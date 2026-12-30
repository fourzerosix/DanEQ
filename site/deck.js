/* The web deck: the page around dsp.js (sound) and views.js (pictures). Everything it knows about bands, presets, effects,
   themes and tunes comes from data.js, which the build writes out of the Python package. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id), D = DanDSP, clamp = D.clamp, deck = $('deck');
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; };
  const store = { get(k, d) { try { return JSON.parse(localStorage.getItem('daneq.' + k)) ?? d; } catch { return d; } }, set(k, v) { try { localStorage.setItem('daneq.' + k, JSON.stringify(v)); } catch {} } };
  const still = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const hz = f => f >= 1000 ? +(f / 1000).toPrecision(3) + 'k' : String(+f.toPrecision(3)), signed = (v, n = 1) => (v > 0 ? '+' : '') + (+v.toFixed(n)), clock = s => { s = Math.max(s | 0, 0); return `${s / 60 | 0}:${String(s % 60).padStart(2, '0')}`; };
  const KIND = { peak: 'Bell', lowshelf: 'Low shelf', highshelf: 'High shelf' }, LIM = DANEQ.limits;
  let sayT = 0;
  const say = (t, ms = 5000) => { $('say').textContent = t; clearTimeout(sayT); if (ms) sayT = setTimeout(() => { $('say').textContent = ''; }, ms); };

  /* ---- state ---- */
  const shape = n => { const l = DANEQ.layouts[n]; return l.freqs.map((f, i) => { const kind = i ? i === n - 1 ? 'highshelf' : 'peak' : 'lowshelf'; return { f, g: 0, q: kind === 'peak' ? l.q : LIM.shelfQ, kind }; }); };
  const S = { bands: shape(10), pre: 0, bypass: false, preset: 'Flat', rack: false, fx: {}, speed: { pitch: 0, tempo: 100, screw: 1 }, view: 'skyline', style: 'braille', theme: 'emerald', sel: 4, fsel: 'Verb' };
  for (const f of DANEQ.fx) S.fx[f.key] = { on: false, p: Object.fromEntries(f.params.map(p => [p[0], p[4]])) };
  const flat = b => { const d = shape(S.bands.length)[S.bands.indexOf(b)]; return d.f === b.f && d.q === b.q && d.kind === b.kind; };

  /* ---- sound ---- */
  let ac, node, gain, anL, anR, live = null, booting = null, playing = false, cur = null, pos = 0, len = 0, stats = { busy: 0, gr: 0, clip: false }, recording = null;
  const post = m => node && node.port.postMessage(m);
  function boot() {
    return booting ||= (async () => {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC || !window.AudioWorkletNode) throw new Error('This browser is too old for the deck. Any current Chrome, Firefox, Safari or Edge will do.');
      ac = new AC({ latencyHint: 'playback' }); ac.resume();
      await ac.audioWorklet.addModule('dsp.js');
      node = new AudioWorkletNode(ac, 'daneq', { numberOfInputs: 1, numberOfOutputs: 1, outputChannelCount: [2] });
      node.port.onmessage = e => heard(e.data);
      const sp = ac.createChannelSplitter(2); [anL, anR] = [0, 1].map(i => { const a = ac.createAnalyser(); a.fftSize = 8192; sp.connect(a, i); return a; });
      gain = ac.createGain(); gain.gain.value = volume(); node.connect(sp); node.connect(gain).connect(ac.destination);
      analyzer = new DanViews.Analyzer(ac.sampleRate); sendAll();
    })().catch(e => { booting = null; say(e.message, 0); throw e; });
  }
  const rate = () => ac ? ac.sampleRate : 48000, volume = () => ($('vol').value / 100) ** 2;
  const rows = () => S.bands.map(b => D.biquad(b.kind, b.f, b.g, b.q, rate()));
  const sendEq = () => post({ t: 'eq', rows: rows(), pre: 10 ** (S.pre / 20), bypass: S.bypass }), sendFx = () => post({ t: 'fx', st: S.fx, bypass: S.rack });
  const sendSpeed = () => post({ t: 'speed', v: { pitch: S.speed.pitch, tempo: S.speed.tempo / 100, screw: S.speed.screw } });
  const sendAll = () => { sendEq(); sendFx(); sendSpeed(); };
  function heard(m) {
    if (m.t === 'tick') { pos = m.pos; stats = m; if (cur && cur.gen) pos += 0; }
    else if (m.t === 'ended') { if (!step(1, true)) setPlaying(false); }
    else if (m.t === 'rec' && recording) { recording.L.push(...m.L); recording.R.push(...m.R); recording.n += m.L.length * 128; if (m.end) saveRec(); }
  }

  /* ---- the shelf ---- */
  const groups = DANEQ.shelf.map(g => ({ ...g })), mine = { name: 'Your files', note: 'They stay on your computer', items: [] };
  const flatList = () => [...(mine.items.length ? [mine] : []), ...groups].flatMap(g => g.items), cache = new Map();
  let repeat = store.get('repeat', false), shuffle = store.get('shuffle', false), wanted = 0;
  function drawShelf() {
    const open = new Set([...$('list').querySelectorAll('details[open]')].map(d => d.dataset.name)), first = !$('list').children.length;
    $('list').replaceChildren(...[...(mine.items.length ? [mine] : []), ...groups].map((g, gi) => {
      const d = el('details'), s = el('summary', '', g.name); d.dataset.name = g.name; d.open = first ? gi < 2 : open.has(g.name) || g === mine; s.append(el('small', '', g.note)); d.append(s);
      const ul = el('ul'); for (const it of g.items) {
        const li = el('li'), b = el('button'); b.type = 'button'; b.append(el('b', '', it.title)); if (it.by) b.append(el('span', '', it.by)); if (it === cur) b.setAttribute('aria-current', 'true'); b.onclick = () => put(it, true); li.append(b);
        if (it.page) { const a = el('a', '', 'Source'); a.href = it.page; a.setAttribute('aria-label', `Source of ${it.title}`); li.append(a); } ul.append(li);
      } d.append(ul); return d;
    }));
  }
  async function decode(it) {
    if (cache.has(it)) return cache.get(it);
    const raw = it.file ? await it.file.arrayBuffer() : await (async () => {
      const r = await fetch(it.src); if (!r.ok) throw new Error('missing'); const total = +r.headers.get('content-length') || 0; if (!r.body || !total) return r.arrayBuffer();
      const rd = r.body.getReader(), parts = []; let n = 0; for (;;) { const { done, value } = await rd.read(); if (done) break; parts.push(value); n += value.length; if (cur === it) say(`Loading ${it.title}, ${Math.min(n / total * 100, 100) | 0}%`, 0); }
      const out = new Uint8Array(n); let o = 0; for (const p of parts) { out.set(p, o); o += p.length; } return out.buffer; })();
    const b = await ac.decodeAudioData(raw), L = b.getChannelData(0).slice(), R = (b.numberOfChannels > 1 ? b.getChannelData(1) : L).slice();
    const n = 900, peaks = new Float32Array(n), k = L.length / n; let top = 1e-6; for (let i = 0; i < n; i++) { let v = 0; for (let j = i * k | 0, e = (i + 1) * k | 0; j < e; j += 7) v = Math.max(v, Math.abs(L[j]), Math.abs(R[j])); peaks[i] = v; top = Math.max(top, v); } for (let i = 0; i < n; i++) peaks[i] /= top;
    const got = { L, R, peaks, len: b.duration }; if (cache.size > 5) cache.delete(cache.keys().next().value); cache.set(it, got); return got;
  }
  async function put(it, play) {
    const ticket = ++wanted; cur = it; peaks = null; len = pos = 0; if (live) dropTab(); title(it); drawShelf(); $('big').hidden = true;
    try {
      await boot(); if (ac.state === 'suspended') await ac.resume();
      if (it.gen) { post({ t: 'gen', name: it.gen, o: it.o }); if (ticket === wanted) say(it.gen === 'binaural' ? 'Use headphones. The beat only exists between your ears.' : ''); }
      else { post({ t: 'play', on: false }); say(`Loading ${it.title}`, 0); const d = await decode(it); if (ticket !== wanted) return; post({ t: 'load', L: d.L, R: d.R, repeat }); peaks = d.peaks; len = d.len; say(''); }
      setPlaying(play); drawWave();
    } catch (e) { if (ticket !== wanted) return; setPlaying(false); if (booting) say(it.file ? `${it.title} is not a format this browser can play.` : `${it.title} did not load. Try another one, or check your connection.`, 9000); }
  }
  const title = it => { $('title').textContent = it.title; $('by').textContent = it.by || ''; if ('mediaSession' in navigator) navigator.mediaSession.metadata = new MediaMetadata({ title: it.title, artist: it.by || 'DanEQ', artwork: [{ src: 'assets/images/daneq-icon.png' }] }); };
  function setPlaying(on) { playing = on; post({ t: 'play', on }); $('play').classList.toggle('on', on); $('play').setAttribute('aria-label', on ? 'Pause' : 'Play'); if (on) $('big').hidden = true; if ('mediaSession' in navigator) navigator.mediaSession.playbackState = on ? 'playing' : 'paused'; }
  async function toggle() { if (!cur && !live) return put(groups[0].items[0], true); await boot(); if (ac.state === 'suspended') await ac.resume(); setPlaying(!playing); }
  function step(dir, auto) { const l = flatList(), i = l.indexOf(cur), g = [mine, ...groups].find(q => q.items.includes(cur)); if (!l.length) return false; if (shuffle && g) { const o = g.items.filter(q => q !== cur); if (o.length) { put(o[Math.random() * o.length | 0], true); return true; } } if (auto && g && g.items[g.items.length - 1] === cur) { put(g.items[0], true); return true; } put(l[(i + dir + l.length) % l.length], true); return true; }
  const prev = () => { if (pos > 3 && cur && !cur.gen) seek(0); else step(-1); }, seek = s => { if (!len) return; pos = clamp(s, 0, len); post({ t: 'seek', s: pos }); drawWave(); };
  const chop = () => { if (!cur || cur.gen || live) { say('Chop needs a tune from the shelf'); return; } post({ t: 'chop', s: cur.bpm ? 60 / cur.bpm : .5 }); $('chop').classList.remove('hit'); void $('chop').offsetWidth; $('chop').classList.add('hit'); };
  function addFiles(fs) { const ok = [...fs].filter(f => /^(audio|video)\//.test(f.type) || /\.(mp3|flac|wav|ogg|oga|opus|m4a|aac|aiff?|mp4|webm)$/i.test(f.name)); if (!ok.length) { say('Those do not look like audio files.'); return; } const its = ok.map(file => ({ title: file.name.replace(/\.[^.]+$/, ''), by: '', file })); mine.items.push(...its); put(its[0], true); }

  /* another browser tab, like the terminal version does with the whole machine */
  async function takeTab() {
    let st; try { st = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: { suppressLocalAudioPlayback: true, echoCancellation: false, noiseSuppression: false, autoGainControl: false }, preferCurrentTab: false, selfBrowserSurface: 'exclude', systemAudio: 'include' }); } catch { say('No tab was shared.'); return; }
    if (!st.getAudioTracks().length) { st.getTracks().forEach(t => t.stop()); say('That share came without sound. Pick a tab and switch on its audio.', 9000); return; }
    await boot(); wanted++; if (live) dropTab(); const src = ac.createMediaStreamSource(new MediaStream(st.getAudioTracks())); src.connect(node); live = { st, src }; cur = null; peaks = null; len = 0; st.getAudioTracks()[0].onended = () => { if (live && live.st === st) { dropTab(); title({ title: 'Nothing on yet' }); setPlaying(false); } };
    post({ t: 'live' }); title({ title: 'Another tab', by: 'Live, through the EQ and effects' }); drawShelf(); setPlaying(true); drawWave(); $('tab').textContent = 'Stop listening to the tab';
  }
  function dropTab() { if (!live) return; live.src.disconnect(); live.st.getTracks().forEach(t => t.stop()); live = null; $('tab').textContent = 'Equalize a browser tab'; }

  /* ---- recording: what you hear, before the volume knob, as a WAV ---- */
  async function record() {
    if (recording) { post({ t: 'rec', on: false }); return; }
    await boot(); recording = { L: [], R: [], n: 0 }; post({ t: 'rec', on: true }); $('rec').setAttribute('aria-pressed', 'true'); say('Recording. Press Record again to save it.');
  }
  function saveRec() {
    const r = recording; recording = null; $('rec').setAttribute('aria-pressed', 'false'); $('rec').textContent = 'Record'; const n = r.L.length * 128, v = new DataView(new ArrayBuffer(44 + n * 4)), str = (o, s) => [...s].forEach((c, i) => v.setUint8(o + i, c.charCodeAt(0)));
    str(0, 'RIFF'); v.setUint32(4, 36 + n * 4, true); str(8, 'WAVEfmt '); v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 2, true); v.setUint32(24, rate(), true); v.setUint32(28, rate() * 4, true); v.setUint16(32, 4, true); v.setUint16(34, 16, true); str(36, 'data'); v.setUint32(40, n * 4, true);
    let o = 44; r.L.forEach((c, k) => { for (let i = 0; i < 128; i++, o += 4) { v.setInt16(o, clamp(c[i], -1, 1) * 32767, true); v.setInt16(o + 2, clamp(r.R[k][i], -1, 1) * 32767, true); } });
    download(new Blob([v.buffer], { type: 'audio/wav' }), 'daneq-recording.wav'); say(`Saved ${clock(n / rate())} as daneq-recording.wav`);
  }
  const download = (blob, name) => { const a = el('a'); a.href = URL.createObjectURL(blob); a.download = name; document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 5000); };

  /* ---- controls ---- */
  const keep = () => store.set('state', pack());
  let keepT = 0; const touch = () => { clearTimeout(keepT); keepT = setTimeout(keep, 400); };
  const range = (kind, lo, hi) => kind === 'log' ? { to: v => Math.log(v / lo) / Math.log(hi / lo), from: n => lo * (hi / lo) ** n } : { to: v => (v - lo) / (hi - lo), from: n => { const v = lo + n * (hi - lo); return kind === 'int' ? Math.round(v) : v; } };
  function slide(e, o) {                                         /* shared by knobs, faders and the cup: drag, keys, wheel, double click */
    const nudge = d => o.set(o.r.from(clamp(o.r.to(o.get()) + d, 0, 1)));
    e.addEventListener('pointerdown', ev => { if (ev.button) return; e.setPointerCapture(ev.pointerId); e.focus({ preventScroll: true }); let y = ev.clientY, n = o.r.to(o.get()); if (o.start) o.start(ev); const mv = m => { if (o.move) { o.move(m); return; } n = clamp(n + (y - m.clientY) * (o.flip || 1) / (m.shiftKey ? 900 : o.px || 190), 0, 1); y = m.clientY; o.set(o.r.from(n)); }, up = () => { e.removeEventListener('pointermove', mv); e.removeEventListener('pointerup', up); e.removeEventListener('pointercancel', up); }; e.addEventListener('pointermove', mv); e.addEventListener('pointerup', up); e.addEventListener('pointercancel', up); ev.preventDefault(); });
    e.addEventListener('dblclick', () => o.set(o.def));
    e.addEventListener('wheel', ev => { if (document.activeElement !== e) return; ev.preventDefault(); nudge(-Math.sign(ev.deltaY) * (o.step || .02)); }, { passive: false });
    e.addEventListener('keydown', ev => { const s = o.step || .02, k = { ArrowUp: s, ArrowRight: s, ArrowDown: -s, ArrowLeft: -s, PageUp: s * 5, PageDown: -s * 5 }[ev.key]; if (k && !ev.altKey && !ev.ctrlKey && !ev.metaKey && (!o.vertical || !/Left|Right/.test(ev.key))) { ev.preventDefault(); ev.stopPropagation(); nudge(k); } else if (ev.key === 'Home' || ev.key === 'End') { ev.preventDefault(); ev.stopPropagation(); o.set(o.r.from(ev.key === 'End' ? 1 : 0)); } else if (ev.key === '0' || ev.key === 'Delete') { ev.preventDefault(); ev.stopPropagation(); o.set(o.def); } });
  }
  const arc = (a, b) => { const p = t => [32 + 25 * Math.cos(t), 32 + 25 * Math.sin(t)].map(v => v.toFixed(2)), A = (135 + 270 * a) * Math.PI / 180, B = (135 + 270 * b) * Math.PI / 180; return `M${p(A)}A25 25 0 ${B - A > Math.PI ? 1 : 0} 1 ${p(B)}`; };
  function knob([key, label, lo, hi, def, unit, kind], get, set, fmt) {
    const r = range(kind, lo, hi), box = el('div', 'knob'), dial = el('div', 'dial'); dial.tabIndex = 0; dial.setAttribute('role', 'slider'); dial.setAttribute('aria-label', label); dial.setAttribute('aria-valuemin', lo); dial.setAttribute('aria-valuemax', hi);
    dial.innerHTML = '<svg viewBox="0 0 64 64" aria-hidden="true"><path class="tr"/><path class="va"/><circle cx="32" cy="32" r="18"/><line x1="32" y1="32" x2="32" y2="17"/></svg>'; const [tr, va] = dial.querySelectorAll('path'), ln = dial.querySelector('line'), val = el('output'); tr.setAttribute('d', arc(0, .9999));
    const show = v => kind === 'int' ? `${v}${unit}` : `${Math.abs(v) >= 100 ? v.toFixed(0) : Math.abs(v) >= 10 ? v.toFixed(1) : v.toFixed(2)}${unit && ' '}${unit}`, mid = lo < 0 && hi > 0 && kind !== 'log' ? r.to(0) : 0;
    const paint = () => { const v = get(), n = clamp(r.to(v), 0, 1); va.setAttribute('d', Math.abs(n - mid) < .002 ? '' : arc(Math.min(n, mid), Math.max(n, mid))); ln.setAttribute('transform', `rotate(${-135 + 270 * n} 32 32)`); val.textContent = (fmt || show)(v); dial.setAttribute('aria-valuenow', +v.toFixed(3)); dial.setAttribute('aria-valuetext', val.textContent); };
    slide(dial, { r, get, def, step: kind === 'int' ? 1 / (hi - lo) * (key === 'stages' ? 2 : 1) : .02, set: v => { set(v); paint(); touch(); } }); box.append(dial, el('span', '', label), val); paint(); box.paint = paint; return box;
  }

  /* ---- equalizer ---- */
  let faderEls = [], bandKnobs = [], peaks = null, spectrum = null, analyzer = null;
  function eqChanged(custom = true) { if (custom) { S.preset = ''; $('preset').value = ''; } sendEq(); faderEls.forEach(f => f.paint()); bandKnobs.forEach(k => k.paint && k.paint()); $('bypass').setAttribute('aria-pressed', !S.bypass); $('bypass').textContent = S.bypass ? 'EQ off' : 'EQ on'; drawCurve(); touch(); }
  function fader(label, get, set, lo, hi, pick) {
    const f = el('div', 'fader'), tr = el('div', 'track'), cap = el('i'), fill = el('u'), val = el('output'), lab = el('span', '', label), r = range('lin', lo, hi); tr.tabIndex = 0; tr.setAttribute('role', 'slider'); tr.setAttribute('aria-orientation', 'vertical'); tr.setAttribute('aria-valuemin', lo); tr.setAttribute('aria-valuemax', hi); tr.append(fill, cap);
    const snap = v => clamp(Math.round(v * 2) / 2, lo, hi), at = ev => { const b = tr.getBoundingClientRect(); set(snap(r.from(clamp(1 - (ev.clientY - b.top - 9) / (b.height - 18), 0, 1)))); };
    slide(tr, { r, get, def: 0, step: .5 / (hi - lo), vertical: true, start: ev => { pick(); if (ev.target !== cap) at(ev); }, move: at, set: v => set(snap(v)) }); tr.addEventListener('focus', pick);
    f.paint = () => { const v = get(), n = r.to(v), z = r.to(0); tr.style.setProperty('--n', n); fill.style.bottom = `calc(9px + (100% - 18px) * ${Math.min(n, z)})`; fill.style.height = `calc((100% - 18px) * ${Math.abs(n - z)})`; fill.className = v < 0 ? 'cut' : ''; val.textContent = v ? signed(v) : '0'; const l = f.name ? f.name() : label; lab.textContent = l; tr.setAttribute('aria-label', f.long ? f.long() : label); tr.setAttribute('aria-valuenow', v); tr.setAttribute('aria-valuetext', `${signed(v)} dB`); f.classList.toggle('sel', f.on ? f.on() : false); };
    f.append(val, tr, lab); return f;
  }
  const select = i => { if (S.sel === i) return; S.sel = i; buildBand(); faderEls.forEach(f => f.paint()); drawCurve(); };
  function buildFaders() {
    const pre = fader('Pre', () => S.pre, v => { S.pre = v; eqChanged(false); }, -24, 12, () => {}); pre.classList.add('pre'); pre.long = () => 'Preamp';
    faderEls = [pre, ...S.bands.map((b, i) => { const f = fader('', () => b.g, v => { b.g = v; eqChanged(); }, ...LIM.gain, () => select(i)); f.name = () => hz(b.f); f.long = () => `Band ${i + 1}, ${hz(b.f)} hertz`; f.on = () => S.sel === i; return f; })];
    $('faders').replaceChildren(...faderEls); faderEls.forEach(f => f.paint()); for (const b of $('bands').children) b.setAttribute('aria-pressed', +b.textContent === S.bands.length);
  }
  function buildBand() {
    const b = S.bands[S.sel], kind = el('select'); kind.setAttribute('aria-label', 'Band type'); for (const [k, t] of Object.entries(KIND)) kind.append(new Option(t, k, false, k === b.kind)); kind.paint = () => { kind.value = b.kind; };
    kind.onchange = () => { if ((kind.value === 'peak') !== (b.kind === 'peak')) b.q = kind.value === 'peak' ? DANEQ.layouts[S.bands.length].q : LIM.shelfQ; b.kind = kind.value; eqChanged(); };
    const back = el('button', '', 'Standard spot'); back.type = 'button'; back.title = 'Put this band back on its usual frequency and width'; back.onclick = () => { Object.assign(b, shape(S.bands.length)[S.sel], { g: b.g }); eqChanged(); };
    bandKnobs = [knob(['f', 'Frequency', ...LIM.freq, shape(S.bands.length)[S.sel].f, 'Hz', 'log'], () => b.f, v => { b.f = v; eqChanged(); }, v => `${hz(v)} Hz`), knob(['q', 'Q (width)', ...LIM.q, shape(S.bands.length)[S.sel].q, '', 'log'], () => b.q, v => { b.q = v; eqChanged(); }, v => v.toFixed(2)), kind];
    $('bandbox').replaceChildren(el('h3', '', `Band ${S.sel + 1}`), ...bandKnobs, back);
  }
  const presetGains = (name, fs) => { const x = DANEQ.refFreqs.map(Math.log2), y = DANEQ.presets[name]; return fs.map(f => { const u = clamp(Math.log2(f), x[0], x[x.length - 1]); let i = 0; while (i < x.length - 2 && u > x[i + 1]) i++; return Math.round((y[i] + (y[i + 1] - y[i]) * (u - x[i]) / (x[i + 1] - x[i])) * 2) / 2; }); };
  function setPreset(name) { S.bands = shape(S.bands.length); presetGains(name, S.bands.map(b => b.f)).forEach((g, i) => { S.bands[i].g = g; }); S.preset = name; $('preset').value = name; buildFaders(); buildBand(); eqChanged(false); }
  function setBands(n) { const old = S.bands, name = S.preset; S.bands = shape(n); S.sel = Math.min(S.sel, n - 1); if (name) setPreset(name); else { S.bands.forEach(b => { b.g = Math.round(clamp(D.responseDb(old.map(o => D.biquad(o.kind, o.f, o.g, o.q, rate())), b.f, rate()), ...LIM.gain) * 2) / 2; }); buildFaders(); buildBand(); eqChanged(); } }
  function headroom() { let top = 0; const r = rows(), fs = S.bands.map(b => b.f); for (let i = 0; i < 512; i++) fs.push(20 * 1000 ** (i / 511)); for (const f of fs) top = Math.max(top, D.responseDb(r, Math.min(f, rate() * .45), rate())); S.pre = clamp(-Math.ceil(top * 2) / 2 || 0, -24, 12); eqChanged(false); say(`Preamp set to ${signed(S.pre)} dB, so the boosts cannot clip`); }

  /* the curve: x is frequency, y is gain, every band has a dot to grab */
  const cc = $('curve'), cg = cc.getContext('2d'), CF = [20, 20000], CR = 15, box = { w: 0, h: 0, l: 30, b: 20 };
  const fx2x = f => box.l + Math.log(f / CF[0]) / Math.log(CF[1] / CF[0]) * (box.w - box.l), x2f = x => CF[0] * (CF[1] / CF[0]) ** clamp((x - box.l) / (box.w - box.l), 0, 1), db2y = d => (CR - clamp(d, -CR, CR)) / (2 * CR) * (box.h - box.b), y2db = y => CR - y / (box.h - box.b) * 2 * CR;
  const fit = (c, g) => { const p = Math.min(devicePixelRatio || 1, 2), w = c.clientWidth, h = c.clientHeight; if (c.width !== Math.round(w * p) || c.height !== Math.round(h * p)) { c.width = Math.round(w * p); c.height = Math.round(h * p); } g.setTransform(p, 0, 0, p, 0, 0); return [w, h]; };
  function drawCurve() {
    [box.w, box.h] = fit(cc, cg); const { w, h, l, b } = box, H = h - b, g = cg; if (w < 40) return; g.clearRect(0, 0, w, h); g.font = '500 11px Archivo, sans-serif'; g.textAlign = 'right'; g.lineWidth = 1;
    for (const d of [12, 6, 0, -6, -12]) { g.strokeStyle = d ? P.grid : P.line; g.beginPath(); g.moveTo(l, db2y(d) + .5 | 0); g.lineTo(w, db2y(d) + .5 | 0); g.stroke(); g.fillStyle = P.muted; g.fillText(signed(d, 0) || '0', l - 6, db2y(d) + 4); }
    g.textAlign = 'center'; for (const f of [50, 100, 200, 500, 1000, 2000, 5000, 10000]) { const x = fx2x(f); g.strokeStyle = P.grid; g.beginPath(); g.moveTo(x, 0); g.lineTo(x, H); g.stroke(); g.fillStyle = P.muted; g.fillText(hz(f), x, h - 5); }
    if (spectrum) { g.fillStyle = P.ghost; g.beginPath(); g.moveTo(l, H); const n = spectrum.length; for (let i = 0; i < n; i++) g.lineTo(fx2x(30 * 600 ** (i / (n - 1))), H - spectrum[i] * H * .92); g.lineTo(w, H); g.fill(); }
    const r = rows(), z = db2y(0), pts = []; for (let x = l; x <= w; x += 1.5) pts.push([x, db2y(S.bypass ? 0 : D.responseDb(r, Math.min(x2f(x), rate() * .49), rate()) + S.pre)]);
    g.fillStyle = P.fill; g.beginPath(); g.moveTo(l, z); for (const p of pts) g.lineTo(...p); g.lineTo(w, z); g.fill(); g.strokeStyle = S.bypass ? P.muted : P.curve; g.lineWidth = 2.5; g.lineJoin = 'round'; g.beginPath(); pts.forEach((p, i) => i ? g.lineTo(...p) : g.moveTo(...p)); g.stroke();
    S.bands.forEach((q, i) => { const x = fx2x(q.f), y = db2y(q.g), on = i === S.sel; if (on) { g.strokeStyle = P.accent; g.globalAlpha = .35; g.lineWidth = 1; g.beginPath(); g.moveTo(x, 0); g.lineTo(x, H); g.stroke(); g.globalAlpha = 1; } g.fillStyle = on ? P.accent : P.face; g.strokeStyle = on ? P.accent : P.curve; g.lineWidth = 2; g.beginPath(); g.arc(x, y, on ? 10 : 8, 0, 7); g.fill(); g.stroke(); g.fillStyle = on ? P.bg : P.text; g.font = '700 10px Archivo, sans-serif'; g.fillText(i + 1, x, y + 3.5); });
  }
  const spot = ev => { const b = cc.getBoundingClientRect(); return [ev.clientX - b.left, ev.clientY - b.top]; };
  cc.addEventListener('pointerdown', ev => {
    const [x, y] = spot(ev); let i = -1, d = 26; S.bands.forEach((b, k) => { const e = Math.hypot(fx2x(b.f) - x, db2y(b.g) - y) - (k === S.sel ? 4 : 0); if (e < d) { d = e; i = k; } }); if (i < 0) return; select(i); cc.setPointerCapture(ev.pointerId); const b = S.bands[i], ox = fx2x(b.f) - x, oy = db2y(b.g) - y;
    const mv = m => { const [mx, my] = spot(m); b.f = clamp(x2f(mx + ox), ...LIM.freq); b.g = clamp(Math.round(y2db(my + oy) * 2) / 2, ...LIM.gain); eqChanged(); }, up = () => { cc.removeEventListener('pointermove', mv); cc.removeEventListener('pointerup', up); cc.removeEventListener('pointercancel', up); }; cc.addEventListener('pointermove', mv); cc.addEventListener('pointerup', up); cc.addEventListener('pointercancel', up); deck.focus({ preventScroll: true }); ev.preventDefault();
  });
  cc.addEventListener('wheel', ev => { const [x, y] = spot(ev), b = S.bands[S.sel]; if (Math.hypot(fx2x(b.f) - x, db2y(b.g) - y) > 60) return; ev.preventDefault(); b.q = clamp(b.q * 1.1 ** -Math.sign(ev.deltaY), ...LIM.q); eqChanged(); }, { passive: false });
  cc.addEventListener('dblclick', ev => { const [x, y] = spot(ev), b = S.bands[S.sel]; if (Math.hypot(fx2x(b.f) - x, db2y(b.g) - y) < 26) { b.g = 0; eqChanged(); } });

  /* ---- effects ---- */
  const fxOf = k => DANEQ.fx.find(f => f.key === k);
  function buildFx() {
    $('pedals').replaceChildren(...DANEQ.fx.map(f => { const p = el('div', 'pedal'), n = el('button', '', f.name.replace('Stereo ', '')), sw = el('button', 'sw'); n.type = sw.type = 'button'; n.setAttribute('aria-pressed', S.fsel === f.key); n.onclick = () => { S.fsel = f.key; buildFx(); }; sw.setAttribute('role', 'switch'); sw.setAttribute('aria-checked', S.fx[f.key].on); sw.setAttribute('aria-label', `${f.name} on or off`); sw.onclick = () => fxOn(f.key, !S.fx[f.key].on, true); p.classList.toggle('on', S.fx[f.key].on); p.classList.toggle('sel', S.fsel === f.key); p.append(sw, n); return p; }));
    const f = fxOf(S.fsel), st = S.fx[f.key]; $('fxdesc').textContent = `${f.name}. ${f.desc}.`; $('rack').setAttribute('aria-pressed', !S.rack); $('rack').textContent = S.rack ? 'Rack off' : 'Rack on';
    $('fxknobs').replaceChildren(...f.params.map(p => knob(p, () => st.p[p[0]], v => { st.p[p[0]] = v; if (!st.on) fxOn(f.key, true); sendFx(); })));
  }
  function fxOn(k, on, pick) { S.fx[k].on = on; if (pick) S.fsel = k; const kn = document.activeElement; if (pick) buildFx(); else for (const [i, f] of DANEQ.fx.entries()) { const p = $('pedals').children[i]; p.classList.toggle('on', S.fx[f.key].on); p.firstChild.setAttribute('aria-checked', S.fx[f.key].on); } if (pick && kn && kn.classList.contains('sw')) $('pedals').children[DANEQ.fx.findIndex(f => f.key === k)].firstChild.focus(); sendFx(); touch(); }

  /* ---- speed, and the cup ---- */
  let speedEls = [];
  const CUP = `<svg viewBox="0 0 120 150" aria-hidden="true"><defs><clipPath id="cupin"><path d="M20 24h80l-11 114q-1 6-7 6H38q-6 0-7-6z"/></clipPath><linearGradient id="foam" x1="0" x2="1"><stop offset="0" stop-color="#c3ccd4"/><stop offset=".28" stop-color="#fbfcfd"/><stop offset=".62" stop-color="#eef1f4"/><stop offset="1" stop-color="#aeb9c3"/></linearGradient><linearGradient id="pour" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#b07bff"/><stop offset="1" stop-color="#5a24b8"/></linearGradient></defs><path class="straw" d="M66 30 80 -14" stroke="#e8edf1" stroke-width="7" stroke-linecap="round"/><path d="M20 24h80l-11 114q-1 6-7 6H38q-6 0-7-6z" fill="url(#foam)"/><g clip-path="url(#cupin)"><path class="liquid" fill="url(#pour)" opacity=".86"/><g fill="none" stroke="#7d8a96" stroke-opacity=".34" stroke-width="1.6"><path d="M22 48h76M24 66h72M26 84h68M28 102h64M29 120h62"/></g></g><rect x="14" y="16" width="92" height="11" rx="5.5" fill="url(#foam)" stroke="#9aa6b1" stroke-width="1"/></svg>`;
  function speedChanged() {
    const { pitch, tempo, screw } = S.speed, st = pitch + 12 * Math.log2(screw); $('speednow').textContent = pitch || tempo !== 100 || screw !== 1 ? `Now at ${(tempo * screw).toFixed(0)}% tempo, ${signed(st)} semitones` : 'Pitch and tempo move on their own. The cup moves both.';
    $('cupval').textContent = `${screw.toFixed(2)}x`; $('cupst').textContent = Math.abs(screw - 1) < .005 ? 'full speed' : `${signed(12 * Math.log2(screw))} semitones`; $('screwed').textContent = Math.abs(screw - 1) < .005 ? 'Screw it' : 'Full speed'; const c = $('cup'), f = clamp((1 - screw) / .5, 0, 1); c.style.setProperty('--fill', f); c.setAttribute('aria-valuemin', .5); c.setAttribute('aria-valuemax', 1.25); c.setAttribute('aria-valuenow', +screw.toFixed(2)); c.setAttribute('aria-valuetext', `${screw.toFixed(2)} times speed`);
    speedEls.forEach(k => k.paint()); sendSpeed(); touch();
  }
  let glide = 0; const screwTo = v => { cancelAnimationFrame(glide); const a = S.speed.screw, t0 = performance.now(), go = t => { const k = clamp((t - t0) / 900, 0, 1), e = k * k * (3 - 2 * k); S.speed.screw = k === 1 ? v : a * (v / a) ** e; speedChanged(); if (k < 1) glide = requestAnimationFrame(go); }; glide = requestAnimationFrame(go); };
  function pour(t) { const f = +($('cup').style.getPropertyValue('--fill') || 0), l = $('cup').querySelector('.liquid'); if (!f) { l.removeAttribute('d'); return; } const y = 142 - f * 100, a = still ? 0 : 1.2 + bass * 5; let d = `M0 150V${y}`; for (let x = 0; x <= 120; x += 6) d += `L${x} ${(y + a * Math.sin(x * .09 + t * 2.4) + a * .5 * Math.sin(x * .17 - t * 1.7)).toFixed(1)}`; l.setAttribute('d', d + 'V150Z'); }

  /* ---- looks ---- */
  let P = {}, pal = [], cols = {};
  const css = c => `rgb(${c.map(Math.round)})`, mix = (a, b, t) => a.map((v, i) => v + (b[i] - v) * t), u32 = c => (255 << 24 | Math.round(c[2]) << 16 | Math.round(c[1]) << 8 | Math.round(c[0])) >>> 0, WHITE = [255, 255, 255];
  function setTheme(name) {
    const th = DANEQ.themes[name]; if (!th) return; S.theme = name; const { a, bg, accent, curve } = th; pal = Array.from({ length: 64 }, (_, i) => { const p = i / 63 * (a.length - 1), k = Math.min(p | 0, a.length - 2); return u32(mix(a[k], a[k + 1], p - k)); });
    const text = mix(bg, WHITE, .92), muted = mix(mix(bg, WHITE, .66), curve, .12), face = mix(bg, WHITE, .055), line = mix(mix(bg, WHITE, .2), curve, .16); cols = { at: f => pal[clamp(f * 63 + .5 | 0, 0, 63)], dim: u32(mix(bg, WHITE, .34)), accent: u32(accent), curve: u32(curve), text: u32(text), warn: u32([255, 84, 70]), off: u32(mix(bg, WHITE, .045)), bg };
    P = { bg: css(bg), face: css(face), text: css(text), muted: css(muted), line: css(line), grid: css(mix(bg, WHITE, .12)), curve: css(curve), accent: css(accent), fill: `rgba(${curve},.2)`, ghost: `rgba(${mix(curve, WHITE, .3).map(Math.round)},.13)`, hi: css(mix(a[a.length - 2], WHITE, .1)) };
    for (const [k, v] of Object.entries({ bg: P.bg, face: P.face, face2: css(mix(bg, WHITE, .1)), text: P.text, muted: P.muted, line: P.line, curve: P.curve, accent: P.accent, on: css(mix(bg, [0, 0, 0], .25)) })) deck.style.setProperty('--d-' + k, v); mask = null; $('themesel').value = name; drawCurve(); drawWave(); touch();
  }
  const vc = $('view'), vg = vc.getContext('2d'), small = document.createElement('canvas'), sg = small.getContext('2d'), views = {}; let dots = null, img = null, mask = null, lvl = null, disp = null, cap = null, capv = null, bass = 0, vt = 0, note = '', drawn = 0;
  function setView(v) { if (!DanViews.make[v]) return; S.view = v; $('viewsel').value = v; $('stylelab').hidden = v !== 'spectrum'; $('note').textContent = ''; once = 3; touch(); }
  let once = 3;
  function size() {
    const p = Math.min(devicePixelRatio || 1, 2), cw = vc.clientWidth, ch = vc.clientHeight, pitch = Math.max(2, Math.round((cw < 520 ? 3 : cw < 1300 ? 4 : 5) * p)), W = Math.ceil(cw * p / pitch), H = Math.ceil(ch * p / pitch); if (!cw || !ch) return false;
    if (!dots || dots.w !== W || dots.h !== H || vc.width !== W * pitch) { dots = new DanViews.Dots(W, H); small.width = W; small.height = H; img = sg.createImageData(W, H); vc.width = W * pitch; vc.height = H * pitch; lvl = new Float32Array(W); disp = new Float32Array(W); cap = new Float32Array(W); capv = new Float32Array(W); mask = null; }
    if (!mask) { const m = document.createElement('canvas'); m.width = m.height = pitch; const g = m.getContext('2d'), r = pitch * .42, id = g.createImageData(pitch, pitch); for (let y = 0; y < pitch; y++) for (let x = 0; x < pitch; x++) { const o = (y * pitch + x) * 4, c = (pitch - 1) / 2; id.data.set([...cols.bg, clamp(Math.hypot(x - c, y - c) - r + .5, 0, 1) * 255], o); } g.putImageData(id, 0, 0); mask = vg.createPattern(m, 'repeat'); mask.pitch = pitch; }
    return true;
  }
  const tL = new Float32Array(8192), tR = new Float32Array(8192), mono = new Float32Array(8192);
  function attract(t) {                                           /* before the first press of Play the screen idles on made-up levels */
    const n = lvl.length, out = new Float32Array(n), beat = Math.exp(-(t * 1.37 % 1) * 5), b2 = Math.exp(-((t * 1.37 + .5) % 1) * 7); for (let i = 0; i < n; i++) { const u = i / n; out[i] = clamp((.62 - .34 * u) * (.62 + .38 * Math.sin(u * 23 + t * 1.1) * Math.sin(u * 51 - t * 1.9)) + .34 * beat * Math.exp(-u * 9) + .18 * b2 * Math.exp(-(((u - .75) / .2) ** 2)), 0, 1); } for (let i = 0; i < 8192; i++) { const q = t + i / 48000; tL[i] = .3 * Math.sin(q * 691) * (.6 + .4 * Math.sin(q * 5)); tR[i] = .3 * Math.sin(q * 691 + .7 + Math.sin(t)) * (.6 + .4 * Math.cos(q * 4)); mono[i] = (tL[i] + tR[i]) / 2; } return out;
  }
  function picture(t, dt) {
    if (!size()) return; const n = lvl.length, idle = !anR || (!cur && !live); let raw;
    if (idle) raw = attract(vt); else { anL.getFloatTimeDomainData(tL); anR.getFloatTimeDomainData(tR); for (let i = 0; i < 8192; i++) mono[i] = (tL[i] + tR[i]) / 2; raw = analyzer.bars(mono, n); for (let i = 0; i < n; i++) raw[i] = clamp((raw[i] + 54) / 44, 0, 1); }
    const a = 1 - Math.exp(-dt * 50), r = 1 - Math.exp(-dt * 11); for (let i = 0; i < n; i++) lvl[i] += (raw[i] - lvl[i]) * (raw[i] > lvl[i] ? a : r); let b = 0, m = 0, h = 0; const n1 = n * .33 | 0, n2 = n * .76 | 0;
    for (let i = 0; i < n; i++) { disp[i] = clamp(lvl[i] * .64 + (lvl[Math.max(i - 1, 0)] + lvl[Math.min(i + 1, n - 1)]) * .18, 0, 1); if (disp[i] >= cap[i]) { cap[i] = disp[i]; capv[i] = 0; } else { capv[i] += 2.6 * dt; cap[i] = Math.max(cap[i] - capv[i] * dt, disp[i]); } if (i < n1) b += disp[i]; else if (i < n2) m += disp[i]; else h += disp[i]; }
    bass = b / n1; vt += dt; dots.a.fill(0); const x = { d: dots, lvl: disp, cap, t: vt, dt, bass, mid: m / (n2 - n1), high: h / (n - n2), mono, L: tL.subarray(4096), R: tR.subarray(4096), col: cols, style: S.style, playing, idle, progress: len ? pos / len : vt / 90 % 1, screw: S.speed.screw * S.speed.tempo / 100, note: '' };
    (views[S.view] ||= DanViews.make[S.view]())(x); if (x.note !== note) { note = x.note; $('note').textContent = note; }
    const px = new Uint32Array(img.data.buffer), s = dots.a, off = cols.off; for (let i = 0; i < px.length; i++) px[i] = s[i] || off; sg.putImageData(img, 0, 0); vg.imageSmoothingEnabled = false; vg.drawImage(small, 0, 0, vc.width, vc.height); vg.fillStyle = mask; vg.fillRect(0, 0, vc.width, vc.height); spectrum = idle ? null : disp;
  }

  /* meters and the waveform */
  const mc = $('meters'), mg = mc.getContext('2d'), mv = [-90, -90], mp = [-90, -90];
  function meters(dt) {
    const [w, h] = fit(mc, mg), g = mg, bh = 14, l = 18, W = w - l - 46; g.clearRect(0, 0, w, h); g.font = '600 12px Archivo, sans-serif'; const idle = !anR || (!cur && !live);
    [tL, tR].forEach((s, k) => { let e = 0, p = 0; if (!idle) for (let i = 6144; i < 8192; i++) { e += s[i] * s[i]; p = Math.max(p, Math.abs(s[i])); } const db = v => 20 * Math.log10(Math.max(v, 1e-5)); mv[k] = Math.max(db(Math.sqrt(e / 2048)), mv[k] - 56 * dt); mp[k] = Math.max(db(p), mp[k] - 30 * dt); const y = 6 + k * (bh + 9), seg = 7, n = Math.floor(W / seg), on = clamp((mv[k] + 60) / 60, 0, 1) * n, pk = Math.round(clamp((mp[k] + 60) / 60, 0, 1) * n);
      g.fillStyle = P.muted; g.textAlign = 'left'; g.fillText('LR'[k], 0, y + 12); for (let i = 0; i < n; i++) { g.fillStyle = i < on || i === pk - 1 ? '#' + (pal[i / n * 63 | 0] & 0xffffff).toString(16).padStart(6, '0').replace(/(..)(..)(..)/, '$3$2$1') : P.grid; g.fillRect(l + i * seg, y, seg - 2, bh); } g.textAlign = 'right'; g.fillStyle = P.text; g.fillText(mp[k] < -80 ? 'silent' : mp[k].toFixed(1), w, y + 12); });
  }
  const wc = $('wave'), wg = wc.getContext('2d');
  function drawWave() { const [w, h] = fit(wc, wg), g = wg; g.clearRect(0, 0, w, h); const n = Math.floor(w / 4), at = len ? pos / len : 0; for (let i = 0; i < n; i++) { const v = peaks ? peaks[i / n * peaks.length | 0] : .06, y = Math.max(v * (h - 4), 2); g.fillStyle = i / n < at ? P.accent : P.line; g.fillRect(i * 4, (h - y) / 2, 2.6, y); } $('time').textContent = len ? `${clock(pos)} / ${clock(len)}` : live || (cur && cur.gen) ? 'live' : '0:00 / 0:00'; const s = $('seek'); s.setAttribute('aria-valuenow', Math.round(at * 100)); s.setAttribute('aria-valuetext', len ? `${clock(pos)} of ${clock(len)}` : 'nothing to seek'); }

  /* ---- share and save ---- */
  const pack = () => ({ v: 1, b: S.bands.map(b => [+b.f.toPrecision(5), b.g, +b.q.toPrecision(4), Object.keys(KIND).indexOf(b.kind)]), pre: S.pre, pr: S.preset, fx: Object.fromEntries(Object.entries(S.fx).filter(([k, f]) => f.on || fxOf(k).params.some(p => p[4] !== f.p[p[0]])).map(([k, f]) => [k, [f.on ? 1 : 0, ...fxOf(k).params.map(p => +f.p[p[0]].toPrecision(4))]])), sp: [S.speed.pitch, S.speed.tempo, S.speed.screw].map(v => +(+v).toPrecision(4)), vw: S.view, st: S.style, th: S.theme });
  function unpack(o) {                                             /* from a link or from last time: check everything, trust nothing */
    if (!o || o.v !== 1) return false; const num = (v, lo, hi, d) => Number.isFinite(+v) ? clamp(+v, lo, hi) : d;
    if (Array.isArray(o.b) && DANEQ.layouts[o.b.length]) { S.bands = shape(o.b.length).map((d, i) => { const b = o.b[i] || []; return { f: num(b[0], ...LIM.freq, d.f), g: num(b[1], ...LIM.gain, 0), q: num(b[2], ...LIM.q, d.q), kind: Object.keys(KIND)[b[3]] || d.kind }; }); S.sel = Math.min(S.sel, o.b.length - 1); }
    S.pre = num(o.pre, -24, 12, 0); S.preset = DANEQ.presets[o.pr] ? o.pr : ''; for (const f of DANEQ.fx) { const v = o.fx && o.fx[f.key]; if (!Array.isArray(v)) continue; S.fx[f.key].on = !!v[0]; f.params.forEach((p, i) => { S.fx[f.key].p[p[0]] = num(v[i + 1], p[2], p[3], p[4]); }); if (v[0]) S.fsel = f.key; }
    const sp = Array.isArray(o.sp) ? o.sp : []; S.speed = { pitch: num(sp[0], -12, 12, 0), tempo: num(sp[1], 50, 200, 100), screw: num(sp[2], .5, 1.25, 1) }; if (DanViews.make[o.vw]) S.view = o.vw; if (DANEQ.styles.includes(o.st)) S.style = o.st; if (Object.hasOwn(DANEQ.themes, o.th)) S.theme = o.th; return true;
  }
  const enc = o => btoa(JSON.stringify(o)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, ''), dec = s => { try { return JSON.parse(atob(s.replace(/-/g, '+').replace(/_/g, '/'))); } catch { return null; } };
  function share() { const u = `${location.origin}${location.pathname}#s=${enc({ ...pack(), t: cur && !cur.file ? cur.id : undefined })}`; const ok = () => say('Link copied. Whoever opens it hears exactly this.'), no = () => { location.hash = u.split('#')[1]; say('The link is in the address bar now.'); }; navigator.clipboard && navigator.clipboard.writeText ? navigator.clipboard.writeText(u).then(ok, no) : no(); }
  const TAG = { lowshelf: 'LSC', peak: 'PK', highshelf: 'HSC' }, apo = () => `Preamp: ${S.pre.toFixed(1)} dB\n${S.bands.map((b, i) => `Filter ${i + 1}: ON ${TAG[b.kind]} Fc ${+b.f.toPrecision(6)} Hz Gain ${b.g.toFixed(1)} dB Q ${b.q.toFixed(3)}`).join('\n')}\n`;
  function loadApo(text, name) {
    const K = { LS: 'lowshelf', LSC: 'lowshelf', LSQ: 'lowshelf', PK: 'peak', PEQ: 'peak', MODAL: 'peak', HS: 'highshelf', HSC: 'highshelf', HSQ: 'highshelf' }, N = '\\s+([-+]?\\d+(?:[.,]\\d+)?)', num = m => m ? +m[1].replace(',', '.') : NaN; let pre = 0, fs = [], left = 0;
    for (const line of text.split(/\r?\n/)) { const p = line.match(/^\W*preamp\s*:\s*([-+]?\d+(?:[.,]\d+)?)/i); if (p) { pre = num(p); continue; } const m = line.match(/^\s*filter\s*\d*\s*:\s*on\s+([a-z]+)\b(.*)/i); if (!m) continue; const kind = K[m[1].toUpperCase()], f = num(m[2].match(RegExp('\\bFc' + N, 'i'))), g = num(m[2].match(RegExp('\\bGain' + N, 'i'))), q = num(m[2].match(RegExp('\\bQ' + N, 'i'))); if (!kind || !(f > 0) || !Number.isFinite(g)) { left++; continue; } fs.push({ kind, f: clamp(f, ...LIM.freq), g: clamp(g, ...LIM.gain), q: clamp(q > 0 ? q : kind === 'peak' ? 1.41 : LIM.shelfQ, ...LIM.q) }); }
    if (!fs.length) { say(`${name} has no filters in it. It should be Equalizer APO text, like the curves saved here.`, 9000); return; } if (fs.length > 10) { left += fs.length - 10; const keepers = new Set([...fs].sort((a, b) => Math.abs(b.g) - Math.abs(a.g)).slice(0, 10)); fs = fs.filter(f => keepers.has(f)); }
    const n = [4, 6, 8, 10].find(k => k >= fs.length); S.bands = shape(n); fs.forEach((f, i) => Object.assign(S.bands[i], f)); S.pre = clamp(pre, -24, 12); S.sel = 0; buildFaders(); buildBand(); eqChanged(); say(`Loaded ${fs.length} bands from ${name}${left ? `, ${left} did not fit` : ''}`);
  }

  /* ---- wiring ---- */
  const opts = (s, list, cur) => s.replaceChildren(...list.map(v => new Option(v[0].toUpperCase() + v.slice(1).replace(/-/g, ' ').replace(/^vu/i, 'VU'), v, false, v === cur)));
  function paintAll() { opts($('viewsel'), DANEQ.views, S.view); opts($('stylesel'), DANEQ.styles, S.style); opts($('themesel'), Object.keys(DANEQ.themes), S.theme); buildFaders(); buildBand(); buildFx(); setTheme(S.theme); setView(S.view); $('preset').value = S.preset; eqChanged(false); speedChanged(); sendAll(); }
  $('preset').replaceChildren(new Option('Your own', ''), ...Object.keys(DANEQ.presets).map(p => new Option(p, p))); $('preset').onchange = e => { if (e.target.value) setPreset(e.target.value); };
  for (const n of [4, 6, 8, 10]) { const b = el('button', '', n); b.type = 'button'; b.onclick = () => setBands(n); $('bands').append(b); }
  $('cup').innerHTML = CUP; slide($('cup'), { r: range('log', .5, 1.25), get: () => S.speed.screw, def: 1, px: 170, set: v => { cancelAnimationFrame(glide); S.speed.screw = Math.abs(v - 1) < .012 ? 1 : v; speedChanged(); } });
  const need = () => { if (cur && cur.gen || live) say('Speed works on tunes and files, not on live signals'); };
  speedEls = DANEQ.speed.slice(0, 2).map(p => knob(p, () => S.speed[p[0]], v => { S.speed[p[0]] = p[0] === 'pitch' ? Math.round(v * 2) / 2 : Math.round(v); speedChanged(); need(); }, p[0] === 'pitch' ? v => `${signed(v)} st` : v => `${v.toFixed(0)}%`)); $('speedknobs').replaceChildren(...speedEls);
  $('screwed').onclick = () => { screwTo(Math.abs(S.speed.screw - 1) < .005 ? .75 : 1); need(); }; $('speedreset').onclick = () => { S.speed.pitch = 0; S.speed.tempo = 100; screwTo(1); };
  $('big').onclick = $('play').onclick = toggle; $('prev').onclick = prev; $('next').onclick = () => step(1); $('chop').onclick = chop; $('rec').onclick = record; $('headroom').onclick = headroom;
  $('eqreset').onclick = () => { S.pre = 0; setPreset('Flat'); }; const bypass = () => { S.bypass = !S.bypass; eqChanged(false); }, rack = () => { S.rack = !S.rack; buildFx(); sendFx(); }; $('bypass').onclick = bypass; $('rack').onclick = rack;
  const flip = { repeat: () => { repeat = !repeat; store.set('repeat', repeat); $('repeat').setAttribute('aria-pressed', repeat); post({ t: 'repeat', on: repeat }); }, shuffle: () => { shuffle = !shuffle; store.set('shuffle', shuffle); $('shuffle').setAttribute('aria-pressed', shuffle); } };
  for (const k of ['repeat', 'shuffle']) { $(k).onclick = flip[k]; $(k).setAttribute('aria-pressed', k === 'repeat' ? repeat : shuffle); }
  $('vol').value = store.get('vol', 80); $('vol').oninput = () => { store.set('vol', +$('vol').value); if (gain) gain.gain.setTargetAtTime(volume(), ac.currentTime, .02); };
  $('viewsel').onchange = e => setView(e.target.value); $('stylesel').onchange = e => { S.style = e.target.value; touch(); }; $('themesel').onchange = e => setTheme(e.target.value);
  $('files').onchange = e => { addFiles(e.target.files); e.target.value = ''; }; if (navigator.mediaDevices && navigator.mediaDevices.getDisplayMedia && !/Mobi|Android/i.test(navigator.userAgent)) { $('tab').hidden = false; $('tab').onclick = () => { if (live) { dropTab(); setPlaying(false); title({ title: 'Nothing on yet' }); } else takeTab(); }; }
  addEventListener('dragover', e => { if ([...e.dataTransfer.types].includes('Files')) { e.preventDefault(); deck.classList.add('drop'); } }); addEventListener('dragleave', e => { if (!e.relatedTarget) deck.classList.remove('drop'); }); addEventListener('drop', e => { deck.classList.remove('drop'); if (e.dataTransfer.files.length) { e.preventDefault(); addFiles(e.dataTransfer.files); } });
  const seekAt = e => { const b = $('seek').getBoundingClientRect(); seek((e.clientX - b.left) / b.width * len); }; $('seek').addEventListener('pointerdown', e => { if (!len) return; $('seek').setPointerCapture(e.pointerId); seekAt(e); const up = () => { $('seek').removeEventListener('pointermove', seekAt); $('seek').removeEventListener('pointerup', up); }; $('seek').addEventListener('pointermove', seekAt); $('seek').addEventListener('pointerup', up); });
  $('seek').addEventListener('keydown', e => { const d = { ArrowLeft: -5, ArrowDown: -5, ArrowRight: 5, ArrowUp: 5, PageDown: -30, PageUp: 30 }[e.key]; if (d) { e.preventDefault(); e.stopPropagation(); seek(pos + d); } });
  $('share').onclick = share; $('save').onclick = () => { download(new Blob([apo()], { type: 'text/plain' }), 'daneq-curve.txt'); say('Saved. In a terminal: daneq --import daneq-curve.txt', 9000); }; $('load').onchange = async e => { const f = e.target.files[0]; if (f) loadApo(await f.text(), f.name); e.target.value = ''; };
  const nerd = () => { const o = $('nerdbox').hidden; $('nerdbox').hidden = !o; $('nerd').setAttribute('aria-expanded', o); }; $('nerd').onclick = nerd;
  $('full').onclick = () => { document.fullscreenElement ? document.exitFullscreen() : $('screen').requestFullscreen && $('screen').requestFullscreen().catch(() => {}); }; if (!document.fullscreenEnabled) $('full').hidden = true;
  const KEYS = [['Space', 'play or pause'], ['z x', 'previous, next'], ['< >', 'back or forward 5 seconds'], ['X', 'chop: jump back a beat'], ['Left Right', 'pick a band'], ['Up Down', 'its gain'], ['- =', 'its frequency'], ["; '", 'its width'], ['y', 'its type'], ['0', 'zero it'], ['b', 'EQ on or off'], ['p P', 'next or previous preset'], ['[ ]', 'preamp'], ['a', 'auto headroom'], ['r', 'reset the EQ'], ['v V', 'next or previous view'], ['g', 'bar style'], ['c C', 'next or previous theme'], ['f', 'full screen'], ['R S', 'repeat, shuffle'], ['w', 'record'], ['n', 'nerd mode'], ['?', 'this list']];
  $('keylist').replaceChildren(...KEYS.flatMap(([k, d]) => { const t = el('dt'); k.split(' ').forEach(q => t.append(el('kbd', '', q), ' ')); return [t, el('dd', '', d)]; })); $('keysbtn').onclick = () => $('keysdlg').showModal(); $('keysdlg').addEventListener('click', e => { if (e.target === $('keysdlg')) $('keysdlg').close(); });
  const cycle = (list, now, d) => list[(list.indexOf(now) + d + list.length) % list.length], B = () => S.bands[S.sel];
  const ACT = { ' ': toggle, z: prev, x: () => step(1), '<': () => seek(pos - 5), '>': () => seek(pos + 5), X: chop, ArrowLeft: () => select((S.sel + S.bands.length - 1) % S.bands.length), ArrowRight: () => select((S.sel + 1) % S.bands.length), ArrowUp: () => { B().g = clamp(B().g + .5, ...LIM.gain); eqChanged(); }, ArrowDown: () => { B().g = clamp(B().g - .5, ...LIM.gain); eqChanged(); }, '-': () => { B().f = clamp(B().f * 2 ** (-1 / 12), ...LIM.freq); eqChanged(); }, '=': () => { B().f = clamp(B().f * 2 ** (1 / 12), ...LIM.freq); eqChanged(); }, ';': () => { B().q = clamp(B().q / 1.12, ...LIM.q); eqChanged(); }, "'": () => { B().q = clamp(B().q * 1.12, ...LIM.q); eqChanged(); },
    y: () => { const s = bandKnobs[2]; s.value = cycle(Object.keys(KIND), B().kind, 1); s.onchange(); }, 0: () => { B().g = 0; eqChanged(); }, b: bypass, p: () => setPreset(cycle(Object.keys(DANEQ.presets), S.preset || 'Classical', 1)), P: () => setPreset(cycle(Object.keys(DANEQ.presets), S.preset || 'Flat', -1)), '[': () => { S.pre = clamp(S.pre - .5, -24, 12); eqChanged(false); }, ']': () => { S.pre = clamp(S.pre + .5, -24, 12); eqChanged(false); }, a: headroom, r: () => $('eqreset').click(), v: () => setView(cycle(DANEQ.views, S.view, 1)), V: () => setView(cycle(DANEQ.views, S.view, -1)), g: () => { S.style = cycle(DANEQ.styles, S.style, 1); $('stylesel').value = S.style; setView('spectrum'); }, c: () => setTheme(cycle(Object.keys(DANEQ.themes), S.theme, 1)), C: () => setTheme(cycle(Object.keys(DANEQ.themes), S.theme, -1)), f: () => $('full').click(), R: flip.repeat, S: flip.shuffle, w: record, n: nerd, '?': () => $('keysdlg').showModal() };
  deck.addEventListener('keydown', e => { if (e.ctrlKey || e.metaKey || e.altKey || !Object.hasOwn(ACT, e.key)) return; const t = e.target; if (/^(SELECT|TEXTAREA)$/.test(t.tagName) || (t.tagName === 'INPUT' && t.type === 'range' && /Arrow/.test(e.key)) || (/^(BUTTON|SUMMARY|A|INPUT)$/.test(t.tagName) && e.key === ' ')) return; e.preventDefault(); ACT[e.key](); });
  deck.addEventListener('pointerdown', e => { if (!e.target.closest('button,a,input,select,summary,label,[role=slider]')) deck.focus({ preventScroll: true }); });
  if ('mediaSession' in navigator) for (const [k, f] of [['play', () => { if (!playing) toggle(); }], ['pause', () => { if (playing) toggle(); }], ['previoustrack', prev], ['nexttrack', () => step(1)]]) try { navigator.mediaSession.setActionHandler(k, f); } catch {}
  for (const t of document.querySelectorAll('[role=tab]')) { const all = [...t.parentNode.children]; t.onclick = () => all.forEach(o => { const on = o === t; o.setAttribute('aria-selected', on); o.tabIndex = on ? 0 : -1; $(o.getAttribute('aria-controls')).hidden = !on; }); t.onkeydown = e => { const d = { ArrowRight: 1, ArrowLeft: -1 }[e.key]; if (d) { const o = all[(all.indexOf(t) + d + all.length) % all.length]; o.focus(); o.click(); } }; }

  /* ---- go ---- */
  const link = (location.hash.match(/^#s=([\w-]+)/) || [])[1], linked = link && dec(link); if (!unpack(linked)) unpack(store.get('state', null)); drawShelf(); paintAll();
  if (linked) { const it = groups.flatMap(g => g.items).find(q => q.id === linked.t); if (it) { $('bigname').textContent = it.title; $('big').onclick = () => put(it, true); } say('Somebody sent you a sound. Press Play to hear it.', 0); }
  let last = performance.now(), seen = true, fps = 0, slow = 0; new IntersectionObserver(e => { seen = e[0].isIntersecting; }).observe(deck);
  function frame(now) {
    requestAnimationFrame(frame); const dt = Math.min((now - last) / 1000, .1); last = now; fps += (1 / Math.max(dt, .004) - fps) * .05; if (!seen || document.hidden) return; const moving = playing || (!still && !cur && !live) || once > 0; once = Math.max(once - 1, 0);
    if (!moving && now - drawn < 250 && [...lvl || []].every(v => v < .004)) return; drawn = now; picture(now / 1000, dt); meters(dt); pour(vt); if (spectrum && playing) drawCurve(); if (now - slow > 120) { slow = now; drawWave(); $('outnote').textContent = stats.clip ? 'Too hot: the limiter is working' : S.fx.Comp.on && stats.gr > .1 ? `Compressor pulling ${stats.gr.toFixed(1)} dB` : ''; $('outnote').classList.toggle('hot', !!stats.clip); if (recording) $('rec').textContent = `Stop ${clock(recording.n / rate())}`; if (!$('nerdbox').hidden) nerdy(); }
  }
  function nerdy() { const f = [['Sample rate', ac ? `${rate()} Hz` : 'not started'], ['Sound thread', ac ? `${(stats.busy * 100).toFixed(1)}% busy, 128 frame blocks` : 'asleep'], ['Latency', ac ? `${((ac.baseLatency || 0) * 1000 + (ac.outputLatency || 0) * 1000).toFixed(0)} ms` : ''], ['Screen', `${Math.round(fps)} fps, ${dots ? (dots.w * dots.h).toLocaleString('en') : 0} dots`], ['EQ', `${S.bands.length} biquads, ${S.bands.filter(b => !flat(b)).length} moved`], ['Effects', DANEQ.fx.filter(q => S.fx[q.key].on).map(q => q.name).join(', ') || 'none'], ['Version', DANEQ.version]]; $('nerdbox').replaceChildren(...f.flatMap(([k, v]) => [el('dt', '', k), el('dd', '', v)])); }
  addEventListener('resize', () => { once = 3; drawCurve(); drawWave(); }); if (document.fonts) document.fonts.ready.then(drawCurve); requestAnimationFrame(frame);
  window.daneq = { S, get ac() { return ac; }, get stats() { return stats; }, get pos() { return pos; }, get playing() { return playing; } };
})();
