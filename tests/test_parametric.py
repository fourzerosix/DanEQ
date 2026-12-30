"""Parametric EQ, Equalizer APO import, recording, chop, and the bugs fixed in 0.5.0."""
import json
import subprocess
import sys
import wave

import numpy as np
import pytest

from daneq import audio, cli, clips, config, visuals
from daneq.dsp import LAYOUTS, Equalizer, apply_apo, layout_for, parse_apo, to_apo
from daneq.engine import Engine
from daneq.player import FilePlayer, scan

RATE = 48000


def tone(f, seconds=1.0, amp=0.1):
    return (amp * np.sin(2 * np.pi * f * np.arange(int(RATE * seconds)) / RATE)).astype(np.float32)[:, None]


def write_wav(path, seconds=1.0, f=440, rate=RATE):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((tone(f, seconds, 0.3)[:, 0] * 32767).astype("<i2").tobytes())
    return str(path)


# ---- parametric EQ ------------------------------------------------------------------------------
@pytest.mark.parametrize("kind,f,gain,q", [("peak", 1234.0, 9.0, 4.0), ("peak", 90.0, -7.5, 0.5), ("lowshelf", 300.0, 6.0, 0.7),
                                           ("highshelf", 5000.0, -9.0, 0.7), ("peak", 9000.0, 6.0, 12.0)])
def test_moved_bands_still_match_the_displayed_curve(kind, f, gain, q):
    eq = Equalizer(4, RATE, 1)
    eq.set_kind(1, kind)
    eq.set_freq(1, f)
    eq.set_q(1, q)
    eq.set_gain(1, gain)
    x = tone(f, 2.0)
    y = eq.process(x)[RATE:]
    assert abs(20 * np.log10(y.std() / x[RATE:].std()) - float(eq.response_db([f])[0])) < 0.05


def test_band_shape_limits_reset_and_custom_flag():
    eq = Equalizer(10, RATE)
    assert not eq.is_custom()
    eq.set_freq(3, 5)
    eq.set_q(3, 999)
    assert eq.freqs[3] == 20.0 and eq.qs[3] == 12.0 and eq.is_custom() and eq.is_custom(3) and not eq.is_custom(2)
    eq.set_kind(3, "highshelf")
    assert eq.qs[3] == 0.707
    eq.set_gain(3, float("nan"))
    assert eq.gains[3] == 0.0
    eq.reset_shape(3)
    assert not eq.is_custom()
    with pytest.raises(ValueError):
        eq.set_kind(0, "wobble")


def test_setting_changes_and_bypass_do_not_click():
    eq = Equalizer(10, RATE, 1)
    x = tone(200, 1.0, 0.5)
    biggest = np.abs(np.diff(x[:, 0])).max()
    out = []
    for n, i in enumerate(range(0, len(x), 1024)):
        if n == 10:
            eq.set_gains([12.0] * 10)
        if n == 20:
            eq.set_bypass(True)
        if n == 30:
            eq.set_bypass(False)
        out.append(eq.process(x[i:i + 1024]))
    y = np.concatenate(out)[:, 0]
    gain = 10 ** (float(eq.response_db([200])[0]) / 20)
    assert np.abs(np.diff(y)).max() < biggest * gain * 1.5


def test_a_nan_block_does_not_silence_the_filters_forever():
    eq = Equalizer(4, RATE, 1)
    eq.set_gain(1, 6)
    x = tone(440)
    bad = x[:1024].copy()
    bad[10] = np.nan
    assert np.isfinite(eq.process(bad)).all()
    y = eq.process(x)
    assert np.isfinite(y).all() and y.std() > 0.05


def test_auto_headroom_sees_a_narrow_peak():
    eq = Equalizer(10, RATE, 1)
    eq.set_freq(5, 1017.0)
    eq.set_q(5, 12.0)
    eq.set_gain(5, 12.0)
    eq.auto_headroom()
    assert -0.5 <= float(eq.response_db(np.linspace(900, 1150, 5000)).max()) <= 0.01


# ---- Equalizer APO text ---------------------------------------------------------------------------
def test_apo_round_trip():
    a = Equalizer(6, RATE)
    a.set_gains([3, -2, 0, 4.5, 1, -6])
    a.set_freq(2, 777)
    a.set_q(2, 3.3)
    a.set_kind(4, "highshelf")
    a.set_preamp(-4.5)
    parsed = parse_apo(to_apo(a))
    b = Equalizer(layout_for(len(parsed["bands"])), RATE)
    assert b.nbands == 6 and apply_apo(b, parsed) == 0
    f = np.geomspace(20, 20000, 200)
    assert np.abs(a.response_db(f) - b.response_db(f)).max() < 0.05


