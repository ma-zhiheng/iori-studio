// One engraved page at a time. Page metadata comes from the layout engine:
// a variable number of measures (and systems) may fit each page.
const SVG = 'http://www.w3.org/2000/svg';
const within = (x, min, max) => Math.max(min, Math.min(max, x));
const parts = new Set(['primo', 'secondo']);

// Verovio uses local <use> references to musical glyphs. Never insert
// user-provided XML or a provider's response as HTML.
function parsePage(text) {
  const parsed = new DOMParser().parseFromString(text, 'image/svg+xml');
  const svg = parsed.documentElement;
  if (svg.namespaceURI !== SVG || svg.localName !== 'svg' || parsed.querySelector('parsererror')) {
    throw new Error('谱面格式无法识别，请重试或导出 PDF。');
  }
  for (const el of [svg, ...svg.querySelectorAll('*')]) {
    if (
      el.namespaceURI !== SVG ||
      /^(script|a|image|foreignObject|animate.*|set|discard)$/i.test(el.localName)
    ) {
      el.remove();
      continue;
    }
    for (const attr of [...el.attributes]) {
      if (
        /^on/i.test(attr.localName) ||
        (attr.localName === 'href' && !attr.value.startsWith('#')) ||
        (attr.localName === 'style' && /url\s*\(|@import/i.test(attr.value))
      ) {
        el.removeAttributeNode(attr);
      }
    }
    if (el.localName === 'style' && /@import|url\s*\(\s*['"]?(?:https?:|\/\/)/i.test(el.textContent))
      el.remove();
  }
  return document.importNode(svg, true);
}

// The generated score contains its own font/glyph styles. Isolate those
// rules from the rest of the editor, including the toolbar SVG icons.
const PAGE_CSS = `
  :host {display:block; width:100%; margin:auto; background:white; color:#242c28;
    box-shadow:0 2px 10px #17332f12; padding:3%; box-sizing:border-box; border-radius:4px}
  :host > svg {display:block; width:100% !important; height:auto !important; overflow:visible}
  .measure[data-t],.note[data-t]{cursor:pointer}
  .measureHit {fill:transparent; pointer-events:all}
  .measure:hover > .measureHit {fill:#f1f6f3}
  .measure.atBeat > .measureHit {fill:#e2f3eb}
  .note[data-id]:hover,.note[data-id]:hover * {fill:#207d70 !important;color:#207d70 !important}
  .note.picked,.note.picked * {fill:#d06236 !important;color:#d06236 !important}
  .measure:focus-visible{outline:2px solid #23877e}
`;

export class Notation {
  constructor(element, callbacks) {
    this.el = element;
    this.cb = callbacks;
    this.page = this.pages = 1;
    this.beat = 0;
    this.zoom = 1;
    this.source = this.playing = this.visible = false;
    this.follow = true;
    this.cache = new Map();
    this.bounds = new Map();
    this.el.hidden = true;
    this.el.classList.add('nt-view');
    this.el.innerHTML = `
      <div class="nt-tools">
        <select data-ui="part" aria-label="显示分谱"></select>
        <button type="button" data-ui="prev" aria-label="上一页">‹</button>
        <label><input data-ui="number" aria-label="页码" type="number" min="1" value="1">
          <span data-ui="pages">/ 1</span></label>
        <button type="button" data-ui="next" aria-label="下一页">›</button>
        <button type="button" data-ui="follow" class="active" aria-pressed="true">跟随播放</button>
        <span class="nt-space"></span>
        <button type="button" data-ui="smaller" aria-label="缩小乐谱">−</button>
        <button type="button" data-ui="scale" title="恢复适合宽度">100%</button>
        <button type="button" data-ui="larger" aria-label="放大乐谱">＋</button>
        <button type="button" data-ui="close" title="收起乐谱" aria-label="收起乐谱">×</button>
      </div>
      <div class="nt-scroll">
        <div class="nt-size"><div class="nt-paper"></div></div>
      </div>
      <div class="nt-footer">
        <span data-ui="message" role="status"></span>
        <button type="button" data-ui="retry" hidden>重新排版</button>
      </div>`;
    this.ui = Object.fromEntries(
      [...this.el.querySelectorAll('[data-ui]')].map((x) => [x.dataset.ui, x]),
    );
    this.scroller = this.el.querySelector('.nt-scroll');
    this.paper = this.el.querySelector('.nt-paper');
    this.shadow = this.paper.attachShadow({ mode: 'open' });
    this.shadow.addEventListener('click', (e) => this.pick(e.target));
    this.shadow.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        this.pick(e.target);
        e.preventDefault();
      }
    });
    const u = this.ui;
    u.close.onclick = () => {
      this.show(false);
      this.cb.close?.();
    };
    u.prev.onclick = () => this.navigate(this.page - 1);
    u.next.onclick = () => this.navigate(this.page + 1);
    u.number.onchange = () => this.navigate(+u.number.value);
    u.number.onkeydown = (e) => {
      if (e.key === 'Enter') u.number.blur();
    };
    u.follow.onclick = () => this.setFollowing(!this.follow);
    u.part.onchange = () => {
      this.source = u.part.value === 'source';
      this.part = parts.has(u.part.value) ? u.part.value : null;
      this.reset();
      this.request(1);
    };
    u.retry.onclick = () => this.request(this.page);
    u.smaller.onclick = () => this.scale(this.zoom - 0.15);
    u.larger.onclick = () => this.scale(this.zoom + 0.15);
    u.scale.onclick = () => this.scale(1);
    this.scale(1);
  }
  scale(scale) {
    this.zoom = within(Math.round(scale * 100) / 100, 0.7, 2.8);
    this.el.querySelector('.nt-size').style.width = this.zoom * 100 + '%';
    this.ui.scale.textContent = Math.round(this.zoom * 100) + '%';
    this.ui.smaller.disabled = this.zoom <= 0.7;
    this.ui.larger.disabled = this.zoom >= 2.8;
  }
  load(score, { sourceAvailable = false, projectId = score.title } = {}) {
    const fresh = projectId !== this.projectId;
    this.projectId = projectId;
    const duet = score.settings?.mode === 'duet';
    const choice = fresh ? '' : this.ui.part.value;
    const opts = [['', duet ? '四手总谱' : '改编谱']];
    if (duet) opts.push(['primo', '第一声部'], ['secondo', '第二声部']);
    if (sourceAvailable) opts.push(['source', '原曲总谱']);
    this.ui.part.replaceChildren(...opts.map(([value, name]) => new Option(name, value)));
    this.ui.part.value = opts.some(([v]) => v === choice) ? choice : '';
    this.source = this.ui.part.value === 'source';
    this.part = parts.has(this.ui.part.value) ? this.ui.part.value : null;
    this.score = score;
    if (fresh) {
      this.follow = true;
      this.activeId = null;
      this.page = 1;
      this.setFollowing(true, false);
    }
    const current = this.page;
    this.reset();
    // Coalesce rapid MIDI edits, and avoid any rendering until shown.
    if (this.visible) this.timer = setTimeout(() => this.request(current, true), 230);
  }
  show(value = true) {
    this.visible = !!value;
    this.el.hidden = !this.visible;
    if (!this.visible) this.stop();
    else if (this.score) this.request(this.page);
  }
  destroy() {
    this.reset();
    this.el.replaceChildren();
  }
  reset() {
    this.stop();
    this.cache.clear();
    this.bounds.clear();
    this.starts = null;
    this.measures = [];
    this.activeMeasure = null;
    this.svg = null;
    this.failed = false;
    this.highlighted = null;
  }
  stop() {
    clearTimeout(this.timer);
    this.requesting?.abort();
    this.requesting = null;
    this.el.classList.remove('nt-pending');
  }
  navigate(num) {
    this.setFollowing(false);
    this.request(within(Math.round(num || 1), 1, this.pages));
  }
  setFollowing(enabled, now = true) {
    this.follow = enabled;
    this.ui.follow.classList.toggle('active', enabled);
    this.ui.follow.setAttribute('aria-pressed', String(enabled));
    if (enabled && now) this.highlight(true);
  }
  async request(page, maintainScroll = false) {
    this.stop();
    if (!this.score || !this.visible) return;
    const u = this.ui;
    const controller = (this.requesting = new AbortController());
    const { signal } = controller;
    this.el.classList.add('nt-pending');
    u.message.textContent = '正在排版…';
    u.retry.hidden = true;
    this.failed = false;
    let ready = false;
    try {
      let raw = this.cache.get(page);
      if (!raw)
        raw = await this.cb.fetchPage({
          page,
          signal,
          score: this.score,
          source: this.source,
          part: this.part,
        });
      if (typeof raw?.text === 'function') raw = await raw.text();
      if (signal.aborted) return;
      const svg = parsePage(raw);
      const { pages, page: actual, start, end } = svg.dataset;
      if (!(+pages >= 1 && +actual >= 1 && +actual <= +pages && +end > +start)) {
        throw new Error('未能读取页码和小节，建议重试。');
      }
      this.page = +actual;
      this.pages = +pages;
      this.starts = svg.dataset.starts?.split(',').map(Number);
      this.bounds.set(this.page, [+start, +end]);
      this.cache.set(this.page, raw);
      if (this.cache.size > 4) this.cache.delete(this.cache.keys().next().value);
      this.mount(svg, maintainScroll);
      u.number.value = this.page;
      u.number.max = this.pages;
      u.pages.textContent = '/ ' + this.pages;
      u.prev.disabled = this.page <= 1;
      u.next.disabled = this.page >= this.pages;
      u.message.textContent = this.source
        ? '原曲估计谱 · 点击乐段定位，修改请切回改编谱。'
        : '点击小节定位，点击音符在卷帘中选中。';
      ready = true;
    } catch (e) {
      if (signal.aborted) return;
      this.failed = true;
      this.page = page;
      this.svg = null;
      this.shadow.replaceChildren();
      this.measures = [];
      u.message.textContent = e.message || '暂时无法排版，卷帘和编辑内容仍可使用。';
      u.retry.hidden = false;
    } finally {
      if (this.requesting === controller) this.stop();
    }
    if (ready) this.highlight(!maintainScroll);
  }
  mount(svg, maintainScroll) {
    const css = document.createElement('style');
    css.textContent = PAGE_CSS;
    this.shadow.replaceChildren(css, svg);
    this.svg = svg;
    this.highlighted = null;
    this.activeMeasure = null;
    this.measures = [...svg.querySelectorAll('g.measure[data-t]')];
    // Read all bounding boxes before inserting hit areas to avoid layout
    // thrashing. Transparent boxes also make rests and empty staves clickable.
    const boxes = this.measures.map((m) => m.getBBox());
    this.measures.forEach((m, i) => {
      m.setAttribute('tabindex', '0');
      m.setAttribute('role', 'button');
      m.setAttribute('aria-label', '前往第 ' + m.dataset.measure + ' 小节');
      const b = boxes[i];
      if (b.width <= 0 || b.height <= 0) return;
      const rect = document.createElementNS(SVG, 'rect');
      rect.setAttribute('class', 'measureHit');
      for (const k of ['x', 'y', 'width', 'height']) rect.setAttribute(k, b[k]);
      m.prepend(rect);
    });
    if (!maintainScroll) this.scroller.scrollTop = this.scroller.scrollLeft = 0;
    this.focus(this.activeId);
  }
  pick(target) {
    if (this.requesting || !this.svg?.contains(target)) return;
    const note = target.closest('.note[data-t]');
    const item = note || target.closest('.measure[data-t]');
    if (!item) return;
    this.cb.seek?.(+item.dataset.t);
    if (note?.dataset.id && !this.source) {
      this.focus(note.dataset.id);
      this.cb.select?.(note.dataset.id);
    }
  }
  focus(id) {
    this.activeId = id;
    this.highlighted?.classList.remove('picked');
    this.highlighted = null;
    if (this.svg && !this.source && id != null) {
      this.highlighted = this.svg.querySelector('g.note[data-id="' + CSS.escape(String(id)) + '"]');
      this.highlighted?.classList.add('picked');
    }
  }
  time(beat, playing) {
    const changed = Math.floor(beat / 4) !== Math.floor(this.beat / 4) || playing !== this.playing;
    this.beat = beat;
    this.playing = playing;
    if (this.visible && changed) this.highlight();
  }
  highlight(force = false) {
    if (!this.visible || this.requesting || this.failed || !this.svg) return;
    const beat = this.beat;
    const [start, end] = this.bounds.get(this.page);
    if (this.follow && (beat < start || beat >= end)) {
      // A seek to the coda must not trigger one request per intervening page.
      const known = [...this.bounds].find(([, [a, b]]) => beat >= a && beat < b);
      const next =
        this.starts?.length === this.pages
          ? this.starts.filter((t) => t <= beat).length
          : known
            ? known[0]
            : beat < start
              ? this.page - 1
              : this.page + 1;
      if (next >= 1 && next <= this.pages && next !== this.page) {
        this.request(next);
        return;
      }
    }
    const m = this.measures.find((x) => +x.dataset.t <= beat && beat < +x.dataset.t + 4);
    if (m !== this.activeMeasure || force) {
      this.activeMeasure?.classList.remove('atBeat');
      this.activeMeasure = m;
      m?.classList.add('atBeat');
      if (!m || !this.follow) return;
      const box = m.getBoundingClientRect(),
        windowRect = this.scroller.getBoundingClientRect();
      if (box.top < windowRect.top + 8 || box.bottom > windowRect.bottom - 8) {
        this.scroller.scrollTop += box.top - windowRect.top - 28;
      }
      if (box.left < windowRect.left || box.right > windowRect.right) {
        this.scroller.scrollLeft += box.left - windowRect.left - 12;
      }
    }
  }
}
