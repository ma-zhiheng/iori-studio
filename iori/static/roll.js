// Piano roll coordinates are quarter-note beats and MIDI pitches, never pixels
// or playback seconds. The audio clock drives the cursor, not the paint loop.
const COLORS = { R: '#23877e', L: '#df8052', R2: '#736bb3', L2: '#bc668e' };
const KEYS = ['C', 'C♯', 'D', 'D♯', 'E', 'F', 'F♯', 'G', 'G♯', 'A', 'A♯', 'B'];
const label = p => KEYS[p % 12] + (Math.floor(p / 12) - 1);
const black = p => KEYS[p % 12].length > 1;
const clamp = (x, lo, hi) => Math.min(Math.max(x, lo), hi);
const snap = x => Math.round(x * 4) / 4;
const clone = a => a.map(n => ({ ...n }));
const order = (a, b) => a.t - b.t || a.p - b.p;
const LEFT = 48, TOP = 30, FOOT = 19;

// Native Web Audio audition instrument. Two detuned strings, a rapidly
// decaying bright attack and a short stereo room. No sample downloads.
class Piano {
  constructor() {
    const ctx = this.ctx = new (window.AudioContext || window.webkitAudioContext)();
    this.output = ctx.createDynamicsCompressor();
    this.output.threshold.value = -14;
    this.output.knee.value = 10;
    this.output.ratio.value = 4;
    this.output.connect(ctx.destination);
    this.waves = [
      [0, 1, .43, .16, .08, .024],
      [0, .69, .24, .14, 0, .045, .025],
      [0, .05, .15, .85, .52, .33, .24, .06, .09, .04, .03, .08]
    ].map(x => ctx.createPeriodicWave(new Float32Array(x.length), Float32Array.from(x)));
    this.room = ctx.createGain();
    for (const [seconds, pan, amp] of [[.032,-.7,.11], [.051,.72,.08], [.092,0,.036]]) {
      const echo = ctx.createDelay(.2), position = ctx.createStereoPanner(), gain = ctx.createGain();
      echo.delayTime.value = seconds;
      position.pan.value = pan;
      gain.gain.value = amp;
      this.room.connect(echo).connect(position).connect(gain).connect(this.output);
    }
    this.voices = new Set();
  }
  sound(note, when, seconds, elapsed = 0) {
    const ctx = this.ctx, { v, p } = note;
    const freq = 440 * 2 ** ((p - 69) / 12), force = (v / 127) ** 1.35;
    const release = Math.min(.21, .11 * (440 / freq) ** .24);
    const velocity = (.025 + .145 * force) * clamp((440 / freq) ** .17, .55, 1.26);
    const pan = ctx.createStereoPanner(), damp = ctx.createGain();
    pan.pan.value = clamp((p - 62) / 86, -.46, .46);
    pan.connect(this.output);
    pan.connect(this.room);
    damp.connect(pan);
    damp.gain.setValueAtTime(0, when);
    damp.gain.linearRampToValueAtTime(1, when + Math.min(.004, seconds / 2));
    damp.gain.setValueAtTime(1, when + seconds);
    damp.gain.exponentialRampToValueAtTime(.0001, when + seconds + release);
    const voice = { damp, oscillators: [] };
    this.voices.add(voice);
    this.waves.forEach((wave, i) => {
      const tau = [1.48, 1.03, .114][i] * (330 / freq) ** .38;
      const amp = [1, .53, .55 * force][i] * velocity * Math.exp(-elapsed / tau);
      if (amp < .0001) return;
      const osc = ctx.createOscillator(), gain = ctx.createGain();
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
      voice.damp.gain.setTargetAtTime(0, now, .004);
      for (const osc of voice.oscillators) osc.stop(now + .021);
    }
    this.voices.clear();
  }
}

export class Roll {
  constructor(element, callbacks = {}) {
    this.el = element;
    this.cb = callbacks;
    this.canvas = document.createElement('canvas');
    this.canvas.style.cssText = 'display:block;width:100%;height:100%;touch-action:none;outline-offset:-2px;';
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
    this.resize = new ResizeObserver(() => this.layout());
    this.resize.observe(element);
    this.layout();
    for (const name of ['pointerdown', 'pointermove', 'pointerup', 'pointercancel', 'wheel', 'keydown', 'dblclick']) {
      this.canvas.addEventListener(name, e => this[name](e), { passive: false });
    }
    this.canvas.addEventListener('contextmenu', e => e.preventDefault());
    this.canvas.addEventListener('pointerleave', () => { this.hover = null; this.redraw(); });
  }