def test_apo_import_reads_autoeq_style_files_and_keeps_the_biggest_filters():
    text = "\ufeffPreamp: -6,1 dB\r\n" + "".join(
        f"Filter {i}: ON {'LSC' if i == 1 else 'PK'} Fc {100 * i} Hz Gain {i / 2:.1f} dB Q 1.41\r\n" for i in range(1, 13))
    text += "Filter 13: OFF PK Fc 50 Hz Gain 9.0 dB Q 1\nFilter 14: ON LP Fc 50 Hz\n"
    p = parse_apo(text)
    assert p["preamp"] == -6.1 and len(p["bands"]) == 12 and p["skipped"] == 1 and layout_for(12) == 10
    eq = Equalizer(10, RATE)
    assert apply_apo(eq, p) == 2 and eq.gains == [i / 2 for i in range(3, 13)] and eq.preamp == -6.1
    with pytest.raises(ValueError):
        parse_apo("hello\n")


def test_cli_import_and_export_go_together(tmp_path, monkeypatch):
    src = tmp_path / "curve.txt"
    src.write_text("Preamp: -3.0 dB\nFilter 1: ON PK Fc 432 Hz Gain 5.0 dB Q 2.000\n")
    r = subprocess.run([sys.executable, "-m", "daneq", "--import", str(src), "--export"], capture_output=True, text=True,
                       env={"PATH": "/usr/bin:/bin", "XDG_CONFIG_HOME": str(tmp_path), "PYTHONPATH": "."})
    assert r.returncode == 0 and "Preamp: -3.0 dB" in r.stdout and "PK Fc 432 Hz Gain 5.0 dB Q 2.000" in r.stdout
    assert r.stdout.count("Filter") == 4                         # the smallest layout that fits
    assert cli.main(["--import", str(tmp_path / "nope.txt"), "--export"]) == 1


