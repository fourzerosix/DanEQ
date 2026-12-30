"""DanEQ command line entry point."""
from __future__ import annotations

import argparse
import locale
import os
import signal
import sys

import numpy as np

from . import __version__, audio, config, sounds
from .dsp import LAYOUTS, PRESET_ORDER, Equalizer, apply_apo, layout_for, parse_apo, preset_gains, to_apo
from .effects import ORDER, FxRack, SpeedControl
from .player import SourceSwitch, scan
from .themes import THEME_ORDER

BLOCK = 1024
SHORTCUTS = sorted(set(sounds.ALL) - {"music"}) + ["music"]
VIEW_NAMES = ["spectrum", "waterfall", "scope", "vectorscope", "radial", "vinyl", "reel-to-reel",
              "fire", "starfield", "ripples", "matrix", "tunnel", "plasma", "aurora", "vu-meters", "skyline", "shoreline"]
STYLE_NAMES = ["braille", "line", "mirror", "dots", "blocks", "ascii"]


def parse_beat(text: str) -> float:
    from .synth import BEATS
    t = text.lower()
    return BEATS[t] if t in BEATS else float(t)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="daneq", allow_abbrev=False,
        description="DanEQ: a btop-style terminal equalizer, effects rack and audio visualizer.",
        epilog="With no FILE, --demo or sound shortcut, DanEQ equalizes all system audio via a virtual sink.")
    p.add_argument("files", nargs="*", metavar="FILE",
                   help="audio files, folders or .m3u playlists to play through DanEQ (WAV, FLAC, OGG, MP3, M4A, ...)")
    src = p.add_argument_group("test signals and easter eggs")
    src.add_argument("--demo", nargs="?", const="music", choices=sorted(sounds.ALL), metavar="NAME",
                     help="built-in signal (see --list-demos); default: music")
    for name in SHORTCUTS:
        try:
            src.add_argument(f"--{name}", dest="demo", action="store_const", const=name,
                             help=argparse.SUPPRESS)
        except argparse.ArgumentError:
            pass
    src.add_argument("--beat", metavar="HZ|NAME", default="10",
                     help="binaural beat frequency or delta/theta/alpha/beta/gamma/schumann (default 10)")
    src.add_argument("--carrier", type=float, default=220.0, metavar="HZ", help="binaural carrier (default 220)")
    src.add_argument("--clip", metavar="NAME|PATH|URL", help="play a clip from the clip library, a local file or a URL")
    src.add_argument("--list-clips", action="store_true", help="list the clip library and exit")
    src.add_argument("--list-demos", action="store_true", help="list all built-in signals and exit")
    io = p.add_argument_group("audio routing")
    io.add_argument("--backend", choices=["auto", "pulse", "portaudio"], default="auto",
                    help="audio backend: pulse (Linux, default there) or portaudio (macOS default)")
    io.add_argument("--input", metavar="DEVICE", help="portaudio: capture device name or number (default: BlackHole/loopback)")
    io.add_argument("--output", metavar="DEVICE", help="portaudio: output device name or number (default: system output)")
    io.add_argument("--list-devices", action="store_true", help="portaudio: list audio devices and exit")
    io.add_argument("--no-output", action="store_true", help="do not play audio, just process and visualize")
    io.add_argument("--sink", metavar="NAME", help="output sink (default: current default sink)")
    io.add_argument("--capture", metavar="SOURCE", help="capture from this source instead of the virtual sink")
    io.add_argument("--record", metavar="FILE", help="record the processed output to this WAV file from the start")
    io.add_argument("--rate", type=int, default=48000, help="sample rate (default 48000)")
    io.add_argument("--latency", type=int, default=30, metavar="MS", help="stream latency in ms (default 30)")
    io.add_argument("--loop", action="store_true", help="same as --repeat all")
    pb = p.add_argument_group("playback (files and folders)")
    pb.add_argument("--repeat", choices=["off", "all", "one"], help="repeat mode (default off)")
    pb.add_argument("--shuffle", action="store_true", help="shuffle the playlist")
    pb.add_argument("--once", action="store_true", help="quit when the playlist ends instead of staying open")
    pb.add_argument("--recursive", action="store_true", help="include sub-folders when a folder is given")
    pb.add_argument("--pitch", type=float, metavar="ST", help="pitch shift in semitones, -12 to 12 (tempo unchanged)")
    pb.add_argument("--tempo", type=float, metavar="PCT", help="tempo in percent, 50 to 200 (pitch unchanged)")
    pb.add_argument("--screw", type=float, metavar="RATIO",
                    help="screw mode: slow pitch and tempo together like a record, 0.5 to 1.25 (try 0.75)")
    ui = p.add_argument_group("interface")
    ui.add_argument("--bands", type=int, choices=sorted(LAYOUTS), help="number of EQ bands (default 10)")
    ui.add_argument("--preset", choices=PRESET_ORDER, help="start with this EQ preset")
    ui.add_argument("--import", dest="import_apo", metavar="FILE",
                    help="load a curve from Equalizer APO text (the web deck's export, AutoEq's ParametricEQ.txt, ...)")
    ui.add_argument("--theme", choices=THEME_ORDER, help="color theme")
    ui.add_argument("--view", choices=VIEW_NAMES, help="start in this view")
    ui.add_argument("--style", choices=STYLE_NAMES, help="spectrum bar style")
    ui.add_argument("--fx", metavar="LIST", help="enable effects at start, e.g. reverb,echo,comp")
    ui.add_argument("--fps", type=int, metavar="N", help="target frame rate (default 60)")
    ui.add_argument("--nerd", action="store_true", help="start in nerd mode (audio processes and streams)")
    ui.add_argument("--transparent", action="store_true", help="do not paint the theme background (use the terminal's own)")
    ui.add_argument("--no-mouse", action="store_true", help="disable mouse support")
    misc = p.add_argument_group("maintenance")
    misc.add_argument("--list", action="store_true", help="list output sinks and exit")
    misc.add_argument("--export", action="store_true", help="print saved settings as Equalizer APO text and exit")
    misc.add_argument("--list-presets", action="store_true", help="list EQ presets and exit")
    misc.add_argument("--restore", action="store_true", help="remove a leftover virtual sink and fix the default sink")
    misc.add_argument("--selftest", action="store_true", help="verify the DSP against its analytic response and exit")
    misc.add_argument("--version", action="version", version=f"daneq {__version__}")
    return p


