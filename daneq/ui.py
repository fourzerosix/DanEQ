"""btop-style curses interface for DanEQ."""
from __future__ import annotations

import curses
import math
import os
import time
import warnings
from pathlib import Path

import numpy as np

from . import __version__, visuals
from .braille import Canvas, blit
from .browser import Browser, human_size
from .config import number
from .dsp import GAIN_MAX, GAIN_MIN, KINDS, PRESET_ORDER, Spectrum, fmt_freq, preset_gains, to_apo
from .effects import SpeedControl
from .nerd import NerdView
from .player import format_time, scan
from .themes import STEPS, THEME_ORDER, THEMES, gradient, rgb_to_256

MIN_H = 24
RANGE_DB = 44.0
GRAD_8 = [2, 2, 3, 3, 1, 1]
RIP = "R.I.P. D.J.E. [08/13/1976 - 11/01/2011]"
KIND_LABEL = {"peak": "bell", "lowshelf": "low shelf", "highshelf": "high shelf"}
HELP = [
    ("Esc", "menu (like btop)"),
    ("Left/Right h/l", "select band / knob"), ("Up/Down k/j", "gain / knob +- fine"),
    ("PgUp/PgDn K/J", "gain / knob +- coarse"), ("0", "zero band / reset knob"),
    ("r", "reset all (FX: reset effect)"), ("b", "bypass EQ (FX mode: rack)"),
    ("- / =", "band frequency down / up (_ + coarse)"), ("; / '", "band Q wider / narrower"),
    ("y", "band type: bell, shelves"), ("\\", "band back to its standard spot"),
    ("p / P", "next / previous EQ preset"), ("[ / ]", "preamp -/+ 0.5 dB"),
    ("a", "auto headroom"), ("f", "toggle FX rack"),
    ("Tab / 1-9", "FX: next effect / pick (last tab: Speed)"), ("o", "FX: effect on/off"),
    ("O", "open a file or folder"), ("w", "record the output to a WAV"), ("Space", "play / pause"), ("z / x", "previous / next track"),
    ("< / >", "seek -5 s / +5 s"), ("X", "chop: jump back a beat"), ("R / S", "repeat mode / shuffle"), ("B", "theme background true/false"),
    ("v / V", "next / previous view"), ("g", "spectrum bar style"),
    ("c / C", "next / previous theme"), ("t", "spectrum tilt"), (", / .", "spectrum sensitivity"),
    ("( / )", "bottom panel shorter / taller"), ("{ / }", "faders narrower / wider"),
    ("n", "nerd mode (audio processes)"), ("m", "mute"), ("e", "export Equalizer APO text"),
    ("s", "save settings"), ("?", "this help"), ("q", "quit"),
    ("mouse", "faders, curve nodes (wheel: Q), borders"),
]


class Colors:
    """Color pairs. With use_bg the theme's background color is painted (btop's `theme_background`);
    without it the terminal's own background shows through (transparency)."""

    def __init__(self, theme="classic", use_bg=True):
        curses.start_color()
        try:
            curses.use_default_colors()
            self.default_bg = -1
        except curses.error:
            self.default_bg = curses.COLOR_BLACK
        self.rich = curses.COLORS >= 256
        self.theme = "classic"
        self.use_bg = bool(use_bg)
        self.set_theme(theme)

    def _mk(self, n, fg_rich, fg_basic, extra=0):
        curses.init_pair(n, fg_rich if self.rich else fg_basic, self.bg)
        return curses.color_pair(n) | (0 if self.rich else extra)

    def _bg_index(self, th):
        """Color index for the theme background, or the terminal default when transparent.

        The full RGB-derived theme palette needs 256-color support.  Still paint
        a dark background on basic 8/16-color terminals, though: macOS' curses
        build can expose fewer colors than the terminal emulator itself, and
        treating that as transparent makes the theme-background toggle appear
        broken.  All DanEQ theme backgrounds are dark, so black is the safest
        readable fallback when a precise 256-color match is unavailable.
        """
        if not (self.use_bg and "bg" in th):
            return self.default_bg
        if not self.rich:
            return curses.COLOR_BLACK if curses.COLORS > 0 else self.default_bg
        r, g, b = th["bg"]
        try:
            if curses.can_change_color():
                # Redefine a dark grey slot so the exact tint shows. Terminals that ignore the request
                # keep that slot's original dark grey, which is still readable.
                curses.init_color(233, int(r * 1000 / 255), int(g * 1000 / 255), int(b * 1000 / 255))
                return 233
        except curses.error:
            pass
        return rgb_to_256(r, g, b)

    def set_use_bg(self, flag):
        self.use_bg = bool(flag)
        self.set_theme(self.theme)

    def set_theme(self, name):
        self.theme = name if name in THEMES else "classic"
        th = THEMES[self.theme]
        self.bg = self._bg_index(th)
        self.border = self._mk(60, 244, 7, curses.A_DIM)
        self.title = self._mk(61, 51, 6) | curses.A_BOLD
        self.dim = self._mk(63, 240, 7, curses.A_DIM)
        self.ok = self._mk(64, 46, 2)
        self.warn = self._mk(65, 196, 1) | curses.A_BOLD
        self.text = self._mk(67, 252, 7)
        self.screen = self._mk(68, 252, 7) if self.bg != self.default_bg else curses.color_pair(0)
        idx = gradient(th["a"], STEPS) if self.rich else GRAD_8
        self.grad = []
        for i, c in enumerate(idx):
            curses.init_pair(i + 1, c, self.bg)
            self.grad.append(curses.color_pair(i + 1))
        curses.init_pair(62, rgb_to_256(*th["accent"]) if self.rich else 5, self.bg)
        curses.init_pair(66, rgb_to_256(*th["curve"]) if self.rich else 6, self.bg)
        self.accent = curses.color_pair(62) | curses.A_BOLD
        self.curve = curses.color_pair(66) | curses.A_BOLD
        self.fill_up, self.fill_dn = self.at(0.78), self.at(0.12)

    def at(self, frac):
        frac = min(max(frac, 0.0), 1.0)
        return self.grad[int(frac * (len(self.grad) - 1) + 0.5)]


