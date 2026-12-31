"""Drives the real curses interface in a pseudo-terminal and reads the screen with pyte."""
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import wave

import numpy as np
import pytest

pyte = pytest.importorskip("pyte")
pty = pytest.importorskip("pty")
fcntl = pytest.importorskip("fcntl")
termios = pytest.importorskip("termios")
select = pytest.importorskip("select")
struct = pytest.importorskip("struct")

KEYS = {"RIGHT": b"\x1bOC", "LEFT": b"\x1bOD", "UP": b"\x1bOA", "DOWN": b"\x1bOB", "BTAB": b"\x1b[Z", "ESC": b"\x1b", "ENTER": b"\n"}


class Tui:
    def __init__(self, args, tmp_path, cols=120, rows=36, terminfo=None):
        self.screen = pyte.Screen(cols, rows)
        self.stream = pyte.ByteStream(self.screen)
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            env = dict(os.environ, TERM="xterm-256color", LANG="C.UTF-8", LC_ALL="C.UTF-8",
                       XDG_CONFIG_HOME=str(tmp_path / "cfg"), HOME=str(tmp_path / "home"))
            if terminfo:
                env["TERMINFO"] = terminfo
            for name in ("LINES", "COLUMNS"):               # curses would believe these over the real window size
                env.pop(name, None)
            os.makedirs(str(tmp_path / "home"), exist_ok=True)
            # Pass env explicitly: GNU readline, which pytest loads, puts LINES=24 and COLUMNS=80 in the C
            # environment behind Python's back, and a plain exec would hand those to the app.
            os.execve(sys.executable, [sys.executable, "-m", "daneq"] + args, env)
        self.rows, self.cols = rows, cols
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    def pump(self, seconds):
        end = time.time() + seconds
        while time.time() < end:
            r, _, _ = select.select([self.fd], [], [], 0.05)
            if r:
                try:
                    self.stream.feed(os.read(self.fd, 65536))
                except OSError:
                    return

    def text(self):
        return "\n".join(self.screen.display)

    def until(self, check, timeout=60.0):
        """Pump the screen until check() holds. Generous, because CI Macs can be very slow."""
        end = time.time() + timeout
        while time.time() < end:
            self.pump(0.2)
            if check():
                return True
        return False

    def wait_for(self, needle, timeout=60.0):
        end = time.time() + timeout
        while time.time() < end:
            self.pump(0.2)
            if needle in self.text():
                self.pump(0.3)                  # let the frame finish: the match may be in a half-painted screen
                return True
        return False

    def send(self, *keys):
        for k in keys:
            os.write(self.fd, KEYS.get(k, k.encode() if isinstance(k, str) else k))
            self.pump(0.25)

    def mouse(self, button, x, y, release=False):
        """Does what a terminal does: only the events the app has asked for, in the form it has asked for."""
        on = {n for n in (1000, 1002, 1006) if n << 5 in self.screen.mode}      # pyte shifts private modes by 5
        if not on & {1000, 1002} or (button & 32 and 1002 not in on):
            return
        if 1006 in on:
            data = f"\x1b[<{button};{x + 1};{y + 1}{'m' if release else 'M'}".encode()
        else:
            data = b"\x1b[M" + bytes((32 + (3 if release else button), 33 + x, 33 + y))
        os.write(self.fd, data)
        self.pump(0.1)

    def drag(self, x0, y0, x1, y1):
        self.mouse(0, x0, y0)
        self.mouse(32, x1, y1)
        self.mouse(0, x1, y1, release=True)

    def find(self, text):
        return next((ln.index(text), y) for y, ln in enumerate(self.screen.display) if text in ln)

    def close(self):
        try:
            os.kill(self.pid, signal.SIGKILL)
            os.waitpid(self.pid, 0)
        except OSError:
            pass


@pytest.fixture
def tui(tmp_path):
    made = []

    def start(args, **size):
        t = Tui(args, tmp_path, **size)
        made.append(t)
        return t

    yield start
    for t in made:
        t.close()


def make_wav(path, seconds=8.0):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(48000)
        w.writeframes((0.3 * np.sin(2 * np.pi * 440 * np.arange(int(48000 * seconds)) / 48000) * 32767).astype("<i2").tobytes())
    return str(path)


