// Piano roll coordinates are quarter-note beats and MIDI pitches, never pixels
// or playback seconds. The audio clock drives the cursor, not the paint loop.
const COLORS = { R: '#23877e', L: '#df8052', R2: '#736bb3', L2: '#bc668e' };
const KEYS = ['C', 'C♯', 'D', 'D♯', 'E', 'F', 'F♯', 'G', 'G♯', 'A', 'A♯', 'B'];
const label = (p) => KEYS[p % 12] + (Math.floor(p / 12) - 1);
const black = (p) => KEYS[p % 12].length > 1;
const clamp = (x, lo, hi) => Math.min(Math.max(x, lo), hi);
const snap = (x, grid = 0.25) => Math.round(x / grid) * grid;
const clone = (a) => a.map((n) => ({ ...n }));
const order = (a, b) => a.t - b.t || a.p - b.p;
const LEFT = 48,
  TOP = 30,
  FOOT = 19;
const MARK = { added: '#137545', changed: '#ab6300', removed: '#a74e5a', before: '#8d8980' };
let serial = 0;
const nextId = () => globalThis.crypto?.randomUUID?.() || 'u' + Date.now().toString(36) + '-' + ++serial;

// Limit the delta for the entire selection as a single unit. Clamping each
// pitch or start separately would silently turn chords into unisons.
function limitDelta(notes, lastBeat, field, delta) {
  for (const n of notes) {
    if (field === 't') delta = clamp(delta, -n.t, lastBeat - n.t - n.d);
    if (field === 'p') delta = clamp(delta, 21 - n.p, 108 - n.p);
    if (field === 'd') delta = clamp(delta, 0.25 - n.d, Math.min(64, lastBeat - n.t) - n.d);
  }
  return delta;
}

function duplicateAttack(notes, changed) {
  const onsets = new Set();
  const key = (n) => n.t + ':' + n.p + ':' + n.hand;
  for (const n of notes) if (!changed.has(n.id)) onsets.add(key(n));
  for (const n of notes) {
    if (!changed.has(n.id)) continue;
    if (onsets.has(key(n))) return true;
    onsets.add(key(n));
  }
  return false;
}

// Identity is stable across a revision. Only compare musical fields, not
// ordering or annotation metadata. A chord is a single navigation stop.
function compareNotes(baseline, current) {
  const old = new Map(baseline.map((n) => [n.id, n]));
  const changed = [],
    inserted = [],
    deleted = [],
    outlines = [];
  const edits = new Map(),
    at = new Map();
  const mark = (n, kind, prior) => {
    const info = { note: n, kind, prior };
    if (!at.has(n.t)) at.set(n.t, []);
    at.get(n.t).push(info);
    if (kind !== 'removed') edits.set(n.id, info);
  };
  for (const n of current) {
    const prior = old.get(n.id);
    if (!prior) {
      inserted.push(n);
      mark(n, 'added');
      continue;
    }
    old.delete(n.id);
    const moved = prior.t !== n.t || prior.p !== n.p || prior.d !== n.d;
    if (moved || prior.v !== n.v || prior.hand !== n.hand) {
      changed.push(n);
      mark(n, 'changed', prior);
      if (moved) outlines.push({ note: prior, kind: 'before' });
    }
  }
  for (const n of old.values()) {
    deleted.push(n);
    outlines.push({ note: n, kind: 'removed' });
    mark(n, 'removed');
  }
  const stops = [...at.keys()].sort((a, b) => a - b);
  const tail = outlines.reduce((t, o) => Math.max(t, o.note.t + o.note.d), 0);
  return { changed, inserted, deleted, stops, at, edits, outlines, tail };
}

function changeLabel({ note: n, kind, prior }) {
  const hands = { L: '左手', R: '右手', L2: 'Ⅱ 左手', R2: 'Ⅱ 右手' };
  if (!prior)
    return (
      { added: '新增', removed: '移除', before: '原位' }[kind] +
      ' · ' +
      hands[n.hand] +
      ' ' +
      label(n.p) +
      ' · ' +
      n.d +
      ' 拍 · 力度 ' +
      n.v
    );
  const values = [];
  if (n.hand !== prior.hand) values.push(hands[prior.hand] + ' → ' + hands[n.hand]);
  values.push(prior.p === n.p ? label(n.p) : label(prior.p) + ' → ' + label(n.p));
  if (n.t !== prior.t) values.push('起点 ' + prior.t + ' → ' + n.t);
  if (n.d !== prior.d) values.push('时值 ' + prior.d + ' → ' + n.d);
  if (n.v !== prior.v) values.push('力度 ' + prior.v + ' → ' + n.v);
  return values.join(' · ');
}

// Native Web Audio audition instrument. Two detuned strings, a rapidly
// decaying bright attack and a short stereo room. No sample downloads.
class Piano {
  constructor() {
    const ctx = (this.ctx = new (window.AudioContext || window.webkitAudioContext)());
    this.output = ctx.createDynamicsCompressor();
    this.output.threshold.value = -14;
    this.output.knee.value = 10;
    this.output.ratio.value = 4;
    this.volume = ctx.createGain();
    this.output.connect(this.volume).connect(ctx.destination);
    this.waves = [
      [0, 1, 0.43, 0.16, 0.08, 0.024],
      [0, 0.69, 0.24, 0.14, 0, 0.045, 0.025],
      [0, 0.05, 0.15, 0.85, 0.52, 0.33, 0.24, 0.06, 0.09, 0.04, 0.03, 0.08],
    ].map((x) => ctx.createPeriodicWave(new Float32Array(x.length), Float32Array.from(x)));
    this.room = ctx.createGain();
    for (const [seconds, pan, amp] of [
      [0.032, -0.7, 0.11],
      [0.051, 0.72, 0.08],
      [0.092, 0, 0.036],
    ]) {
      const echo = ctx.createDelay(0.2),
        position = ctx.createStereoPanner(),
        gain = ctx.createGain();
      echo.delayTime.value = seconds;
      position.pan.value = pan;
      gain.gain.value = amp;
      this.room.connect(echo).connect(position).connect(gain).connect(this.output);
    }
    this.voices = new Set();
  }
  // A short woodblock click shares the voice bus and the same hardware
  // timeline as the keys, including when a loop starts on a subdivision.
  tick(when, strong) {
    const ctx = this.ctx,
      damp = ctx.createGain(),
      osc = ctx.createOscillator();
    const voice = { damp, oscillators: [osc] };
    this.voices.add(voice);
    osc.type = 'sine';
    osc.frequency.setValueAtTime(strong ? 1790 : 1230, when);
    osc.frequency.exponentialRampToValueAtTime(strong ? 1410 : 970, when + 0.025);
    damp.gain.setValueAtTime(0, when);
    damp.gain.linearRampToValueAtTime(strong ? 0.129 : 0.086, when + 0.001);
    damp.gain.exponentialRampToValueAtTime(0.0001, when + 0.043);
    osc.connect(damp).connect(this.output);
    osc.onended = () => this.voices.delete(voice);
    osc.start(when);
    osc.stop(when + 0.044);
  }
  sound(note, when, seconds, elapsed = 0) {
    const ctx = this.ctx,
      { v, p } = note;
    const freq = 440 * 2 ** ((p - 69) / 12),
      force = (v / 127) ** 1.35;
    const release = Math.min(0.21, 0.11 * (440 / freq) ** 0.24);
    const velocity = (0.025 + 0.145 * force) * clamp((440 / freq) ** 0.17, 0.55, 1.26);
    const pan = ctx.createStereoPanner(),
      damp = ctx.createGain();
    pan.pan.value = clamp((p - 62) / 86, -0.46, 0.46);
    pan.connect(this.output);
    pan.connect(this.room);
    damp.connect(pan);
    damp.gain.setValueAtTime(0, when);
    damp.gain.linearRampToValueAtTime(1, when + Math.min(0.004, seconds / 2));
    damp.gain.setValueAtTime(1, when + seconds);
    damp.gain.exponentialRampToValueAtTime(0.0001, when + seconds + release);
    const voice = { damp, oscillators: [] };
    this.voices.add(voice);
    this.waves.forEach((wave, i) => {
      const tau = [1.48, 1.03, 0.114][i] * (330 / freq) ** 0.38;
      const amp = [1, 0.53, 0.55 * force][i] * velocity * Math.exp(-elapsed / tau);
      if (amp < 0.0001) return;
      const osc = ctx.createOscillator(),
        gain = ctx.createGain();
      osc.setPeriodicWave(wave);
      osc.frequency.value = freq * [1, 1.00186, 1.0035][i];
      gain.gain.setValueAtTime(amp, when);
      gain.gain.setTargetAtTime(0, when, tau);
      osc.connect(gain).connect(damp);
      voice.oscillators.push(osc);
      osc.onended = () => {
        voice.oscillators.splice(voice.oscillators.indexOf(osc), 1);
        if (!voice.oscillators.length) this.voices.delete(voice);
      };
      osc.start(when);
      osc.stop(when + Math.min(seconds + release, 9 * tau));
    });
    if (!voice.oscillators.length) this.voices.delete(voice);
  }
  stop() {
    const now = this.ctx.currentTime;
    for (const voice of this.voices) {
      voice.damp.gain.cancelScheduledValues(now);
      voice.damp.gain.setTargetAtTime(0, now, 0.004);
      for (const osc of voice.oscillators) osc.stop(now + 0.021);
    }
    this.voices.clear();
  }
}

