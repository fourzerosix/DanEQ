/* DanEQ's signal path in JavaScript: parametric EQ, the eleven effects, tempo / pitch / screw, limiter, recorder.
   A port of daneq/dsp.py, effects.py, player.py and engine.py. tests/test_web.py runs both and compares the samples.
   The same file is loaded twice: by the page (for the curve maths) and by the audio thread (as an AudioWorklet). */
const DanDSP = (() => {
  'use strict';
  const TAU = 2 * Math.PI, clamp = (v, lo, hi) => Math.min(Math.max(v, lo), hi);

  /* ---- filters: RBJ biquads as [b0 b1 b2 a1 a2] ---- */
  function biquad(kind, f0, db, q, fs) {
    f0 = Math.min(f0, 0.45 * fs);
    const A = 10 ** (db / 40), w = TAU * f0 / fs, c = Math.cos(w), al = Math.sin(w) / (2 * q);
    if (kind === 'peak') { const a0 = 1 + al / A; return [(1 + al * A) / a0, -2 * c / a0, (1 - al * A) / a0, -2 * c / a0, (1 - al / A) / a0]; }
    const s = 2 * Math.sqrt(A) * al, p = A + 1, m = A - 1, g = kind === 'lowshelf' ? 1 : -1;
    const a0 = p + g * m * c + s;
    return [A * (p - g * m * c + s) / a0, g * 2 * A * (m - g * p * c) / a0, A * (p - g * m * c - s) / a0, -g * 2 * (m + g * p * c) / a0, (p + g * m * c - s) / a0];
  }
  /* first and second order Butterworth, matching scipy.signal.butter */
  function butter(order, fc, fs, high) {
    const k = Math.tan(Math.PI * fc / fs);
    if (order === 1) { const n = 1 / (1 + k); return high ? [n, -n, 0, (k - 1) * n, 0] : [k * n, k * n, 0, (k - 1) * n, 0]; }
    const n = 1 / (1 + Math.SQRT2 * k + k * k), a1 = 2 * (k * k - 1) * n, a2 = (1 - Math.SQRT2 * k + k * k) * n;
    return high ? [n, -2 * n, n, a1, a2] : [k * k * n, 2 * k * k * n, k * k * n, a1, a2];
  }
  const magnitude = (c, f, fs) => {
    const w = TAU * f / fs, c1 = Math.cos(w), s1 = Math.sin(w), c2 = Math.cos(2 * w), s2 = Math.sin(2 * w);
    const nr = c[0] + c[1] * c1 + c[2] * c2, ni = c[1] * s1 + c[2] * s2, dr = 1 + c[3] * c1 + c[4] * c2, di = c[3] * s1 + c[4] * s2;
    return Math.sqrt((nr * nr + ni * ni) / (dr * dr + di * di));
  };
  const responseDb = (rows, f, fs) => { let m = 1; for (const c of rows) m *= magnitude(c, f, fs); return 20 * Math.log10(Math.max(m, 1e-9)); };

  /* one filter, in place, transposed direct form II like scipy's sosfilt; z = [z1, z2] */
  function run(c, x, z, n) {
    const b0 = c[0], b1 = c[1], b2 = c[2], a1 = c[3], a2 = c[4]; let s1 = z[0], s2 = z[1];
    for (let i = 0; i < n; i++) { const v = x[i], y = b0 * v + s1; s1 = b1 * v - a1 * y + s2; s2 = b2 * v - a2 * y; x[i] = y; }
    z[0] = Math.abs(s1) < 1e-20 || s1 !== s1 ? 0 : s1; z[1] = Math.abs(s2) < 1e-20 || s2 !== s2 ? 0 : s2;
  }

  class Equalizer {
    constructor(nmax = 16) { this.z = [0, 1].map(() => Array.from({ length: nmax }, () => new Float64Array(2))); this.now = { rows: [], pre: 1, bypass: false }; this.next = null; this.t = [new Float64Array(2), new Float64Array(2)]; this.buf = null; }
    set(rows, pre, bypass) { this.next = { rows, pre, bypass }; }
    process(L, R, n) {
      const nx = this.next; this.next = null;
      if (!this.buf || this.buf[0].length < n) this.buf = [new Float64Array(n), new Float64Array(n)];
      [L, R].forEach((x, ch) => {
        const z = this.z[ch]; let old = null;
        if (nx) {                                           /* settings changed: run both and crossfade, so nothing clicks */
          old = this.buf[ch]; old.set(n === x.length ? x : x.subarray(0, n)); const o = this.now;
          if (!o.bypass) { for (let i = 0; i < n; i++) old[i] *= o.pre; o.rows.forEach((c, k) => { this.t[ch].set(z[k]); run(c, old, this.t[ch], n); }); }
        }
        const s = nx || this.now;
        if (s.bypass) { const d = this.dry || (this.dry = new Float64Array(n)); if (d.length < n) this.dry = new Float64Array(n); this.dry.set(x.length === n ? x : x.subarray(0, n)); }
        for (let i = 0; i < n; i++) x[i] *= s.pre;
        s.rows.forEach((c, k) => run(c, x, z[k], n));
        if (s.bypass) for (let i = 0; i < n; i++) x[i] = this.dry[i];
        if (old) for (let i = 0; i < n; i++) { const w = i / n; x[i] = old[i] * (1 - w) + x[i] * w; }
      });
      if (nx) this.now = nx;
    }
  }

  /* ---- effects: process(L, R, n) in place, p = knob values ---- */
  class Fx { constructor(fs) { this.fs = fs; this.p = {}; this.on = false; this.setup(); } setup() {} }
  const wetdry = (x, d, m, n) => { for (let i = 0; i < n; i++) x[i] = d[i] * (1 - m) + x[i] * m; };

  class Comp extends Fx {
    setup() { this.env = -90; this.gr = 0; }
    process(L, R, n) {
      const p = this.p, ch = 32, m = Math.ceil(n / ch), g = this.g && this.g.length >= m ? this.g : (this.g = new Float64Array(m));
      const att = 1 - Math.exp(-ch / (this.fs * p.attack / 1000)), rel = 1 - Math.exp(-ch / (this.fs * p.release / 1000)), slope = 1 - 1 / p.ratio; let top = 0;
      for (let k = 0; k < m; k++) {
        let pk = 0; for (let i = k * ch, e = Math.min(i + ch, n); i < e; i++) pk = Math.max(pk, Math.abs(L[i]), Math.abs(R[i]));
        const lev = 20 * Math.log10(Math.max(pk, 1e-6)); this.env += (lev - this.env) * (lev > this.env ? att : rel);
        const red = Math.max(this.env - p.thresh, 0) * slope; g[k] = -red; top = Math.max(top, red);
      }
      this.gr += (top - this.gr) * 0.4;
      for (let i = 0; i < n; i++) {
        const u = (i - ch / 2) / ch, k = Math.floor(u), db = (u <= 0 ? g[0] : k >= m - 1 ? g[m - 1] : g[k] + (g[k + 1] - g[k]) * (u - k)) + p.makeup, a = (1 - p.mix) + 10 ** (db / 20) * p.mix;
        L[i] *= a; R[i] *= a;
      }
    }
  }
  class Drive extends Fx {
    setup() { this.z = [new Float64Array(2), new Float64Array(2)]; }
    process(L, R, n) {
      const p = this.p, c = butter(1, Math.min(p.tone, this.fs * 0.45), this.fs), d = 10 ** (p.drive / 20), lv = 10 ** (p.level / 20);
      [L, R].forEach((x, k) => { const dry = x.slice(0, n); for (let i = 0; i < n; i++) x[i] = Math.tanh(x[i] * d); run(c, x, this.z[k], n); for (let i = 0; i < n; i++) x[i] *= lv; wetdry(x, dry, p.mix, n); });
    }
  }
  const even = v => { const r = Math.round(v); return Math.abs(v % 1) === 0.5 && r % 2 ? r - 1 : r; };          /* numpy rounds halves to even */
  class Crush extends Fx {
    setup() { this.pos = 0; this.h = [0, 0]; }
    process(L, R, n) {
      const p = this.p, q = 2 ** (p.bits - 1), d = Math.max(p.down | 0, 1);
      [L, R].forEach((x, k) => { let h = this.h[k]; for (let i = 0; i < n; i++) { if ((this.pos + i) % d === 0) h = even(x[i] * q) / q; x[i] = x[i] * (1 - p.mix) + h * p.mix; } this.h[k] = h; });
      this.pos = (this.pos + n) % d;
    }
  }
  class Mega extends Fx {
    setup() { const f = this.fs; this.hp = butter(2, 450, f, true); this.lp = butter(2, 3400, f); this.z = [0, 1, 2].map(() => new Float64Array(2)); this.L = Math.floor(f * 0.4); this.b = new Float64Array(this.L); this.w = 0; }
    process(L, R, n) {
      const p = this.p, y = new Float64Array(n), d = Math.floor(this.fs * 0.12), g = 10 ** (p.drive / 20);
      for (let i = 0; i < n; i++) y[i] = (L[i] + R[i]) / 2;
      run(this.hp, y, this.z[0], n); run(this.lp, y, this.z[1], n); run(biquad('peak', 1400, p.honk, 2, this.fs), y, this.z[2], n);
      for (let i = 0; i < n; i++) {
        const v = Math.tanh(y[i] * g) * 0.45 + this.b[(this.w - d + this.L) % this.L] * p.slap;
        this.b[this.w] = v; this.w = (this.w + 1) % this.L; L[i] = L[i] * (1 - p.mix) + v * p.mix; R[i] = R[i] * (1 - p.mix) + v * p.mix;
      }
    }
  }
  class Phase extends Fx {
    setup() { this.ph = 0; this.z = [0, 1].map(() => new Float64Array(8)); this.prev = [0, 1].map(() => new Float64Array(32)); }
    process(L, R, n) {
      const p = this.p, st = clamp(even(p.stages / 2) * 2, 2, 8);
      for (let s = 0; s < n; s += 32) {
        const m = Math.min(32, n - s), ph = this.ph + (s + m / 2) / this.fs * p.rate, lfo = 0.5 + 0.5 * p.depth * Math.sin(TAU * ph);
        const t = Math.tan(Math.PI * Math.min(200 * 17.5 ** lfo, this.fs * 0.45) / this.fs), a = (t - 1) / (t + 1);
        [L, R].forEach((x, k) => {
          const z = this.z[k], pv = this.prev[k];
          for (let i = 0; i < m; i++) { let y = x[s + i] + p.fb * pv[i]; for (let j = 0; j < st; j++) { const o = a * y + z[j]; z[j] = y - a * o; y = o; } pv[i] = y; x[s + i] = x[s + i] * (1 - p.mix) + y * p.mix; }
        });
      }
      this.ph = (this.ph + n / this.fs * p.rate) % 1;
    }
  }
  class ModDelay {                                                /* fractional delay line, per-sample delay, feedback */
    constructor(max) { this.N = Math.floor(max) + 8; this.L = this.N + 64; this.b = new Float64Array(this.L); this.w = 0; }
    tap(x, d, fb) {
      d = clamp(d, 34, this.N - 2); const p = this.w - d + this.L, i = Math.floor(p), f = p - i, y = this.b[i % this.L] * (1 - f) + this.b[(i + 1) % this.L] * f;
      this.b[this.w] = x + fb * y; this.w = (this.w + 1) % this.L; return y;
    }
  }
  class Flang extends Fx {
    setup() { this.ph = 0; this.d = [0, 1].map(() => new ModDelay(this.fs * 0.02)); }
    process(L, R, n) {
      const p = this.p, base = p.delay * this.fs / 1000;
      [L, R].forEach((x, k) => { for (let i = 0; i < n; i++) x[i] = x[i] * (1 - 0.5 * p.mix) + this.d[k].tap(x[i], base * (1 + 0.9 * p.depth * Math.sin(TAU * (i / this.fs * p.rate + this.ph + 0.2 * k))), p.fb) * p.mix; });
      this.ph = (this.ph + n / this.fs * p.rate) % 1;
    }
  }
  class Chorus extends Fx {
    setup() { this.ph = 0; this.d = [0, 1].map(() => new ModDelay(this.fs * 0.06)); }
    process(L, R, n) {
      const p = this.p, base = p.delay * this.fs / 1000, m = p.mix * 0.6;
      [L, R].forEach((x, k) => { for (let i = 0; i < n; i++) x[i] = x[i] * (1 - m) + this.d[k].tap(x[i], base * (1 + 0.35 * p.depth * Math.sin(TAU * (i / this.fs * p.rate + this.ph + 0.25 * k))), 0) * m; });
      this.ph = (this.ph + n / this.fs * p.rate) % 1;
    }
  }
  class Trem extends Fx {
    setup() { this.ph = 0; }
    process(L, R, n) {
      const p = this.p; [L, R].forEach((x, k) => { for (let i = 0; i < n; i++) x[i] *= 1 - p.depth * (0.5 + 0.5 * Math.sin(TAU * (i / this.fs * p.rate + this.ph + 0.5 * p.stereo * k))); });
      this.ph = (this.ph + n / this.fs * p.rate) % 1;
    }
  }
  class Echo extends Fx {
    setup() { this.L = Math.floor(this.fs * 1.05); this.b = [0, 1].map(() => new Float64Array(this.L)); this.w = 0; this.z = [0, 1].map(() => new Float64Array(2)); }
    process(L, R, n) {
      const p = this.p, d = Math.max(Math.floor(p.time * this.fs / 1000), n), c = butter(1, Math.min(p.tone, this.fs * 0.45), this.fs), wet = new Float64Array(n);
      [L, R].forEach((x, k) => {
        const b = this.b[k]; for (let i = 0; i < n; i++) wet[i] = b[(this.w - d + i + 2 * this.L) % this.L];
        run(c, wet, this.z[k], n); for (let i = 0; i < n; i++) { b[(this.w + i) % this.L] = x[i] + p.fb * wet[i]; x[i] += wet[i] * p.mix; }
      });
      this.w = (this.w + n) % this.L;
    }
  }
  class Verb extends Fx {
    setup() {
      const k = this.fs / 44100, mk = (ds, s) => ds.map(d => ({ b: new Float64Array(Math.floor(d * k) + s), w: 0, z: 0 }));
      this.c = [0, Math.floor(23 * k)].map(s => mk([1116, 1188, 1277, 1356, 1422, 1491, 1557, 1617], s)); this.a = [0, Math.floor(23 * k)].map(s => mk([556, 441, 341, 225], s));
    }
    process(L, R, n) {
      const p = this.p, fb = 0.7 + 0.28 * p.size, damp = 0.05 + 0.85 * p.damp * 0.6, w = p.width, o = [0, 0];
      for (let i = 0; i < n; i++) {
        const x = (L[i] + R[i]) * 0.015;
        for (let s = 0; s < 2; s++) {
          let acc = 0;
          for (const c of this.c[s]) { const y = c.b[c.w]; c.z = y * (1 - damp) + c.z * damp; if (Math.abs(c.z) < 1e-20) c.z = 0; c.b[c.w] = x + fb * c.z; if (++c.w === c.b.length) c.w = 0; acc += y; }
          for (const a of this.a[s]) { const y = a.b[a.w], v = acc + 0.5 * y; a.b[a.w] = v; if (++a.w === a.b.length) a.w = 0; acc = y - 0.5 * v; }
          o[s] = acc * 2.75;
        }
        const d = 1 - 0.3 * p.mix, u = 0.5 + 0.5 * w, v = 0.5 - 0.5 * w;
        L[i] = L[i] * d + (o[0] * u + o[1] * v) * p.mix; R[i] = R[i] * d + (o[1] * u + o[0] * v) * p.mix;
      }
    }
  }
  class Wide extends Fx { process(L, R, n) { const w = this.p.width; for (let i = 0; i < n; i++) { const m = (L[i] + R[i]) / 2, s = (L[i] - R[i]) / 2 * w; L[i] = m + s; R[i] = m - s; } } }
  const FX = { Comp, Drive, Crush, Mega, Phase, Flang, Chorus, Trem, Echo, Verb, Wide };

  class Rack {
    constructor(fs) { this.fx = Object.entries(FX).map(([k, C]) => { const f = new C(fs); f.key = k; return f; }); this.bypass = false; }
    set(st, bypass) { this.bypass = bypass; for (const f of this.fx) { const s = st[f.key]; if (!s) continue; if (s.on && !f.on) f.setup(); f.on = !!s.on; Object.assign(f.p, s.p); } }
    process(L, R, n) { if (!this.bypass) for (const f of this.fx) if (f.on) f.process(L, R, n); }
  }
  /* soft knee limiter: the last thing before the speakers */
  const limit = (x, n) => { for (let i = 0; i < n; i++) { const a = Math.abs(x[i]); if (a > 0.9) x[i] = Math.sign(x[i]) * (0.9 + 0.1 * Math.tanh((a - 0.9) / 0.1)); } };

  /* ---- playback: WSOLA for tempo, cubic resampler for pitch and screw ---- */
  class Deck {
    constructor(fs) { this.fs = fs; this.L = this.R = new Float32Array(0); this.len = 0; this.speed = { pitch: 0, tempo: 1, screw: 1 }; const N = 2048; this.win = Float32Array.from({ length: N }, (_, i) => 0.5 - 0.5 * Math.cos(TAU * i / N)); this.out = [new Float32Array(4096), new Float32Array(4096)]; this.last = [0, 0]; this.reset(0); this.playing = false; this.repeat = true; this.g = 0; this.ended = false; }
    load(L, R, repeat) { this.L = L; this.R = R; this.len = L.length; this.repeat = repeat; this.reset(0); }
    reset(pos) { this.pos = pos; this.tau = pos; this.prev = -1; this.tail = [new Float32Array(1024), new Float32Array(1024)]; this.q = [[], []]; this.s = [new Float32Array(0), new Float32Array(0)]; this.sp = 0; this.frac = 1; this.b = [new Float64Array(4), new Float64Array(4)]; this.nb = 0; this.dc = 256; this.ended = false; this.wsola = false; }
    at(x, i) { if (this.repeat && this.len) { i %= this.len; if (i < 0) i += this.len; } return i >= 0 && i < this.len ? x[i] : 0; }
    seconds() { const p = this.wsola ? this.tau : this.pos - (this.s[0].length - this.sp); return Math.max(this.repeat && this.len ? ((p % this.len) + this.len) % this.len : Math.min(p, this.len), 0) / this.fs; }
    seek(t) { const l = this.last; this.reset(clamp(t * this.fs, 0, Math.max(this.len - 64, 0)) | 0); this.last = l; }
    chop(t) { const l = this.last, p = this.seconds() - t; this.reset(Math.max(p, 0) * this.fs | 0); this.last = l; }
    frame(a) {                                              /* 1024 new samples at speed a, same pitch */
      const H = 1024, D = 384, A = [this.L, this.R]; let p = Math.round(this.tau);
      if (this.prev >= 0) {
        const nat = this.prev + H, lo = Math.round(this.tau) - D, mono = i => this.at(this.L, i) + this.at(this.R, i), T = this.tm || (this.tm = new Float32Array(H)), S = this.sm || (this.sm = new Float32Array(H + 2 * D + 1));
        for (let i = 0; i < H; i++) T[i] = mono(nat + i); for (let i = 0; i < S.length; i++) S[i] = mono(lo + i);
        const score = (k, st) => { let c = 0, e = 1e-9; for (let i = 0; i < H; i += st) { const s = S[k + i]; c += s * T[i]; e += s * s; } return c / Math.sqrt(e); };
        let best = -Infinity, bk = D; for (let k = 0; k <= 2 * D; k += 4) { const v = score(k, 4); if (v > best) { best = v; bk = k; } }
        best = -Infinity; let bb = bk; for (let k = Math.max(bk - 4, 0); k <= Math.min(bk + 4, 2 * D); k++) { const v = score(k, 1); if (v > best) { best = v; bb = k; } }
        p = lo + bb;
      }
      const o = [new Float32Array(H), new Float32Array(H)];
      for (let c = 0; c < 2; c++) for (let i = 0; i < H; i++) { o[c][i] = this.tail[c][i] + this.at(A[c], p + i) * this.win[i]; this.tail[c][i] = this.at(A[c], p + H + i) * this.win[H + i]; }
      this.prev = p; this.tau += H * a; return o;
    }
    more(a) {
      const want = Math.abs(a - 1) >= 1e-3, H = 1024; let o;
      if (want !== this.wsola) {
        if (want) { if (this.pos >= H) { this.prev = this.pos - H; for (let i = 0; i < H; i++) { this.tail[0][i] = this.at(this.L, this.pos + i) * this.win[H + i]; this.tail[1][i] = this.at(this.R, this.pos + i) * this.win[H + i]; } this.tau = this.pos - H + H * a; } else { this.prev = -1; this.tau = this.pos; } }
        else if (this.prev >= 0) { const p = this.prev; o = [this.L, this.R].map((x, c) => Float32Array.from({ length: H }, (_, i) => this.tail[c][i] + this.at(x, p + H + i) * this.win[i])); this.pos = p + 2 * H; this.prev = -1; }
        this.wsola = want; if (o) return o;
      }
      if (want) { if (!this.repeat && this.tau - 384 >= this.len) this.ended = true; return this.frame(a); }
      if (!this.repeat && this.pos >= this.len) this.ended = true;
      o = [new Float32Array(256), new Float32Array(256)]; for (let i = 0; i < 256; i++) { o[0][i] = this.at(this.L, this.pos + i); o[1][i] = this.at(this.R, this.pos + i); } this.pos += 256; return o;
    }
    render(L, R, n) {
      const { pitch, tempo, screw } = this.speed, P = 2 ** (pitch / 12), a = tempo / P, q = P * screw, out = [L, R];
      const raw = c => { if (this.sp >= this.s[0].length) { this.s = this.more(a); this.sp = 0; } return this.s[c][this.sp]; };
      const straight = Math.abs(q - 1) < 1e-6 && this.frac === 1;
      for (let i = 0; i < n; i++) {
        if (straight && !this.nb) { L[i] = raw(0); R[i] = raw(1); this.sp++; }
        else {                                                /* Catmull-Rom over four samples of the stretched stream */
          if (!this.nb) { for (let k = 0; k < 4; k++) { if (k) { const x = raw(0), y = raw(1); this.sp++; this.b[0][k] = x; this.b[1][k] = y; } else { this.b[0][0] = this.last[0]; this.b[1][0] = this.last[1]; } } this.nb = 1; this.frac = 0; }
          while (this.frac >= 1) { const x = raw(0), y = raw(1); this.sp++; for (let c = 0; c < 2; c++) { const b = this.b[c]; b[0] = b[1]; b[1] = b[2]; b[2] = b[3]; b[3] = c ? y : x; } this.frac -= 1; }
          const f = this.frac; for (let c = 0; c < 2; c++) { const [p0, p1, p2, p3] = this.b[c]; out[c][i] = p1 + 0.5 * f * (p2 - p0 + f * (2 * p0 - 5 * p1 + 4 * p2 - p3 + f * (3 * (p1 - p2) + p3 - p0))); }
          this.frac += q;
        }
        if (this.dc > 0) { const w = this.dc / 256; L[i] = L[i] * (1 - w) + this.last[0] * w; R[i] = R[i] * (1 - w) + this.last[1] * w; this.dc--; if (!this.dc) { this.last = [L[i], R[i]]; } }
        else { this.last[0] = L[i]; this.last[1] = R[i]; }
      }
    }
    pull(L, R, n) {                                          /* render with a short fade on play and pause */
      if (!this.playing && this.g <= 0) { L.fill(0); R.fill(0); return; }
      this.render(L, R, n);
      for (let i = 0; i < n; i++) { this.g = clamp(this.g + (this.playing ? 1 : -1) / 512, 0, 1); L[i] *= this.g; R[i] *= this.g; }
    }
  }

  /* ---- test signals, generated forever ---- */
  const GEN = {
    pink: () => { const b = [0.049922035, -0.095993537, 0.050612699, -0.004408786], a = [-2.494956002, 2.017265875, -0.522189400], z = [new Float64Array(3), new Float64Array(3)];
      return () => z.map(s => { const w = gauss(), y = b[0] * w + s[0]; s[0] = b[1] * w - a[0] * y + s[1]; s[1] = b[2] * w - a[1] * y + s[2]; s[2] = b[3] * w - a[2] * y; return y * 1.4; }); },
    white: () => () => [gauss() * 0.15, gauss() * 0.15],
    brown: () => { const s = [0, 0]; return () => s.map((v, k) => (s[k] = v * 0.998 + gauss()) * 0.02); },
    sweep: fs => { let p = 0; const T = 12, f0 = 20, r = Math.min(20000, fs * 0.45) / f0, k = TAU * f0 * T / Math.log(r); return () => { const t = p++ / fs % T, y = 0.3 * Math.sin(k * (r ** (t / T) - 1)); return [y, y]; }; },
    binaural: (fs, o) => { let a = 0, b = 0, g = 0; return () => { a = (a + (o.carrier - o.beat / 2) / fs) % 1; b = (b + (o.carrier + o.beat / 2) / fs) % 1; g = Math.min(1, g + 0.5 / fs); return [0.3 * g * Math.sin(TAU * a), 0.3 * g * Math.sin(TAU * b)]; }; },
  };
  function gauss() { let u = 0; while (!u) u = Math.random(); return Math.sqrt(-2 * Math.log(u)) * Math.cos(TAU * Math.random()); }

  return { biquad, butter, magnitude, responseDb, Equalizer, Rack, FX, Deck, GEN, limit, clamp };
})();

