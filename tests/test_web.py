"""The web deck runs a JavaScript port of the signal path. These tests run both and compare the samples (needs node)."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from daneq.dsp import Equalizer
from daneq.effects import ORDER

ROOT = Path(__file__).resolve().parent.parent
DSP = ROOT / "site" / "dsp.js"
RATE, BLOCK = 48000, 1024
node = pytest.mark.skipif(not shutil.which("node") or not DSP.exists(), reason="needs node and a checkout with site/")

HARNESS = """
const D = require(process.argv[1]), fs = require('fs'), job = JSON.parse(process.argv[2]);
const raw = fs.readFileSync(0), x = new Float32Array(raw.buffer, raw.byteOffset, raw.length / 4), n = x.length / 2;
const out = [];
const L = Float64Array.from({length: n}, (_, i) => x[2 * i]), R = Float64Array.from({length: n}, (_, i) => x[2 * i + 1]);
if (job.speed) {
  const d = new D.Deck(job.rate); d.load(Float32Array.from(L), Float32Array.from(R), false); d.speed = job.speed; d.playing = true;
  const a = new Float64Array(128), b = new Float64Array(128); let k = 0;
  while (!d.ended && k++ < 1e5) { d.render(a, b, 128); for (let i = 0; i < 128; i++) out.push(a[i], b[i]); }
} else {
  let unit;
  if (job.fx) { const r = new D.Rack(job.rate); r.set({[job.fx]: {on: true, p: job.p}}, false); unit = r; }
  else { unit = new D.Equalizer(); unit.now = {rows: job.bands.map(b => D.biquad(b[0], b[1], b[2], b[3], job.rate)), pre: 10 ** (job.pre / 20), bypass: false}; }
  for (let s = 0; s < n; s += job.block) { const a = L.subarray(s, s + job.block), b = R.subarray(s, s + job.block); unit.process(a, b, a.length); for (let i = 0; i < a.length; i++) out.push(a[i], b[i]); }
}
fs.writeSync(1, Buffer.from(Float32Array.from(out).buffer));
"""


def js(job, x):
    r = subprocess.run(["node", "-e", HARNESS, str(DSP), json.dumps(job)], input=x.astype("<f4").tobytes(), capture_output=True)
    assert r.returncode == 0, r.stderr.decode()
    return np.frombuffer(r.stdout, "<f4").reshape(-1, 2)


@pytest.fixture(scope="module")
def music():
    rng = np.random.default_rng(4)
    t = np.arange(BLOCK * 48) / RATE
    beat = np.exp(-(t % 0.25) * 9)
    x = np.stack((np.sin(2 * np.pi * 220 * t) + 0.5 * np.sin(2 * np.pi * 3100 * t), np.sin(2 * np.pi * 277 * t)), 1)
    return (0.35 * x * beat[:, None] + 0.05 * rng.standard_normal(x.shape)).astype(np.float32)


@node
def test_js_equalizer_matches_python(music):
    eq = Equalizer(10, RATE)
    eq.set_gains([6, -4, 3, 0, -8, 12, 2, -3, 5, -6])
    eq.set_freq(4, 640)
    eq.set_q(5, 7.0)
    eq.set_kind(2, "highshelf")
    eq.set_preamp(-5)
    job = {"rate": RATE, "block": BLOCK, "pre": eq.preamp, "bands": [list(b) for b in zip(eq.kinds, eq.freqs, eq.gains, eq.qs)]}
    want = np.vstack([eq.process(music[i:i + BLOCK]) for i in range(0, len(music), BLOCK)])
    assert np.abs(js(job, music) - want).max() < 1e-5


@node
@pytest.mark.parametrize("cls", ORDER, ids=lambda c: c.short)
@pytest.mark.parametrize("setting", ["default", "low", "high"])
def test_js_effects_match_python(cls, setting, music):
    fx = cls(RATE)
    fx.set_enabled(True)
    if setting != "default":
        for key, *_ in fx.PARAMS:
            fx.set_norm(key, 0.2 if setting == "low" else 0.8)
    want = np.vstack([fx.process(music[i:i + BLOCK].astype(float)) for i in range(0, len(music), BLOCK)])
    got = js({"rate": RATE, "block": BLOCK, "fx": cls.short, "p": fx.p}, music)
    assert np.abs(got - want).max() < 2e-4 * max(np.abs(want).max(), 1.0)


@node
@pytest.mark.parametrize("pitch,tempo,screw,seconds,hz", [(0, 1, 1, 3.0, 440), (0, 1.5, 1, 2.0, 440), (12, 1, 1, 3.0, 880),
                                                          (0, 1, 0.75, 4.0, 330), (-5, 0.8, 1.1, 3.41, 440 * 2 ** (-5 / 12) * 1.1)])
def test_js_speed_controls_change_what_they_say(pitch, tempo, screw, seconds, hz):
    t = np.arange(RATE * 3) / RATE
    x = np.repeat(0.4 * np.sin(2 * np.pi * 440 * t)[:, None], 2, 1)
    y = js({"rate": RATE, "speed": {"pitch": pitch, "tempo": tempo, "screw": screw}}, x)[:, 0]
    assert abs((np.flatnonzero(np.abs(y) > 1e-3)[-1] + 1) / RATE - seconds) < 0.08
    seg = y[RATE // 2:RATE // 2 + 32768]
    assert abs(np.argmax(np.abs(np.fft.rfft(seg * np.hanning(len(seg)), 1 << 18))) * RATE / (1 << 18) - hz) < 0.01 * hz
    assert np.abs(np.diff(y)).max() < 0.4 * 2 * np.pi * hz / RATE * 1.6       # no clicks at the seams
    if (pitch, tempo, screw) == (0, 1, 1):
        assert np.abs(y[256:RATE] - x[256:RATE, 0]).max() < 1e-6


@node
def test_js_files_parse():
    for f in sorted((ROOT / "site").glob("*.js")):
        r = subprocess.run(["node", "--check", str(f)], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr


def test_site_does_not_hardcode_the_version():
    page = ROOT / "site" / "index.html"
    if page.exists():
        assert not re.search(r"\bv0\.\d+\.\d+", page.read_text(encoding="utf-8"))