# ---- settings -----------------------------------------------------------------------------------------
def test_shape_is_saved_and_damaged_settings_are_survivable(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    a = Equalizer(4, RATE)
    a.set_freq(1, 640)
    config.save({"bands": 4, "gains": {"4": [1, 2, 3, 4]}, "shape": {"4": a.shape()}, "preamp": -2})
    eq = cli._saved_eq(config.load(), None, RATE)
    assert eq.nbands == 4 and eq.freqs[1] == 640 and eq.gains == [1, 2, 3, 4] and eq.preamp == -2
    for junk in ([], "x", {"gains": None, "bands": "many", "preamp": "loud", "shape": {"10": {"freqs": ["a", None], "kinds": 7}}},
                 {"gains": {"10": 5}}):
        config.path().write_text(json.dumps(junk))
        assert cli._saved_eq(config.load(), None, RATE).nbands == 10


# ---- recording -----------------------------------------------------------------------------------------
class ListSink:
    def __init__(self):
        self.data = b""

    def write(self, b):
        self.data += b


def test_the_recording_is_what_was_played(tmp_path):
    eq = Equalizer(4, RATE)
    eq.set_gain(0, 6)
    x = np.repeat(tone(440, 0.5, 0.4), 2, axis=1)
    sink = ListSink()
    e = Engine(eq, [x[i:i + 1024] for i in range(0, len(x), 1024)], sink, RATE)
    path = e.start_recording(tmp_path / "deep" / "out.wav")
    e.run()
    assert e.recording is None and e.error is None
    with wave.open(str(path)) as w:
        assert (w.getnchannels(), w.getframerate(), w.getnframes()) == (2, RATE, len(x))
        got = np.frombuffer(w.readframes(len(x)), "<i2") / 32767.0
    assert np.abs(got - np.frombuffer(sink.data, "<f4")).max() < 1e-4


# ---- player ----------------------------------------------------------------------------------------------
def test_unreadable_first_track_is_skipped(tmp_path):
    bad = tmp_path / "bad.wav"
    bad.write_bytes(b"not audio")
    good = write_wav(tmp_path / "good.wav")
    p = FilePlayer([str(bad), good], RATE)
    assert p.title == "good" and p.playing and "skipped" in p.message
    assert np.abs(np.vstack([p.read_block() for _ in range(4)])).max() > 0.1
    p = FilePlayer([str(bad)], RATE)
    assert p.ended and not p.playing and "bad" in p.message and not p.read_block().any()


def test_pause_seek_and_chop_do_not_click(tmp_path):
    p = FilePlayer([write_wav(tmp_path / "a.wav", 4.0, 200)], RATE)
    out = []
    for n in range(120):
        if n == 30:
            p.pause()
        if n == 40:
            p.play()
        if n == 60:
            before = p.position()
            p.chop(0.5)
            assert abs(before - p.position() - 0.5) < 0.01
        if n == 80:
            p.seek_abs(1.2345)
        out.append(p.read_block())
    y = np.vstack(out)[:, 0]
    limit = 0.3 * 2 * np.pi * 200 / RATE
    assert np.abs(np.diff(y)).max() < limit * 2.5
    assert not y[35 * 1024:39 * 1024].any()


def test_playlists_with_equals_signs_boms_and_pls(tmp_path):
    (tmp_path / "a.m3u8").write_text("\ufeffa=b.wav\n#EXTINF:1,x\nsub/c.wav\n", encoding="utf-8")
    assert scan([tmp_path / "a.m3u8"]) == [str(tmp_path / "a=b.wav"), str(tmp_path / "sub/c.wav")]
    (tmp_path / "b.pls").write_text("[playlist]\nNumberOfEntries=2\nFile1=x=1.wav\nTitle1=Hey\nFile2=y.wav\nLength1=-1\nVersion=2\n")
    assert scan([tmp_path / "b.pls"]) == [str(tmp_path / "x=1.wav"), str(tmp_path / "y.wav")]
    p = FilePlayer([], RATE)
    p.add(s for s in [write_wav(tmp_path / "z.wav")])
    assert p.count == 1 and p.order == [0] and p.title == "z"


# ---- everything else ---------------------------------------------------------------------------------------
def test_pactl_is_asked_for_english(monkeypatch):
    seen = {}

    def fake(cmd, **kw):
        seen.update(kw["env"])
        return subprocess.CompletedProcess(cmd, 0, "Default Sink: speakers\n", "")

    monkeypatch.setattr(audio.subprocess, "run", fake)
    monkeypatch.setenv("LANG", "de_DE.UTF-8")
    assert audio.default_sink() == "speakers" and seen["LC_ALL"] == "C"


def test_vectorscope_copes_with_a_silent_channel(recwarn):
    out = []

    class C:
        dim = curve = 0

    st = np.stack((np.zeros(4096), np.random.default_rng(0).standard_normal(4096) * 0.1), 1)
    cx = visuals.Ctx(lambda y, x, s, a=0: out.append(s), C(), 0, 0, 60, 12, np.zeros(120), 0, 0.01, RATE, st.mean(1), st)
    visuals.Vector().draw(cx)
    assert not recwarn.list and not any("nan" in s for s in out)


def test_custom_clip_library_can_be_malformed(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    (tmp_path / "daneq").mkdir()
    for text in ("[1, 2]", '{"a": 5, "b": {"url": "https://x.org/b.ogg"}}', "nope"):
        (tmp_path / "daneq" / "clips.json").write_text(text)
        assert "moon" in clips.library() and clips.describe()
    monkeypatch.chdir(tmp_path)
    (tmp_path / "moon").mkdir()                                     # a folder called moon must not shadow the clip
    monkeypatch.setattr(clips, "download", lambda url, dest: dest)
    assert "Neil_Armstrong" in clips.resolve("moon")


def test_music_clips_are_direct_audio_links():
    assert len(clips.MUSIC) >= 8
    for name, (title, who, year, why, url) in clips.MUSIC.items():
        assert url.startswith("https://upload.wikimedia.org/") and url.endswith(".mp3") and title and who and 1900 < year < 2026 and why
        assert clips.library()[name]["url"] == url


def test_porch_figures_unpack():
    p = visuals.porch()
    assert p.shape == visuals.PORCH_SIZE and p.max() <= 15 and 0.3 < (p > 0).mean() < 0.8


def test_layout_for():
    assert [layout_for(n) for n in (1, 4, 5, 8, 9, 40)] == [4, 4, 6, 8, 10, 10] and set(LAYOUTS) == {4, 6, 8, 10}
