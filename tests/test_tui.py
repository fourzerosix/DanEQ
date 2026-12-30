"""Drives the real curses interface in a pseudo-terminal and reads the screen with pyte."""
import os
import signal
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
    def __init__(self, args, tmp_path, cols=120, rows=36):
        self.screen = pyte.Screen(cols, rows)
        self.stream = pyte.ByteStream(self.screen)
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.environ.update(TERM="xterm-256color", LANG="C.UTF-8", LC_ALL="C.UTF-8",
                              XDG_CONFIG_HOME=str(tmp_path / "cfg"), HOME=str(tmp_path / "home"))
            os.makedirs(str(tmp_path / "home"), exist_ok=True)
            os.execvp(sys.executable, [sys.executable, "-m", "daneq"] + args)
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
    t.send("f", "BTAB")                                     # FX rack, then the last tab: Speed
    assert t.wait_for("SCREW") and "SCREW" in t.text() and "Pitch" in t.text() and "Tempo" in t.text()
    t.send("f", "ESC")
    assert t.wait_for("Theme background")
    assert "Theme background" in t.text() and "Open file" in t.text()


def test_transport_bar_and_keys_for_file_playback(tui, tmp_path):
    a, b = make_wav(tmp_path / "a-one.wav"), make_wav(tmp_path / "b-two.wav")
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


def test_parametric_keys_and_curve_mouse(tui):
    t = tui(["--demo", "pink", "--no-output", "--preset", "Flat"])
    assert t.wait_for("Response") and "◉" in t.text(), t.text()
    t.send("RIGHT", "RIGHT", "=", "'", "y")
    assert t.until(lambda: "132.4 Hz" in t.text() and "low shelf" in t.text()), t.text()
    t.send("\\")
    assert t.until(lambda: "125 Hz" in t.text() and "bell" in t.text()), t.text()
    t.pump(0.5)
    y = next(i for i, ln in enumerate(t.screen.display) if "◉" in ln)
    x = t.screen.display[y].index("◉")
    mouse = lambda b, cx, cy, end: f"\x1b[<{b};{cx + 1};{cy + 1}{end}".encode()  # noqa: E731
    os.write(t.fd, mouse(0, x, y, "M"))
    t.pump(0.4)
    os.write(t.fd, mouse(32, x + 10, y - 2, "M"))
    t.pump(0.4)
    os.write(t.fd, mouse(0, x + 10, y - 2, "m"))

    def moved():
        spot = [(i, ln.index("◉")) for i, ln in enumerate(t.screen.display) if "◉" in ln]
        return bool(spot) and spot[0][0] < y and spot[0][1] > x

    assert t.until(moved, 20), t.text()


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
