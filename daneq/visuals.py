"""Visualizations. Each Visual draws into a rectangle using a Ctx from the UI."""
from __future__ import annotations

import base64
import math
import random
import zlib
from collections import deque

import numpy as np

from .braille import SHADE, Canvas, bar_rows, blit

TAU = 2.0 * math.pi
STYLES = ["braille", "line", "mirror", "dots", "blocks", "ascii"]


class Ctx:
    """Everything a visual needs. Built fresh by the UI every frame."""

    def __init__(self, put, colors, iy, ix, w, h, lvl, t, dt, rate, mono, stereo):
        self.put, self.c = put, colors
        self.iy, self.ix, self.w, self.h = iy, ix, w, h
        self.lvl, self.t, self.dt, self.rate = lvl, t, dt, rate
        self.mono, self.stereo = mono, stereo
        n = max(len(lvl), 1)
        self.bass = float(lvl[: int(n * 0.33) or 1].mean())
        self.mid = float(lvl[int(n * 0.33): int(n * 0.76) or 2].mean()) if n > 3 else 0.0
        self.high = float(lvl[int(n * 0.76):].mean()) if n > 3 else 0.0
        self.onset = 0.0


def _bands(c, k):
    return [c.at((i + 0.5) / k) for i in range(k)]


# ---- spectrum styles ----------------------------------------------------------------
def zoned(cx, y, x, s, hf, zones=10):
    """One row, colored by height with a slight shift along frequency."""
    n = len(s)
    for z in range(zones):
        a, b = n * z // zones, n * (z + 1) // zones
        if b > a:
            cx.put(y, x + a, s[a:b], cx.c.at(min(hf * 0.88 + 0.12 * z / max(zones - 1, 1), 1.0)))


def draw_bars(cx, style, lvl, cap):
    w, h = cx.w, cx.h
    n = w * 2
    if style == "blocks":
        v = lvl.reshape(-1, 2).max(axis=1) * h * 8
        table = np.array(list(" ▁▂▃▄▅▆▇█"))
        for i in range(h):
            e = np.clip(v - (h - 1 - i) * 8, 0, 8).astype(int)
            zoned(cx, cx.iy + i, cx.ix, "".join(table[e]), (h - 1 - i) / max(h - 1, 1))
        return
    if style == "ascii":
        rows = np.clip((lvl.reshape(-1, 2).max(axis=1) * h).round().astype(int), 0, h)
        for i in range(h):
            level = h - i
            s = "".join("=" if r == level else ("|" if r > level else " ") for r in rows)
            zoned(cx, cx.iy + i, cx.ix, s, (h - 1 - i) / max(h - 1, 1))
        return
    if style == "braille":
        levels = np.clip((lvl * h * 4).astype(int), 0, h * 4)
        caps = np.clip((cap * h * 4).astype(int), 0, h * 4 - 1)
        caps = np.where(cap < 0.02, -1, caps)
        for i, row in enumerate(bar_rows(levels, caps, h)):
            zoned(cx, cx.iy + i, cx.ix, row, (h - 1 - i) / max(h - 1, 1))
        return
    cv = Canvas(w, h)
    top = np.clip(((1.0 - lvl) * (h * 4 - 1)).round().astype(int), 0, h * 4 - 1)
    if style == "line":
        prev = None
        for x in range(n):
            if prev is not None:
                cv.vspan(x, prev, top[x])
            cv.set(x, top[x])
            prev = top[x]
    elif style == "dots":
        for x in range(n):
            cv.a[top[x]::3, x] = True
            if cap[x] > 0.02:
                cv.set(x, int((1 - cap[x]) * (h * 4 - 1)))
    elif style == "mirror":
        hh = h // 2
        ys = np.arange(hh * 4)[:, None]
        up = ys >= (hh * 4 - (lvl[None, :] * hh * 4))
        cv = Canvas(w, hh * 2)
        cv.a[: hh * 4] = up
        cv.a[hh * 4:] = up[::-1]
    k = cv.h
    layers = [(b, cx.c.at(1.0 - (i + 0.5) / k if style != "mirror" else abs(1.0 - (i + 0.5) / k * 2)))
              for i, b in enumerate(cv.bands(k))]
    blit(cx.put, cx.iy, cx.ix, layers)


# ---- visuals -------------------------------------------------------------------------------
class Visual:
    name = "?"

    def draw(self, cx):  # pragma: no cover
        raise NotImplementedError


class Waterfall(Visual):
    name = "Waterfall"

    def __init__(self):
        self.hist, self.acc = deque(maxlen=128), 0.0

    def draw(self, cx):
        self.acc += cx.dt
        if self.acc >= 0.045 or not self.hist:
            self.acc = 0.0
            self.hist.appendleft(cx.lvl.reshape(-1, 2).max(axis=1).copy())
        n = len(cx.c.grad)
        for i in range(min(cx.h, len(self.hist))):
            v = self.hist[i]
            if len(v) != cx.w:
                continue
            dots = np.minimum((v * 9).astype(int), 8)
            ci = np.minimum((v * (n - 1) + 0.5).astype(int), n - 1)
            j = 0
            while j < cx.w:
                k = j
                while k < cx.w and ci[k] == ci[j]:
                    k += 1
                cx.put(cx.iy + i, cx.ix + j, "".join(SHADE[d] for d in dots[j:k]), cx.c.grad[ci[j]])
                j = k


