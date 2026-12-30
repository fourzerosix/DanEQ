"""Real-time engine thread: source -> EQ -> meters/analyzer tap -> sink."""
from __future__ import annotations

import threading
import time
import wave
from pathlib import Path

import numpy as np


class Recorder:
    """Writes what you hear to a 16-bit stereo WAV."""

    LIMIT = 4_000_000_000                 # a WAV header cannot describe more than 4 GB

    def __init__(self, path, rate: int):
        self.path, self.rate, self.frames = Path(path).expanduser(), rate, 0
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.w = wave.open(str(self.path), "wb")  # noqa: SIM115 - closed by close()
        self.w.setnchannels(2)
        self.w.setsampwidth(2)
        self.w.setframerate(rate)

    @property
    def seconds(self) -> float:
        return self.frames / float(self.rate)

    @property
    def full(self) -> bool:
        return self.frames * 4 >= self.LIMIT

    def write(self, y: np.ndarray) -> None:
        self.w.writeframes((np.clip(y, -1.0, 1.0) * 32767.0).round().astype("<i2").tobytes())
        self.frames += len(y)

    def close(self) -> None:
        self.w.close()


class Engine(threading.Thread):
    def __init__(self, eq, source, sink, rate: int, block: int = 1024,
                 nfft: int = 8192, latency_ms: float = 0.0, fx=None):
        super().__init__(name="daneq-engine", daemon=True)
        self.eq = eq
        self.fx = fx
        self.source = source
        self.sink = sink
        self.rate = rate
        self.block = block
        self.nfft = nfft
        self.latency_ms = latency_ms
        self.muted = False
        self.load = 0.0
        self.last_clip = 0.0
        self.error = None
        self.finished = False
        self._stop_evt = threading.Event()
        self._lock = threading.Lock()
        self._ring = np.zeros(nfft, dtype=np.float32)
        self._lr = np.zeros((4096, 2), dtype=np.float32)
        self._peak = np.zeros(2)
        self._ssq = np.zeros(2)
        self._cnt = 0
        self._rec = None
        self._rec_lock = threading.Lock()
        self.rec_error = ""

    def stop(self) -> None:
        self._stop_evt.set()

    # ---- recording ----------------------------------------------------------
    @property
    def recording(self):
        """The active Recorder, or None."""
        return self._rec

    def start_recording(self, path) -> Path:
        rec = Recorder(path, self.rate)
        with self._rec_lock:
            old, self._rec, self.rec_error = self._rec, rec, ""
        if old is not None:
            old.close()
        return rec.path

    def stop_recording(self):
        """Closes the file and returns the Recorder (None when nothing was being recorded)."""
        with self._rec_lock:
            rec, self._rec = self._rec, None
        if rec is not None:
            rec.close()
        return rec

    def _record(self, y) -> None:
        with self._rec_lock:
            if self._rec is None:
                return
            try:
                self._rec.write(y)
                if not self._rec.full:
                    return
                self.rec_error = "recording stopped at the 4 GB limit of WAV files"
            except OSError as exc:                     # disk full: keep playing, say so
                self.rec_error = f"recording stopped: {exc}"
            rec, self._rec = self._rec, None
        try:
            rec.close()
        except OSError:
            pass

    def run(self) -> None:
        try:
            for blk in self.source:
                if self._stop_evt.is_set():
                    break
                t0 = time.perf_counter()
                y = self.eq.process(blk)
                if self.fx is not None:
                    y = self.fx.process(y)
                if self.muted:
                    y = np.zeros_like(y)
                absy = np.abs(y)
                peak = absy.max(axis=0)
                mono = y.mean(axis=1)
                with self._lock:
                    self._peak = np.maximum(self._peak, peak)
                    self._ssq += (y.astype(np.float64) ** 2).sum(axis=0)
                    self._cnt += len(y)
                    self._lr = (y[-4096:].astype(np.float32) if len(y) >= 4096
                                else np.vstack((self._lr[len(y):], y.astype(np.float32))))
                    if len(mono) >= self.nfft:
                        self._ring = mono[-self.nfft:].copy()
                    else:
                        self._ring = np.concatenate((self._ring[len(mono):], mono))
                if peak.max() > 1.0:
                    self.last_clip = time.time()
                if peak.max() > 0.9:  # soft knee limiter: never exceeds full scale
                    y = np.where(absy > 0.9, np.sign(y) * (0.9 + 0.1 * np.tanh((absy - 0.9) / 0.1)), y)
                self._record(y)
                busy = time.perf_counter() - t0
                self.load += 0.1 * (busy / (len(blk) / self.rate) - self.load)
                self.sink.write(np.ascontiguousarray(y, dtype="<f4").tobytes())
        except Exception as exc:  # noqa: BLE001 - surfaced to the UI
            if not self._stop_evt.is_set():
                self.error = exc
        finally:
            self.stop_recording()
            self.finished = True

    # ---- taps for the UI --------------------------------------------------
    def snapshot(self) -> np.ndarray:
        with self._lock:
            return self._ring.copy()

    def snapshot_lr(self) -> np.ndarray:
        with self._lock:
            return self._lr.copy()

    def take_meter(self):
        """Peak and RMS (linear, per channel) since the last call."""
        with self._lock:
            peak = self._peak.copy()
            rms = np.sqrt(self._ssq / max(self._cnt, 1))
            self._peak[:] = 0
            self._ssq[:] = 0
            self._cnt = 0
        return peak, rms