export class Roll {
  constructor(element, callbacks = {}) {
    this.el = element;
    this.cb = callbacks;
    this.canvas = document.createElement('canvas');
    this.canvas.style.cssText =
      'display:block;width:100%;height:100%;touch-action:none;outline-offset:-2px;';
    this.canvas.tabIndex = 0;
    this.canvas.setAttribute('aria-label', '钢琴卷帘。方向键调整音符，Delete 删除，Shift 拖动选择乐段。');
    this.g = this.canvas.getContext('2d');
    element.replaceChildren(this.canvas);
    this.beat = this.left = 0;
    this.playing = false;
    this.hand = 'all';
    this.notes = [];
    this.bpm = 100;
    this.duration = 16;
    this.loop = { start: 0, end: 4, enabled: false };
    this.top = 78;
    this.row = 12;
    this.level = 1;
    this.selected = null;
    this.ids = new Set();
    this.clipboard = [];
    this.grid = 0.25;
    this.marquee = false;
    this.rate = 1;
    this._masterGain = 1;
    this._metronome = false;
    this.installMixer();
    this.installTools();
    this.resize = new ResizeObserver(() => this.layout());
    this.resize.observe(element);
    this.layout();
    for (const name of [
      'pointerdown',
      'pointermove',
      'pointerup',
      'pointercancel',
      'wheel',
      'keydown',
      'dblclick',
    ]) {
      this.canvas.addEventListener(name, (e) => this[name](e), { passive: false });
    }
    this.canvas.addEventListener('contextmenu', (e) => e.preventDefault());
    this.canvas.addEventListener('pointerleave', () => {
      this.hover = this.ghost = null;
      this.redraw();
    });
  }

  get visible() {
    return Math.max(1, this.width - LEFT) / this.unit;
  }
  get rows() {
    return Math.max(1, Math.floor((this.height - TOP - FOOT) / this.row));
  }
  get extent() {
    return Math.max(this.duration, this.comparison?.tail || 0);
  }
  get maxLeft() {
    return Math.max(0, this.extent + 2 - this.visible);
  }
  get bps() {
    return this.bpm / 60;
  }
  get clockBps() {
    return this.bps * this.rate;
  }
  get lastBeat() {
    return Math.min(3200, Math.floor(620 * this.bps * 4) / 4);
  }
  get barLength() {
    return Math.max(4, Math.ceil(this.duration / 4) * 4);
  }
  x(t) {
    return LEFT + (t - this.left) * this.unit;
  }
  y(p) {
    return TOP + (this.top - p) * this.row;
  }
  at(x) {
    return this.left + (x - LEFT) / this.unit;
  }
  pitch(y) {
    return clamp(this.top - Math.floor((y - TOP) / this.row), 21, 108);
  }
  locate(e) {
    const r = this.canvas.getBoundingClientRect();
    return [e.clientX - r.left, e.clientY - r.top];
  }
  layout() {
    const w = this.canvas.clientWidth,
      h = this.canvas.clientHeight;
    if (!w || !h) return;
    const dpr = Math.min(3, window.devicePixelRatio || 1);
    this.width = w;
    this.height = h;
    this.canvas.width = Math.round(w * dpr);
    this.canvas.height = Math.round(h * dpr);
    this.g.setTransform(dpr, 0, 0, dpr, 0, 0);
    this.baseUnit = Math.max(30, (w - LEFT) / (w > 810 ? 16 : w > 520 ? 12 : 8));
    this.unit = this.baseUnit * this.level;
    this.frameNotes();
    this.pan(this.left, this.top);
  }
  frameNotes() {
    if (!this.height || !this.notes.length) return;
    const pitches = this.notes.map((n) => n.p).sort((a, b) => a - b);
    const hi = pitches.at(-1),
      lo = pitches[0];
    // Leave room for a cue note above and below, even in the compact editor.
    this.row = clamp(Math.floor((2 * (this.height - TOP - FOOT)) / (hi - lo + 3)) / 2, 5, 19);
    this.top = Math.round((hi + lo + this.rows - 1) / 2);
  }
  pan(left, top) {
    this.left = clamp(left, 0, this.maxLeft);
    this.top = clamp(Math.round(top), Math.min(108, 20 + this.rows), 108);
    this.redraw();
  }
  zoom(factor, x = LEFT + (this.width - LEFT) * 0.5) {
    if (!this.unit) return;
    const beat = this.at(x);
    this.level = clamp(this.level * factor, 0.33, 5);
    this.unit = this.baseUnit * this.level;
    this.pan(beat - (x - LEFT) / this.unit, this.top);
  }
  load(score) {
    const wasPlaying = this.playing,
      old = this.notes.find((n) => n.id === this.selected);
    const recenter = !this.notes.length || this.title !== score.title;
    this.halt();
    if (this.comparison) this.setComparison(null);
    this.drag = this.range = this.hover = null;
    this.title = score.title;
    this.notes = clone(score.notes).sort(order);
    this.bpm = score.bpm || 100;
    this.pedal = score.settings?.pedal;
    this.pedalBeats = score.settings?.pedal_beats || 2;
    this.duet = score.settings?.mode === 'duet';
    if (!this.duet && ['R2', 'L2'].includes(this.hand)) this.hand = 'all';
    this.updateDuration();
    if (recenter) {
      this.frameNotes();
      this.selected = null;
      this.ids.clear();
      this.beat = this.left = 0;
      this.loop = { start: 0, end: this.barLength, enabled: false };
      this.range = null;
    } else {
      this.ids = new Set(this.group().map((n) => n.id));
      if (!this.ids.has(this.selected)) this.selected = this.ids.values().next().value ?? null;
    }
    if (this.unit) this.pan(this.left, this.top);
    if (old) this.notifySelection();
    else this.updateTools();
    if (wasPlaying) this.play();
    else this.emitTime();
  }
  updateDuration() {
    this.duration = this.notes.reduce((end, n) => Math.max(end, n.t + n.d), 0) || 16;
    this.beat = Math.min(this.beat, this.duration);
  }
  emitTime() {
    this.cb.time?.(this.beat, this.playing);
  }
  focus(id) {
    const note = this.notes.find((n) => n.id === id);
    this.selected = note?.id ?? null;
    this.ids = new Set(note ? [note.id] : []);
    this.updateTools();
    this.reveal(note);
  }
  reveal(note) {
    if (note && this.unit) {
      let left = this.left,
        top = this.top;
      if (note.t < left || note.t >= left + this.visible) left = note.t - this.visible * 0.32;
      if (note.p > top || note.p <= top - this.rows) top = note.p + this.rows / 2;
      this.pan(left, top);
    }
    this.redraw();
  }
  notifySelection() {
    const n = this.notes.find((n) => n.id === this.selected);
    this.updateTools();
    this.cb.select?.(n && this.ids.size === 1 ? { ...n } : null);
  }
  solo(hand) {
    this.hand = hand in COLORS ? hand : 'all';
    if (this.hand !== 'all' && this.ids.size) {
      this.choose(
        this.group()
          .filter((n) => n.hand === this.hand)
          .map((n) => n.id),
      );
    }
    if (this.playing) this.restart();
    this.redraw();
  }
  setLoop(start, end, enabled) {
    if (!Number.isFinite(start) || !Number.isFinite(end)) return;
    start = Math.max(0, start);
    end = Math.max(start + 0.25, end);
    const old = this.loop;
    this.loop = { start, end, enabled: !!enabled };
    if (
      this.playing &&
      (old.enabled !== !!enabled || (enabled && (start !== old.start || end !== old.end)))
    ) {
      this.restart();
    }
    this.redraw();
  }
  seek(beat) {
    if (!Number.isFinite(beat)) return;
    this.beat = clamp(beat, 0, this.barLength);
    if (this.playing) this.restart();
    this.follow();
    this.emitTime();
    this.redraw();
  }
  follow() {
    if (!this.unit) return;
    if (this.beat < this.left || this.beat >= this.left + this.visible * 0.98) {
      this.left = clamp(this.beat - this.visible * 0.12, 0, this.maxLeft);
    }
  }

