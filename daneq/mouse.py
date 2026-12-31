"""Mouse input that works the same with every curses library.

Curses alone is not enough: it asks the terminal for clicks but not for movement, so nothing can be dragged,
and on macOS it only knows the old form of the reports, not the modern (SGR) one. So DanEQ switches the reports
on and reads them itself.
"""
import curses
import os
import re
import signal
import sys
import time

PRESS, RELEASE, MOVE, DOUBLE, WHEEL_UP, WHEEL_DOWN = 1, 2, 4, 8, 16, 32
ON, OFF = "\x1b[?1000h\x1b[?1002h\x1b[?1006h", "\x1b[?1006l\x1b[?1002l\x1b[?1000l"
DOUBLE_CLICK = 0.35
SGR = re.compile(r"(\d+);(\d+);(\d+)([Mm])")


def decode(button, released):
    """The state bits for a button code from the terminal, or 0 for something DanEQ does not use."""
    if button & 64:
        return {0: WHEEL_UP, 1: WHEEL_DOWN}.get(button & 3, 0)
    if released:
        return RELEASE
    if button & 3:                              # middle and right button, or movement with nothing pressed
        return 0
    return MOVE if button & 32 else PRESS


class Mouse:
    def __init__(self, scr, enabled=True):
        self.scr = scr
        self.x = self.y = self.state = 0
        self._last = (-1.0, -1, -1)
        self._old_tstp = None
        # The Linux text console has no such reports; there curses talks to the gpm daemon instead.
        self.native = enabled and os.environ.get("TERM", "").startswith("linux")
        self.enabled = enabled and not self.native
        if self.native:
            try:
                curses.mousemask(curses.ALL_MOUSE_EVENTS | curses.REPORT_MOUSE_POSITION)
            except curses.error:
                pass
        if self.enabled:
            self._sgr_key = (curses.tigetstr("kmous") or b"").endswith(b"<")
            self._write(ON)
            if hasattr(signal, "SIGTSTP"):
                self._old_tstp = signal.signal(signal.SIGTSTP, self._suspend)

    def _write(self, text):
        try:
            sys.stdout.write(text)
            sys.stdout.flush()
        except (OSError, ValueError):
            pass

    def close(self):
        if self.enabled:
            self.enabled = False
            self._write(OFF)
            if self._old_tstp is not None:
                signal.signal(signal.SIGTSTP, self._old_tstp)

    def _suspend(self, *_):
        """Ctrl-Z: give the shell a clean terminal, and take the mouse back on return."""
        self._write(OFF)
        curses.endwin()
        signal.signal(signal.SIGTSTP, signal.SIG_DFL)
        os.kill(os.getpid(), signal.SIGTSTP)
        signal.signal(signal.SIGTSTP, self._suspend)
        self.scr.redrawwin()
        self.scr.refresh()
        self._write(ON)

    def _next(self):
        self.scr.timeout(20)
        return self.scr.getch()

    def getch(self):
        """Like the window's getch(). For a mouse event it returns KEY_MOUSE, with x, y and state filled in."""
        while True:
            k = self.scr.getch()
            if self.native and k == curses.KEY_MOUSE:
                return k if self._read_native() else -1
            if not self.enabled or k not in (27, curses.KEY_MOUSE):
                return k
            if k == 27:
                a = self._next()
                if a != ord("["):
                    if a != -1:
                        curses.ungetch(a)
                    return 27                   # a plain Esc
                b = self._next()
                sgr = b == ord("<")
                if not sgr and b != ord("M"):   # a key that curses has no name for: skip it, it is not Esc
                    while b != -1 and not 64 <= b <= 126:
                        b = self._next()
                    self.scr.timeout(0)
                    continue
            else:
                sgr = self._sgr_key             # curses knew the start of the report and swallowed it
            if self._read_sgr() if sgr else self._read_x10():
                return curses.KEY_MOUSE
            self.scr.timeout(0)

    def _read_sgr(self):
        text = ""
        while len(text) < 24:
            c = self._next()
            if not 0 <= c < 128:
                return False
            text += chr(c)
            if text[-1] in "Mm":
                break
        m = SGR.fullmatch(text)
        return bool(m) and self._event(decode(int(m[1]), m[4] == "m"), int(m[2]) - 1, int(m[3]) - 1)

    def _read_x10(self):
        """The old three byte form, from terminals that do not know the modern one."""
        b, x, y = self._next(), self._next(), self._next()
        if min(b, x, y) < 32:
            return False
        b -= 32
        return self._event(decode(b, not b & 64 and b & 3 == 3), x - 33, y - 33)

    def _read_native(self):
        try:
            _, x, y, _, st = curses.getmouse()
        except curses.error:
            return False
        for names, state in ((("BUTTON1_RELEASED",), RELEASE), (("BUTTON1_DOUBLE_CLICKED",), PRESS | DOUBLE),
                             (("BUTTON1_PRESSED", "BUTTON1_CLICKED"), PRESS), (("BUTTON4_PRESSED",), WHEEL_UP),
                             (("BUTTON5_PRESSED",), WHEEL_DOWN), (("REPORT_MOUSE_POSITION",), MOVE)):
            if any(st & getattr(curses, n, 0) for n in names):
                self.x, self.y, self.state = x, y, state
                return True
        return False

    def _event(self, state, x, y):
        if not state:
            return False
        if state == PRESS:
            now = time.monotonic()
            t, px, py = self._last
            if now - t < DOUBLE_CLICK and (px, py) == (x, y):
                state |= DOUBLE
                now = -1.0                      # a third click starts over
            self._last = (now, x, y)
        self.x, self.y, self.state = x, y, state
        return True
