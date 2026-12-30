#!/usr/bin/env python3
"""Builds what the web deck needs out of the daneq package itself. Usage: build_data.py OUT

* data.js: version, band layouts, presets, themes, effects with their knob ranges, and the record shelf. The page never carries
  its own copy of these, so changing them in the app changes them on the site.
* assets/sounds: the app's synthesized animals, cartoon effects and chiptunes, rendered with daneq/sounds.py.
* assets/tunes: the real public domain recordings from daneq/clips.py, downloaded once per build so the page plays them from its
  own address. When one cannot be fetched the shelf links to the original instead, and the build carries on.

Needs numpy, scipy and ffmpeg.
"""
import base64
import json
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from daneq import __version__, clips, cli, dsp, effects, sounds, synth, themes, visuals  # noqa: E402

SR = 44100
U = "https://upload.wikimedia.org/wikipedia/commons/transcoded/"
# made for DanEQ and SAMPire with SAMPire's own instruments, all CC0: file, title, line underneath, beats per minute
HOUSE = [("ferry-lights", "Ferry Lights", "Lo-fi beat made for this page", 82), ("lofi-keys-78", "Lo-fi keys", "Rhodes, tape and vinyl", 78),
         ("boombap-90", "Boom bap", "Swung drums and a sub bass", 90), ("dub-bass-70", "Dub bass", "Heavy bass, rim shots, echo", 70),
         ("house-stabs-124", "House stabs", "Four on the floor", 124), ("satie-gymnopedie-1", "Gymnopedie No. 1", "Satie, 1888, on synth piano", 73),
         ("bach-prelude-c", "Prelude in C", "Bach, 1722, on synth piano", 66), ("greensleeves", "Greensleeves", "Traditional, plucked over strings", 96),
         ("amazing-grace-choir", "Amazing Grace", "Traditional, sung by a synth choir", 80)]
VOICES = [("moon", "One small step", "Neil Armstrong, 1969", U + "b/bb/Neil_Armstrong_small_step.wav/Neil_Armstrong_small_step.wav.mp3"),
          ("infamy", "A date which will live in infamy", "Franklin D. Roosevelt, 1941", U + "7/7e/Roosevelt_Infamy.ogg/Roosevelt_Infamy.ogg.mp3"),
          ("jfk", "Inaugural address", "John F. Kennedy, 1961", U + "d/d5/JFK_inaugural_address.ogg/JFK_inaugural_address.ogg.mp3"),
          ("jazzsinger", "Wait a minute, wait a minute", "Al Jolson in The Jazz Singer, 1927", U + "6/61/Jolson-WaitAMinute.ogg/Jolson-WaitAMinute.ogg.mp3")]
TITLES = {"grace": "Amazing Grace", "twinkle": "Twinkle Twinkle", "row": "Row Your Boat", "jingle": "Jingle Bells", "silentnight": "Silent Night",
          "yankee": "Yankee Doodle", "susanna": "Oh! Susanna", "canon": "Canon in D", "tetris": "Korobeiniki", "ode": "Ode to Joy", "elise": "Fur Elise",
          "birthday": "Happy Birthday", "dtmf": "Touch tones", "dialup": "Dial-up modem", "loudspeaker": "Bullhorn", "cartoon": "Cartoon effects",
          "siren": "Siren", "morse": "DANEQ in Morse", "zoo": "The whole zoo"}


def encode(x, path, rate="80k"):
    pcm = (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "s16le", "-ar", str(SR), "-ac", "2", "-i", "-", "-c:a", "libmp3lame", "-b:a", rate, str(path)],
                   input=pcm, check=True)


def render_sounds(out):
    out.mkdir(parents=True, exist_ok=True)
    jobs = {n: lambda f=f: sounds._animal_buffer(SR, [f], 9.0) for n, f in sounds.ANIMALS.items()}
    jobs["zoo"] = lambda: sounds._animal_buffer(SR, list(sounds.ANIMALS.values()), 60.0)
    jobs.update({n: lambda f=getattr(sounds, n): f(SR) for n in ("cartoon", "loudspeaker", "dialup", "dtmf", "siren", "morse")})
    jobs.update({n: lambda v=v: sounds._chip(SR, sounds._parse(v[1]), v[0]) for n, v in sounds.MELODIES.items()})
    with ThreadPoolExecutor(4) as ex:
        list(ex.map(lambda kv: encode(kv[1](), out / f"{kv[0]}.mp3"), jobs.items()))
    name = lambda n: TITLES.get(n, n.capitalize())  # noqa: E731
    mk = lambda names, bpm=0: [{"id": n, "title": name(n), "src": f"assets/sounds/{n}.mp3", "bpm": bpm or (sounds.MELODIES[n][0] if n in sounds.MELODIES else 0)} for n in names]  # noqa: E731
    return (mk(sounds.MELODIES), mk(["zoo", *sounds.ANIMALS, "cartoon", "loudspeaker", "dialup", "dtmf", "siren", "morse"]))