  installMixer() {
    this.mixer = document.createElement('div');
    this.mixer.className = 'roll-mixer';
    this.mixer.innerHTML =
      '<label>试听速度<select aria-label="试听速度" title="仅影响试听，不更改乐谱速度">' +
      [0.4, 0.5, 0.6, 0.65, 0.75, 0.8, 0.9, 1, 1.1, 1.25, 1.5]
        .map((r) => '<option value="' + r + '"' + (r === 1 ? ' selected' : '') + '>' + r + '×</option>')
        .join('') +
      '</select></label>' +
      '<button type="button" aria-pressed="false" title="钢琴试听时标出每拍，第一拍加重">节拍器</button>' +
      '<label>音量<input aria-label="试听音量" type="range" value="100" min="0" max="100" step="1">' +
      '<output>100%</output></label>';
    this.el.before(this.mixer);
    this.rateMenu = this.mixer.querySelector('select');
    this.rateMenu.onchange = () => this.setRate(+this.rateMenu.value);
    this.clickButton = this.mixer.querySelector('button');
    this.clickButton.onclick = () => {
      this.metronome = !this.metronome;
    };
    this.fader = this.mixer.querySelector('input');
    this.fader.oninput = () => {
      this.masterGain = +this.fader.value / 100;
    };
    this.installComparison();
  }
  installComparison() {
    const node = (this.compareBar = document.createElement('div'));
    node.className = 'roll-compare';
    node.hidden = true;
    node.innerHTML =
      '<button type="button" data-action="show" title="切换前后差异" aria-pressed="true">显示差异</button>' +
      '<span class="nc nc-add"></span><span class="nc nc-edit"></span><span class="nc nc-remove"></span>' +
      '<div><button type="button" data-action="back" title="上一处修改 · [" aria-label="上一处修改">‹</button>' +
      '<span class="nc-position"></span>' +
      '<button type="button" data-action="next" title="下一处修改 · ]" aria-label="下一处修改">›</button></div>' +
      '<span class="nc-description" role="status"></span>';
    this.mixer.append(node);
    node.onclick = (e) => {
      const op = e.target.closest('[data-action]')?.dataset.action;
      if (op === 'show') this.toggleComparison(!this.overlay);
      else if (op) this.jumpChange(op === 'back' ? -1 : 1);
    };
  }
  setComparison(baseline) {
    this.comparison = Array.isArray(baseline) ? compareNotes(baseline, this.notes) : null;
    this.changeIndex = -1;
    this.hover = this.ghost = null;
    const c = this.comparison,
      bar = this.compareBar;
    if (bar) {
      bar.hidden = !c;
      if (c) {
        bar.querySelector('.nc-add').textContent = '新增 ' + c.inserted.length;
        bar.querySelector('.nc-edit').textContent = '调整 ' + c.changed.length;
        bar.querySelector('.nc-remove').textContent = '移除 ' + c.deleted.length;
        bar.querySelector('.nc-position').textContent = c.stops.length
          ? c.stops.length + ' 处'
          : '无差异';
        bar.querySelector('.nc-description').textContent = '';
        for (const b of bar.querySelectorAll('button')) b.disabled = !c.stops.length;
      }
    }
    this.toggleComparison(!!c?.stops.length);
    if (this.unit) this.left = clamp(this.left, 0, this.maxLeft);
  }
  toggleComparison(show) {
    this.overlay = !!(show && this.comparison?.stops.length);
    this.ghost = null;
    this.compareBar
      ?.querySelector('[data-action="show"]')
      .setAttribute('aria-pressed', String(this.overlay));
    this.redraw();
  }
  jumpChange(direction = 1) {
    const c = this.comparison;
    if (!c?.stops.length) return;
    this.cb.comparisonSeek?.();
    this.toggleComparison(true);
    const stops = c.stops,
      step = direction < 0 ? -1 : 1;
    // First press also considers an edit under the playhead. After landing,
    // consecutive presses advance through unique timestamps, wrapping around.
    let index;
    if (this.changeIndex >= 0 && Math.abs(this.beat - this.changeBeat) < 0.01) {
      index = (this.changeIndex + step + stops.length) % stops.length;
    } else if (step > 0) {
      index = stops.findIndex((t) => t >= this.beat);
      if (index < 0) index = 0;
    } else {
      index = stops.length - 1;
      while (index >= 0 && stops[index] > this.beat) index--;
      if (index < 0) index = stops.length - 1;
    }
    const t = stops[index],
      items = c.at.get(t);
    const item = items.find((i) => i.note.hand === this.hand) || items[0];
    const beyond = t >= this.duration;
    if (this.playing && (beyond || (this.loop.enabled && (t < this.loop.start || t >= this.loop.end))))
      this.pause();
    this.seek(Math.min(t, this.duration));
    this.changeIndex = index;
    this.changeBeat = this.beat;
    this.focus(item.kind === 'removed' ? null : item.note.id);
    if (item.kind === 'removed') this.reveal(item.note);
    this.notifySelection();
    if (this.compareBar) {
      this.compareBar.querySelector('.nc-position').textContent = index + 1 + ' / ' + stops.length;
      const caption = this.compareBar.querySelector('.nc-description');
      caption.textContent =
        '第 ' +
        (Math.floor(t / 4) + 1) +
        ' 小节 · ' +
        changeLabel(item) +
        (items.length > 1 ? ' · 同拍共 ' + items.length + ' 音' : '');
      caption.title = items.slice(0, 16).map(changeLabel).join('\n');
    }
    return t;
  }
  emitMix() {
    this.cb.mix?.({ rate: this.rate, gain: this.masterGain, metronome: this.metronome });
  }
  setRate(value) {
    if (!Number.isFinite(value)) return;
    if (this.playing) this.beat = this.position();
    this.rate = clamp(value, 0.4, 1.5);
    if (![...this.rateMenu.options].some((o) => +o.value === this.rate)) {
      this.rateMenu.add(new Option(this.rate + '×', String(this.rate)));
    }
    this.rateMenu.value = String(this.rate);
    if (this.playing) this.restart();
    this.emitMix();
  }
  get masterGain() {
    return this._masterGain;
  }
  set masterGain(value) {
    if (!Number.isFinite(value)) return;
    this._masterGain = clamp(value, 0, 1);
    if (this.piano)
      this.piano.volume.gain.setTargetAtTime(this.masterGain, this.piano.ctx.currentTime, 0.009);
    this.fader.value = String(Math.round(this.masterGain * 100));
    this.mixer.querySelector('output').textContent = this.fader.value + '%';
    this.emitMix();
  }
  get metronome() {
    return this._metronome;
  }
  set metronome(enabled) {
    this._metronome = !!enabled;
    this.clickButton.setAttribute('aria-pressed', String(this.metronome));
    this.clickButton.classList.toggle('active', this.metronome);
    if (this.playing) this.restart();
    this.emitMix();
  }