def test_main_screen_menu_and_speed_tab(tui):
    t = tui(["--demo", "pink", "--no-output"])
    assert t.wait_for("DanEQ v"), t.text()
    assert "Equalizer 10-band" in t.text() and "Spectrum" in t.text()
    assert max(len(ln.rstrip()) for ln in t.screen.display) == 120      # it fills the window the test asked for
    t.send("f", "BTAB")                                     # FX rack, then the last tab: Speed
    assert t.wait_for("SCREW") and "SCREW" in t.text() and "Pitch" in t.text() and "Tempo" in t.text()
    t.send("f", "ESC")
    assert t.wait_for("Theme background")
    assert "Theme background" in t.text() and "Open file" in t.text()


def test_transport_bar_and_keys_for_file_playback(tui, tmp_path):
    a, b = make_wav(tmp_path / "a-one.wav", 60), make_wav(tmp_path / "b-two.wav", 60)
    t = tui([a, b, "--no-output"])
    assert t.wait_for("[||]") and "1/2" in t.text() and "a-one" in t.text(), t.text()
    t.send(" ")
    assert t.wait_for("[ > ]")                              # paused
    t.send(" ", "x")
    assert t.wait_for("2/2") and t.wait_for("b-two")
    t.send(">")
    assert t.wait_for("0:0")
    t.send("S", "R")
    assert t.wait_for("[S]") and t.wait_for("[R:all]")


def test_ffmpeg_does_not_steal_the_keyboard(tui, tmp_path, monkeypatch):
    """A stand-in ffmpeg that, like the real one, reads any key it can get hold of."""
    tools = tmp_path / "bin"
    tools.mkdir()
    (tools / "ffmpeg").write_text(f"""#!{sys.executable}
import os, threading
def keys():
    while os.read(0, 1):
        pass
threading.Thread(target=keys, daemon=True).start()
while True:
    os.write(1, bytes(65536))
""")
    (tools / "ffmpeg").chmod(0o755)
    monkeypatch.setenv("PATH", str(tools) + os.pathsep + os.environ["PATH"])
    song = tmp_path / "song.m4a"
    song.write_bytes(b"not something soundfile can read" * 100)
    t = tui([str(song), "--no-output"])
    assert t.wait_for("[||]"), t.text()
    for want in ("all", "one", "off", "all", "one", "off"):
        t.send("R")
        assert t.wait_for(f"[R:{want}]", 10), t.text()


def test_file_browser_plays_the_selected_file(tui, tmp_path):
    folder = tmp_path / "music"
    folder.mkdir()
    make_wav(folder / "first.wav")
    make_wav(folder / "second.wav")
    t = tui([str(folder / "first.wav"), "--no-output"])
    assert t.wait_for("first")
    t.send("O")
    assert t.wait_for("Open file") and t.wait_for("second.wav")
    t.send("DOWN", "DOWN", "ENTER")                         # .., first.wav, second.wav
    assert t.wait_for("playing 2 track"), t.text()
    assert "second" in t.text()


def test_theme_background_toggle_with_key(tui, tmp_path):
    t = tui(["--demo", "pink", "--no-output"])
    assert t.wait_for("DanEQ v")
    assert t.screen.buffer[5][60].bg != "default"
    t.send("B")
    assert t.wait_for("theme background: false")
    assert t.screen.buffer[5][60].bg == "default"


def test_open_a_file_while_a_test_signal_plays_then_go_back(tui, tmp_path):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    make_wav(home / "song.wav")
    t = tui(["--demo", "pink", "--no-output"])
    assert t.wait_for("DanEQ v")
    assert "[||]" not in t.text()                           # no transport bar for a generator
    t.send("O", "DOWN", "ENTER")                            # .., song.wav
    assert t.wait_for("playing 1 track") and "[||]" in t.text(), t.text()
    t.send("ESC")
    assert t.wait_for("Back to live input")
    t.send("DOWN", "DOWN", "DOWN")                          # Resume, Open file, Play/Pause, ...


def test_parametric_keys(tui):
    t = tui(["--demo", "pink", "--no-output", "--preset", "Flat"])
    assert t.wait_for("Response") and "◉" in t.text(), t.text()
    t.send("RIGHT", "RIGHT", "=", "'", "y")
    assert t.until(lambda: "132.4 Hz" in t.text() and "low shelf" in t.text()), t.text()
    t.send("\\")
    assert t.until(lambda: "125 Hz" in t.text() and "bell" in t.text()), t.text()