class Scope(Visual):
    name = "Scope"

    def __init__(self):
        self.amp = 0.25

    def draw(self, cx):
        x = cx.mono
        n = cx.w * 2
        chunk = max(len(x) // n, 1)
        seg = x[len(x) - chunk * n:].reshape(n, chunk) if len(x) >= chunk * n else np.zeros((n, 1))
        mn, mx = seg.min(axis=1), seg.max(axis=1)
        self.amp = max(float(np.abs(x).max()), 0.05, self.amp * 0.98)
        dh = cx.h * 4 - 1
        cv, mid = Canvas(cx.w, cx.h), Canvas(cx.w, cx.h)
        y = lambda v: (1.0 - np.clip(v / self.amp, -1, 1)) / 2.0 * dh  # noqa: E731
        y0, y1 = y(mx), y(mn)
        for xd in range(n):
            cv.vspan(xd, y0[xd], y1[xd])
        mid.a[dh // 2, ::4] = True
        k = cx.h
        layers = [(mid, cx.c.dim)] + [(b, cx.c.at(1.0 - abs((i + 0.5) / k * 2 - 1))) for i, b in enumerate(cv.bands(k))]
        blit(cx.put, cx.iy, cx.ix, layers)


class Vector(Visual):
    name = "Vectorscope"

    def __init__(self):
        self.amp = 0.3

    def draw(self, cx):
        st = cx.stereo
        W, H = cx.w * 2, cx.h * 4
        cxx, cyy, R = W / 2.0, H / 2.0, min(W, H) / 2.0 - 2
        grid, tr = Canvas(cx.w, cx.h), Canvas(cx.w, cx.h)
        grid.circle(cxx, cyy, R)
        grid.circle(cxx, cyy, R / 2)
        grid.a[int(cyy), ::3] = True
        grid.a[::3, int(cxx)] = True
        if len(st):
            l, r = st[:, 0], st[:, 1]
            self.amp = max(float(np.abs(st).max()), 0.05, self.amp * 0.98)
            m, s = (l + r) * 0.7071 / self.amp, (l - r) * 0.7071 / self.amp
            tr.points(cxx + s * R, cyy - m * R)
        # a channel that is silent (or constant) has no correlation to speak of
        corr = float(np.corrcoef(st[:, 0], st[:, 1])[0, 1]) if len(st) > 8 and st.std(axis=0).min() > 1e-6 else 0.0
        blit(cx.put, cx.iy, cx.ix, [(grid, cx.c.dim), (tr, cx.c.curve)])
        cx.put(cx.iy + cx.h - 1, cx.ix + 1, f"L/R corr {corr:+.2f}  (+1 mono, 0 wide, -1 out of phase)", cx.c.dim)


class Radial(Visual):
    name = "Radial"

    def __init__(self):
        self.rot = 0.0

    def draw(self, cx):
        W, H = cx.w * 2, cx.h * 4
        cxx, cyy = W / 2.0, H / 2.0
        rmax, r0 = min(W, H) / 2.0 - 2, min(W, H) * 0.16
        self.rot += cx.dt * (0.15 + cx.bass * 0.9)
        k = 6
        cvs = [Canvas(cx.w, cx.h) for _ in range(k)]
        nb = 120
        half = np.interp(np.linspace(0, len(cx.lvl) - 1, nb // 2), np.arange(len(cx.lvl)), cx.lvl)
        vals = np.concatenate((half, half[::-1]))
        ang = self.rot + np.arange(nb) * TAU / nb
        ln = r0 + vals * (rmax - r0)
        rr = np.arange(0.0, rmax - r0 + 1, 0.7)[None, :] + r0
        m = rr <= ln[:, None]
        px, py = cxx + rr * np.cos(ang)[:, None], cyy + rr * np.sin(ang)[:, None]
        band = np.minimum(((rr - r0) / (rmax - r0) * k).astype(int), k - 1) * np.ones_like(m, dtype=int)
        for b in range(k):
            sel = m & (band == b)
            cvs[b].points(px[sel], py[sel])
        ring = Canvas(cx.w, cx.h)
        ring.circle(cxx, cyy, r0 - 2 - cx.bass * 3)
        blit(cx.put, cx.iy, cx.ix, [(ring, cx.c.accent)] + [(c, cx.c.at((i + 0.5) / k)) for i, c in enumerate(cvs)])


class Vinyl(Visual):
    name = "Vinyl"

    def __init__(self):
        self.ang, self.spin = 0.0, 0.0
        rnd = random.Random(4)
        self.specks = [(rnd.random() * TAU, 0.35 + 0.6 * rnd.random()) for _ in range(46)]

    def draw(self, cx):
        W, H = cx.w * 2, cx.h * 4
        R = min(W / 2.7, H / 2.0 - 2)
        c0x, c0y = W * 0.42, H / 2.0
        lr = R * 0.34
        self.spin += (1.0 - self.spin) * min(cx.dt * 1.2, 1.0)
        self.ang = (self.ang + cx.dt * self.spin * TAU * (100.0 / 180.0)) % TAU
        base, sheen, label, speck, arm = (Canvas(cx.w, cx.h) for _ in range(5))
        base.circle(c0x, c0y, R)
        base.circle(c0x, c0y, R - 1.2)
        radii = [r for r in np.arange(lr + 3, R - 2.5, 2.6) if not (abs(r - (lr + (R - lr) * 0.45)) < 2.0 or abs(r - (lr + (R - lr) * 0.75)) < 2.0)]
        wob = cx.bass * 0.9
        width = 0.35 + 0.9 * cx.mid
        for r in radii:
            base.circle(c0x, c0y, r + wob * math.sin(r))
            for s in (self.ang, self.ang + math.pi):
                sheen.circle(c0x, c0y, r + wob * math.sin(r), s - width, s + width)
        label.circle(c0x, c0y, lr)
        label.circle(c0x, c0y, lr * 0.55)
        label.circle(c0x, c0y, 1.6)
        for k in range(3):
            a = self.ang + k * TAU / 3
            label.circle(c0x, c0y, lr * 0.8, a, a + 0.9)
        label.line(c0x, c0y, c0x + lr * 0.95 * math.cos(self.ang), c0y + lr * 0.95 * math.sin(self.ang))
        for a, rf in self.specks:
            a2 = a + self.ang
            speck.set(c0x + R * rf * math.cos(a2), c0y + R * rf * math.sin(a2))
        px, py = W * 0.9, H * 0.1
        prog = (cx.t / 90.0) % 1.0
        dist = math.hypot(px - c0x, py - c0y)
        larm = dist - lr * 1.15
        a0 = math.atan2(c0y - py, c0x - px)
        deltas = np.linspace(0, 1.3, 200)
        ds = np.hypot(px + larm * np.cos(a0 + deltas) - c0x, py + larm * np.sin(a0 + deltas) - c0y)
        target = (R * 0.9) - prog * (R * 0.9 - lr * 1.2)
        d = float(np.interp(target, ds, deltas)) if ds[0] < ds[-1] else 0.0
        nx = px + larm * math.cos(a0 + d) + cx.high * math.sin(cx.t * 90)
        ny = py + larm * math.sin(a0 + d) + cx.high * math.cos(cx.t * 70)
        arm.circle(px, py, 3.2)
        arm.line(px, py, nx, ny)
        arm.line(nx, ny, nx + 4 * math.cos(a0 + d + 0.5), ny + 4 * math.sin(a0 + d + 0.5))
        blit(cx.put, cx.iy, cx.ix, [(base, cx.c.dim), (sheen, cx.c.curve), (speck, cx.c.text), (label, cx.c.accent), (arm, cx.c.text)])
        cx.put(cx.iy + cx.h - 2, cx.ix + 2, "33 1/3 RPM", cx.c.dim)
        cx.put(cx.iy + cx.h - 1, cx.ix + 2, f"SIDE A  {int(cx.t // 60):02d}:{int(cx.t % 60):02d}", cx.c.dim)


class Reel(Visual):
    name = "Reel-to-reel"

    def __init__(self):
        self.al = self.ar = 0.0
        self.tape_t = 0.0

    def draw(self, cx):
        W, H = cx.w * 2, cx.h * 4
        R = min(H * 0.40, W * 0.21)
        ly, lxl, lxr = H * 0.40, W * 0.26, W * 0.74
        rmin = R * 0.32
        self.tape_t += cx.dt
        p = (self.tape_t / 120.0) % 1.0
        rr = math.sqrt(rmin ** 2 + p * (R * R * 0.9 - rmin ** 2))
        rl = math.sqrt(rmin ** 2 + (1 - p) * (R * R * 0.9 - rmin ** 2))
        speed = 22.0                                   # tape speed in dots per second
        self.al += cx.dt * speed / rl
        self.ar += cx.dt * speed / rr
        body, pack, spokes, head, tape, glow = (Canvas(cx.w, cx.h) for _ in range(6))
        for x0, rp, ang in ((lxl, rl, self.al), (lxr, rr, self.ar)):
            body.circle(x0, ly, R)
            body.circle(x0, ly, R - 1.3)
            for r in np.arange(rmin + 1, rp, 2.2):
                pack.circle(x0, ly, r)
            pack.circle(x0, ly, rp)
            spokes.circle(x0, ly, rmin)
            spokes.circle(x0, ly, 2.0)
            for k in range(3):
                a = ang + k * TAU / 3
                spokes.line(x0 + 2.5 * math.cos(a), ly + 2.5 * math.sin(a), x0 + rmin * math.cos(a), ly + rmin * math.sin(a))
                spokes.circle(x0, ly, rmin * 0.62, a + 0.25, a + 0.95)
        gy = ly + R * 0.95
        gl, gr, hx = W * 0.40, W * 0.60, W * 0.50
        tape.line(lxl + rl * 0.7, ly + rl * 0.72, gl, gy)
        tape.line(gl, gy, gr, gy)
        tape.line(gr, gy, lxr - rr * 0.7, ly + rr * 0.72)
        for gx in (gl, gr):
            head.circle(gx, gy - 2, 2.2)
        for off in (-8, 0, 8):
            head.hspan(gy + 3, hx + off - 2, hx + off + 2)
            head.hspan(gy + 4, hx + off - 2, hx + off + 2)
        glow.circle(hx, gy + 3, 5 + cx.mid * 8)
        capx = W * 0.62 + 12
        head.circle(capx, gy + 1, 3.0)
        cap_a = self.tape_t * 6
        head.line(capx, gy + 1, capx + 3 * math.cos(cap_a), gy + 1 + 3 * math.sin(cap_a))
        blit(cx.put, cx.iy, cx.ix, [(body, cx.c.dim), (pack, cx.c.curve), (tape, cx.c.text), (spokes, cx.c.accent), (head, cx.c.text), (glow, cx.c.at(0.8))])
        tt = int(self.tape_t)
        rec = "REC" if int(cx.t * 2) % 2 == 0 else "   "
        cx.put(cx.iy + cx.h - 1, cx.ix + 2, f"15 IPS  {tt // 3600:02d}:{tt // 60 % 60:02d}:{tt % 60:02d}  {rec}", cx.c.warn if rec.strip() else cx.c.dim)


class Fire(Visual):
    name = "Fire"

    def __init__(self):
        self.heat, self.acc = None, 0.0
        self.rng = np.random.default_rng(3)

    def draw(self, cx):
        w, h = cx.w, cx.h
        if self.heat is None or self.heat.shape != (h + 1, w):
            self.heat = np.zeros((h + 1, w))
        self.acc += cx.dt
        steps = 0
        while self.acc >= 1 / 40.0 and steps < 3:
            self.acc -= 1 / 40.0
            steps += 1
            cells = cx.lvl.reshape(-1, 2).max(axis=1)
            self.heat[h] = np.clip(0.12 + cells * 1.5 + self.rng.random(w) * 0.15, 0, 1.2)
            cool = 1.15 / max(h, 1)
            for y in range(h - 1, -1, -1):
                b = self.heat[y + 1]
                src = (np.roll(b, 1) + b + np.roll(b, -1) + self.heat[min(y + 2, h)]) / 4.0
                self.heat[y] = np.maximum(src - cool * (0.4 + 1.2 * self.rng.random(w)), 0)
        self.acc = min(self.acc, 0.1)
        n = len(cx.c.grad)
        for y in range(h):
            v = np.clip(self.heat[y], 0, 1)
            dots = np.minimum((v * 9).astype(int), 8)
            ci = np.minimum((v * (n - 1) + 0.5).astype(int), n - 1)
            j = 0
            while j < w:
                k = j
                while k < w and ci[k] == ci[j]:
                    k += 1
                if dots[j:k].any():
                    cx.put(cx.iy + y, cx.ix + j, "".join(SHADE[d] for d in dots[j:k]), cx.c.grad[ci[j]])
                j = k


class Starfield(Visual):
    name = "Starfield"

    def __init__(self):
        rng = np.random.default_rng(8)
        self.n = 260
        self.x, self.y = rng.uniform(-1, 1, self.n), rng.uniform(-1, 1, self.n)
        self.z = rng.uniform(0.05, 1.0, self.n)
        self.boost = 0.0
        self.rng = rng

    def draw(self, cx):
        W, H = cx.w * 2, cx.h * 4
        self.boost = max(self.boost * (1 - cx.dt * 3), cx.bass * 2.5)
        speed = 0.12 + self.boost * 0.9
        pz = self.z.copy()
        self.z -= speed * cx.dt
        dead = (self.z <= 0.02)
        self.z[dead] = 1.0
        self.x[dead], self.y[dead] = self.rng.uniform(-1, 1, dead.sum()), self.rng.uniform(-1, 1, dead.sum())
        pz[dead] = 1.0
        s = min(W, H) * 0.55
        sx, sy = W / 2 + self.x / self.z * s * 0.5, H / 2 + self.y / self.z * s * 0.5
        px, py = W / 2 + self.x / pz * s * 0.5, H / 2 + self.y / pz * s * 0.5
        layers = [Canvas(cx.w, cx.h) for _ in range(3)]
        for i in range(self.n):
            k = 0 if self.z[i] > 0.66 else 1 if self.z[i] > 0.33 else 2
            if 0 <= sx[i] < W and 0 <= sy[i] < H:
                if self.boost > 0.3 and k > 0:
                    layers[k].line(px[i], py[i], sx[i], sy[i])
                else:
                    layers[k].set(sx[i], sy[i])
        blit(cx.put, cx.iy, cx.ix, [(layers[0], cx.c.dim), (layers[1], cx.c.at(0.55)), (layers[2], cx.c.at(1.0))])


class Ripples(Visual):
    name = "Ripples"

    def __init__(self):
        self.drops, self.avg, self.cool = [], 0.0, 0.0
        self.rng = random.Random(12)

    def draw(self, cx):
        W, H = cx.w * 2, cx.h * 4
        self.avg += (cx.bass - self.avg) * min(cx.dt * 3, 1)
        self.cool -= cx.dt
        if cx.bass > self.avg + 0.08 and self.cool <= 0:
            self.drops.append([self.rng.uniform(0.15, 0.85) * W, self.rng.uniform(0.2, 0.8) * H, 0.0, 1.0])
            self.cool = 0.18
        if self.rng.random() < cx.high * cx.dt * 12:
            self.drops.append([self.rng.uniform(0.05, 0.95) * W, self.rng.uniform(0.1, 0.9) * H, 0.0, 0.5])
        layers = [Canvas(cx.w, cx.h) for _ in range(3)]
        keep = []
        for d in self.drops:
            d[2] += cx.dt
            r = d[2] * 28 * d[3] ** 0.5
            if r > max(W, H) * 0.7 or d[2] > 3.5:
                continue
            keep.append(d)
            k = 2 if d[2] < 0.8 else 1 if d[2] < 1.8 else 0
            for off in (0, 5, 10):
                if r - off > 1:
                    layers[k].circle(d[0], d[1], r - off)
        self.drops = keep[-24:]
        blit(cx.put, cx.iy, cx.ix, [(layers[0], cx.c.dim), (layers[1], cx.c.at(0.45)), (layers[2], cx.c.at(0.9))])


class Matrix(Visual):
    name = "Matrix"
    CHARS = "01abcdefABCDEF$#@%&*+=<>/\\|?"

    def __init__(self):
        self.cols = {}
        self.rng = random.Random(6)

    def draw(self, cx):
        w, h = cx.w, cx.h
        cells = cx.lvl.reshape(-1, 2).max(axis=1)
        for c in range(w):
            col = self.cols.get(c)
            if col is None:
                if self.rng.random() < (0.01 + cells[c] * 0.25) * cx.dt * 30:
                    self.cols[c] = [0.0, self.rng.uniform(8, 22), self.rng.randint(5, max(6, h))]
                continue
            col[0] += col[1] * (0.7 + cells[c] * 1.5) * cx.dt
            if col[0] - col[2] > h:
                del self.cols[c]
                continue
            head = int(col[0])
            for i in range(col[2]):
                y = head - i
                if 0 <= y < h:
                    fr = 1.0 - i / col[2]
                    attr = cx.c.accent if i == 0 else cx.c.at(0.25 + 0.65 * fr)
                    cx.put(cx.iy + y, cx.ix + c, self.rng.choice(self.CHARS) if i < 3 or self.rng.random() < 0.05 else self.CHARS[(c * 7 + y * 3) % len(self.CHARS)], attr)


class Tunnel(Visual):
    name = "Tunnel"

    def __init__(self):
        self.u0 = 0.0
        self.rot = 0.0

    def draw(self, cx):
        W, H = cx.w * 2, cx.h * 4
        rmax = math.hypot(W, H) * 0.55
        self.u0 = (self.u0 + cx.dt * (0.22 + cx.bass * 1.4)) % 1.0
        self.rot += cx.dt * (0.25 + cx.mid * 1.2)
        ccx = W / 2 + math.sin(cx.t * 0.6) * W * 0.06 * (0.3 + cx.mid)
        ccy = H / 2 + math.cos(cx.t * 0.5) * H * 0.06 * (0.3 + cx.mid)
        layers = [Canvas(cx.w, cx.h) for _ in range(3)]
        rings, sides = 14, 6
        for k in range(rings):
            u = (k + self.u0) / rings                  # 0 far, 1 near
            r = rmax * u ** 2.2
            if r < 1.5:
                continue
            ang = self.rot + u * 2.2
            pts = [(ccx + r * math.cos(ang + j * TAU / sides), ccy + r * 0.62 * math.sin(ang + j * TAU / sides)) for j in range(sides + 1)]
            cv = layers[0 if u < 0.4 else 1 if u < 0.75 else 2]
            for (x0, y0), (x1, y1) in zip(pts[:-1], pts[1:]):
                cv.line(x0, y0, x1, y1)
        for j in range(sides):                          # spokes
            a = self.rot + j * TAU / sides
            layers[0].line(ccx, ccy, ccx + rmax * math.cos(a), ccy + rmax * 0.62 * math.sin(a))
        blit(cx.put, cx.iy, cx.ix, [(layers[0], cx.c.dim), (layers[1], cx.c.at(0.5)), (layers[2], cx.c.at(0.95))])


class Plasma(Visual):
    name = "Plasma"

    def __init__(self):
        self.phase = 0.0

    def draw(self, cx):
        w, h = cx.w, cx.h
        self.phase += cx.dt * (0.8 + cx.bass * 3.0)
        t = self.phase
        x = np.linspace(0, 1, w)[None, :] * (6.0 + cx.mid * 6.0)
        y = np.linspace(0, 1, h)[:, None] * (3.0 + cx.high * 4.0) * 2.0
        v = (np.sin(x + t) + np.sin(y - t * 1.3) + np.sin((x + y) * 0.7 + t * 0.7)
             + np.sin(np.hypot(x - 3.0, y - 1.5) * 1.3 - t * 2.0))
        v = (v + 4.0) / 8.0
        n_grad = len(cx.c.grad)
        level = 0.45 + 0.55 * min(1.0, cx.bass * 1.5 + cx.mid * 0.5)
        dots = np.clip((v * level * 9.0).astype(int), 0, 8)
        ci = np.clip((v * (n_grad - 1) + 0.5).astype(int) // 2 * 2, 0, n_grad - 1)
        for r in range(h):
            j = 0
            while j < w:
                k = j
                while k < w and ci[r, k] == ci[r, j]:
                    k += 1
                cx.put(cx.iy + r, cx.ix + j, "".join(SHADE[d] for d in dots[r, j:k]), cx.c.grad[ci[r, j]])
                j = k


class Aurora(Visual):
    name = "Aurora"

    def __init__(self):
        self.t = 0.0

    def draw(self, cx):
        W, H = cx.w * 2, cx.h * 4
        self.t += cx.dt
        t = self.t
        xs = np.arange(W)
        bands = (cx.bass, cx.mid, cx.high)
        layers = []
        for k in range(3):
            cv = Canvas(cx.w, cx.h)
            amp = 0.10 + 0.18 * min(1.0, bands[k] * 1.6)
            base = H * (0.42 + 0.13 * k)
            yc = base + H * amp * np.sin(xs * (0.045 + 0.012 * k) + t * (0.7 + 0.35 * k) + k * 1.7) \
                 + H * 0.05 * np.sin(xs * 0.11 - t * 1.3 + k)
            length = (H * (0.20 + 0.45 * min(1.0, bands[k] * 1.4))) * (0.55 + 0.45 * np.sin(xs * 0.07 + t * 0.9 + k * 2.1) ** 2)
            for x in range(W):
                y0 = int(yc[x])
                y1 = int(max(y0 - length[x], 0))
                cv.a[y1:y0 + 1:2 if (x + k) % 2 == 0 else 3, x] = True
                cv.set(x, y0)
            layers.append((cv, cx.c.at(0.25 + 0.3 * k)))
        blit(cx.put, cx.iy, cx.ix, layers[::-1])


class VUMeters(Visual):
    name = "VU meters"

    def __init__(self):
        self.pos = [0.0, 0.0]

    @staticmethod
    def _frac(db):
        db = max(min(db, 3.0), -20.0)
        return (db + 20.0) / 23.0                       # -20 dB at 0, +3 dB at 1

    def draw(self, cx):
        W, H = cx.w * 2, cx.h * 4
        st = cx.stereo
        rms = [0.0, 0.0]
        if len(st):
            rms = [float(np.sqrt(np.mean(st[:, 0] ** 2))), float(np.sqrt(np.mean(st[:, 1] ** 2)))]
        arc, red, needle, ticks = Canvas(cx.w, cx.h), Canvas(cx.w, cx.h), Canvas(cx.w, cx.h), Canvas(cx.w, cx.h)
        radius = min(W / 4.0 - 4, H * 0.82)
        span = math.radians(100)                         # needle sweep, centered on straight up
        for m in range(2):
            level = 20.0 * math.log10(max(rms[m], 1e-5)) + 14.0     # -14 dBFS RMS reads as 0 VU
            target = self._frac(level)
            k = 1 - math.exp(-cx.dt * (6.0 if target > self.pos[m] else 3.5))   # roughly VU ballistics
            self.pos[m] += (target - self.pos[m]) * k
            pcx, pcy = W * (0.25 + 0.5 * m), H - 3
            a0 = -math.pi / 2 - span / 2
            for r in (radius, radius * 0.94):
                arc.circle(pcx, pcy, r, a0, a0 + span * 0.87)
                red.circle(pcx, pcy, r, a0 + span * 0.87, a0 + span)
            for db in (-20, -10, -7, -5, -3, 0, 3):
                f = self._frac(db)
                a = a0 + f * span
                tgt = red if db >= 0 else ticks
                tgt.line(pcx + radius * 0.86 * math.cos(a), pcy + radius * 0.86 * math.sin(a),
                         pcx + radius * 1.0 * math.cos(a), pcy + radius * 1.0 * math.sin(a))
            a = a0 + self.pos[m] * span
            needle.line(pcx, pcy, pcx + radius * 0.97 * math.cos(a), pcy + radius * 0.97 * math.sin(a))
            needle.circle(pcx, pcy, 3.0)
            cx.put(cx.iy + cx.h - 1, cx.ix + int(pcx / 2) - 3, f"{'L' if m == 0 else 'R'}  VU", cx.c.dim)
        blit(cx.put, cx.iy, cx.ix, [(ticks, cx.c.dim), (arc, cx.c.text), (red, cx.c.warn), (needle, cx.c.accent)])


class Skyline(Visual):
    """The city on DanEQ's logo: every building is a slice of the spectrum, and the lake gives it all back."""

    name = "Skyline"

    def __init__(self):
        rnd = random.Random(1976)
        self.plan = [(rnd.uniform(0.55, 1.5), rnd.uniform(0.10, 0.30), rnd.randint(0, 3)) for _ in range(64)]
        self.stars = [(rnd.random(), rnd.random() ** 1.6 * 0.5, rnd.random() * TAU) for _ in range(70)]
        self.lit = None

    def draw(self, cx):
        W, H = cx.w * 2, cx.h * 4
        shore = int(H * 0.84)
        n = max(min(W // 11, len(self.plan)), 6)
        plan = self.plan[:n]
        edges = np.cumsum([0.0] + [p[0] for p in plan])
        edges = np.rint(edges / edges[-1] * W).astype(int)
        lv = np.interp(np.linspace(0, len(cx.lvl) - 1, n), np.arange(len(cx.lvl)), cx.lvl)
        if self.lit is None or len(self.lit) != n:
            self.lit = lv.copy()
        self.lit += (lv - self.lit) * (1 - math.exp(-cx.dt * 9.0))
        sky, wall, low, mid, top, needle, beacon, lake = (Canvas(cx.w, cx.h) for _ in range(8))
        for x, y, ph in self.stars:
            if math.sin(cx.t * 1.7 + ph) > 0.2 - cx.high * 2.0:
                sky.set(x * W, y * H)
        tall = shore - H * 0.06
        for i, (_, base, cap) in enumerate(plan):
            x0, x1 = edges[i] + 1, edges[i + 1] - 1
            if x1 - x0 < 3:
                continue
            roof = int(shore - min(base + 0.62 * self.lit[i], 0.92) * tall)
            wall.vspan(x0, roof, shore)
            wall.vspan(x1, roof, shore)
            wall.hspan(roof, x0, x1)
            mx = (x0 + x1) // 2
            if cap == 1:
                wall.vspan(mx, roof - 5, roof)
            elif cap == 2:
                wall.hspan(roof - 2, x0 + 2, x1 - 2)
            for y in range(roof + 2, shore - 1, 3):
                f = (shore - y) / tall
                cv = low if f < 0.28 else mid if f < 0.55 else top
                for x in range(x0 + 2, x1 - 1, 2):
                    if (x * 7 + y * 13 + i * 5) % 11 > 2:
                        cv.set(x, y)
        # the tower with the saucer
        nx, ny = round(W * 0.62), round(H * 0.20)
        for y in range(int(ny), shore):
            f = (y - ny) / max(shore - ny, 1)
            half = round(1.6 + H * 0.075 * abs(f - 0.38) ** 1.35)
            for q in (half, half + 1):
                needle.set(nx - q, y)
                needle.set(nx + q, y)
            if f > 0.12 and y % 3 == 0:                                     # the elevator shaft
                needle.set(nx, y)
        sw = max(H * 0.13, 7)
        for dy, k in ((-4, 0.32), (-3, 0.62), (-2, 1.0), (-1, 1.0), (0, 0.72), (2, 0.5), (3, 0.34)):
            needle.hspan(ny + dy, nx - sw * k, nx + sw * k)
        needle.vspan(nx, ny - H * 0.15, ny - 4)
        beacon.disc(nx, ny - H * 0.15 - 1, 0.8 + cx.bass * 4.0)
        # reflection: the same picture upside down, squeezed and broken up by ripples
        city = np.logical_or.reduce([c.a for c in (wall, low, mid, top, needle)])
        depth = H - shore - 1
        for d in range(1, depth):
            src = shore - int(d * shore / max(depth, 1) * 0.8)
            if 0 <= src < H:
                shift = int(round(math.sin(d * 1.1 + cx.t * 2.2) * (1.0 + cx.bass * 5.0)))
                row = np.roll(city[src], shift)
                row[(d + int(cx.t * 3)) % 3::3] = False
                lake.a[shore + d] = row
        lake.hspan(shore, 0, W - 1)
        blit(cx.put, cx.iy, cx.ix, [(sky, cx.c.dim), (lake, cx.c.at(0.35)), (wall, cx.c.at(0.18)), (low, cx.c.at(0.45)),
                                    (mid, cx.c.at(0.7)), (top, cx.c.at(0.95)), (needle, cx.c.text), (beacon, cx.c.accent)])


# Pops and Danny on the porch rail, from the photo in assets/images: 4 bits a dot, 0 is outside the outline.
PORCH_SIZE = (72, 62)
PORCH = (
    'c-no{ZEO=|902frP#M9%?z)W#A$Zqr3u>ahyDk_%Xxr<U`a!qdwcSXF$nM(02gR*-*ZP9M>|KjUh`_F8^JOGk*KU~+kgeU;Xl4TI2E-VR+d@AW'
    'Bg$R^NN`)*$LmbiLp$zcfBnBa&;Oshq9WB(T=dX~uKwa7s?};y;-$6JjN>Q*uf>>7+koMSW-Ycc7A=NAg~M?aMKL{wLL~(m#Z8d%4|om6YLB8Q'
    'WQLK#j8`2+U_=8!P(g;O8}txVYKGu93UOWKr&=9qIJrjjnWjsWUZd+;gNve<TM;d8fuJV~a-XlAv~nC$_+-Tx5%O~`!L-J~H^ifYn_}KUq2~(v'
    'LQHhiY>RTd*9-A`v37=KYbCi=S3n=xJl<{<*+VlEvC}&XxI8I3+MRO~$uNcfZ>sBfey1pLA1J|XDEi-}SVz0O!EYq%{LHxAfTGBb2U&Doo!WDO'
    'J&}oZTg;d;_qQLY+YyMhy~a4fOiu$rVknN3t5Y8z2@odu1puZ`84Q$JSsO?-*T?6289j<rD!h-NX-dhCJdx*(SK4wBIxsg#nQ1o1D4gdWu0{C)'
    'EeFYNn#!?K9nN2EGe@Eb3T?|KeJrCSSGF2Q^K&=RG>W`(aC;`ku`F$KlQ@QJ4XceK1X*7y9p0V}vks1OaI_i4aeOuUvG-f8Rjr3#oc6JT$nh*q'
    'VmMBIm@jUz+WD5mxai;onYGdkhNG7J$&0VhJh%Hste0nB9dcV)g|!ydRxHvECO)4``rh0!?qfLyBXBkMu-x-wU~bxN+&V3D9EA~DgDcOxgS$Ej'
    '<}TC7(=$Upj#e61vqeZOr@%}%4egkSg;&_3;z#Y7tBGvVZH6kN@gbg4xW=QJDGzQAWCoi}kij2`h!lyNtpOEp?Dl|}GgK2w2)z-RBMI^W-VkZZ'
    'j=SlRE}g=?zGmFu2&s5|@{`OUV;h;lU6FW9W^h`Hsu*Mwv+b;Hc(%o^M9Xf1u=T0==KK`r5QguZb4Fsa=r$AfVKx6eKge>8$C2~)zPKzhW}<OY'
    ')p(lAbhDi2B;022NXjBd;;zv=Z(63(ZM*1m@Lq#6nv^BC8Q(vm;=hfzD60*sK}tQ5cu+}>?^o4c_)Ra94N$q>Q09-sdL@R$4|J$HJCEpU>R?ml'
    '$x=b#2{%Q)E2#L09yTCav<HH1q2AG1jwZc(@{MQq1|S69WkX=x5js0JXr)Q#=fCG0H;$$e7(#VsjS%d(;?|H>@8ln=d|x{W?h+(nM(drD=VF;B'
    'Ci$ZitI5CC1;9PKo6^-;w<P27@|Y|M{?66n7l;$SPDd+Ysi3yRWBuPw3`wHDZ*^DK8*RpFuaDa0JLrw{fxD?$(J#bTzk1h>=#YwIrwFRa7>%Z~'
    '-!0tmdZhUEe{mFKo%LwfQ$EKjs4Nb$$uTf;K=600aB&KNdx0NXOb}8*AY~)qR{!nvFJ7n6xx$$Q06!+rEk09T0nwVuSSks+mTm@J&gk`(D@kM*'
    'ruwz1Z0p5lOMO}R+QKs3e<|#3?Efk^tff%s>|jcFDE(_>A7Lt$0T{0skbAt&f!w<fj3ICplRbQVYUzNlRbS=@%i+ywe|x}{$mPx=kky1hc<IMk'
    'DdfYdqhRRRwne`j^yV1chqj)kS>D&6uL=e~Y9bP8Iq_^bps;f1n?M)D^Sls<j_!qDc6Yn*#GeC;yTza+ANxxQUe=ehf+U0@KM~k=<M)k3Vi=6o'
    '^0FkIy<M^qT+lEyD@mcS#(iI5du;|R9cgs73sUEoC8;H24P)g*f2gkPtsFO=0NKzT+QakGXLTk2086}MhX')


def porch():
    """The shaded figures as an array of 0 (outside) and 1..15 (dark to light)."""
    raw = np.frombuffer(zlib.decompress(base64.b85decode(PORCH)), dtype=np.uint8).reshape(PORCH_SIZE[0], -1)
    return np.stack((raw >> 4, raw & 15), axis=2).reshape(PORCH_SIZE)


BAYER = (np.array([[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]]) + 0.5) / 16.0


class Shoreline(Visual):
    """An evening at the ocean, after the photo of Pops and Dan. The music is the tide."""

    name = "Shoreline"

    def __init__(self):
        self.phase = 0.0
        self.swell = np.zeros(3)
        self.who = porch()

    def draw(self, cx):
        W, H = cx.w * 2, cx.h * 4
        self.swell += (np.array([cx.bass, cx.mid, cx.high]) - self.swell) * (1 - math.exp(-cx.dt * 5.0))
        self.phase += cx.dt * (0.55 + self.swell[0] * 1.1)
        hz = int(H * 0.46)
        sun, haze, rock, far, near, glint, body, people = (Canvas(cx.w, cx.h) for _ in range(8))
        sx, sr = W * 0.17, H * (0.15 + 0.05 * self.swell[0])
        for y in range(int(hz - H * 0.10 - sr), hz):                      # the sun, sliced by haze near the water
            half = max(sr * sr - (y - (hz - H * 0.10)) ** 2, 0.0) ** 0.5
            if half and not ((hz - y) < H * 0.12 and (hz - y) % 3 == 0):
                sun.hspan(y, sx - half, sx + half)
        for k in range(3):
            y = int(H * (0.10 + 0.09 * k))
            xs = np.arange(W)
            on = np.sin(xs * (0.021 + 0.006 * k) + k * 2.0 + cx.t * 0.08) + 0.4 * np.sin(xs * 0.07 + k) > 0.75 - self.swell[2]
            haze.a[y, xs[on & (xs % 2 == k % 2)]] = True
        stack = max(W * 0.44, sx + H * 0.62)
        for cxr, w, h in ((stack, H * 0.23, H * 0.36), (stack - H * 0.32, H * 0.045, H * 0.12)):      # sea stacks
            for x in range(int(cxr - w), int(cxr + w) + 1):
                u = (x - cxr) / max(w, 1e-6)
                y0 = hz - h * max(1 - abs(u) ** 1.9, 0) * (1 + 0.05 * math.sin(x * 1.9))
                rock.a[max(int(y0), 0):hz + 1, x] = True
        for x in range(int(W * 0.60), W):                                  # headland
            u = (x - W * 0.60) / (W * 0.40)
            y0 = hz - H * 0.12 * min(u * 3.2, 1) * (0.75 + 0.25 * math.sin(u * 7.0))
            rock.a[int(y0) + (x % 2):hz + 1:2, x] = True
        xs = np.arange(W)
        rows = max(int((H - hz) / 4), 3)
        for r in range(rows):                                              # waves come in, wider and taller as they get close
            f = (r + (self.phase * 0.6) % 1.0) / rows
            y0 = hz + 1 + (H - hz) * f ** 1.5
            amp = (0.4 + 5.0 * self.swell[0] * f + 1.6 * self.swell[1]) * (0.3 + f)
            y = y0 + amp * np.sin(xs * (0.16 - 0.10 * f) + r * 1.9 + self.phase * (1.6 + 0.3 * r)) \
                + 0.5 * amp * np.sin(xs * 0.043 - self.phase + r)
            foam = np.sin(xs * 0.09 + r * 2.4 + self.phase) > 0.1 - self.swell[2]
            keep = foam | (xs % 2 == 0)
            (near if f > 0.45 else far).points(xs[keep], y[keep])
            shine = np.abs(xs - sx) < sr * (0.5 + f) * (0.6 + 0.4 * np.sin(r * 2.1 + self.phase * 3))
            glint.points(xs[shine & (xs % 2 == r % 2)], y[shine & (xs % 2 == r % 2)])
        ph = max(int(H * 0.82), 14)                                        # the two of them, on the rail
        pw = max(int(ph * PORCH_SIZE[1] / PORCH_SIZE[0]), 10)
        yy = (np.arange(ph) * PORCH_SIZE[0] / ph).astype(int)
        xx = (np.arange(pw) * PORCH_SIZE[1] / pw).astype(int)
        shade = self.who[np.ix_(yy, xx)]
        x0, y0 = int(W * 0.95) - pw, H - ph
        if x0 > 2:
            fig = shade > 0
            pad = np.zeros((ph + 2, pw + 4), dtype=bool)
            for dy in range(3):
                for dx in range(5):
                    pad[dy:dy + ph, dx:dx + pw] |= fig
            hole = np.zeros((H, W + 4), dtype=bool)
            hole[y0 - 2:H, x0 - 2:x0 + pw + 2] = pad[: H - y0 + 2]
            for cv in (sun, haze, rock, far, near, glint):                # nothing shows through them
                cv.a[hole[:, :W]] = False
            tile = np.tile(BAYER, (ph // 4 + 1, pw // 4 + 1))[:ph, :pw]
            inner = fig.copy()
            inner[1:, 1:-1] &= fig[:-1, 1:-1] & fig[1:, :-2] & fig[1:, 2:]
            dark = (np.add.outer(np.arange(ph), np.arange(pw)) % 2 == 0) & (shade < 3)
            body.a[y0:H, x0:x0 + pw] = fig & (~inner | dark)
            people.a[y0:H, x0:x0 + pw] = fig & ((shade - 1) / 14.0 > tile)
        blit(cx.put, cx.iy, cx.ix, [(haze, cx.c.at(0.35)), (sun, cx.c.at(0.85)), (rock, cx.c.at(0.12)), (far, cx.c.at(0.3)),
                                    (near, cx.c.at(0.55)), (glint, cx.c.at(0.95)), (body, cx.c.at(0.42)), (people, cx.c.accent)])


def make_all():
    return [Waterfall(), Scope(), Vector(), Radial(), Vinyl(), Reel(), Fire(), Starfield(), Ripples(), Matrix(),
            Tunnel(), Plasma(), Aurora(), VUMeters(), Skyline(), Shoreline()]