def fetch(out, key, url):
    """Same-origin copy of a recording, or the original address when it cannot be had right now."""
    dest = out / f"{key}.mp3"
    try:
        clips.download(url, dest)
        head = dest.read_bytes()[:3]
        if dest.stat().st_size < 20000 or not (head == b"ID3" or head[:1] == b"\xff"):
            raise clips.ClipError("that is not an mp3")
        if dest.stat().st_size > 6_000_000 and shutil.which("ffmpeg"):          # some are 320k; the page does not need that
            small = dest.with_suffix(".small.mp3")
            if subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(dest), "-vn", "-map_metadata", "-1", "-c:a", "libmp3lame", "-b:a", "160k", str(small)]).returncode == 0:
                small.replace(dest)
            small.unlink(missing_ok=True)
        return f"assets/tunes/{key}.mp3"
    except (clips.ClipError, OSError) as exc:
        dest.unlink(missing_ok=True)
        print(f"note: {key} will play from its original address ({str(exc)[:120]})", file=sys.stderr)
        return url


def page_of(url):
    """The Commons page that describes a file, for the credit link."""
    name = url.split("/transcoded/")[1].split("/")[2] if "/transcoded/" in url else url.rsplit("/", 1)[1]
    return "https://commons.wikimedia.org/wiki/File:" + name


def shelf(out):
    tunes = out / "assets" / "tunes"
    tunes.mkdir(parents=True, exist_ok=True)
    for f, *_ in HOUSE:
        shutil.copyfile(ROOT / "site" / "tunes" / f"{f}.mp3", tunes / f"{f}.mp3")
    want = {k: v[4] for k, v in clips.MUSIC.items()} | {k: url for k, _, _, url in VOICES}
    with ThreadPoolExecutor(3) as ex:
        got = dict(zip(want, ex.map(lambda kv: fetch(tunes, *kv), want.items())))
    chip, noises = render_sounds(out / "assets" / "sounds")
    return [
        {"name": "House beats", "note": "CC0, made with SAMPire's instruments", "items": [{"id": f, "title": t, "by": by, "bpm": bpm, "src": f"assets/tunes/{f}.mp3"} for f, t, by, bpm in HOUSE]},
        {"name": "Old records", "note": "Real recordings, all in the public domain",
         "items": [{"id": k, "title": t, "by": f"{who}, {year}", "src": got[k], "page": page_of(url)} for k, (t, who, year, _, url) in clips.MUSIC.items()]},
        {"name": "Voices", "note": "Public domain speech and film", "items": [{"id": k, "title": t, "by": by, "src": got[k], "page": page_of(url)} for k, t, by, url in VOICES]},
        {"name": "Chiptunes", "note": "Public domain melodies, played by the app", "items": chip},
        {"name": "Animals and oddities", "note": "All synthesized, no animals were recorded", "items": noises},
        {"name": "Test signals", "note": "Boost a band and watch it bulge", "items": [
            {"id": "pink", "title": "Pink noise", "by": "The best test for an EQ", "gen": "pink"}, {"id": "white", "title": "White noise", "gen": "white"},
            {"id": "brown", "title": "Brown noise", "gen": "brown"}, {"id": "sweep", "title": "Sweep", "by": "20 Hz to 20 kHz in 12 seconds", "gen": "sweep"},
            *({"id": f"beat-{n}", "title": f"Binaural, {n}", "by": f"{hz:g} Hz apart. Needs headphones", "gen": "binaural", "o": {"beat": hz, "carrier": 220}}
              for n, hz in synth.BEATS.items())]},
    ]


def main():
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    data = {
        "version": __version__,
        "layouts": dsp.LAYOUTS, "presets": dsp.PRESETS, "refFreqs": dsp.REF_FREQS,
        "limits": {"gain": [dsp.GAIN_MIN, dsp.GAIN_MAX], "freq": [dsp.FREQ_MIN, dsp.FREQ_MAX], "q": [dsp.Q_MIN, dsp.Q_MAX], "shelfQ": dsp.SHELF_Q},
        "themes": themes.THEMES, "styles": cli.STYLE_NAMES, "views": [n for n in cli.VIEW_NAMES],
        "fx": [{"key": c.short, "name": c.name, "desc": re.sub(r"\s*\(feedback.*\)", "", c.desc), "params": c.PARAMS} for c in effects.ORDER],
        "speed": effects.SpeedControl.PARAMS,
        "porch": {"w": visuals.PORCH_SIZE[1], "h": visuals.PORCH_SIZE[0], "b64": base64.b64encode(visuals.porch().astype(np.uint8).tobytes()).decode()},
        "shelf": shelf(out),
    }
    (out / "data.js").write_text("const DANEQ = " + json.dumps(data, separators=(",", ":")) + ";\n", encoding="utf-8")
    n = sum(len(g["items"]) for g in data["shelf"])
    print(f"data.js: {n} things to play, {len(data['themes'])} themes, {len(data['views'])} views, {len(data['fx'])} effects")


if __name__ == "__main__":
    main()