@pytest.fixture(params=["modern", "old"])
def terminfo(request, tmp_path):
    """The machine's own terminal description, and one like macOS has, which only knows the old mouse reports."""
    if request.param == "modern":
        return None
    if not (shutil.which("infocmp") and shutil.which("tic")):
        pytest.skip("needs infocmp and tic")
    text = subprocess.run(["infocmp", "-1", "-x", "xterm-256color"], capture_output=True, text=True, check=True).stdout
    text = re.sub(r"(?m)^\s(XM|xm|kmous)=.*\n", "", text) + "\tkmous=\\E[M,\n"
    (tmp_path / "old.src").write_text(text)
    subprocess.run(["tic", "-x", "-o", str(tmp_path / "terminfo"), str(tmp_path / "old.src")], check=True, capture_output=True)
    return str(tmp_path / "terminfo")


def test_mouse_drags_dots_and_faders(tui, terminfo):
    t = tui(["--demo", "pink", "--no-output", "--preset", "Flat"], terminfo=terminfo)
    assert t.wait_for("Response") and "◉" in t.text(), t.text()
    x, y = t.find("◉")
    t.drag(x, y, x + 10, y - 2)                             # a dot on the curve: right and up

    def moved():
        spots = [(ln.index("◉"), i) for i, ln in enumerate(t.screen.display) if "◉" in ln]
        return bool(spots) and spots[0][0] > x and spots[0][1] < y

    assert t.until(moved, 20), t.text()
    assert "Resume" not in t.text()                         # the menu must not open
    fx, fy = t.find("▐█▌  ▐█▌")
    fx += 1                                                 # the second fader: the first one moved with its dot
    t.drag(fx, fy, fx, fy - 4)
    assert t.until(lambda: "band 2/10" in t.text() and "▐█▌" in t.screen.display[fy - 4], 20), t.text()
    t.mouse(0, fx, fy - 4)
    t.mouse(0, fx, fy - 4, release=True)
    t.mouse(0, fx, fy - 4)
    t.mouse(0, fx, fy - 4, release=True)                    # double click: back to zero
    assert t.until(lambda: "+0.0dB" in t.screen.display[1], 20), t.text()
    t.mouse(65, fx, fy)                                     # wheel down
    assert t.until(lambda: "-0.5dB" in t.screen.display[1], 20), t.text()


def test_unknown_keys_do_not_open_the_menu_but_esc_does(tui, terminfo):
    t = tui(["--demo", "pink", "--no-output"], terminfo=terminfo)
    assert t.wait_for("DanEQ v")
    t.send("\x1b[57399u", "\x1b[I")                         # a kitty style key, a focus report
    t.pump(0.5)
    assert "Resume" not in t.text(), t.text()
    t.send("ESC")
    assert t.wait_for("Resume")


def test_mouse_reports_are_switched_off_on_exit(tui):
    t = tui(["--demo", "pink", "--no-output"])
    assert t.wait_for("DanEQ v")
    assert 1002 << 5 in t.screen.mode
    t.send("q")
    assert t.until(lambda: not {1000 << 5, 1002 << 5, 1006 << 5} & t.screen.mode, 20)


def test_help_scrolls_on_a_small_terminal(tui):
    t = tui(["--demo", "pink", "--no-output"], cols=80, rows=24)
    assert t.wait_for("DanEQ v")
    t.send("?")
    assert t.wait_for("DanEQ keys") and "quit" not in "\n".join(t.screen.display[2:-2])
    t.send(b"\x1b[6~", b"\x1b[6~", b"\x1b[6~")
    assert t.wait_for("borders"), t.text()
    t.send("x")
    assert t.until(lambda: "DanEQ keys" not in t.text())


def test_record_key_writes_a_wav(tui, tmp_path):
    t = tui(["--demo", "pink", "--no-output"])
    assert t.wait_for("DanEQ v")
    t.send("w")
    assert t.wait_for("REC 0:0"), t.text()
    t.pump(0.6)
    t.send("w")
    assert t.wait_for("saved 0:0"), t.text()
    files = list((tmp_path / "home" / "daneq-recordings").glob("*.wav"))
    with wave.open(str(files[0])) as w:
        assert w.getnframes() > 10000