def selftest() -> int:
    """Pushes real tones through the filters and checks them against the displayed curve."""
    rate, bad = 48000, 0
    print(f"DanEQ {__version__} DSP self-test ({rate} Hz)")
    for nb in sorted(LAYOUTS):
        eq = Equalizer(nb, rate, 1)
        x = (np.random.default_rng(0).standard_normal((rate, 1)) * 0.1).astype(np.float32)
        flat_ok = float(np.abs(eq.process(x) - x).max()) < 1e-6
        bad += not flat_ok
        print(f"  {nb:2d}-band flat passthrough: {'PASS' if flat_ok else 'FAIL'}")
        for gain in (9.0, -9.0):
            worst = 0.0
            for i, f in enumerate(eq.freqs):
                e = Equalizer(nb, rate, 1)
                e.set_gain(i, gain)
                t = np.arange(rate * 2) / rate
                tone = (0.1 * np.sin(2 * np.pi * f * t)).astype(np.float32)[:, None]
                y = e.process(tone)[rate:]
                meas = 20 * np.log10(y.std() / tone[rate:].std())
                worst = max(worst, abs(meas - float(e.response_db([f])[0])))
            ok = worst < 0.1
            bad += not ok
            print(f"  {nb:2d}-band {gain:+.0f} dB, every band: worst error {worst:.3f} dB: {'PASS' if ok else 'FAIL'}")
    rack = FxRack(rate)
    x = (np.random.default_rng(1).standard_normal((BLOCK * 8, 2)) * 0.1)
    for fx in rack.fx:
        fx.set_enabled(True)
        y = np.vstack([fx.process(x[i:i + BLOCK]) for i in range(0, len(x), BLOCK)])
        ok = bool(np.isfinite(y).all()) and y.shape == x.shape
        bad += not ok
        print(f"  fx {fx.name:<15s} finite and shape-preserving: {'PASS' if ok else 'FAIL'}")
        fx.set_enabled(False)
    from .player import ArrayDecoder, TrackPlayback
    tone = np.sin(2 * np.pi * 440 * np.arange(rate * 4) / rate) * 0.4
    for label, (pitch, tempo, screw), want_len, want_hz in (
            ("tempo 150%", (0.0, 1.5, 1.0), 4 / 1.5, 440.0), ("pitch +12 st", (12.0, 1.0, 1.0), 4.0, 880.0),
            ("screw 0.5", (0.0, 1.0, 0.5), 8.0, 220.0)):
        tp = TrackPlayback("selftest", rate, ArrayDecoder(tone, rate))
        blocks, done = [], False
        while not done and len(blocks) < 2000:
            b, done = tp.render(BLOCK, tempo, pitch, screw)
            blocks.append(b)
        y = np.vstack(blocks)[:, 0]
        nz = np.flatnonzero(np.abs(y) > 1e-4)
        length = (nz[-1] + 1) / rate
        seg = y[len(y) // 4: len(y) // 4 + 16384]
        hz = np.argmax(np.abs(np.fft.rfft(seg * np.hanning(len(seg))))) * rate / len(seg)
        ok = abs(length - want_len) < 0.1 and abs(hz - want_hz) < 0.02 * want_hz + 3
        bad += not ok
        print(f"  speed {label:<12s} length {length:5.2f}s (want {want_len:5.2f}) pitch {hz:6.1f} Hz (want {want_hz:.0f}): {'PASS' if ok else 'FAIL'}")
    print("RESULT:", "all checks passed" if not bad else f"{bad} check(s) failed")
    return 1 if bad else 0


def _die(msg: str) -> int:
    print(f"daneq: {msg}", file=sys.stderr)
    return 1


def _saved_eq(cfg: dict, nb, rate: int) -> Equalizer:
    """An equalizer with the saved curve for this layout. Damaged settings are skipped, never fatal."""
    nb = nb or int(config.number(cfg, "bands", 10))
    eq = Equalizer(nb if nb in LAYOUTS else 10, rate, 2)
    for key, load in (("shape", eq.load_shape), ("gains", eq.set_gains)):
        table = cfg.get(key)
        saved = table.get(str(eq.nbands)) if isinstance(table, dict) else None
        if saved:
            try:
                load(saved)
            except (TypeError, ValueError):
                pass
    eq.set_preamp(config.number(cfg, "preamp", 0.0))
    return eq


def _apply_preset(eq: Equalizer, name: str) -> None:
    eq.reset_shape()
    eq.set_gains(preset_gains(name, eq.freqs))


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    for flag, val, lo, hi in (("--rate", args.rate, 8000, 192000), ("--latency", args.latency, 1, 5000), ("--fps", args.fps or 60, 1, 240),
                              ("--carrier", args.carrier, 20, 20000)):
        if not lo <= val <= hi:
            parser.error(f"{flag} must be between {lo} and {hi}")
    curve = None
    if args.import_apo:
        try:
            with open(os.path.expanduser(args.import_apo), encoding="utf-8", errors="replace") as f:
                curve = parse_apo(f.read())
        except (OSError, ValueError) as exc:
            return _die(f"cannot import {args.import_apo}: {exc}")
        args.bands = args.bands or layout_for(len(curve["bands"]))
    if args.selftest:
        return selftest()
    if args.list_presets:
        print("\n".join(PRESET_ORDER))
        return 0
    if args.list_demos:
        for name in sorted(sounds.ALL):
            print(f"{name:12s} {sounds.DESCRIPTIONS.get(name, '')}")
        return 0
    if args.list_clips:
        from . import clips
        print(clips.describe())
        return 0
    if args.export:
        eq = _saved_eq(config.load(), args.bands, args.rate)
        if args.preset:
            _apply_preset(eq, args.preset)
        if curve:
            apply_apo(eq, curve)
        print(to_apo(eq), end="")
        return 0
    if args.list_devices:
        try:
            for i, name, n_in, n_out, rate, virt in audio.list_devices():
                print(f"{i:3d}  in={n_in} out={n_out}  {rate}Hz  {name}{'  [virtual]' if virt else ''}")
        except audio.AudioError as exc:
            return _die(str(exc))
        return 0
    if args.list or args.restore:
        try:
            if args.restore:
                print("default sink:", audio.restore() or "(none)")
            else:
                for idx, name in audio.list_sinks():
                    print(f"{idx}\t{name}")
        except audio.AudioError as exc:
            return _die(str(exc))
        return 0

    for name in ("", "C.UTF-8", "en_US.UTF-8"):         # ssh often forwards a LANG that this machine does not have
        try:
            locale.setlocale(locale.LC_ALL, name)
            break
        except locale.Error:
            continue
    if "utf" not in (locale.getpreferredencoding(False) or "").lower():
        print("daneq: warning: terminal is not UTF-8; try LANG=en_US.UTF-8", file=sys.stderr)
    if not sys.stdout.isatty():
        return _die("needs an interactive terminal (try --selftest for a headless check)")

    cfg = config.load()
    notice = ""
    rate, mode = args.rate, "system"
    vsink = source = sink = collector = None
    raw_paths = list(args.files)
    if args.clip:
        from . import clips
        try:
            raw_paths.append(clips.resolve(args.clip))
        except clips.ClipError as exc:
            return _die(str(exc))
    playlist = scan(raw_paths, args.recursive) if raw_paths else []
    if raw_paths and not playlist:
        return _die("no audio files found in: " + ", ".join(raw_paths))
    missing = [pth for pth in playlist if not os.path.exists(pth)]
    if missing:
        playlist = [pth for pth in playlist if pth not in set(missing)]
        if not playlist:
            return _die("file not found: " + ", ".join(missing[:5]))
        notice = f"skipped {len(missing)} missing file(s), first: {os.path.basename(missing[0])}"
    live = not (playlist or args.demo)
    if args.transparent:
        cfg["theme_background"] = False
    backend = args.backend
    if backend == "auto":
        backend = "pulse" if (sys.platform.startswith("linux") and audio.have_pulse_tools()) else \
                  ("portaudio" if audio.have_portaudio() else "pulse")
    mac_in = route = None

    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda *_: sys.exit(0))

    try:
        speed = SpeedControl(rate)
        saved_speed = cfg.get("speed")
        if isinstance(saved_speed, dict):
            for key in ("pitch", "tempo", "screw"):
                try:
                    speed.p[key] = float(saved_speed[key])
                except (KeyError, TypeError, ValueError):
                    pass
            speed.enabled = bool(saved_speed.get("on", True))
        for key, val, lo, hi in (("pitch", args.pitch, -12.0, 12.0), ("tempo", args.tempo, 50.0, 200.0), ("screw", args.screw, 0.5, 1.25)):
            if val is not None:
                speed.p[key] = min(max(float(val), lo), hi)
                speed.enabled = True
        if playlist:
            mode = os.path.basename(playlist[0]) if len(playlist) == 1 else f"{len(playlist)} tracks"
            # --once means "quit at the end", so a repeat mode saved from last time must not keep it going forever
            repeat = args.repeat or ("all" if args.loop else "off" if args.once else cfg.get("repeat", "off"))
            shuffle = args.shuffle or bool(cfg.get("shuffle", False))
            source = SourceSwitch(None, rate, BLOCK, speed, once=args.once)
            source.start_player(playlist, 0, repeat=repeat, shuffle=shuffle)
        elif args.demo:
            mode = f"demo:{args.demo}"
            try:
                opts = {"beat": parse_beat(args.beat), "carrier": args.carrier}
            except (KeyError, ValueError):
                return _die("--beat needs a number or one of delta, theta, alpha, beta, gamma, schumann")
            source = SourceSwitch(audio.GenSource(sounds.ALL[args.demo](rate, BLOCK, **opts)), rate, BLOCK, speed)
            if args.demo == "binaural":
                mode = f"binaural {opts['beat']:g} Hz beat (use headphones)"
        if live and backend == "portaudio" and not args.no_output:
            mac_in = audio.find_device(args.input or args.capture, "input") if (args.input or args.capture) else audio.pick_loopback()
            if mac_in is None:
                return _die("no loopback capture device found.\n" + audio.mac_help())
            rate = mac_in[4]
        eq = _saved_eq(cfg, args.bands, rate)
        if args.preset:
            _apply_preset(eq, args.preset)
        if curve:
            left = apply_apo(eq, curve)
            notice = f"imported {len(curve['bands']) - left} bands from {os.path.basename(args.import_apo)}"
            if left or curve["skipped"]:
                notice += f" ({left + curve['skipped']} filter(s) did not fit)"
        fx = FxRack(rate)
        if isinstance(cfg.get("fx"), dict):
            fx.load(cfg["fx"])
        if args.fx:
            for name in args.fx.split(","):
                f = fx.by_short(name.strip())
                if f is None:
                    return _die(f"unknown effect '{name}'. Choose from: " + ", ".join(c.short.lower() for c in ORDER))
                f.set_enabled(True)
        for key, val in (("theme", args.theme), ("view", args.view), ("style", args.style), ("fps", args.fps)):
            if val:
                cfg[key] = val
        if args.nerd:
            cfg["nerd_start"] = True

        dst = "(no output)"
        src = ""
        if args.no_output:
            if live:
                return _die("--no-output needs FILE, --demo or a sound shortcut")
            sink = audio.NullSink(rate)
        elif backend == "portaudio":
            if not audio.have_portaudio():
                return _die("the portaudio backend needs: pip install sounddevice\n" + (audio.mac_help() if sys.platform == "darwin" else ""))
            out = audio.find_device(args.output, "output") if args.output else audio.pick_output()
            if out is None:
                return _die("no real output device found (try --list-devices and --output NAME)")
            if live:
                source = audio.SdSource(mac_in[0], rate, BLOCK)
                src = f"capture '{mac_in[1]}'"
                if sys.platform == "darwin":
                    route = audio.MacRoute(mac_in[1])
                    if not route.open():
                        src += f" (set Sound Output to '{mac_in[1]}')"
            dst = out[1]
            sink = audio.SdSink(out[0], rate, BLOCK)
        else:
            if not audio.have_pulse_tools():
                return _die("pactl/parec/pacat not found. Install pulseaudio-utils (works with PipeWire too), "
                            "or use --demo --no-output" + (("\n" + audio.mac_help()) if sys.platform == "darwin" else ""))
            if live and not args.capture:
                vsink = audio.VirtualSink(rate, args.sink)
                dst = vsink.open()
                source = audio.ParecSource(vsink.monitor, rate, BLOCK, max(10, args.latency // 2))
                src = f"all apps via sink '{audio.VSINK}'"
            else:
                dst = args.sink or audio.default_sink() or "default"
                if live:
                    source = audio.ParecSource(args.capture, rate, BLOCK, max(10, args.latency // 2))
            sink = audio.PacatSink(args.sink if args.sink else (vsink.target if vsink else None), rate, args.latency)
        if live:
            info = f"{args.capture or src} > {dst}  {rate}Hz"
        else:
            info = f"{mode} > {dst}  {rate}Hz"
        lat = (args.latency * 1.5 + BLOCK * 1000.0 / rate) if not args.no_output else 0.0

        from .engine import Engine
        from .nerd import Collector
        from . import ui
        collector = Collector()
        collector.start()
        if not isinstance(source, SourceSwitch):
            source = SourceSwitch(source, rate, BLOCK, speed)
        engine = Engine(eq, source, sink, rate, BLOCK, latency_ms=lat, fx=fx)
        if args.record:
            try:
                engine.start_recording(args.record)
            except OSError as exc:
                return _die(f"cannot record to {args.record}: {exc}")
        engine.start()
        try:
            state = ui.run(engine, eq, fx, cfg, info, mouse=not args.no_mouse, collector=collector, speed=speed, notice=notice)
        finally:
            engine.stop()
            engine.stop_recording()               # writes the final WAV header, also on SIGTERM
            collector.stop()
        if state:
            config.save(state)
        if engine.error:
            return _die(str(engine.error))
        if source.player is not None and source.player.message:
            print(f"daneq: {source.player.message}", file=sys.stderr)
        return 0
    except audio.AudioError as exc:
        return _die(str(exc))
    except KeyboardInterrupt:
        return 0
    finally:
        for obj in (source, sink):
            if obj is not None:
                try:
                    obj.close()
                except Exception:  # noqa: BLE001
                    pass
        if vsink is not None:
            vsink.close()
        if route is not None:
            route.close()