  // Schedule intersecting notes once per transport pass. Carry-in notes use
  // the decayed envelope when seeking into a held chord or looping a phrase.
  preparePass(from, time) {
    const end = this.loop.enabled ? this.loop.end : this.duration;
    const speed = this.clockBps;
    const events = [];
    for (const n of this.notes) {
      if (n.t >= end) break;
      if (this.hand !== 'all' && n.hand !== this.hand) continue;
      const release = this.pedal
        ? Math.max(n.t + n.d, Math.ceil((n.t + 0.01) / this.pedalBeats) * this.pedalBeats)
        : n.t + n.d;
      const a = Math.max(from, n.t),
        b = Math.min(end, release);
      if (a < b)
        events.push({ n, at: time + (a - from) / speed, d: (b - a) / speed, age: (a - n.t) / speed });
    }
    this.pass = {
      events,
      i: 0,
      next: time + (end - from) / speed,
      from,
      time,
      end,
      click: Math.ceil(from),
    };
  }
  position() {
    const now = this.piano.ctx.currentTime;
    const b = this.from + Math.max(0, now - this.startTime) * this.clockBps;
    const { start, end, enabled } = this.loop;
    return enabled && b >= end ? start + ((b - start) % (end - start)) : Math.min(b, this.duration);
  }
  schedule() {
    if (!this.playing) return;
    const now = this.piano.ctx.currentTime,
      horizon = now + 0.17;
    if (!this.loop.enabled && this.position() >= this.duration) {
      this.beat = this.duration;
      this.halt(false);
      this.emitTime();
      this.redraw();
      return;
    }
    // A tab may have been asleep for several loop passes. Skip stale cycles.
    if (this.loop.enabled && this.pass.next < now - 0.25) this.preparePass(this.position(), now);
    for (;;) {
      const pass = this.pass;
      while (this.metronome && pass.click < pass.end) {
        const at = pass.time + (pass.click - pass.from) / this.clockBps;
        if (at >= horizon) break;
        if (at >= now - 0.01) this.piano.tick(Math.max(now, at), pass.click % 4 === 0);
        pass.click++;
      }
      while (pass.i < pass.events.length && pass.events[pass.i].at < horizon) {
        const { n, at, d, age } = pass.events[pass.i++];
        const late = Math.max(0, now - at);
        if (d - late > 0.003) this.piano.sound(n, at + late, d - late, age + late);
      }
      if (!this.loop.enabled || pass.next >= horizon) break;
      this.preparePass(this.loop.start, pass.next);
    }
  }
  animate() {
    if (!this.playing) return;
    this.beat = this.position();
    this.follow();
    this.emitTime();
    this.draw();
    this.frame = requestAnimationFrame(() => this.animate());
  }
  unlock() {
    if (!this.piano) {
      this.piano = new Piano();
      this.piano.volume.gain.value = this.masterGain;
    }
    if (this.piano.ctx.state !== 'running') this.piano.ctx.resume().catch(() => this.pause());
  }
  audition(n) {
    if (this.playing) return;
    this.unlock();
    this.piano.sound(n, this.piano.ctx.currentTime, clamp(n.d / this.bps, 0.14, 0.68));
  }
  play() {
    if (this.playing || !this.notes.length) return;
    this.unlock();
    if (this.loop.enabled) {
      if (this.beat < this.loop.start || this.beat >= this.loop.end) this.beat = this.loop.start;
    } else if (this.beat >= this.duration) this.beat = 0;
    this.playing = true;
    this.from = this.beat;
    this.startTime = this.piano.ctx.currentTime + 0.024;
    this.preparePass(this.beat, this.startTime);
    this.schedule();
    this.timer = setInterval(() => this.schedule(), 40);
    this.animate();
  }
  halt(silence = true) {
    this.playing = false;
    clearInterval(this.timer);
    cancelAnimationFrame(this.frame);
    if (silence) this.piano?.stop();
  }
  restart() {
    this.halt();
    this.play();
  }
  pause() {
    if (this.playing) this.beat = this.position();
    this.halt();
    this.emitTime();
    this.redraw();
  }
  destroy() {
    this.halt();
    cancelAnimationFrame(this.paint);
    this.resize.disconnect();
    clearTimeout(this.noticeTimer);
    this.tools.remove();
    this.mixer.remove();
    this.canvas.remove();
    this.piano?.ctx.close();
  }