  get visible() { return Math.max(1, this.width - LEFT) / this.unit; }
  get rows() { return Math.max(1, Math.floor((this.height - TOP - FOOT) / this.row)); }
  get maxLeft() { return Math.max(0, this.duration + 2 - this.visible); }
  get bps() { return this.bpm / 60; }
  get lastBeat() { return Math.min(3200, Math.floor(620 * this.bps * 4) / 4); }
  get barLength() { return Math.max(4, Math.ceil(this.duration / 4) * 4); }
  x(t) { return LEFT + (t - this.left) * this.unit; }
  y(p) { return TOP + (this.top - p) * this.row; }
  at(x) { return this.left + (x - LEFT) / this.unit; }
  pitch(y) { return clamp(this.top - Math.floor((y - TOP) / this.row), 21, 108); }
  locate(e) {
    const r = this.canvas.getBoundingClientRect();
    return [e.clientX - r.left, e.clientY - r.top];
  }
  layout() {
    const w = this.canvas.clientWidth, h = this.canvas.clientHeight;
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
    const pitches = this.notes.map(n => n.p).sort((a,b) => a-b);
    const hi = pitches.at(-1), lo = pitches[0];
    // Leave room for a cue note above and below, even in the compact editor.
    this.row = clamp(Math.floor(2 * (this.height - TOP - FOOT) / (hi - lo + 3)) / 2, 5, 19);
    this.top = Math.round((hi + lo + this.rows - 1) / 2);
  }
  pan(left, top) {
    this.left = clamp(left, 0, this.maxLeft);
    this.top = clamp(Math.round(top), Math.min(108, 20 + this.rows), 108);
    this.redraw();
  }
  zoom(factor, x = LEFT + (this.width - LEFT) * .5) {
    if (!this.unit) return;
    const beat = this.at(x);
    this.level = clamp(this.level * factor, .33, 5);
    this.unit = this.baseUnit * this.level;
    this.pan(beat - (x - LEFT) / this.unit, this.top);
  }
  load(score) {
    const wasPlaying = this.playing, old = this.notes.find(n => n.id === this.selected);
    const recenter = !this.notes.length || this.title !== score.title;
    this.halt();
    this.drag = this.range = this.hover = null;
    this.title = score.title;
    this.notes = clone(score.notes).sort(order);
    this.bpm = score.bpm || 100;
    this.pedal = score.settings?.pedal;
    this.duet = score.settings?.mode === 'duet';
    if (!this.duet && ['R2','L2'].includes(this.hand)) this.hand = 'all';
    this.updateDuration();
    if (recenter) {
      this.frameNotes();
      this.selected = null;
      this.beat = this.left = 0;
      this.loop = { start: 0, end: this.barLength, enabled: false };
      this.range = null;
    } else if (old && !this.notes.some(n => n.id === old.id)) this.selected = null;
    if (this.unit) this.pan(this.left, this.top);
    if (old) this.notifySelection();
    if (wasPlaying) this.play();
    else this.emitTime();
  }
  updateDuration() {
    this.duration = this.notes.reduce((end, n) => Math.max(end, n.t + n.d), 0) || 16;
    this.beat = Math.min(this.beat, this.duration);
  }
  emitTime() { this.cb.time?.(this.beat, this.playing); }
  focus(id) {
    const note = this.notes.find(n => n.id === id);
    this.selected = note?.id ?? null;
    if (note && this.unit) {
      let left = this.left, top = this.top;
      if (note.t < left || note.t >= left + this.visible) left = note.t - this.visible * .32;
      if (note.p > top || note.p <= top - this.rows) top = note.p + this.rows / 2;
      this.pan(left, top);
    }
    this.redraw();
  }
  notifySelection() {
    const n = this.notes.find(n => n.id === this.selected);
    this.cb.select?.(n ? { ...n } : null);
  }
  solo(hand) {
    this.hand = hand in COLORS ? hand : 'all';
    if (this.playing) this.restart();
    this.redraw();
  }
  setLoop(start, end, enabled) {
    if (!Number.isFinite(start) || !Number.isFinite(end)) return;
    start = Math.max(0, start);
    end = Math.max(start + .25, end);
    const old = this.loop;
    this.loop = { start, end, enabled: !!enabled };
    if (this.playing && (old.enabled !== !!enabled || enabled && (start !== old.start || end !== old.end))) {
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
    if (this.beat < this.left || this.beat >= this.left + this.visible * .98) {
      this.left = clamp(this.beat - this.visible * .12, 0, this.maxLeft);
    }
  }

  // Schedule intersecting notes once per transport pass. Carry-in notes use
  // the decayed envelope when seeking into a held chord or looping a phrase.
  preparePass(from, time) {
    const end = this.loop.enabled ? this.loop.end : this.duration;
    const events = [];
    for (const n of this.notes) {
      if (n.t >= end) break;
      if (this.hand !== 'all' && n.hand !== this.hand) continue;
      const release = this.pedal ? Math.max(n.t + n.d, Math.ceil((n.t + .01) / 2) * 2) : n.t + n.d;
      const a = Math.max(from, n.t), b = Math.min(end, release);
      if (a < b) events.push({ n, at: time + (a - from) / this.bps, d: (b - a) / this.bps, age: (a - n.t) / this.bps });
    }
    this.pass = { events, i: 0, next: time + (end - from) / this.bps };
  }
  position() {
    const now = this.piano.ctx.currentTime;
    const b = this.from + Math.max(0, now - this.startTime) * this.bps;
    const { start, end, enabled } = this.loop;
    return enabled && b >= end ? start + (b - start) % (end - start) : Math.min(b, this.duration);
  }
  schedule() {
    if (!this.playing) return;
    const now = this.piano.ctx.currentTime, horizon = now + .17;
    if (!this.loop.enabled && this.position() >= this.duration) {
      this.beat = this.duration;
      this.halt(false);
      this.emitTime();
      this.redraw();
      return;
    }
    // A tab may have been asleep for several loop passes. Skip stale cycles.
    if (this.loop.enabled && this.pass.next < now - .25) this.preparePass(this.position(), now);
    for (;;) {
      const pass = this.pass;
      while (pass.i < pass.events.length && pass.events[pass.i].at < horizon) {
        const { n, at, d, age } = pass.events[pass.i++];
        const late = Math.max(0, now - at);
        if (d - late > .003) this.piano.sound(n, at + late, d - late, age + late);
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
    this.piano ??= new Piano();
    if (this.piano.ctx.state !== 'running') this.piano.ctx.resume().catch(() => this.pause());
  }
  audition(n) {
    if (this.playing) return;
    this.unlock();
    this.piano.sound(n, this.piano.ctx.currentTime, clamp(n.d / this.bps, .14, .68));
  }
  play() {
    if (this.playing || !this.notes.length) return;
    this.unlock();
    if (this.loop.enabled) {
      if (this.beat < this.loop.start || this.beat >= this.loop.end) this.beat = this.loop.start;
    } else if (this.beat >= this.duration) this.beat = 0;
    this.playing = true;
    this.from = this.beat;
    this.startTime = this.piano.ctx.currentTime + .024;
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
    this.canvas.remove();
    this.piano?.ctx.close();
  }

  // Editor events. A drag is a single undoable change regardless of how many
  // pointermove events the browser dispatches.
  find(x, y) {
    if (x < LEFT || y < TOP || y >= this.height - FOOT) return null;
    const p = this.pitch(y), beat = this.at(x);
    let found;
    for (const n of this.notes) {
      if (n.p !== p || n.t > beat || n.t + n.d < beat) continue;
      if (n.id === this.selected) return n;
      if (!found || this.hand === 'all' || n.hand === this.hand) found = n;
    }
    return found;
  }
  nearEnd(n, x) { return this.x(n.t + n.d) - x < Math.min(8, n.d * this.unit * .35); }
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
    if (this.readOnly || this.notes.length < 2) return;
    this.notes = this.notes.filter(n => n.id !== id);
    this.selected = null;
    this.commit();
  }
  keydown(e) {
    if (e.metaKey || e.altKey || e.ctrlKey || this.readOnly) return;
    const n = this.notes.find(n => n.id === this.selected);
    if (!n || !['Delete','Backspace','ArrowUp','ArrowDown','ArrowLeft','ArrowRight'].includes(e.key)) return;
    e.preventDefault();
    e.stopPropagation();
    if (['Delete','Backspace'].includes(e.key)) return this.remove(n.id);
    const dir = ['ArrowUp','ArrowRight'].includes(e.key) ? 1 : -1;
    if (['ArrowUp','ArrowDown'].includes(e.key)) {
      n.p = clamp(n.p + dir * (e.shiftKey ? 12 : 1), 21, 108);
      this.audition(n);
    } else if (e.shiftKey) n.d = clamp(n.d + dir * .25, .25, Math.min(64, this.lastBeat - n.t));
    else n.t = clamp(snap(n.t + dir * .25), 0, this.lastBeat - n.d);
    this.focus(n.id);
    this.commit();
  }
  dblclick(e) {
    const [x, y] = this.locate(e);
    if (this.readOnly || this.notes.length >= 30000 || e.shiftKey || x < LEFT ||
        y < TOP || y >= this.height - FOOT || this.find(x, y)) return;
    const p = this.pitch(y), t = Math.max(0, snap(this.at(x)));
    if (t + .5 > this.lastBeat) return;
    const hand = this.hand !== 'all' ? this.hand : (p >= 60 ? 'R' : 'L');
    const id = globalThis.crypto?.randomUUID?.() || 'u' + Date.now().toString(36);
    const n = { id, t, d: .5, p, v: 82, hand };
    this.notes.push(n);
    this.selected = id;
    this.commit();
    this.audition(n);
  }
  pointerdown(e) {
    if (this.drag || !e.isPrimary) return;
    this.canvas.focus({ preventScroll: true });
    const [x, y] = this.locate(e);
    this.hover = null;
    const n = this.find(x, y), t = Math.max(0, snap(this.at(x)));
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
      if (y >= TOP) this.audition({ p: this.pitch(y), v: 88, d: .5 });
      return;
    } else if (e.shiftKey) {
      drag.type = 'range';
      this.range = { start: t, end: t + .25 };
    } else if (n) {
      this.selected = n.id;
      this.notifySelection();
      this.audition(n);
      if (!this.readOnly) {
        drag.type = this.nearEnd(n, x) ? 'resize' : 'move';
        drag.n = n;
        drag.original = { ...n };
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
      if (this.hover !== n) {
        this.hover = n;
        this.redraw();
      }
      this.canvas.style.cursor = y >= this.height - FOOT ? 'grab'
        : x < LEFT || y < TOP ? 'pointer' : e.shiftKey ? 'crosshair'
        : n && !this.readOnly ? this.nearEnd(n,x) ? 'ew-resize' : 'move' : 'default';
      return;
    }
    if (drag.id !== e.pointerId) return;
    const dx = x - drag.x, dy = y - drag.y;
    const t = Math.max(0, snap(this.at(x)));
    const delta = snap(dx / this.unit);
    const { n, original } = drag;
    switch (drag.type) {
      case 'scroll':
        this.scrubBar(x);
        break;
      case 'move': {
        const p = clamp(original.p - Math.round(dy / this.row), 21, 108);
        n.t = clamp(original.t + delta, 0, this.lastBeat - n.d);
        if (n.p !== p) {
          n.p = p;
          this.audition(n);
        }
        break;
      }
      case 'resize':
        n.d = clamp(original.d + delta, .25, Math.min(64, this.lastBeat - n.t));
        break;
      case 'range':
        this.range = { start: Math.min(t, drag.t), end: Math.max(drag.t, t, Math.min(t, drag.t) + .25) };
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
    const { n, original } = drag;
    if (drag.type === 'range') {
      const { start, end } = this.range;
      this.range = null;
      this.setLoop(start, end, this.loop.enabled);
      this.cb.range?.(start, end);
    } else if (drag.type === 'empty' && !drag.moved) {
      this.selected = null;
      this.notifySelection();
      this.seek(drag.t);
    } else if (n && (n.p !== original.p || n.t !== original.t || n.d !== original.d)) this.commit();
    this.redraw();
  }
  pointercancel(e) {
    if (this.drag?.id !== e.pointerId) return;
    if (this.drag.n) Object.assign(this.drag.n, this.drag.original);
    this.range = this.drag = null;
    this.redraw();
  }
  wheel(e) {
    e.preventDefault();
    const factor = e.deltaMode === 1 ? 14 : e.deltaMode === 2 ? this.height : 1;
    if (e.altKey) {
      const y = Math.max(0, this.locate(e)[1] - TOP);
      const p = this.top - y / this.row;
      this.row = clamp(this.row * Math.exp(-e.deltaY * factor * .0028), 5, 26);
      this.pan(this.left, p + y / this.row);
      return;
    }
    if (e.ctrlKey || e.metaKey) {
      return this.zoom(Math.exp(-e.deltaY * factor * .0028), Math.max(LEFT, this.locate(e)[0]));
    }
    if (e.shiftKey || Math.abs(e.deltaX) > Math.abs(e.deltaY)) {
      this.pan(this.left + (e.deltaX || e.deltaY) * factor / this.unit, this.top);
    } else {
      this.wheelOffset = (this.wheelOffset || 0) + e.deltaY * factor / Math.max(16, this.row);
      this.pan(this.left, this.top - Math.trunc(this.wheelOffset));
      this.wheelOffset %= 1;
    }
  }
  scrubBar(x) {
    this.pan((x - LEFT) / (this.width - LEFT) * (this.duration + 2) - this.visible / 2, this.top);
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
    const bottom = h - FOOT, dark = '#252824', rule = '#e7e6df';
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
    const visible = [], pressed = new Map();
    for (const n of this.notes) {
      if (n.t > left + this.visible || n.t + n.d < left) continue;
      if (this.playing && n.t <= this.beat && n.t + n.d > this.beat && (this.hand === 'all' || this.hand === n.hand)) {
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
      const y = this.y(p), active = pressed.get(p);
      if (black(p)) {
        box(LEFT, y, w - LEFT, row, '#f6f5f0');
        round(-3, y + .5, 31, row - 1, 2, active || '#363c39');
      } else {
        if (active) box(0, y, LEFT, row, active);
        box(0, y + row - 1, LEFT, 1, rule);
        if (p % 12 === 0 || row >= 17 && p % 12 === 5) {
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
    const sub = unit > 68 ? 4 : unit > 36 ? 2 : 1;
    for (let i = Math.floor(left * sub); i <= (left + this.visible) * sub; i++) {
      const t = i / sub, x = Math.round(this.x(t)), bar = !(t % 4);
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
      const x = this.x(start), length = (end - start) * unit;
      box(x, 0, length, bottom, '#23877e0e');
      box(x, 0, length, TOP, '#23877e12');
      box(x, 0, length, 2, '#23877e');
      for (const edge of [x, x + length]) box(edge, 0, 1, bottom, '#23877e78');
    }
    g.beginPath();
    g.rect(LEFT, TOP, w - LEFT, bottom - TOP);
    g.clip();
    const paintNote = n => {
      const selected = n.id === this.selected, active = pressed.has(n.p) && n.t <= this.beat && n.t + n.d > this.beat;
      const gap = row < 9 ? .4 : .85;
      const x = this.x(n.t) + .6, y = this.y(n.p) + gap;
      const width = Math.max(n.d * unit - 1.3, 2), height = row - 2 * gap;
      const audible = this.hand === 'all' || this.hand === n.hand;
      g.globalAlpha = audible || selected ? 1 : .21;
      if (selected) round(x - 2, y - 2, width + 4, height + 4, 4, dark);
      g.globalAlpha *= active || selected ? 1 : .65 + .35 * n.v / 127;
      round(x, y, width, height, 2.6, COLORS[n.hand] || COLORS.R);
      if (selected || active) {
        g.strokeStyle = '#ffffffbe';
        g.lineWidth = 1.5;
        g.stroke();
      }
      if (width >= 28 && height >= 10 && (selected || active || width > 49)) {
        g.fillStyle = '#ffffffeb';
        g.font = '600 ' + Math.min(10, height - 1) + 'px system-ui, sans-serif';
        g.fillText(label(n.p), x + 4, y + height / 2);
      }
      if (selected && width > 14) box(x + width - 5, y + 2, 1.7, height - 4, '#ffffffce');
      g.globalAlpha = 1;
    };
    let selected;
    for (const n of visible) {
      if (n.id === this.selected) selected = n;
      else paintNote(n);
    }
    if (selected) paintNote(selected);
    g.restore();
    const cursor = Math.round(this.x(this.beat)), accent = '#ce503f';
    if (cursor >= LEFT && cursor <= w) {
      box(cursor, 0, 1.45, bottom, accent);
      g.beginPath();
      g.moveTo(cursor - 5, 0);
      g.lineTo(cursor + 6, 0);
      g.lineTo(cursor + 6, 6);
      g.lineTo(cursor + .6, 12);
      g.lineTo(cursor - 5, 6);
      g.closePath();
      g.fillStyle = accent;
      g.fill();
    }
    const hint = this.drag?.n || this.hover;
    if (hint && this.y(hint.p) >= TOP && this.y(hint.p) < bottom) {
      const message = label(hint.p) + '   ·   ' + hint.d + ' 拍   ·   力度 ' + hint.v;
      g.font = '500 11px system-ui, sans-serif';
      const size = g.measureText(message).width + 18;
      const x = clamp(this.x(hint.t), LEFT + 2, w - size - 4);
      const y = this.y(hint.p) > TOP + 32 ? this.y(hint.p) - 29 : this.y(hint.p) + row + 4;
      round(x, y, size, 24, 5, '#252824ef');
      g.fillStyle = '#fffefa';
      g.fillText(message, x + 9, y + 12);
    }
    box(0, bottom, w, FOOT, '#faf9f5');
    box(0, bottom, w, 1, rule);
    const width = w - LEFT - 7, total = Math.max(this.visible, this.duration + 2);
    const thumb = Math.min(width, Math.max(12, width * this.visible / total));
    const offset = this.maxLeft ? left / this.maxLeft * (width - thumb) : 0;
    round(LEFT, bottom + 6, width, 7, 4, '#edede7');
    round(LEFT + offset, bottom + 6, thumb, 7, 4, '#afb7ac');
    box(LEFT + width * this.beat / total, bottom + 5, 2, 9, accent);
  }
}