class App:
    def __init__(self, scr, engine, eq, fx, cfg, info, mouse=True, collector=None, speed=None):
        self.scr, self.engine, self.eq, self.fx, self.cfg, self.info = scr, engine, eq, fx, cfg, info
        self.vis = visuals.make_all()
        self.view_names = ["Spectrum"] + [v.name for v in self.vis]
        self.view = self._pick(cfg.get("view"), self.view_names)
        self.style = max(visuals.STYLES.index(cfg.get("style", "braille")) if cfg.get("style") in visuals.STYLES else 0, 0)
        self.sel, self.fsel, self.kidx = 0, 0, 0
        sp = cfg.get("speed") if speed is None else None
        self.speed = speed if speed is not None else SpeedControl(engine.rate)
        if isinstance(sp, dict):
            for key in ("pitch", "tempo", "screw"):
                if key in sp:
                    try:
                        self.speed.p[key] = float(sp[key])
                    except (TypeError, ValueError):
                        pass
            self.speed.enabled = bool(sp.get("on", True))
        self.stages = self.fx.fx + [self.speed]
        self.browser = None
        self.tbar = []
        self.mode = "eq"
        self.spec = Spectrum(engine.rate, engine.nfft)
        self.tilt = number(cfg, "tilt", 3.0)
        self.ceil = min(max(number(cfg, "ceil", -10.0), -40.0), 0.0)
        self.lvl = np.zeros(0)
        self.disp = np.zeros(0)
        self.cap = np.zeros(0)
        self.capv = np.zeros(0)
        self.bass_avg = 0.0
        self.rms_db = np.full(2, -90.0)
        self.pk_db = np.full(2, -90.0)
        self.bottom_h = int(number(cfg, "bottom_h", 0)) or None
        self.bw = min(max(int(number(cfg, "bw", 5)), 4), 9)
        self.fps = min(max(number(cfg, "fps", 60), 1.0), 240.0)
        self.fps_now = 0.0
        self.t = 0.0
        self.dt = 1 / 60.0
        self.show_help = False
        self.help_top = 0
        self.help_rows = 1
        self.resp = None                      # response plot geometry, for dragging nodes
        self.menu = None                      # stack of [title, builder, index]
        self.menu_rect = (0, 0, 0, 0, 0)
        self.msg, self.msg_until = "", 0.0
        self.drag = None
        self.lay = {}
        self.fader = (0, 0, 0)
        self.tabs, self.knobs = [], []
        self.fmin = 30.0
        self.preset = "Custom"
        for name in PRESET_ORDER:
            if not eq.is_custom() and preset_gains(name, eq.freqs) == list(eq.gains):
                self.preset = name
        self.collector = collector
        self.nerd = NerdView(collector) if collector else None
        self.nerd_on = bool(cfg.get("nerd_start"))
        if self.nerd_on and collector:
            collector.active.set()
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        self.scr.keypad(True)
        if mouse:
            try:
                curses.mousemask(curses.ALL_MOUSE_EVENTS | curses.REPORT_MOUSE_POSITION)
            except curses.error:
                pass
        self.c = Colors(cfg.get("theme", "classic"), bool(cfg.get("theme_background", True)))
        self.apply_background()

    def apply_background(self):
        try:
            self.scr.bkgd(ord(" "), self.c.screen)
        except curses.error:
            pass

    def paint_background(self):
        """Explicitly paint the theme background across the visible screen.

        ncurses may optimize ``erase()`` into the terminal's clear-screen
        capability.  That capability clears with the terminal's default
        background, not the color pair installed by ``bkgd()``.  Blank cells
        carrying the same attributes as the window background can then be
        treated as already cleared, leaving large areas transparent.  Give
        the blank fill an otherwise invisible DIM attribute so ncurses emits
        the background color.  This also works with the black fallback used
        by terminals whose curses library exposes only 8/16 colors.
        """
        if self.c.bg == self.c.default_bg or self.W < 2 or self.H < 2:
            return
        attr = self.c.screen | curses.A_DIM
        for y in range(self.H):
            # ncurses returns ERR if addstr() advances past the lower-right
            # cell. Leave that one cell alone; the footer is drawn afterward.
            width = self.W - (2 if y == self.H - 1 else 1)
            try:
                self.scr.addstr(y, 0, " " * width, attr)
            except curses.error:
                continue

    @property
    def player(self):
        return getattr(self.engine.source, "player", None)

    def stage(self):
        return self.stages[self.fsel % len(self.stages)]

    @staticmethod
    def _pick(name, names):
        if name is None:
            return 0
        if isinstance(name, int):
            return name % len(names)
        low = [n.lower().replace(" ", "-") for n in names]
        key = str(name).lower().replace(" ", "-")
        return low.index(key) if key in low else 0

    # ---- primitives --------------------------------------------------------------
    def put(self, y, x, s, attr=0):
        if y < 0 or y >= self.H or x >= self.W or not s:
            return
        if x < 0:
            s, x = s[-x:], 0
        s = s[: self.W - x]
        if y == self.H - 1 and x + len(s) >= self.W:
            s = s[: self.W - x - 1]
        try:
            self.scr.addstr(y, x, s, attr)
        except curses.error:
            pass

    def box(self, y, x, h, w, title="", right=""):
        if h < 3 or w < 6:
            return
        b = self.c.border
        self.put(y, x, "╭" + "─" * (w - 2) + "╮", b)
        for r in range(1, h - 1):
            self.put(y + r, x, "│", b)
            self.put(y + r, x + w - 1, "│", b)
        self.put(y + h - 1, x, "╰" + "─" * (w - 2) + "╯", b)
        if title:
            self.put(y, x + 2, "┤", b)
            self.put(y, x + 3, title, self.c.title)
            self.put(y, x + 3 + len(title), "├", b)
        if right:
            rx = x + w - 3 - len(right)
            self.put(y, rx - 1, "┤", b)
            self.put(y, rx, right, self.c.text)
            self.put(y, rx + len(right), "├", b)

    def flash(self, text, secs=3.0):
        self.msg, self.msg_until = text, time.time() + secs

    # ---- analysis ------------------------------------------------------------------
    def update_meters(self):
        peak, rms = self.engine.take_meter()
        to_db = lambda v: 20.0 * np.log10(np.maximum(v, 1e-5))  # noqa: E731
        fall = self.dt * 70.0
        self.rms_db = np.maximum(to_db(rms), self.rms_db - fall * 0.8)
        self.pk_db = np.maximum(to_db(peak), self.pk_db - self.dt * 30.0)

    def update_bars(self, nbars, hi):
        raw = self.spec.bars(self.engine.snapshot(), nbars, self.fmin, hi, self.tilt)
        floor = self.ceil - RANGE_DB
        new = np.clip((raw - floor) / (self.ceil - floor), 0.0, 1.0)
        if len(self.lvl) != nbars:
            self.lvl, self.cap, self.capv = np.zeros(nbars), np.zeros(nbars), np.zeros(nbars)
        a, r = 1 - math.exp(-self.dt * 50.0), 1 - math.exp(-self.dt * 11.0)
        self.lvl += (new - self.lvl) * np.where(new > self.lvl, a, r)
        pad = np.pad(self.lvl, 1, mode="edge")
        self.disp = np.clip(self.lvl * 0.64 + (pad[:-2] + pad[2:]) * 0.18, 0.0, 1.0)
        rising = self.disp >= self.cap
        self.capv = np.where(rising, 0.0, self.capv + 2.6 * self.dt)
        self.cap = np.where(rising, self.disp, np.maximum(self.cap - self.capv * self.dt, self.disp))

    # ---- layout ----------------------------------------------------------------------
    def compute_layout(self):
        H, W = self.H, self.W
        top = 2 if self.player else 1
        body = H - top - 1
        bottom = self.bottom_h or max(11, int(body * 0.5))
        bottom = max(11, min(int(bottom), body - 8))
        nb = self.eq.nbands
        fw = nb * self.bw + 2
        left = min(W, max(fw, 60)) if self.mode == "fx" else fw
        right = W - left
        if right < 20:
            left, right = W, 0
        self.lay = dict(top=top, spec_h=body - bottom, by=top + body - bottom, bottom=bottom, left=left, right=right, fw=fw)

    # ---- header / footer ---------------------------------------------------------------
    def draw_header(self):
        e, eq = self.engine, self.eq
        self.put(0, 1, f" DanEQ v{__version__} ", self.c.title)
        self.put(0, 16, self.info[: max(self.W - 70, 10)], self.c.dim)
        chips = []
        if time.time() - e.last_clip < 2.0:
            chips.append(("CLIP", self.c.warn))
        if e.muted:
            chips.append(("MUTE", self.c.warn))
        rec = e.recording
        if rec is not None:
            chips.append((f"REC {format_time(rec.seconds)}", self.c.warn))
        n_on = sum(f.enabled for f in self.fx.fx)
        if n_on:
            chips.append((f"FX {n_on}" + (" off" if self.fx.bypass else ""), self.c.warn if self.fx.bypass else self.c.accent))
        chips.append(("BYPASS" if eq.bypass else "EQ ON", self.c.warn if eq.bypass else self.c.ok))
        chips.append((f"dsp {e.load * 100:3.0f}%", self.c.text))
        chips.append((f"{self.fps_now:3.0f}fps", self.c.dim))
        if e.latency_ms:
            chips.append((f"~{e.latency_ms:.0f}ms", self.c.text))
        x = self.W - 1
        for text, attr in reversed(chips):
            x -= len(text) + 2
            self.put(0, x, f"[{text}]", attr)

    def draw_footer(self):
        if time.time() < self.msg_until:
            self.put(self.H - 1, 1, self.msg, self.c.accent)
            return
        if self.nerd_on:
            keys = "nerd mode:  ^/v select  o sort  n back  v view  c theme  ? help  q quit"
        elif self.mode == "fx":
            keys = ("FX:  </> knob  ^/v adjust  Tab effect  o on/off  b rack bypass  r reset  f back to EQ  "
                    "Space play  v view  ? help  q quit")
        else:
            keys = ("Esc menu  ? help  O open  Space play  z/x track  < > seek  arrows EQ  f fx  v view  g style  "
                    "c theme  B bg  q quit") if self.player else (
                "Esc menu  ? help  O open file  </> band  ^/v gain  b bypass  p preset  f fx  v view  g style  "
                "c theme  B bg  n nerd  q quit")
        self.put(self.H - 1, 1, keys, self.c.dim)

    # ---- analyzer panel -------------------------------------------------------------------
    def draw_analyzer(self, y, x, h, w):
        eq = self.eq
        name = self.view_names[self.view]
        tag = "bypass" if eq.bypass else "post-EQ"
        right = ""
        if self.view == 0:
            f = eq.freqs[self.sel]
            right = f"{visuals.STYLES[self.style]}  band {self.sel + 1}/{eq.nbands}: {self.short_freq(f)}Hz {eq.gains[self.sel]:+.1f}dB"
        self.box(y, x, h, w, f"{name} {tag}", right)
        iy, ix, ih, iw = y + 1, x + 1, h - 2, w - 2
        sw = 5 if self.view == 0 else 0
        bw = iw - sw
        bh = ih - 2 if self.view == 0 else ih
        if bw < 10 or bh < 3:
            return
        hi = min(18000.0, self.engine.rate / 2 * 0.95)
        self.update_bars(bw * 2, hi)
        mono, st = self.engine.snapshot(), self.engine.snapshot_lr()
        cx = visuals.Ctx(self.put, self.c, iy, ix + sw, bw, bh, self.disp, self.t, self.dt, self.engine.rate, mono, st)
        if self.view == 0:
            visuals.draw_bars(cx, visuals.STYLES[self.style], self.disp, self.cap)
            floor = self.ceil - RANGE_DB
            for k in range(5):
                i = round(k * (bh - 1) / 4)
                self.put(iy + i, ix, f"{self.ceil - (self.ceil - floor) * i / max(bh - 1, 1):4.0f}", self.c.dim)
            self.draw_freq_axis(iy + bh, ix + sw, bw, hi)
        else:
            self.vis[self.view - 1].draw(cx)

    def draw_freq_axis(self, y, x0, bw, hi):
        eq = self.eq

        def xpos(freq):
            return x0 + int(round(math.log(freq / self.fmin) / math.log(hi / self.fmin) * (bw - 1)))

        last = -1
        for freq in (50, 100, 200, 500, 1000, 2000, 5000, 10000):
            if freq > hi:
                continue
            label = fmt_freq(freq)
            px = xpos(freq) - len(label) // 2
            if px > last:
                self.put(y, px, label, self.c.dim)
                last = px + len(label)
        for i, freq in enumerate(eq.freqs):
            px = min(max(xpos(min(max(freq, self.fmin), hi)), x0), x0 + bw - 1)
            self.put(y + 1, px, "▲", self.c.accent if i == self.sel else self.c.dim)

    @staticmethod
    def short_freq(f, width=6):
        """1234.5 -> '1.23k'. Fits a fader column even when a band sits on an odd frequency."""
        label = fmt_freq(float(f"{f:.3g}"))
        return label if len(label) < width else fmt_freq(float(f"{f:.2g}"))

    # ---- EQ faders ---------------------------------------------------------------------------
    def draw_faders(self, y, x, h, w):
        eq, bw = self.eq, self.bw
        self.box(y, x, h, w, f"Equalizer {eq.nbands}-band", f"preset: {self.preset}")
        iy, ix, ih = y + 1, x + 1, h - 2
        nt = ih - 2
        if nt % 2 == 0:
            nt -= 1
        if nt < 3:
            return
        tc = nt // 2
        self.fader = (iy + 1, ix, nt)
        off = eq.bypass
        for i in range(eq.nbands):
            cx = ix + i * bw + bw // 2
            g, sel = eq.gains[i], i == self.sel
            t = int(round((GAIN_MAX - g) / (GAIN_MAX - GAIN_MIN) * (nt - 1)))
            gtxt = f"{g:+g}" if g else "0"
            self.put(iy, cx - len(gtxt) // 2, gtxt, self.c.accent if sel else self.c.text)
            fill = self.c.dim if off else (self.c.at(0.45 + 0.55 * abs(g) / GAIN_MAX) if g > 0 else self.c.curve)
            for j in range(nt):
                ry = iy + 1 + j
                if j == tc:
                    self.put(ry, cx - 1, "┈┼┈", self.c.dim)
                else:
                    self.put(ry, cx, "│", self.c.dim)
                if (g > 0 and t <= j < tc) or (g < 0 and tc < j <= t):
                    self.put(ry, cx, "┃", fill)
            knob = self.c.accent if sel else (self.c.dim if off else fill)
            self.put(iy + 1 + t, cx - 1, "▐█▌", knob)
            lab = self.short_freq(eq.freqs[i], bw)
            self.put(iy + ih - 1, cx - len(lab) // 2, lab, (self.c.accent | curses.A_REVERSE) if sel else self.c.dim)

    # ---- FX rack ------------------------------------------------------------------------------
    def draw_cup(self, ty, kx, fx, selected):
        """The SCREW knob: a styrofoam cup that fills as you slow the record down."""
        lo = 0.5
        screw = fx.p["screw"]
        fill = 0.0 if screw >= 1.0 else min(max((1.0 - screw) / (1.0 - lo), 0.0), 1.0)
        cup, liquid, ridges, straw = (Canvas(5, 4) for _ in range(4))
        wall_l = lambda yy: 2.0 * (yy - 1) / 13.0            # noqa: E731
        cup.hspan(1, 0, 9)
        cup.hspan(2, 0, 9)
        cup.line(0, 1, 2, 14)
        cup.line(9, 1, 7, 14)
        cup.hspan(14, 2, 7)
        for yy in (6, 10):
            for xx in range(int(wall_l(yy)) + 1, 9 - int(wall_l(yy)), 2):
                ridges.set(xx, yy)
        top_y = 13 - fill * 10
        for yy in range(int(math.ceil(top_y)), 14):
            if fill > 0:
                for xx in range(int(math.ceil(wall_l(yy))) + 1, int(9 - wall_l(yy))):
                    if (xx + yy) % 2 == 0:
                        liquid.set(xx, yy)
        straw.line(5, 13, 8, 0)
        base = self.c.accent if selected else self.c.text
        blit(self.put, ty, kx, [(ridges, self.c.dim), (liquid, self.c.accent), (straw, self.c.curve), (cup, base)])
        label = "SCREW"
        self.put(ty, kx + 7, label, self.c.accent if selected else self.c.dim)
        self.put(ty + 1, kx + 7, fx.fmt("screw"), self.c.accent if selected else self.c.text)
        pct = (screw - 1.0) * 100.0
        self.put(ty + 2, kx + 7, f"{pct:+.0f}% speed", self.c.dim)
        self.put(ty + 3, kx + 7, "pitch+tempo", self.c.dim)

    def draw_fx(self, y, x, h, w):
        fx = self.stage()
        is_speed = fx is self.speed
        right = "RACK BYPASSED" if (self.fx.bypass and not is_speed) else f"{fx.name}: {'ON' if fx.enabled else 'off'}"
        self.box(y, x, h, w, "FX rack", right)
        iy, ix, iw = y + 1, x + 1, w - 2
        self.tabs = []
        row, cur = 0, 0
        for i, f in enumerate(self.stages):
            label = ("●" if f.enabled else "○") + f.short
            if cur + len(label) + 1 > iw:
                row, cur = row + 1, 0
            attr = (self.c.accent | curses.A_REVERSE) if i == self.fsel else (self.c.ok if f.enabled else self.c.dim)
            self.put(iy + row, ix + cur, label, attr)
            self.tabs.append((iy + row, ix + cur, len(label), i))
            cur += len(label) + 2
        ty = iy + row + 2
        params = fx.PARAMS
        pitch = min(10, max(7, iw // max(len(params), 1)))
        self.knobs = []
        self.kidx = min(self.kidx, len(params) - 1)
        for j, (key, label, lo, hi, dflt, unit, kind) in enumerate(params):
            kx = ix + 1 + j * pitch
            sel = j == self.kidx
            if is_speed and key == "screw":
                self.draw_cup(ty, kx, fx, sel)
                self.knobs.append((ty, kx, 20, j))
                continue
            cv = Canvas(4, 2)
            cv.circle(3.5, 3.5, 3.5)
            th = math.radians(135 + fx.norm(key) * 270)
            cv.line(3.5, 3.5, 3.5 + 2.8 * math.cos(th), 3.5 + 2.8 * math.sin(th))
            blit(self.put, ty, kx + (pitch - 4) // 2, [(cv, self.c.accent if sel else (self.c.curve if fx.enabled else self.c.dim))])
            val = fx.fmt(key)
            self.put(ty + 2, kx + (pitch - len(label)) // 2, label, self.c.text if sel else self.c.dim)
            self.put(ty + 3, kx + (pitch - len(val)) // 2, val, self.c.accent if sel else self.c.text)
            self.knobs.append((ty, kx, pitch, j))
        status = fx.desc
        if is_speed:
            status = fx.summary() + ("" if self.player else "   (plays files only: press O to open one)")
        else:
            meter = fx.meter()
            if meter:
                status += f"    {meter}"
        self.put(ty + 5, ix + 1, status[: iw - 2], self.c.dim)

    # ---- response / meters ----------------------------------------------------------------------
    def draw_response(self, y, x, h, w):
        eq = self.eq
        i = self.sel
        right = "bypass" if eq.bypass else f"preamp {eq.preamp:+.1f}dB"
        detail = f"{self.short_freq(eq.freqs[i])}Hz Q{eq.qs[i]:.2f} {KIND_LABEL[eq.kinds[i]]}  {right}"
        self.box(y, x, h, w, "Response", detail if len(detail) + 16 <= w else right)
        iy, ix, ih, iw = y + 1, x + 1, h - 2, w - 2
        sw = 4
        cw, ch = iw - sw, ih - 1
        if cw < 8 or ch < 3:
            return
        fmin, fmax = 20.0, min(20000.0, eq.rate / 2 * 0.98)
        n = cw * 2
        freqs = fmin * (fmax / fmin) ** (np.arange(n) / (n - 1))
        db = eq.response_db(freqs)
        rng, dh = 15.0, ch * 4 - 1
        yof = lambda d: (rng - np.clip(d, -rng, rng)) / (2 * rng) * dh  # noqa: E731
        ys = np.rint(yof(db)).astype(int)
        y0 = int(round(float(yof(0.0))))
        self.resp = dict(y=iy, x=ix + sw, w=cw, h=ch, fmin=fmin, fmax=fmax, rng=rng)
        grid, sel, curve, up, dn = (Canvas(cw, ch) for _ in range(5))
        for d, step in ((0, 2), (6, 4), (-6, 4), (12, 8), (-12, 8)):
            grid.a[int(round(float(yof(d)))), ::step] = True
        for i, f in enumerate(eq.freqs):
            xd = int(round(math.log(f / fmin) / math.log(fmax / fmin) * (n - 1)))
            (sel if i == self.sel else grid).a[:: 2 if i == self.sel else 4, xd] = True
        for xd in range(n):
            ya, yb = (ys[xd], y0) if ys[xd] < y0 else (y0, ys[xd])
            (up if ys[xd] < y0 else dn).a[ya + (xd % 2):yb + 1:2, xd] = True
        prev = None
        for xd in range(n):
            if prev is not None:
                curve.vspan(xd, prev, ys[xd])
            curve.set(xd, ys[xd])
            prev = ys[xd]
        blit(self.put, iy, ix + sw, [(grid, self.c.dim), (dn, self.c.fill_dn), (up, self.c.fill_up), (sel, self.c.accent), (curve, self.c.curve)])
        for d in (12, 6, 0, -6, -12):
            self.put(iy + min(int(yof(d)) // 4, ch - 1), ix, f"{d:+d}" if d else " 0", self.c.dim)
        for i in [k for k in range(eq.nbands) if k != self.sel] + [self.sel]:         # the parametric nodes, grab one
            ny, nx = self.node_cell(i)
            self.put(ny, nx, "◉" if i == self.sel else "●", self.c.accent if i == self.sel else self.c.text)
        last = -1
        for freq in (50, 100, 200, 500, 1000, 2000, 5000, 10000):
            if freq > fmax:
                continue
            label = fmt_freq(freq)
            px = ix + sw + int(round(math.log(freq / fmin) / math.log(fmax / fmin) * (cw - 1))) - len(label) // 2
            if px > last:
                self.put(iy + ch, px, label, self.c.dim)
                last = px + len(label)

    def draw_meters(self, y, x, h, w):
        self.box(y, x, h, w, "Levels", "dBFS")
        bx = x + 4
        bar_w = w - 4 - 10
        if bar_w < 6:
            return
        for k, name in enumerate("LR"):
            row = y + 1 + k
            self.put(row, x + 2, name, self.c.title)
            v = min(max((self.rms_db[k] + 60.0) / 60.0, 0.0), 1.0) * bar_w
            full = int(v)
            for i in range(min(full, bar_w)):
                self.put(row, bx + i, "█", self.c.at(i / (bar_w - 1)))
            rem = int((v - full) * 8)
            if rem and full < bar_w:
                self.put(row, bx + full, " ▏▎▍▌▋▊▉"[rem], self.c.at(full / (bar_w - 1)))
            pk = int(min(max((self.pk_db[k] + 60.0) / 60.0, 0.0), 1.0) * (bar_w - 1))
            if pk >= full:
                self.put(row, bx + pk, "│", self.c.text | curses.A_BOLD)
            self.put(row, bx + bar_w + 1, f"{self.pk_db[k]:6.1f}", self.c.warn if self.pk_db[k] >= -0.1 else self.c.text)

    def node_cell(self, i):
        """Screen cell of band i's node on the response plot."""
        r, eq = self.resp, self.eq
        frac = math.log(max(eq.freqs[i], r["fmin"]) / r["fmin"]) / math.log(r["fmax"] / r["fmin"])
        row = int((r["rng"] - eq.gains[i]) / (2 * r["rng"]) * r["h"])
        return r["y"] + min(max(row, 0), r["h"] - 1), r["x"] + min(max(int(round(frac * (r["w"] - 1))), 0), r["w"] - 1)

    def draw_help(self):
        col = 60
        cols = 2 if self.W >= 2 * col + 2 else 1
        need = -(-len(HELP) // cols)
        rows = max(min(need, self.H - 4), 1)
        self.help_rows = rows
        self.help_top = min(max(self.help_top, 0), need - rows)
        w, h = cols * col, rows + 4
        y, x = max((self.H - h) // 2, 0), max((self.W - w) // 2, 0)
        for r in range(h):
            self.put(y + r, x, " " * w)
        self.box(y, x, h, w, "DanEQ keys", "any key closes" if need == rows else "Up/Down scroll, any other key closes")
        for i, (k, d) in enumerate(HELP):
            c, r = divmod(i, need)
            r -= self.help_top
            if 0 <= r < rows:
                self.put(y + 2 + r, x + c * col + 3, k, self.c.accent)
                self.put(y + 2 + r, x + c * col + 20, d, self.c.text)

    # ---- dedication ------------------------------------------------------------------------
    def draw_rip(self):
        text = f"┤ {RIP} ├"
        x = self.W - len(text) - 2
        if x > 2:
            self.put(self.H - 2, x, text, self.c.dim)

    # ---- Esc menu ---------------------------------------------------------------------------
    def _list_builder(self, names, current, apply):
        def build():
            cur = current()
            return [(("● " if n == cur else "○ ") + n, (lambda n=n: self._apply(apply, n))) for n in names]
        return build

    @staticmethod
    def _apply(apply, n):
        apply(n)
        return "stay"

    def _set_view(self, name):
        self.view = self.view_names.index(name)

    def _set_style(self, name):
        self.style = visuals.STYLES.index(name)
        self.view = 0

    def _set_theme(self, name):
        self.c.set_theme(name)

    def _set_preset(self, name):
        self.eq.reset_shape()                 # a preset is the whole curve, not just the fader positions
        self.eq.set_gains(preset_gains(name, self.eq.freqs))
        self.preset = name

    def _toggle_fx(self):
        self.mode = "eq" if self.mode == "fx" else "fx"
        self.nerd_on = False
        return None

    def _toggle_nerd(self):
        if self.nerd:
            self.nerd_on = not self.nerd_on
            (self.collector.active.set if self.nerd_on else self.collector.active.clear)()
        return None

    @staticmethod
    def _stay(fn):
        fn()
        return "stay"

    def _do(self, fn):
        fn()
        return None

    def _about_lines(self):
        return [(f"DanEQ v{__version__}", lambda: "stay"), ("github.com/fourzerosix/DanEQ", lambda: "stay"),
                ("GPL-3.0 license  -  Jeremy Bell", lambda: "stay"), ("", lambda: "stay"), (RIP, lambda: "stay")]

    def menu_main(self):
        pl, sw = self.player, self.engine.source
        items = [
            ("Resume", lambda: None),
            ("Open file...", lambda: self._do(self.open_browser)),
            (f"View          {self.view_names[self.view]}  >", lambda: ("push", "View", self._list_builder(self.view_names, lambda: self.view_names[self.view], self._set_view))),
            (f"Bar style     {visuals.STYLES[self.style]}  >", lambda: ("push", "Bar style", self._list_builder(visuals.STYLES, lambda: visuals.STYLES[self.style], self._set_style))),
            (f"Theme         {self.c.theme}  >", lambda: ("push", "Theme", self._list_builder(THEME_ORDER, lambda: self.c.theme, self._set_theme))),
            (f"EQ preset     {self.preset}  >", lambda: ("push", "EQ preset", self._list_builder(PRESET_ORDER, lambda: self.preset, self._set_preset))),
            (f"FX rack       {'shown' if self.mode == 'fx' else 'hidden'}", self._toggle_fx),
        ]
        if pl is not None:
            items += [
                (f"Play / Pause   {'playing' if pl.playing else 'paused'}", lambda: self._stay(pl.toggle)),
                ("Previous track", lambda: self._stay(pl.prev)),
                ("Next track", lambda: self._stay(pl.next)),
                (f"Repeat         {pl.repeat}", lambda: self._stay(pl.cycle_repeat)),
                (f"Shuffle        {'on' if pl.shuffle else 'off'}", lambda: self._stay(pl.toggle_shuffle)),
            ]
        if getattr(sw, "base", None) is not None and getattr(sw, "mode", "") == "player":
            items.append(("Back to live input", lambda: self._do(sw.back_to_base)))
        items.append((f"Theme background  {'true' if self.c.use_bg else 'false'}", lambda: self._stay(self.toggle_theme_bg)))
        if self.nerd:
            items.append((f"Nerd mode     {'on' if self.nerd_on else 'off'}", self._toggle_nerd))
        items += [
            ("Auto headroom", lambda: self._do(lambda: self.flash(f"auto headroom: preamp {self.eq.auto_headroom():+.1f} dB"))),
            ("Bypass EQ" if not self.eq.bypass else "Enable EQ", lambda: self._do(lambda: self.eq.set_bypass(not self.eq.bypass))),
            ("Save settings", lambda: self._do(lambda: (self.save(), self.flash("settings saved")))),
            ("Export Equalizer APO", lambda: self._do(self.export)),
            ("Stop recording" if self.engine.recording else "Record the output to WAV", lambda: self._do(self.toggle_record)),
            ("Bands back to standard spots", lambda: self._do(self.reset_shape)),
            ("Keyboard help", lambda: self._do(lambda: setattr(self, "show_help", True))),
            ("About", lambda: ("push", "About", self._about_lines)),
            ("Quit", lambda: "quit"),
        ]
        return items

    def open_menu(self):
        self.menu = [["DanEQ", self.menu_main, 0]]

    def menu_activate(self, items, idx):
        res = items[idx][1]()
        if res is None:
            self.menu = None
        elif isinstance(res, tuple) and res[0] == "push":
            self.menu.append([res[1], res[2], 0])
        return res != "quit"

    def menu_key(self, k) -> bool:
        title, builder, idx = self.menu[-1]
        items = builder()
        n = len(items)
        if k in (curses.KEY_UP, ord("k")):
            idx = (idx - 1) % n
        elif k in (curses.KEY_DOWN, ord("j")):
            idx = (idx + 1) % n
        elif k == curses.KEY_HOME:
            idx = 0
        elif k == curses.KEY_END:
            idx = n - 1
        elif k in (10, 13, curses.KEY_ENTER, ord(" "), curses.KEY_RIGHT, ord("l")):
            self.menu[-1][2] = idx
            return self.menu_activate(items, idx)
        elif k in (27, curses.KEY_LEFT, ord("h"), ord("q"), ord("Q")):
            self.menu.pop()
            if not self.menu:
                self.menu = None
            return True
        elif k == curses.KEY_MOUSE:
            try:
                _, mx, my, _, st = curses.getmouse()
            except curses.error:
                return True
            y, x, w, cnt, top = self.menu_rect
            if (st & (curses.BUTTON1_PRESSED | curses.BUTTON1_CLICKED)) and x <= mx < x + w and y <= my < y + cnt:
                self.menu[-1][2] = top + my - y
                return self.menu_activate(items, top + my - y)
            return True
        self.menu[-1][2] = min(idx, n - 1)
        return True

    def draw_menu(self):
        title, builder, idx = self.menu[-1]
        items = builder()
        w = max(34, max(len(label) for label, _ in items) + 8)
        rows = min(len(items), max(self.H - 8, 3))
        top = min(max(idx - rows + 1, 0), len(items) - rows) if len(items) > rows else 0
        h = rows + 4
        y, x = max((self.H - h) // 2, 0), max((self.W - w) // 2, 0)
        for r in range(h):
            self.put(y + r, x, " " * w)
        more = f"{idx + 1}/{len(items)}  " if len(items) > rows else ""
        self.box(y, x, h, w, title, more + "Esc: back")
        self.menu_rect = (y + 2, x + 1, w - 2, rows, top)
        for i in range(rows):
            label = items[top + i][0]
            attr = (self.c.accent | curses.A_REVERSE) if top + i == idx else self.c.text
            self.put(y + 2 + i, x + 1, (" " + label).ljust(w - 2), attr)

    # ---- frame ---------------------------------------------------------------------------------------
    # ---- transport bar -----------------------------------------------------------------------
    def draw_transport(self, y):
        pl = self.player
        self.tbar = []
        if pl is None:
            return
        c = self.c
        x = 1

        def btn(label, action, attr=None):
            nonlocal x
            self.put(y, x, label, attr if attr is not None else c.text)
            self.tbar.append((y, x, len(label), action))
            x += len(label) + 1

        btn("|<", "prev")
        btn("<<", "back")
        btn("[||]" if pl.playing else "[ > ]", "toggle", c.accent)
        btn(">>", "fwd")
        btn(">|", "next")
        pos, dur = pl.position(), pl.duration()
        label = f"{format_time(pos)}/{format_time(dur)}"
        self.put(y, x, label, c.text)
        x += len(label) + 1
        flags = f"{pl.index + 1}/{pl.count}"
        tail = f" {flags} "
        rep_txt = f"[R:{pl.repeat}]"
        shuf_txt = "[S]" if pl.shuffle else "[ ]"
        reserve = len(tail) + len(rep_txt) + len(shuf_txt) + 4
        bar_w = max(8, min(40, self.W - x - reserve - 12))
        frac = min(max(pos / dur, 0.0), 1.0) if dur else 0.0
        filled = int(round(frac * (bar_w - 1)))
        self.put(y, x, "━" * filled, c.accent)
        self.put(y, x + filled, "●", c.accent)
        self.put(y, x + filled + 1, "─" * (bar_w - filled - 1), c.dim)
        self.tbar.append((y, x, bar_w, "seek"))
        self.tbar_seek = (x, bar_w)
        x += bar_w + 1
        self.put(y, x, tail, c.dim)
        x += len(tail)
        self.put(y, x, shuf_txt, c.accent if pl.shuffle else c.dim)
        self.tbar.append((y, x, len(shuf_txt), "shuffle"))
        x += len(shuf_txt) + 1
        self.put(y, x, rep_txt, c.accent if pl.repeat != "off" else c.dim)
        self.tbar.append((y, x, len(rep_txt), "repeat"))
        x += len(rep_txt) + 2
        text = pl.message or pl.title
        self.put(y, x, text[: max(self.W - x - 1, 0)], c.warn if pl.message else c.title)

    def transport(self, action, mx=0):
        pl = self.player
        if pl is None:
            return
        if action == "prev":
            pl.prev()
        elif action == "next":
            pl.next()
        elif action == "back":
            pl.seek_rel(-10)
        elif action == "fwd":
            pl.seek_rel(10)
        elif action == "toggle":
            pl.toggle()
        elif action == "repeat":
            self.flash(f"repeat: {pl.cycle_repeat()}")
        elif action == "shuffle":
            self.flash(f"shuffle: {'on' if pl.toggle_shuffle() else 'off'}")
        elif action == "seek":
            x0, w = self.tbar_seek
            dur = pl.duration()
            if dur:
                pl.seek_abs(min(max((mx - x0) / max(w - 1, 1), 0.0), 1.0) * dur)

    # ---- file browser --------------------------------------------------------------------------
    def open_browser(self):
        start = self.cfg.get("last_dir")
        pl = self.player
        if pl is not None and pl.track is not None:
            start = os.path.dirname(pl.track.path) or start
        self.browser = Browser(start)

    def play_files(self, paths, start=0):
        expanded = scan(paths)
        if not expanded:
            self.flash("nothing to play there")
            return
        if len(expanded) != len(paths):
            start = 0
        sw = self.engine.source
        if not hasattr(sw, "start_player"):
            self.flash("playback is not available in this mode")
            return
        sw.start_player(expanded, min(start, len(expanded) - 1),
                        repeat=self.cfg.get("repeat", "off"), shuffle=bool(self.cfg.get("shuffle", False)))
        self.cfg["last_dir"] = os.path.dirname(expanded[min(start, len(expanded) - 1)])
        self.browser = None
        self.flash(f"playing {len(expanded)} track(s)")

    def browser_key(self, k) -> bool:
        b = self.browser
        if k in (27, ord("q"), ord("Q")):
            self.browser = None
        elif k in (curses.KEY_UP, ord("k")):
            b.move(-1)
        elif k in (curses.KEY_DOWN, ord("j")):
            b.move(1)
        elif k == curses.KEY_PPAGE:
            b.move(-10)
        elif k == curses.KEY_NPAGE:
            b.move(10)
        elif k == curses.KEY_HOME:
            b.idx = 0
        elif k == curses.KEY_END:
            b.idx = max(len(b.entries) - 1, 0)
        elif k in (10, 13, curses.KEY_ENTER, curses.KEY_RIGHT, ord("l")):
            res = b.activate()
            if res:
                self.play_files(*res)
        elif k in (curses.KEY_LEFT, curses.KEY_BACKSPACE, 127, 8, ord("h")):
            b.go_up()
        elif k == ord("~"):
            b.go_home()
        elif k == ord("."):
            b.toggle_hidden()
        elif k == ord(" "):
            b.toggle_mark()
        elif k == curses.KEY_MOUSE:
            self.browser_mouse()
        return True

    def browser_mouse(self):
        try:
            _, mx, my, _, st = curses.getmouse()
        except curses.error:
            return
        b = self.browser
        y0, x0, w, rows, top = self.browser_rect
        if st & getattr(curses, "BUTTON4_PRESSED", 0):
            b.move(-3)
        elif st & getattr(curses, "BUTTON5_PRESSED", 0):
            b.move(3)
        elif (st & (curses.BUTTON1_PRESSED | curses.BUTTON1_CLICKED)) and x0 <= mx < x0 + w and y0 <= my < y0 + rows:
            i = top + my - y0
            if 0 <= i < len(b.entries):
                if i == b.idx:
                    res = b.activate()
                    if res:
                        self.play_files(*res)
                else:
                    b.idx = i

    def draw_browser(self):
        b = self.browser
        w, h = min(self.W - 4, 84), min(self.H - 4, 28)
        y, x = (self.H - h) // 2, (self.W - w) // 2
        for r in range(h):
            self.put(y + r, x, " " * w)
        self.box(y, x, h, w, f"Open file  ({len(b.entries)} items, {len(b.marked)} marked)", "Enter open  Space mark  ~ home  . hidden  Esc")
        path = str(b.cwd)
        if len(path) > w - 4:
            path = "..." + path[-(w - 7):]
        self.put(y + 1, x + 2, path, self.c.title)
        rows = h - 4
        top = min(max(b.idx - rows // 2, 0), max(len(b.entries) - rows, 0))
        self.browser_rect = (y + 2, x + 1, w - 2, rows, top)
        for r in range(rows):
            i = top + r
            if i >= len(b.entries):
                break
            e = b.entries[i]
            mark = "[x]" if e.path in b.marked else "   "
            name = e.name + ("/" if e.is_dir else "")
            size = "" if e.is_dir else human_size(e.size)
            room = w - 4 - len(mark) - len(size) - 2
            line = f"{mark} {name[:room]}".ljust(w - 4 - len(size)) + size
            if i == b.idx:
                attr = self.c.accent | curses.A_REVERSE
            elif e.is_dir:
                attr = self.c.title
            else:
                attr = self.c.text
            self.put(y + 2 + r, x + 2, line, attr)
        if b.error:
            self.put(y + h - 2, x + 2, b.error[: w - 4], self.c.warn)

    def toggle_theme_bg(self):
        self.c.set_use_bg(not self.c.use_bg)
        self.apply_background()
        self.flash(f"theme background: {'true' if self.c.use_bg else 'false (transparent)'}")

    def draw(self):
        self.scr.erase()
        self.H, self.W = self.scr.getmaxyx()
        self.paint_background()
        need_w = max(80, self.eq.nbands * 4 + 2 + 20)
        if self.H < MIN_H or self.W < need_w:
            self.put(0, 0, f"DanEQ needs at least {need_w}x{MIN_H}; this terminal is {self.W}x{self.H}", self.c.warn)
            self.scr.refresh()
            return
        self.update_meters()
        self.draw_header()
        top = 2 if self.player else 1
        self.tbar = []
        if self.player:
            self.draw_transport(1)
        if self.nerd_on and self.nerd:
            self.nerd.draw(self, top, 0, self.H - top - 1, self.W)
        else:
            self.compute_layout()
            L = self.lay
            self.draw_analyzer(top, 0, L["spec_h"], self.W)
            by, bh = L["by"], L["bottom"]
            (self.draw_fx if self.mode == "fx" else self.draw_faders)(by, 0, bh, L["left"])
            if L["right"]:
                self.draw_response(by, L["left"], bh - 4, L["right"])
                self.draw_meters(by + bh - 4, L["left"], 4, L["right"])
        self.draw_footer()
        self.draw_rip()
        if self.show_help:
            self.draw_help()
        if self.browser:
            self.draw_browser()
        if self.menu:
            self.draw_menu()
        self.scr.refresh()

    # ---- input -----------------------------------------------------------------------------------------
    def nudge(self, d, i=None):
        i = self.sel if i is None else i
        self.set_band(i, round((self.eq.gains[i] + d) * 2) / 2)

    def set_band(self, i, g):
        self.eq.set_gain(i, g)
        self.preset = "Custom"

    def cycle_preset(self, step):
        n = len(PRESET_ORDER)
        cur = PRESET_ORDER.index(self.preset) if self.preset in PRESET_ORDER else (-1 if step > 0 else 0)
        self._set_preset(PRESET_ORDER[(cur + step) % n])

    # ---- parametric controls ------------------------------------------------------------------
    def show_band(self):
        eq, i = self.eq, self.sel
        self.preset = "Custom"
        self.flash(f"band {i + 1}: {eq.freqs[i]:.4g} Hz  {eq.gains[i]:+.1f} dB  Q {eq.qs[i]:.2f}  {KIND_LABEL[eq.kinds[i]]}")

    def move_freq(self, octaves):
        self.eq.set_freq(self.sel, self.eq.freqs[self.sel] * 2.0 ** octaves)
        self.show_band()

    def scale_q(self, factor):
        self.eq.set_q(self.sel, self.eq.qs[self.sel] * factor)
        self.show_band()

    def cycle_kind(self):
        self.eq.set_kind(self.sel, KINDS[(KINDS.index(self.eq.kinds[self.sel]) + 1) % len(KINDS)])
        self.show_band()

    def reset_shape(self):
        self.eq.reset_shape()
        self.flash("all bands back to their standard frequency, Q and type")

    # ---- recording -------------------------------------------------------------------------------
    def toggle_record(self):
        e = self.engine
        try:
            if e.recording is not None:
                rec = e.stop_recording()
                self.flash(f"saved {format_time(rec.seconds)} to {rec.path}", 6.0)
            else:
                path = Path.home() / "daneq-recordings" / time.strftime("daneq-%Y%m%d-%H%M%S.wav")
                self.flash(f"recording to {e.start_recording(path)}   (w stops)", 5.0)
        except OSError as exc:
            self.flash(f"recording failed: {exc}", 5.0)

    def knob_nudge(self, direction, coarse=False):
        fx = self.stage()
        key, _, lo, hi, _, _, kind = fx.PARAMS[self.kidx]
        if kind == "int":
            step = 2 if key == "stages" else 1
            fx.p[key] = float(min(max(fx.p[key] + direction * step * (2 if coarse else 1), lo), hi))
        else:
            fx.set_norm(key, fx.norm(key) + direction * (0.1 if coarse else 0.02))

    def select_fx(self, i):
        self.fsel = i % len(self.stages)
        self.kidx = 0

    def on_mouse(self):
        try:
            _, mx, my, _, st = curses.getmouse()
        except curses.error:
            return
        L = self.lay
        if st & curses.BUTTON1_RELEASED:
            self.drag = None
            return
        if (st & (curses.BUTTON1_PRESSED | curses.BUTTON1_CLICKED)):
            for ty, tx, tw, action in self.tbar:
                if my == ty and tx <= mx < tx + tw:
                    self.transport(action, mx)
                    return
        wheel = (1 if st & getattr(curses, "BUTTON4_PRESSED", 0) else -1 if st & getattr(curses, "BUTTON5_PRESSED", 0) else 0)
        pressed = st & (curses.BUTTON1_PRESSED | curses.BUTTON1_CLICKED)
        moving = st & curses.REPORT_MOUSE_POSITION
        if self.nerd_on or not L:
            return
        if pressed and my in (L["by"] - 1, L["by"]):
            self.drag = "h"
        elif pressed and self.mode == "eq" and L["right"] and mx in (L["left"] - 1, L["left"]) and my >= L["by"]:
            self.drag = "v"
        if self.drag == "h" and (moving or pressed):
            self.bottom_h = max(11, min(self.H - 1 - my, self.H - 2 - 8))
            return
        if self.drag == "v" and (moving or pressed):
            self.bw = min(max(int(round((mx - 1) / self.eq.nbands)), 4), 9)
            return
        if self.on_mouse_response(mx, my, pressed, moving, wheel):
            return
        if self.mode == "fx":
            for ty, kx, pitch, j in self.knobs:
                if wheel and kx <= mx < kx + pitch and ty <= my <= ty + 3:
                    self.kidx = j
                    self.knob_nudge(wheel)
                    return
                if pressed and kx <= mx < kx + pitch and ty <= my <= ty + 3:
                    self.kidx = j
                    return
            for ty, tx, n, i in self.tabs:
                if pressed and my == ty and tx <= mx < tx + n:
                    if i == self.fsel:
                        f = self.stages[i]
                        f.set_enabled(not f.enabled)
                    self.select_fx(i)
                    return
            return
        ty, ix, nt = self.fader
        if nt < 3:
            return
        band = (mx - ix) // self.bw
        inside = 0 <= band < self.eq.nbands and ty - 1 <= my <= ty + nt
        if wheel:
            i = band if inside else self.sel
            self.sel = i
            self.nudge(0.5 * wheel, i)
        elif st & getattr(curses, "BUTTON1_DOUBLE_CLICKED", 0) and inside:
            self.sel = band
            self.set_band(band, 0.0)
        elif (pressed or (self.drag == "fader" and moving)) and inside:
            self.sel = band
            row = min(max(my - ty, 0), nt - 1)
            self.set_band(band, round((GAIN_MAX - row / (nt - 1) * (GAIN_MAX - GAIN_MIN)) * 2) / 2)
            self.drag = "fader"

    def on_mouse_response(self, mx, my, pressed, moving, wheel) -> bool:
        """Drag a node on the curve: sideways is frequency, up and down is gain. The wheel changes Q."""
        r, eq = self.resp, self.eq
        if not r or not self.lay.get("right"):
            return False
        if isinstance(self.drag, dict):
            if moving or pressed:
                d = self.drag
                eq.set_freq(d["band"], d["freq"] * (r["fmax"] / r["fmin"]) ** ((mx - d["x"]) / max(r["w"] - 1, 1)))
                self.set_band(d["band"], round((d["gain"] - (my - d["y"]) * 2 * r["rng"] / r["h"]) * 2) / 2)
                self.show_band()
            return True
        if not (r["x"] <= mx < r["x"] + r["w"] and r["y"] <= my < r["y"] + r["h"]):
            return False
        if wheel:
            self.scale_q(1.12 ** wheel)
            return True
        if pressed:
            cells = [self.node_cell(i) for i in range(eq.nbands)]
            dist = [abs(cx - mx) + 2.5 * abs(cy - my) for cy, cx in cells]
            i = min(range(eq.nbands), key=dist.__getitem__)
            if dist[i] <= 5:
                self.sel = i
                self.drag = {"band": i, "x": mx, "y": my, "freq": eq.freqs[i], "gain": eq.gains[i]}
            return True
        return False

    def on_key(self, k) -> bool:
        n = self.eq.nbands
        if self.show_help:
            step = {curses.KEY_UP: -1, curses.KEY_DOWN: 1, curses.KEY_PPAGE: -self.help_rows, curses.KEY_NPAGE: self.help_rows}.get(k)
            if step is None:
                self.show_help, self.help_top = False, 0
            else:
                self.help_top += step
            return True
        if self.browser:
            return self.browser_key(k)
        if self.menu:
            return self.menu_key(k)
        if k == 27:
            self.open_menu()
            return True
        if k in (ord("q"), ord("Q")):
            return False
        if k == ord("?"):
            self.show_help = True
            return True
        if k == curses.KEY_MOUSE:
            self.on_mouse()
            return True
        if self.nerd_on and self.nerd and self.nerd.on_key(k, curses):
            return True
        # global keys
        if k == ord("n") and self.nerd:
            self.nerd_on = not self.nerd_on
            (self.collector.active.set if self.nerd_on else self.collector.active.clear)()
            return True
        pl = self.player
        if k == ord("O"):
            self.open_browser()
            return True
        if k == ord("B"):
            self.toggle_theme_bg()
            return True
        if pl is not None:
            handled = True
            if k == ord(" "):
                pl.toggle()
            elif k == ord("z"):
                pl.prev()
            elif k == ord("x"):
                pl.next()
            elif k == ord("<"):
                pl.seek_rel(-5)
            elif k == ord(">"):
                pl.seek_rel(5)
            elif k == ord("X"):
                pl.chop()
            elif k == ord("R"):
                self.flash(f"repeat: {pl.cycle_repeat()}")
            elif k == ord("S"):
                self.flash(f"shuffle: {'on' if pl.toggle_shuffle() else 'off'}")
            else:
                handled = False
            if handled:
                return True
        if k == ord("v"):
            self.view = (self.view + 1) % len(self.view_names)
            self.flash(f"view: {self.view_names[self.view]}")
            return True
        if k == ord("V"):
            self.view = (self.view - 1) % len(self.view_names)
            self.flash(f"view: {self.view_names[self.view]}")
            return True
        if k == ord("g"):
            self.style = (self.style + 1) % len(visuals.STYLES)
            self.view = 0
            self.flash(f"style: {visuals.STYLES[self.style]}")
            return True
        if k in (ord("c"), ord("C")):
            i = (THEME_ORDER.index(self.c.theme) + (1 if k == ord("c") else -1)) % len(THEME_ORDER)
            self.c.set_theme(THEME_ORDER[i])
            self.flash(f"theme: {THEME_ORDER[i]}")
            return True
        if k == ord("f"):
            self.mode = "eq" if self.mode == "fx" else "fx"
            self.nerd_on = False
            return True
        if k == ord("("):
            self.bottom_h = max(11, (self.lay.get("bottom", 12)) - 1)
            return True
        if k == ord(")"):
            self.bottom_h = (self.lay.get("bottom", 12)) + 1
            return True
        if k == ord("{"):
            self.bw = max(4, self.bw - 1)
            return True
        if k == ord("}"):
            self.bw = min(9, self.bw + 1)
            return True
        if k == ord("m"):
            self.engine.muted = not self.engine.muted
            return True
        if k == ord("w"):
            self.toggle_record()
            return True
        if k == ord("s"):
            self.save()
            self.flash("settings saved")
            return True
        if k == ord("e"):
            self.export()
            return True
        if k == ord("t"):
            self.tilt = 0.0 if self.tilt else 3.0
            return True
        if k == ord("."):
            self.ceil = max(-40.0, self.ceil - 5.0)
            return True
        if k == ord(","):
            self.ceil = min(0.0, self.ceil + 5.0)
            return True
        if k == ord("a"):
            self.flash(f"auto headroom: preamp {self.eq.auto_headroom():+.1f} dB")
            return True
        if k in (ord("["), ord("]")):
            self.eq.set_preamp(self.eq.preamp + (0.5 if k == ord("]") else -0.5))
            return True
        if self.nerd_on:
            return True
        if k in (ord("-"), ord("="), ord("_"), ord("+")):
            self.move_freq((1 if k in (ord("="), ord("+")) else -1) * (1 / 3 if k in (ord("_"), ord("+")) else 1 / 12))
            return True
        if k in (ord(";"), ord("'")):
            self.scale_q(1.12 if k == ord("'") else 1 / 1.12)
            return True
        if k == ord("y"):
            self.cycle_kind()
            return True
        if k == ord("\\"):
            self.eq.reset_shape(self.sel)
            self.show_band()
            return True
        if self.mode == "fx":
            return self.on_key_fx(k)
        if k in (curses.KEY_LEFT, ord("h")):
            self.sel = (self.sel - 1) % n
        elif k in (curses.KEY_RIGHT, ord("l")):
            self.sel = (self.sel + 1) % n
        elif k == curses.KEY_HOME:
            self.sel = 0
        elif k == curses.KEY_END:
            self.sel = n - 1
        elif k in (curses.KEY_UP, ord("k")):
            self.nudge(0.5)
        elif k in (curses.KEY_DOWN, ord("j")):
            self.nudge(-0.5)
        elif k in (curses.KEY_PPAGE, ord("K")):
            self.nudge(3.0)
        elif k in (curses.KEY_NPAGE, ord("J")):
            self.nudge(-3.0)
        elif k == ord("0"):
            self.set_band(self.sel, 0.0)
        elif k == ord("r"):
            self.eq.reset_shape()
            self.eq.set_gains([0.0] * n)
            self.eq.set_preamp(0.0)
            self.preset = "Flat"
        elif k == ord("b"):
            self.eq.set_bypass(not self.eq.bypass)
        elif k == ord("p"):
            self.cycle_preset(1)
        elif k == ord("P"):
            self.cycle_preset(-1)
        return True

    def on_key_fx(self, k) -> bool:
        fx = self.stage()
        np_ = len(fx.PARAMS)
        if k in (curses.KEY_LEFT, ord("h")):
            self.kidx = (self.kidx - 1) % np_
        elif k in (curses.KEY_RIGHT, ord("l")):
            self.kidx = (self.kidx + 1) % np_
        elif k in (curses.KEY_UP, ord("k")):
            self.knob_nudge(1)
        elif k in (curses.KEY_DOWN, ord("j")):
            self.knob_nudge(-1)
        elif k in (curses.KEY_PPAGE, ord("K")):
            self.knob_nudge(1, True)
        elif k in (curses.KEY_NPAGE, ord("J")):
            self.knob_nudge(-1, True)
        elif k == ord("\t"):
            self.select_fx(self.fsel + 1)
        elif k == getattr(curses, "KEY_BTAB", -9):
            self.select_fx(self.fsel - 1)
        elif ord("1") <= k <= ord("9"):
            self.select_fx(k - ord("1"))
        elif k == ord("o"):
            fx.set_enabled(not fx.enabled)
            self.flash(f"{fx.name}: {'ON' if fx.enabled else 'off'}")
        elif k == ord("0"):
            fx.reset_param(fx.PARAMS[self.kidx][0])
        elif k == ord("r"):
            for spec in fx.PARAMS:
                fx.reset_param(spec[0])
        elif k == ord("b"):
            self.fx.bypass = not self.fx.bypass
            self.flash("FX rack bypassed" if self.fx.bypass else "FX rack active")
        return True

    # ---- persistence ---------------------------------------------------------------------------------
    def state(self) -> dict:
        nb = str(self.eq.nbands)
        saved = [self.cfg.get(key) for key in ("gains", "shape")]
        gains, shape = (dict(v) if isinstance(v, dict) else {} for v in saved)
        gains[nb] = list(self.eq.gains)
        shape.pop(nb, None)
        if self.eq.is_custom():
            shape[nb] = self.eq.shape()
        st = {**self.cfg, "bands": self.eq.nbands, "gains": gains, "shape": shape, "preamp": self.eq.preamp,
              "tilt": self.tilt, "ceil": self.ceil, "theme": self.c.theme,
              "view": self.view_names[self.view], "style": visuals.STYLES[self.style],
              "bw": self.bw, "fx": self.fx.state(), "theme_background": self.c.use_bg,
              "speed": {"pitch": self.speed.p["pitch"], "tempo": self.speed.p["tempo"],
                        "screw": self.speed.p["screw"], "on": self.speed.enabled}}
        pl = self.player
        if pl is not None:
            st["repeat"], st["shuffle"] = pl.repeat, pl.shuffle
        st.pop("nerd_start", None)
        if self.bottom_h:
            st["bottom_h"] = int(self.bottom_h)
        return st

    def save(self):
        from . import config
        config.save(self.state())

    def export(self):
        from . import config
        path = config.path().with_name(f"daneq-{self.eq.nbands}band.apo.txt")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(to_apo(self.eq))
            self.flash(f"exported {path}", 5.0)
        except OSError as exc:
            self.flash(f"export failed: {exc}", 5.0)

    def run(self):
        last = time.monotonic()
        frames, fps_t = 0, last
        while True:
            if self.engine.error or self.engine.finished:
                return
            if self.engine.rec_error:
                self.flash(self.engine.rec_error, 8.0)
                self.engine.rec_error = ""
            now = time.monotonic()
            self.dt = min(max(now - last, 0.001), 0.1)
            last = now
            self.t += self.dt
            self.draw()
            frames += 1
            if now - fps_t >= 1.0:
                self.fps_now, frames, fps_t = frames / (now - fps_t), 0, now
            spent = time.monotonic() - now
            self.scr.timeout(max(1, int((1.0 / self.fps - spent) * 1000)))
            k = self.scr.getch()
            while k != -1:
                if not self.on_key(k):
                    return
                self.scr.timeout(0)
                k = self.scr.getch()


def run(engine, eq, fx, cfg, info, mouse=True, collector=None, speed=None, notice=""):
    """Runs the TUI, returns the final state dict to persist."""
    os.environ.setdefault("ESCDELAY", "25")
    warnings.simplefilter("ignore")           # a warning printed to the terminal would scribble over the interface
    out = {}

    def main(scr):
        app = App(scr, engine, eq, fx, cfg, info, mouse, collector, speed)
        if notice:
            app.flash(notice, 7.0)
        try:
            app.run()
        finally:
            out.update(app.state())

    curses.wrapper(main)
    return out