  // Selection and the clipboard are local to this editor. A paste never
  // transfers notes or private project data to the OS clipboard.
  get readOnly() {
    return !!this.frozen;
  }
  set readOnly(value) {
    this.frozen = !!value;
    if (value && this.drag) this.pointercancel({ pointerId: this.drag.id });
    this.tools.hidden = this.frozen;
    if (value) this.marquee = false;
    this.updateTools();
  }
  group() {
    return this.notes.filter((n) => this.ids.has(n.id));
  }
  choose(ids) {
    this.ids = new Set(ids);
    this.selected = this.ids.values().next().value ?? null;
    this.notifySelection();
    this.redraw();
  }
  installTools() {
    this.tools = document.createElement('div');
    this.tools.className = 'roll-tools';
    this.tools.setAttribute('aria-label', '钢琴卷帘编辑工具');
    const btn = (action, text, hint, css = '') =>
      '<button type="button" class="' +
      css +
      '" data-op="' +
      action +
      '" title="' +
      hint +
      '" aria-label="' +
      hint +
      '">' +
      text +
      '</button>';
    const pair = (name, action, low, high, hint) =>
      '<span class="roll-pair"><span>' +
      name +
      '</span>' +
      btn(action + '-', low, name + ' ' + low + ' · ' + hint) +
      btn(action + '+', high, name + ' ' + high + ' · ' + hint) +
      '</span>';
    this.tools.innerHTML =
      '<div class="roll-chunk">' +
      btn('marquee', '框选', '拖动框选多个音符，也可按住 Ctrl 或 ⌘ 拖动') +
      btn('region', '选中乐段内音符', '选中当前乐段内起音的音符，单听时只选该声部') +
      '</div><label>网格 <select aria-label="吸附网格"><option value=".25">1/16</option>' +
      '<option value=".5">1/8</option><option value="1">1/4</option><option value="2">1/2</option></select></label>' +
      '<div class="roll-chunk">' +
      btn('align', '量化', '将选中音符的起点对齐吸附网格 · Q') +
      btn('copy', '复制', '复制到本编辑器 · Ctrl / ⌘ C') +
      btn('paste', '粘贴', '从播放指针处粘贴 · Ctrl / ⌘ V') +
      btn('repeat', '重复', '在所选音符末尾重复 · Ctrl / ⌘ D') +
      btn('delete', '删除', '删除选中音符 · Delete', 'roll-delete') +
      '</div>' +
      '<span class="roll-hint">Ctrl / ⌘ 点选多个</span><span class="roll-notice" role="status" hidden></span>' +
      '<div class="roll-adjust" hidden><strong></strong>' +
      pair('移调', 'p', '−1', '+1', '半音 · ↑ ↓') +
      pair('八度', 'oct', '−1', '+1', '八度 · Shift ↑ ↓') +
      pair('起点', 't', '←', '→', '移动一格 · ← →') +
      pair('时值', 'd', '−', '+', '增减一格 · Shift ← →') +
      pair('力度', 'v', '−6', '+6', '调节力度 · − / +') +
      btn('clear', '取消选择', '取消选择 · Esc') +
      '</div>';
    this.el.after(this.tools);
    this.tool = Object.fromEntries(
      [...this.tools.querySelectorAll('[data-op]')].map((b) => [b.dataset.op, b]),
    );
    this.toolHint = this.tools.querySelector('.roll-hint');
    this.toolNotice = this.tools.querySelector('.roll-notice');
    this.batch = this.tools.querySelector('.roll-adjust');
    this.tools.querySelector('select').onchange = (e) => {
      this.grid = +e.target.value;
      this.canvas.focus({ preventScroll: true });
      this.redraw();
    };
    this.tools.onclick = (e) => {
      const op = e.target.closest('[data-op]')?.dataset.op;
      if (!op) return;
      this.action(op);
      this.canvas.focus({ preventScroll: true });
    };
    this.updateTools();
  }
  updateTools() {
    const count = this.ids.size;
    this.tool.marquee.classList.toggle('active', this.marquee);
    this.tool.marquee.setAttribute('aria-pressed', String(this.marquee));
    for (const op of ['align', 'copy', 'repeat', 'delete']) this.tool[op].disabled = !count;
    this.tool.paste.disabled = !this.clipboard.length;
    this.tools.dataset.group = String(count > 1);
    this.batch.hidden = !count;
    this.batch.querySelector('strong').textContent = '已选 ' + count + ' 音';
    if (this.toolNotice.hidden) this.toolHint.hidden = !!count;
  }
  notice(text) {
    clearTimeout(this.noticeTimer);
    this.toolHint.hidden = true;
    this.toolNotice.textContent = text;
    this.toolNotice.hidden = false;
    this.noticeTimer = setTimeout(() => {
      this.toolNotice.hidden = true;
      this.toolHint.hidden = !!this.ids.size;
    }, 3200);
  }
  paste(source, target) {
    if (!source.length) return;
    if (this.notes.length + source.length > 30000) return this.notice('粘贴后将超过三万个音符。');
    if (!this.duet && source.some((n) => n.hand.endsWith('2')))
      return this.notice('请在四手联弹中粘贴第二声部。');
    const delta = target - source[0].t;
    const added = source.map((n) => ({ ...n, id: nextId(), t: n.t + delta }));
    if (added.some((n) => n.t < 0 || n.t + n.d > this.lastBeat)) return this.notice('粘贴超出时长限制。');
    const ids = new Set(added.map((n) => n.id)),
      result = this.notes.concat(added);
    if (duplicateAttack(result, ids)) return this.notice('目标位置已有相同音符，请先移动播放指针。');
    this.ids = ids;
    this.selected = added[0].id;
    this.notes = result;
    this.commit();
    this.reveal(added[0]);
  }
  action(op) {
    if (this.readOnly || this.drag) return;
    if (op === 'marquee') {
      this.marquee = !this.marquee;
      this.updateTools();
      return;
    }
    if (op === 'clear') {
      this.marquee = false;
      return this.choose([]);
    }
    if (op === 'all' || op === 'region') {
      const selected = this.notes.filter(
        (n) =>
          (this.hand === 'all' || n.hand === this.hand) &&
          (op === 'all' || (n.t >= this.loop.start && n.t < this.loop.end)),
      );
      if (!selected.length) this.notice('当前乐段没有此声部的音符。');
      return this.choose(selected.map((n) => n.id));
    }
    if (op === 'paste') return this.paste(this.clipboard, snap(this.beat, this.grid));
    const group = this.group();
    if (!group.length) return;
    if (op === 'copy' || op === 'cut') {
      this.clipboard = clone(group);
      this.updateTools();
      this.notice('已复制 ' + group.length + ' 个音符。');
      if (op === 'copy') return;
    }
    if (op === 'repeat')
      return this.paste(
        group,
        group.reduce((v, n) => Math.max(v, n.t + n.d), 0),
      );
    if (op === 'cut' || op === 'delete') return this.remove(this.selected);
    const sign = op.endsWith('+') ? 1 : -1;
    const field = op.startsWith('oct') ? 'p' : op[0];
    const unit = op.startsWith('oct') ? 12 : field === 'v' ? 6 : field === 'p' ? 1 : this.grid;
    const amount = limitDelta(group, this.lastBeat, field, unit * sign);
    const result = this.notes.map((n) => {
      if (!this.ids.has(n.id)) return n;
      if (op === 'align') {
        const end = Math.floor((this.lastBeat - n.d) / this.grid) * this.grid;
        return { ...n, t: Math.min(snap(n.t, this.grid), end) };
      }
      if (field === 'v') return { ...n, v: clamp(n.v + amount, 1, 127) };
      return { ...n, [field]: n[field] + amount };
    });
    if (['t', 'p', 'a'].includes(field) && duplicateAttack(result, this.ids)) {
      return this.notice('修改会产生同声部重复起音，已保留原内容。');
    }
    if (
      !result.some(
        (n, i) => n[op === 'align' ? 't' : field] !== this.notes[i][op === 'align' ? 't' : field],
      )
    ) {
      return this.notice(op === 'align' ? '起点已对齐。' : '已到达可调范围的边界。');
    }
    this.notes = result;
    this.commit();
    const first = this.notes.find((n) => n.id === this.selected);
    if (field !== 'v') this.reveal(first);
    if (field === 'p' || field === 'v') this.audition(first);
  }