if (typeof registerProcessor === 'function') {
  registerProcessor('daneq', class extends AudioWorkletProcessor {
    constructor() {
      super();
      this.eq = new DanDSP.Equalizer(); this.rack = new DanDSP.Rack(sampleRate); this.deck = new DanDSP.Deck(sampleRate);
      this.mode = 'deck'; this.gen = null; this.vol = 1; this.v = 0; this.rec = null; this.clip = 0; this.busy = 0; this.n = 0; this.told = false;
      this.L = new Float64Array(128); this.R = new Float64Array(128);
      this.port.onmessage = e => this.on(e.data);
    }
    on(m) {
      const d = this.deck;
      switch (m.t) {
        case 'eq': this.eq.set(m.rows, m.pre, m.bypass); break;
        case 'fx': this.rack.set(m.st, m.bypass); break;
        case 'speed': d.speed = m.v; break;
        case 'load': d.load(m.L, m.R, m.repeat); this.mode = 'deck'; this.told = false; break;
        case 'gen': this.gen = DanDSP.GEN[m.name](sampleRate, m.o || {}); this.mode = 'gen'; break;
        case 'live': this.mode = 'live'; break;
        case 'play': if (m.on && d.ended) d.seek(0); d.playing = m.on; this.told = false; break;
        case 'seek': d.seek(m.s); this.told = false; break;
        case 'chop': d.chop(m.s); break;
        case 'repeat': d.repeat = m.on; break;
        case 'vol': this.vol = m.v; break;
        case 'rec': if (m.on) this.rec = { L: [], R: [], n: 0 }; else if (this.rec) { this.flush(true); this.rec = null; } break;
      }
    }
    flush(end) { const r = this.rec; this.port.postMessage({ t: 'rec', L: r.L, R: r.R, end }); r.L = []; r.R = []; r.n = 0; }
    process(inputs, outputs) {
      const t0 = Date.now(), [ol, or = ol] = outputs[0], n = ol.length, L = this.L, R = this.R, d = this.deck;
      if (this.mode === 'live') { const i = inputs[0]; if (i && i[0]) { L.set(i[0]); R.set(i[1] || i[0]); } else { L.fill(0); R.fill(0); } }
      else if (this.mode === 'gen') { for (let i = 0; i < n; i++) { d.g = DanDSP.clamp(d.g + (d.playing ? 1 : -1) / 512, 0, 1); if (d.g > 0) { const s = this.gen(); L[i] = s[0] * d.g; R[i] = s[1] * d.g; } else L[i] = R[i] = 0; } }
      else d.pull(L, R, n);
      this.eq.process(L, R, n); this.rack.process(L, R, n);
      let pk = 0; for (let i = 0; i < n; i++) { if (!(Math.abs(L[i]) < 1e6)) L[i] = 0; if (!(Math.abs(R[i]) < 1e6)) R[i] = 0; pk = Math.max(pk, Math.abs(L[i]), Math.abs(R[i])); }
      if (pk > 1) this.clip = currentTime + 1.5;
      DanDSP.limit(L, n); DanDSP.limit(R, n);
      if (this.rec) { this.rec.L.push(Float32Array.from(L)); this.rec.R.push(Float32Array.from(R)); if ((this.rec.n += n) >= 48000) this.flush(false); }
      for (let i = 0; i < n; i++) { this.v += (this.vol - this.v) * 0.002; ol[i] = L[i] * this.v; or[i] = R[i] * this.v; }
      if (this.mode === 'deck' && d.ended && d.playing && !this.told) { this.told = true; d.playing = false; this.port.postMessage({ t: 'ended' }); }
      this.busy += Date.now() - t0; this.n += n;
      if (this.n >= sampleRate / 20) { this.port.postMessage({ t: 'tick', pos: d.seconds(), clip: currentTime < this.clip, gr: this.rack.fx[0].on ? this.rack.fx[0].gr : 0, busy: this.busy / (this.n / sampleRate * 1000) }); this.busy = 0; this.n = 0; }
      return true;
    }
  });
}
if (typeof module !== 'undefined') module.exports = DanDSP;