  // Editor events. A drag is a single undoable change regardless of how many
  // pointermove events the browser dispatches.
  find(x, y) {
    if (x < LEFT || y < TOP || y >= this.height - FOOT) return null;
    const p = this.pitch(y),
      beat = this.at(x);
    let found;
    for (const n of this.notes) {
      if (n.p !== p || n.t > beat || n.t + n.d < beat) continue;
      if (n.id === this.selected) return n;
      if (!found || this.hand === 'all' || n.hand === this.hand) found = n;
    }
    return found;
  }
  nearEnd(n, x) {
    return this.x(n.t + n.d) - x < Math.min(8, n.d * this.unit * 0.35);
  }
  commit() {
    this.notes.sort(order);
    this.updateDuration();
    this.left = clamp(this.left, 0, this.maxLeft);
    if (this.playing) this.restart();
    this.cb.change?.(clone(this.notes));
    this.notifySelection();
    this.redraw();
  }
  remove(id) {
    if (this.readOnly) return;
    const ids = this.ids.has(id) ? this.ids : new Set([id]);
    if (this.notes.length <= ids.size) return this.notice('作品中至少需要保留一个音符。');
    this.notes = this.notes.filter((n) => !ids.has(n.id));
    this.selected = null;
    this.ids.clear();
    this.commit();
  }
  keydown(e) {
    if (this.comparison && (e.key === '[' || e.key === ']') && !e.metaKey && !e.ctrlKey && !e.altKey) {
      e.preventDefault();
      this.jumpChange(e.key === '[' ? -1 : 1);
      return;
    }
    if (e.altKey || this.readOnly || this.drag) return;
    const command = e.ctrlKey || e.metaKey;
    const op = command
      ? { a: 'all', c: 'copy', v: 'paste', d: 'repeat', x: 'cut' }[e.key.toLowerCase()]
      : {
          Delete: 'delete',
          Backspace: 'delete',
          Escape: 'clear',
          q: 'align',
          Q: 'align',
          ArrowUp: e.shiftKey ? 'oct+' : 'p+',
          ArrowDown: e.shiftKey ? 'oct-' : 'p-',
          ArrowLeft: e.shiftKey ? 'd-' : 't-',
          ArrowRight: e.shiftKey ? 'd+' : 't+',
          '=': 'v+',
          '+': 'v+',
          '-': 'v-',
        }[e.key];
    if (!op) return;
    e.preventDefault();
    e.stopPropagation();
    this.action(op);
  }
  dblclick(e) {
    const [x, y] = this.locate(e);
    if (
      this.readOnly ||
      this.notes.length >= 30000 ||
      this.marquee ||
      e.shiftKey ||
      e.ctrlKey ||
      e.metaKey ||
      x < LEFT ||
      y < TOP ||
      y >= this.height - FOOT ||
      this.find(x, y)
    )
      return;
    const p = this.pitch(y),
      t = Math.max(0, snap(this.at(x), this.grid));
    if (t + 0.5 > this.lastBeat) return;
    const hand = this.hand !== 'all' ? this.hand : p >= 60 ? 'R' : 'L';
    const id = nextId();
    const n = { id, t, d: 0.5, p, v: 82, hand };
    this.notes.push(n);
    this.ids = new Set([id]);
    this.selected = id;
    this.commit();
    this.audition(n);
  }
  pointerdown(e) {
    if (this.drag || !e.isPrimary) return;
    this.canvas.focus({ preventScroll: true });
    const [x, y] = this.locate(e);
    this.hover = this.ghost = null;
    const n = this.find(x, y),
      t = Math.max(0, snap(this.at(x), this.grid));
    if (e.button === 2) {
      if (n) this.remove(n.id);
      return;
    }
    if (e.button !== 0) return;
    const drag = { id: e.pointerId, x, y, t, left: this.left, top: this.top };
    if (y >= this.height - FOOT) {
      drag.type = 'scroll';
      this.scrubBar(x);
    } else if (x < LEFT) {
      if (y >= TOP) this.audition({ p: this.pitch(y), v: 88, d: 0.5 });
      return;
    } else if (e.shiftKey) {
      drag.type = 'range';
      this.range = { start: t, end: t + 0.25 };
    } else if (!this.readOnly && y >= TOP && (e.ctrlKey || e.metaKey || this.marquee)) {
      drag.type = 'marquee';
      drag.add = e.ctrlKey || e.metaKey;
      drag.initial = this.ids;
      drag.n = n;
      drag.edgeX = x;
      drag.edgeY = y;
    } else if (n) {
      if (!this.ids.has(n.id)) this.ids = new Set([n.id]);
      this.selected = n.id;
      this.notifySelection();
      this.audition(n);
      if (!this.readOnly) {
        drag.type = this.nearEnd(n, x) ? 'resize' : 'move';
        drag.n = n;
        drag.group = this.group();
        drag.originals = clone(drag.group);
      }
    } else if (y < TOP) {
      drag.type = 'seek';
      this.seek(t);
    } else {
      drag.type = 'empty';
    }
    if (drag.type) {
      this.drag = drag;
      this.canvas.setPointerCapture(e.pointerId);
    }
    this.redraw();
  }
  pointermove(e) {
    const [x, y] = this.locate(e);
    const drag = this.drag;
    if (!drag) {
      const n = this.find(x, y);
      let ghost = null;
      if (!n && this.overlay && x >= LEFT && y > TOP && y < this.height - FOOT) {
        const p = this.pitch(y),
          beat = this.at(x);
        ghost = this.comparison.outlines.find(
          ({ note: m }) => m.p === p && m.t <= beat && beat < m.t + m.d,
        );
      }
      if (this.hover !== n || this.ghost !== ghost) {
        this.hover = n;
        this.ghost = ghost;
        this.redraw();
      }
      this.canvas.style.cursor =
        y >= this.height - FOOT
          ? 'grab'
          : x < LEFT || y < TOP
            ? 'pointer'
            : e.shiftKey || e.ctrlKey || e.metaKey || this.marquee
              ? 'crosshair'
              : n && !this.readOnly
                ? this.nearEnd(n, x)
                  ? 'ew-resize'
                  : 'move'
                : 'default';
      return;
    }
    if (drag.id !== e.pointerId) return;
    const dx = x - drag.x,
      dy = y - drag.y;
    const t = Math.max(0, snap(this.at(x), this.grid));
    const delta = snap(dx / this.unit, this.grid);
    const { n, originals, group } = drag;
    switch (drag.type) {
      case 'scroll':
        this.scrubBar(x);
        break;
      case 'move': {
        const oldPitch = n.p;
        const dp = limitDelta(originals, this.lastBeat, 'p', -Math.round(dy / this.row));
        const dt = limitDelta(originals, this.lastBeat, 't', delta);
        for (let i = 0; i < group.length; i++) {
          group[i].t = originals[i].t + dt;
          group[i].p = originals[i].p + dp;
        }
        if (oldPitch !== n.p) this.audition(n);
        break;
      }
      case 'resize': {
        const dd = limitDelta(originals, this.lastBeat, 'd', delta);
        for (let i = 0; i < group.length; i++) group[i].d = originals[i].d + dd;
        break;
      }
      case 'marquee': {
        drag.edgeX = clamp(x, LEFT, this.width);
        drag.edgeY = clamp(y, TOP, this.height - FOOT);
        if (Math.abs(dx) + Math.abs(dy) < 4 && !drag.moved) break;
        drag.moved = true;
        const [a, b] = [this.at(drag.x), this.at(drag.edgeX)].sort((a, b) => a - b);
        const [lo, hi] = [this.pitch(drag.y), this.pitch(drag.edgeY)].sort((a, b) => a - b);
        this.ids = new Set(drag.add ? drag.initial : []);
        for (const item of this.notes) {
          if (item.t > b || item.t + item.d < a || item.p < lo || item.p > hi) continue;
          if (this.hand === 'all' || item.hand === this.hand) this.ids.add(item.id);
        }
        break;
      }
      case 'range':
        this.range = { start: Math.min(t, drag.t), end: Math.max(drag.t, t, Math.min(t, drag.t) + 0.25) };
        break;
      case 'seek':
        this.seek(t);
        break;
      case 'empty':
        if (Math.abs(dx) + Math.abs(dy) > 5) drag.moved = true;
        if (drag.moved) this.pan(drag.left - dx / this.unit, drag.top + dy / this.row);
        break;
    }
    this.redraw();
  }
  pointerup(e) {
    const drag = this.drag;
    if (!drag || drag.id !== e.pointerId) return;
    this.drag = null;
    const { n, originals, group } = drag;
    if (drag.type === 'marquee') {
      if (!drag.moved) {
        const ids = new Set(drag.add || this.marquee ? drag.initial : []);
        if (n && ids.has(n.id)) ids.delete(n.id);
        else if (n) ids.add(n.id);
        else if (!drag.add) ids.clear();
        this.ids = ids;
      } else this.marquee = false;
      this.choose(this.ids);
    } else if (drag.type === 'range') {
      const { start, end } = this.range;
      this.range = null;
      this.setLoop(start, end, this.loop.enabled);
      this.cb.range?.(start, end);
    } else if (drag.type === 'empty' && !drag.moved) {
      this.choose([]);
      this.seek(drag.t);
    } else if (
      group &&
      group.some((m, i) => m.p !== originals[i].p || m.t !== originals[i].t || m.d !== originals[i].d)
    ) {
      if (drag.type === 'move' && duplicateAttack(this.notes, this.ids)) {
        group.forEach((m, i) => Object.assign(m, originals[i]));
        this.notice('目标位置已有相同音符，已保留原内容。');
      } else this.commit();
    } else if (n && this.ids.size > 1) this.choose([n.id]);
    this.redraw();
  }
  pointercancel(e) {
    if (this.drag?.id !== e.pointerId) return;
    if (this.drag.group) this.drag.group.forEach((m, i) => Object.assign(m, this.drag.originals[i]));
    if (this.drag.initial) this.ids = this.drag.initial;
    this.range = this.drag = null;
    this.redraw();
  }
  wheel(e) {
    e.preventDefault();
    const factor = e.deltaMode === 1 ? 14 : e.deltaMode === 2 ? this.height : 1;
    if (e.altKey) {
      const y = Math.max(0, this.locate(e)[1] - TOP);
      const p = this.top - y / this.row;
      this.row = clamp(this.row * Math.exp(-e.deltaY * factor * 0.0028), 5, 26);
      this.pan(this.left, p + y / this.row);
      return;
    }
    if (e.ctrlKey || e.metaKey) {
      return this.zoom(Math.exp(-e.deltaY * factor * 0.0028), Math.max(LEFT, this.locate(e)[0]));
    }
    if (e.shiftKey || Math.abs(e.deltaX) > Math.abs(e.deltaY)) {
      this.pan(this.left + ((e.deltaX || e.deltaY) * factor) / this.unit, this.top);
    } else {
      this.wheelOffset = (this.wheelOffset || 0) + (e.deltaY * factor) / Math.max(16, this.row);
      this.pan(this.left, this.top - Math.trunc(this.wheelOffset));
      this.wheelOffset %= 1;
    }
  }
  scrubBar(x) {
    this.pan(((x - LEFT) / (this.width - LEFT)) * (this.extent + 2) - this.visible / 2, this.top);
  }

  redraw() {
    if (this.paint || this.playing) return;
    this.paint = requestAnimationFrame(() => {
      this.paint = 0;
      this.draw();
    });
  }
  draw() {
    if (!this.width) return;
    const { g, width: w, height: h, row, unit, top, left } = this;
    const diff = this.overlay ? this.comparison : null;
    const bottom = h - FOOT,
      dark = '#252824',
      rule = '#e7e6df';
    const box = (x, y, width, height, color) => {
      g.fillStyle = color;
      g.fillRect(x, y, width, height);
    };
    const round = (x, y, width, height, r, color) => {
      g.fillStyle = color;
      g.beginPath();
      g.roundRect(x, y, width, height, r);
      g.fill();
    };
    g.textBaseline = 'middle';
    g.textAlign = 'left';
    g.font = '500 11px system-ui, sans-serif';
    box(0, 0, w, h, '#fffefa');
    const visible = [],
      pressed = new Map();
    for (const n of this.notes) {
      if (n.t > left + this.visible || n.t + n.d < left) continue;
      if (
        this.playing &&
        n.t <= this.beat &&
        n.t + n.d > this.beat &&
        (this.hand === 'all' || this.hand === n.hand)
      ) {
        pressed.set(n.p, COLORS[n.hand]);
      }
      if (n.p > top || n.p < top - this.rows) continue;
      visible.push(n);
    }
    box(0, 0, w, TOP, '#f9f8f4');
    box(0, TOP, LEFT, bottom - TOP, '#faf9f5');
    g.save();
    g.beginPath();
    g.rect(0, TOP, w, bottom - TOP);
    g.clip();
    for (let p = top; p >= Math.max(21, top - this.rows); --p) {
      const y = this.y(p),
        active = pressed.get(p);
      if (black(p)) {
        box(LEFT, y, w - LEFT, row, '#f6f5f0');
        round(-3, y + 0.5, 31, row - 1, 2, active || '#363c39');
      } else {
        if (active) box(0, y, LEFT, row, active);
        box(0, y + row - 1, LEFT, 1, rule);
        if (p % 12 === 0 || (row >= 17 && p % 12 === 5)) {
          g.fillStyle = active ? '#fff' : p % 12 === 0 ? '#474c49' : '#aaaba6';
          g.font = '600 ' + clamp(row - 2, 8, 11) + 'px system-ui, sans-serif';
          g.fillText(label(p), 8, y + row / 2);
        }
      }
      if (p % 12 === 0) box(LEFT, y + row - 1, w - LEFT, 1, rule);
    }
    g.restore();
    box(LEFT - 1, 0, 1, bottom, '#deded7');
    box(0, TOP - 1, w, 1, '#deded7');
    g.font = '600 10px system-ui, sans-serif';
    g.fillStyle = '#888b83';
    g.fillText('4 / 4', 10, TOP / 2);
    g.save();
    g.beginPath();
    g.rect(LEFT, 0, w - LEFT, bottom);
    g.clip();
    const sub = Math.min(Math.max(1, 1 / this.grid), unit > 38 ? 4 : unit > 19 ? 2 : 1);
    for (let i = Math.floor(left * sub); i <= (left + this.visible) * sub; i++) {
      const t = i / sub,
        x = Math.round(this.x(t)),
        bar = !(t % 4);
      if (bar) {
        box(x, 0, 1, bottom, '#d9dad2');
        g.font = '600 11px system-ui, sans-serif';
        g.fillStyle = '#51564f';
        g.fillText(String(t / 4 + 1), x + 7, TOP / 2);
      } else {
        const tick = Number.isInteger(t);
        box(x, TOP - (tick ? 6 : 3), 1, tick ? 6 : 3, '#d5d5cc');
        box(x, TOP, 1, bottom - TOP, tick ? '#eae9e3' : '#eeede752');
      }
    }
    if (this.range || this.loop.enabled) {
      const { start, end } = this.range || this.loop;
      const x = this.x(start),
        length = (end - start) * unit;
      box(x, 0, length, bottom, '#23877e0e');
      box(x, 0, length, TOP, '#23877e12');
      box(x, 0, length, 2, '#23877e');
      for (const edge of [x, x + length]) box(edge, 0, 1, bottom, '#23877e78');
    }
    g.beginPath();
    g.rect(LEFT, TOP, w - LEFT, bottom - TOP);
    g.clip();
    if (diff) {
      // Outlines are annotations only. They never enter the set of keys to
      // audition, edit or export, and are intentionally behind current notes.
      g.save();
      g.lineWidth = 1.15;
      g.setLineDash([3, 2]);
      const right = left + this.visible;
      for (const { note: n, kind } of diff.outlines) {
        if (n.t + n.d < left || n.t > right || n.p > top || n.p < top - this.rows) continue;
        const x = this.x(n.t) + 1,
          y = this.y(n.p) + 1;
        const width = Math.max(n.d * unit - 2, 2),
          height = row - 2;
        const color = MARK[kind];
        round(x, y, width, height, 2, color + '17');
        g.strokeStyle = color;
        g.stroke();
        if (kind === 'removed') box(x, y + height / 2 - 0.5, width, 1, color);
      }
      g.restore();
    }
    const paintNote = (n) => {
      const selected = this.ids.has(n.id),
        active = pressed.has(n.p) && n.t <= this.beat && n.t + n.d > this.beat;
      const gap = row < 9 ? 0.4 : 0.85;
      const x = this.x(n.t) + 0.6,
        y = this.y(n.p) + gap;
      const width = Math.max(n.d * unit - 1.3, 2),
        height = row - 2 * gap;
      const audible = this.hand === 'all' || this.hand === n.hand;
      const mark = diff?.edits.get(n.id);
      g.globalAlpha = audible || selected ? 1 : 0.21;
      if (selected) round(x - 2, y - 2, width + 4, height + 4, 4, dark);
      g.globalAlpha *= active || selected ? 1 : 0.65 + (0.35 * n.v) / 127;
      if (diff && !mark && !selected && !active) g.globalAlpha *= 0.46;
      round(x, y, width, height, 2.6, COLORS[n.hand] || COLORS.R);
      if (selected || active) {
        g.strokeStyle = '#ffffffbe';
        g.lineWidth = 1.5;
        g.stroke();
      }
      if (mark) {
        const color = MARK[mark.kind];
        const wide = width > 11 && height >= 7;
        g.globalAlpha = audible || selected ? 1 : 0.48;
        g.strokeStyle = color;
        g.lineWidth = 1.1;
        g.stroke();
        round(x, y, wide ? 9 : Math.min(4, width), height, 1.5, color);
        if (wide) {
          box(x + 2, y + height / 2 - 0.65, 5, 1.3, '#fff');
          if (mark.kind === 'added') box(x + 3.85, y + height / 2 - 2.5, 1.3, 5, '#fff');
          else box(x + 2, y + height / 2 - 2.65, 5, 1, '#fff');
        }
      }
      if (width >= (mark ? 40 : 28) && height >= 10 && (selected || active || width > 49)) {
        g.fillStyle = '#ffffffeb';
        g.font = '600 ' + Math.min(10, height - 1) + 'px system-ui, sans-serif';
        g.fillText(label(n.p), x + (mark ? 12 : 4), y + height / 2);
      }
      if (selected && width > 14) box(x + width - 5, y + 2, 1.7, height - 4, '#ffffffce');
      g.globalAlpha = 1;
    };
    const selected = [];
    for (const n of visible) {
      if (this.ids.has(n.id)) selected.push(n);
      else paintNote(n);
    }
    selected.forEach(paintNote);
    if (this.drag?.type === 'marquee') {
      const { x, y, edgeX, edgeY } = this.drag;
      box(x, y, edgeX - x, edgeY - y, '#20796e17');
      g.strokeStyle = '#20796e';
      g.lineWidth = 1.25;
      g.strokeRect(x, y, edgeX - x, edgeY - y);
    }
    g.restore();
    const cursor = Math.round(this.x(this.beat)),
      accent = '#ce503f';
    if (cursor >= LEFT && cursor <= w) {
      box(cursor, 0, 1.45, bottom, accent);
      g.beginPath();
      g.moveTo(cursor - 5, 0);
      g.lineTo(cursor + 6, 0);
      g.lineTo(cursor + 6, 6);
      g.lineTo(cursor + 0.6, 12);
      g.lineTo(cursor - 5, 6);
      g.closePath();
      g.fillStyle = accent;
      g.fill();
    }
    const hint = this.drag?.n || this.hover || this.ghost?.note;
    if (hint && this.y(hint.p) >= TOP && this.y(hint.p) < bottom) {
      const edit = this.ghost || diff?.edits.get(hint.id);
      const message = edit
        ? changeLabel(edit)
        : label(hint.p) + '   ·   ' + hint.d + ' 拍   ·   力度 ' + hint.v;
      g.font = '500 11px system-ui, sans-serif';
      const size = Math.min(Math.max(28, w - LEFT - 6), g.measureText(message).width + 18);
      const x = clamp(this.x(hint.t), LEFT + 2, w - size - 4);
      const y = this.y(hint.p) > TOP + 32 ? this.y(hint.p) - 29 : this.y(hint.p) + row + 4;
      round(x, y, size, 24, 5, '#252824ef');
      g.fillStyle = '#fffefa';
      g.fillText(message, x + 9, y + 12, size - 18);
    }
    box(0, bottom, w, FOOT, '#faf9f5');
    box(0, bottom, w, 1, rule);
    const width = w - LEFT - 7,
      total = Math.max(this.visible, this.extent + 2);
    const thumb = Math.min(width, Math.max(12, (width * this.visible) / total));
    const offset = this.maxLeft ? (left / this.maxLeft) * (width - thumb) : 0;
    round(LEFT, bottom + 6, width, 7, 4, '#edede7');
    round(LEFT + offset, bottom + 6, thumb, 7, 4, '#afb7ac');
    if (diff) {
      let previousX = -1;
      for (const t of diff.stops) {
        const x = Math.round(LEFT + (width * t) / total);
        if (x === previousX) continue;
        box(x, bottom + 6, 1.4, 7, MARK[diff.at.get(t)[0].kind]);
        previousX = x;
      }
    }
    box(LEFT + (width * this.beat) / total, bottom + 5, 2, 9, accent);
  }
}
