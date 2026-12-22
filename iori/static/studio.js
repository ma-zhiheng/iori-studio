import { Drafts } from './drafts.js';
import { Notation } from './notation.js';
import { delivery } from './delivery.js';
import { Roll } from './roll.js';

const $ = (id) => document.getElementById(id);
const text = (id, s) => ($(id).textContent = s);
const show = (id, yes) => ($(id).hidden = !yes);
const val = (id) => $(id).value;
const paths = {
  folder: 'M3 6h7l2 2h9v12H3z M3 11h18',
  plus: 'M12 4v16M4 12h16',
  minus: 'M4 12h16',
  settings: 'M3 7h4m5 0h9M3 17h9m5 0h4M7 4h5v6H7zM12 14h5v6h-5z',
  download: 'M12 3v12m-5-5 5 5 5-5M4 16v5h16v-5',
  undo: 'M8 5 3 10l5 5M3 10h12a5 5 0 0 1 0 10h-2',
  redo: 'M16 5l5 5-5 5m5-5H9a5 5 0 0 0 0 10h2',
  save: 'M4 4h13l3 3v13H4zM8 4v6h8V4M8 20v-6h8v6',
  history: 'M3 5v6h6M3 11a9 9 0 1 1 1 6M12 7v5l3 2',
  start: 'M5 5v14M19 5 8 12l11 7z',
  play: 'M6 4 20 12 6 20z',
  pause: 'M8 5v14M16 5v14',
  wave: 'M3 10v4m4-8v12m5-15v18m5-14v10m4-7v4',
  loop: 'M17 2l4 4-4 4M21 6H7a4 4 0 0 0-4 4v2m4 10-4-4 4-4m-4 4h14a4 4 0 0 0 4-4v-2',
  score: 'M8 17V5l12-2v12M8 9l12-2M8 17a3 2 0 1 1-6 0 3 2 0 0 1 6 0M20 15a3 2 0 1 1-6 0 3 2 0 0 1 6 0',
  help: 'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M9 9a3 3 0 1 1 5 2c-2 1-2 2-2 3M12 17v.1',
  message: 'M4 4h16v13H9l-5 4z',
  spark: 'M10 4q1 8 8 9-7 1-8 9-1-8-8-9 7-1 8-9ZM19 2v6m-3-3h6',
  close: 'M5 5l14 14M19 5 5 19',
};
const icon = (name) =>
  '<svg aria-hidden="true" viewBox="0 0 24 24" fill="' +
  (name === 'play' ? 'currentColor' : 'none') +
  '" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round"><path d="' +
  paths[name] +
  '"/></svg>';
document
  .querySelectorAll('[data-ico]')
  .forEach((b) => b.insertAdjacentHTML('afterbegin', icon(b.dataset.ico)));
const esc = (s) =>
  String(s ?? '').replace(
    /[&<>"']/g,
    (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c],
  );
const styles = { anime: '动漫', classical: '古典', minimal: '极简', lyrical: '抒情', jazz: '爵士' };
const levels = { easy: '入门', medium: '中级', hard: '高级' };
const colors = { R: '#23877e', L: '#df8052', R2: '#736bb3', L2: '#bc668e' };
const names = { all: '全部', R: '右手', L: '左手', R2: 'Ⅱ 右手', L2: 'Ⅱ 左手' };
const hands = () => (score.settings.mode === 'duet' ? Object.keys(names) : ['all', 'R', 'L']);
const handOptions = (all) =>
  hands()
    .slice(all ? 0 : 1)
    .map((h) => '<option value="' + h + '">' + names[h] + '</option>')
    .join('');
const time = (sec) =>
  [Math.floor(sec / 60), Math.floor(sec % 60)].map((x) => String(x).padStart(2, '0')).join(':');
const dateLabel = (unix) =>
  new Date(unix * 1000).toLocaleString('zh-CN', { dateStyle: 'short', timeStyle: 'short' });
const base = () => '/api/projects/' + doc.id;
let doc,
  score,
  config = {},
  changed = false,
  preview = null,
  version = null,
  alt = false,
  loading = false;
let stack = [],
  future = [],
  range = [0, 16],
  loop = false,
  toastId,
  roll,
  cue = null,
  snapshot;
const drafts = new Drafts();
const original = new Audio();
original.preload = 'none';

function toast(msg) {
  let t = $('toast');
  (document.querySelector('dialog[open]') || document.body).append(t);
  text('toast', msg);
  show('toast', true);
  clearTimeout(toastId);
  toastId = setTimeout(() => show('toast', false), 5200);
}
async function task(title, fn) {
  if (loading) return;
  loading = true;
  const busy = $('busy');
  (document.querySelector('dialog[open]') || document.body).append(busy);
  busy.querySelector('strong').textContent = title;
  show('busy', true);
  try {
    return await fn();
  } catch (err) {
    toast(err.message || '无法完成，请确认本地服务正在运行。');
  } finally {
    show('busy', false);
    loading = false;
  }
}
async function api(path, body, method, raw = false) {
  const options = { headers: { 'x-iori': 'studio' }, method: method || (body ? 'POST' : 'GET') };
  if (body instanceof FormData) options.body = body;
  else if (body) {
    options.headers['Content-Type'] = 'application/json';
    options.body = JSON.stringify(body);
  }
  const res = await fetch(path, options);
  if (!res.ok) {
    const problem = await res.json().catch(() => ({}));
    throw Object.assign(new Error(problem.detail || '操作失败，请检查输入或本地服务。'), {
      status: res.status,
    });
  }
  return raw ? res : res.json();
}
function sheet(title, html) {
  text('heading', title);
  $('body').innerHTML = html;
  if (!$('sheet').open) $('sheet').showModal();
}
document.querySelectorAll('button.close').forEach((b) => (b.onclick = () => b.closest('dialog').close()));
document.querySelectorAll('dialog').forEach(
  (d) =>
    (d.oncancel = (e) => {
      if (loading) e.preventDefault();
    }),
);
function tab(id) {
  for (const b of document.querySelectorAll('[data-tab]')) {
    const yes = b.dataset.tab === id;
    b.classList.toggle('active', yes);
    show(b.dataset.tab, yes);
  }
}
document.querySelectorAll('[data-tab]').forEach((b) => (b.onclick = () => tab(b.dataset.tab)));

function protect() {
  if (preview) {
    toast('请先采纳或放弃当前试听版。');
    return false;
  }
  return !changed || confirm('当前仍有未保存的编辑。放弃这些编辑并继续？');
}
window.onbeforeunload = (e) => {
  if (changed || preview) {
    e.preventDefault();
    e.returnValue = true;
  }
};
function buttons() {
  const frozen = !!(preview || version);
  roll.readOnly = frozen;
  for (const id of ['prompt', 'note', 'revise', 'tempo', 'versions']) $(id).disabled = frozen;
  $('save').disabled = frozen || !changed;
  $('undo').disabled = frozen || !stack.length;
  $('redo').disabled = frozen || !future.length;
  text(
    'state',
    version
      ? '历史版本 v' + version
      : preview
        ? alt
          ? '试听 A · 原版'
          : '试听 B · 提案'
        : changed
          ? '尚未保存'
          : 'v' + doc.rev + ' · 已保存在本机',
  );
  show('proposal', frozen);
  show('decision', !!preview && !version);
  for (const b of $('segments').children) b.disabled = frozen;
  if (frozen) {
    $('hearA').classList.toggle('active', alt);
    $('hearB').classList.toggle('active', !alt);
    text('accept', version ? '恢复为新版' : '采纳 B');
    text('reject', version ? '返回' : '放弃');
  }
  $('export').disabled = frozen;
  for (const b of $('suggestions').children) b.disabled = frozen;
  for (const id of ['first', 'last', 'all', 'hand']) $(id).disabled = frozen;
  for (const b of $('log').querySelectorAll('button')) b.disabled = frozen;
}
function setDoc(data, reset = false) {
  show('workspace', true);
  show('welcome', false);
  show('export', true);
  stop();
  if (doc && changed) drafts.discard(doc);
  doc = data;
  score = structuredClone(data.score);
  changed = false;
  stack = [];
  future = [];
  preview = version = null;
  cue = null;
  alt = false;
  if (reset) {
    loop = false;
    $('loop').classList.remove('active');
    roll.solo('all');
    original.removeAttribute('src');
    original.load();
    loadSources();
    $('prompt').value = '';
    $('hand').innerHTML = handOptions(true);
    tab('assistant');
  }
  roll.focus(null);
  roll.load(score);
  if (reset) roll.seek(0);
  show('orig', doc.audio);
  segmentBar();
  setRange(...(reset ? [0, Math.min(16, roll.barLength)] : range));
  drawHands();
  inspect(null);
  refresh();
  renderLog();
  renderInfo();
  buttons();
}
async function openStored(data) {
  setDoc(data, true);
  const pending = await drafts.get(data);
  if (!pending || doc !== data || changed || preview) return;
  sheet(
    '发现未保存的校订',
    '<p>浏览器在 ' +
      esc(new Date(pending.savedAt).toLocaleString('zh-CN')) +
      ' 留下了 ' +
      pending.notes.length +
      ' 个音符的草稿。找回后可先试听，确认再保存为新版本。</p>' +
      '<div class="row"><button id="forgetDraft" class="border">放弃草稿</button><span class="grow"></span><button class="primary" id="getDraft">找回草稿</button></div>',
  );
  $('getDraft').onclick = () => {
    edit(pending.notes, pending.bpm);
    $('sheet').close();
  };
  $('forgetDraft').onclick = () => {
    drafts.discard(data);
    $('sheet').close();
  };
}
function drawHands() {
  $('hands').innerHTML = hands()
    .map(
      (h) =>
        '<button data-hand="' +
        h +
        '" class="' +
        (roll.hand === h ? 'active' : '') +
        '">' +
        (colors[h] ? '<i style="--dot:' + colors[h] + '"></i>' : '') +
        names[h] +
        '</button>',
    )
    .join('');
  for (const b of $('hands').children)
    b.onclick = () => {
      original.pause();
      roll.solo(b.dataset.hand);
      drawHands();
    };
}
function refresh() {
  sheetPreview.load(
    { ...score, notes: roll.notes, bpm: roll.bpm },
    { sourceAvailable: !!score.tracks?.length, projectId: doc.id },
  );
  const cfg = score.settings;
  text('title', score.title);
  document.title = score.title + ' · Iori Studio';
  text(
    'meta',
    [
      cfg.mode === 'duet' ? '四手联弹' : '钢琴独奏',
      styles[cfg.style],
      levels[cfg.difficulty],
      Math.ceil(roll.duration / 4) + ' 小节',
      roll.notes.length.toLocaleString() + ' 音符',
    ].join('   /   '),
  );
  $('tempo').value = roll.bpm;
  text('total', time(roll.duration / roll.bps));
  overview();
  const issues = preview && !alt ? preview.issues : doc.issues;
  text('count', changed ? '·' : issues.length);
  $('checks').innerHTML = changed
    ? '<p>保存版本后将重新检查乐谱。</p>'
    : '<strong>' +
      (issues.length ? '建议复核 ' + issues.length + ' 处' : '当前规则未发现异常') +
      '</strong><p class="muted">按实际持键检查跨度、碰撞和大跳。踏板延音不计作持键，实际手感仍需试弹。</p>' +
      issues
        .slice(0, 200)
        .map(
          (i) =>
            '<div class="entry"><button class="link" data-at="' +
            Number(i.t) +
            '">第 ' +
            (1 + Math.floor(i.t / 4)) +
            ' 小节 · ' +
            esc(names[i.hand] || i.hand) +
            '</button><p>' +
            esc(i.message) +
            '</p></div>',
        )
        .join('');
  $('checks')
    .querySelectorAll('button')
    .forEach(
      (b) =>
        (b.onclick = () => {
          original.pause();
          roll.seek(+b.dataset.at);
        }),
    );
}
const capabilities = {};
const instruments = {
  vocals: '人声',
  piano: '钢琴',
  guitar: '吉他',
  bass: '贝斯',
  drums: '鼓组',
  other: '其他乐器',
};
const sheetPreview = new Notation($('notation'), {
  async fetchPage({ page, source, part, signal, score }) {
    const body = {
      base: version && !alt ? version : doc.rev,
      page,
      source,
      part,
      notes: source ? undefined : score.notes,
      bpm: score.bpm,
    };
    const response = await fetch(base() + '/sheet', {
      method: 'POST',
      signal,
      headers: { 'x-iori': 'studio', 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    if (!response.ok)
      throw new Error((await response.json().catch(() => ({}))).detail || '排版出错，请检查音符。');
    return response.text();
  },
  seek(beat) {
    original.pause();
    roll.seek(beat);
  },
  select(id) {
    roll.focus(id);
    inspect(roll.notes.find((n) => n.id === id));
  },
  close() {
    $('print').classList.remove('active');
  },
});
$('print').onclick = () => {
  sheetPreview.show(!sheetPreview.visible);
  $('print').classList.toggle('active', sheetPreview.visible);
  if (sheetPreview.visible) $('notation').scrollIntoView({ block: 'nearest' });
};
function segmentBar() {
  const parts = score.sections || [],
    bar = $('segments');
  show('segments', parts.length > 0);
  bar.replaceChildren(
    ...parts.map((section) => {
      const b = document.createElement('button');
      b.innerHTML = '<span>' + esc(section.id) + '</span>' + esc(section.label);
      b.dataset.role = section.role;
      b.dataset.a = section.start;
      b.dataset.b = section.end;
      b.title =
        '选择第 ' +
        (Math.floor(section.start / 4) + 1) +
        '–' +
        Math.ceil(section.end / 4) +
        ' 小节 · 自动推测乐段';
      b.onclick = () => {
        if (preview || version) return;
        stop();
        setRange(section.start, section.end);
        roll.seek(section.start);
        tab('assistant');
      };
      return b;
    }),
  );
}
function loadSources() {
  const tracks = doc.stems || [];
  $('stem').replaceChildren(
    new Option('原曲混音', ''),
    ...tracks.map((k) => new Option(instruments[k], k)),
  );
  show('stem', doc.audio && !!tracks.length);
  if (doc.audio) original.src = base() + '/audio';
}
$('stem').onchange = () => {
  const playing = !original.paused;
  original.pause();
  original.src = base() + '/audio' + (val('stem') ? '?track=' + encodeURIComponent(val('stem')) : '');
  if (playing) $('orig').click();
};
function editableInfo() {
  if (preview || version) {
    toast('请先结束试听。');
    return;
  }
  sheet(
    '作品与署名',
    '<form id="credits"><label>作品名<input required maxlength="100" id="editTitle"></label>' +
      '<label>原曲作者<input maxlength="100" id="editComposer"></label>' +
      '<label>钢琴改编<input maxlength="100" id="editArranger"></label><button class="primary">保存署名</button></form>',
  );
  $('editTitle').value = score.title;
  $('editComposer').value = score.composer || '';
  $('editArranger').value = score.arranger || '';
  $('credits').onsubmit = (e) => {
    e.preventDefault();
    task('保存作品信息', async () => {
      await save('作品与署名', {
        title: val('editTitle').trim(),
        credits: { composer: val('editComposer'), arranger: val('editArranger') },
      });
      $('sheet').close();
    });
  };
}
function renderInfo() {
  const s = score.settings,
    d = score.diagnostics || {},
    tracks = score.tracks || [];
  const modes = {
    stems: '导入分轨',
    demucs: 'Demucs 六轨分离',
    midi: 'MIDI 多轨',
    mix: '混音估计',
    demo: '原创小品',
    snapshot: '工程快照',
  };
  const values = [
    ['原曲作者', score.composer || '—'],
    ['钢琴改编', score.arranger || '—'],
    ['分析方式', modes[d.mode] || '初版分析'],
    [
      '原速 / 第一拍',
      (score.sourceBpm || score.bpm) + ' BPM / ' + Number(score.offset || 0).toFixed(2) + ' s',
    ],
    ['初始旋律', score.lead + ' 个音符'],
    ['最大手距', s.span + ' 半音'],
    ['密度 / 力度', s.density + ' / ' + s.energy],
    ['旋律保留 / 独立性', (s.fidelity ?? 88) + ' / ' + (s.independence ?? 45)],
    ['延音踏板', s.pedal ? '每 ' + (s.pedal_beats || 2) + ' 拍' : '关'],
  ];
  $('info').innerHTML =
    '<div class="row"><strong>作品信息</strong><button id="creditBtn" class="link">编辑署名</button></div>' +
    '<dl>' +
    values.map(([k, v]) => '<dt>' + k + '</dt><dd>' + esc(v) + '</dd>').join('') +
    '</dl>' +
    (tracks.length
      ? '<strong>原曲音轨 · ' +
        tracks.length +
        '</strong>' +
        tracks
          .map(
            (t) =>
              '<div class="track-line"><span>' +
              esc(t.name) +
              '</span>' +
              '<meter min="0" max="1" value="' +
              Number(t.confidence || 0) +
              '" title="相对置信度"></meter>' +
              t.notes.length +
              ' 音</div>',
          )
          .join('') +
        '<p class="muted">条形图显示相对置信度，需对照原曲检查音高与起拍。</p>'
      : '') +
    (d.warnings || []).map((w) => '<p class="muted">' + esc(w) + '</p>').join('') +
    '<strong>改编思路</strong><p>' +
    esc(score.prompt || '按面板参数改编') +
    '</p><p class="muted">' +
    esc(score.summary) +
    '</p>' +
    '<details><summary>查看规划与校订过程</summary><ol>' +
    score.trace.map((t) => '<li>' + esc(t) + '</li>').join('') +
    '</ol></details>' +
    '<strong>参考作品 · 权重 ' +
    (s.reference_strength ?? 50) +
    '</strong>' +
    (score.references
      .map(
        (r) =>
          '<div class="entry">' +
          esc(r.name) +
          '<p class="muted">' +
          r.density.toFixed(1) +
          ' 音符/拍 · 分解型起音 ' +
          Math.round(r.arpeggio * 100) +
          '%' +
          (r.motifs?.length ? ' · ' + r.motifs.length + ' 组织体' : '') +
          (r.pair ? '<br>' + esc(pairSummary(r)) : '') +
          '</p></div>',
      )
      .join('') || '<p class="muted">未使用外部参考谱</p>');
  $('creditBtn').onclick = editableInfo;
  for (const receipt of [...(score.receipts || [])].reverse().slice(0, 10)) {
    const d = receipt.diff;
    const steps = {
      local: '本地规则',
      inspect: '查谱',
      audit: '检查',
      propose: '提案',
      rejected: '拒绝',
      finish: '完成',
    };
    const el = document.createElement('details');
    el.innerHTML =
      '<summary>v' +
      receipt.base +
      ' → v' +
      receipt.rev +
      ' · ' +
      d.hands.map((h) => names[h]).join(' / ') +
      '</summary>' +
      '<p>' +
      receipt.tools.map((t) => steps[t]).join(' → ') +
      '</p><p class="muted">新增 ' +
      d.added +
      ' · 移除 ' +
      d.removed +
      ' · 调整 ' +
      d.modified +
      '<br>音高 ' +
      d.pitch +
      ' · 力度 ' +
      d.velocity +
      ' · 起拍 ' +
      d.onset +
      ' · 时值 ' +
      d.duration +
      '</p>';
    $('info').append(el);
  }
}
function renderLog() {
  const items = score.comments.slice().reverse();
  text('logcount', items.length + ' 条');
  $('log').innerHTML =
    items
      .map(
        (m, i) =>
          '<div class="entry"><button class="link" data-i="' +
          i +
          '">第 ' +
          (Math.floor(m.start / 4) + 1) +
          '–' +
          Math.ceil(m.end / 4) +
          ' 小节 · ' +
          names[m.hand] +
          ' · v' +
          m.rev +
          '</button><p>' +
          esc(m.text) +
          '</p></div>',
      )
      .join('') || '<p class="muted">还没有留言。选中乐段后写下听感，或让助手先做一版供你比较。</p>';
  for (const b of $('log').querySelectorAll('button'))
    b.onclick = () => {
      original.pause();
      const m = items[+b.dataset.i];
      setRange(m.start, m.end);
      roll.seek(m.start);
      $('hand').value = m.hand;
      $('prompt').value = m.text;
    };
}
function setRange(start, end) {
  const max = roll.barLength;
  start = Math.max(0, Math.min(start, max - 0.25));
  end = Math.max(start + 0.25, Math.min(end, max));
  for (const b of $('segments').children)
    b.classList.toggle('active', start === +b.dataset.a && end === Math.min(max, +b.dataset.b));
  range = [start, end];
  roll.setLoop(start, end, loop);
  $('first').max = $('last').max = max / 4;
  $('first').value = Math.floor(start / 4) + 1;
  $('last').value = Math.ceil(end / 4);
  text('region', time(start / roll.bps) + ' – ' + time(end / roll.bps) + '　·　' + (end - start) + ' 拍');
  overview();
}
function overview() {
  if (!roll || !doc) return;
  const canvas = $('overview'),
    w = canvas.clientWidth,
    h = canvas.clientHeight;
  const scale = window.devicePixelRatio || 1;
  canvas.width = w * scale;
  canvas.height = h * scale;
  snapshot = document.createElement('canvas');
  snapshot.width = canvas.width;
  snapshot.height = canvas.height;
  const g = snapshot.getContext('2d');
  g.scale(scale, scale);
  const factor = w / roll.barLength;
  g.fillStyle = '#f3f4ef';
  g.fillRect(0, 4, w, h - 8);
  g.fillStyle = '#e1eee7';
  g.fillRect(range[0] * factor, 4, (range[1] - range[0]) * factor, h - 8);
  const pp = roll.notes.map((n) => n.p),
    lo = Math.min(...pp),
    hi = Math.max(...pp);
  for (const n of roll.notes) {
    g.fillStyle = colors[n.hand];
    g.globalAlpha = 0.45 + n.v / 245;
    g.fillRect(
      n.t * factor,
      8 + ((hi - n.p) / (hi - lo || 1)) * (h - 19),
      Math.max(1, n.d * factor - 1.5),
      3,
    );
  }
  cursor(roll.beat);
}
function cursor(beat) {
  if (!snapshot) return;
  const c = $('overview'),
    g = c.getContext('2d'),
    x = (beat / roll.barLength) * c.width;
  g.clearRect(0, 0, c.width, c.height);
  g.drawImage(snapshot, 0, 0);
  g.fillStyle = '#163d37';
  g.fillRect(x, 0, 2 * devicePixelRatio, c.height);
  g.fillRect(x - 3, 0, 8, 5);
}
new ResizeObserver(overview).observe($('overview'));
$('overview').onclick = (e) => {
  original.pause();
  roll.seek((e.offsetX / e.currentTarget.clientWidth) * roll.barLength);
};
function tick(beat, playing) {
  if (!roll) return;
  sheetPreview.time(beat, playing || !original.paused);
  cursor(beat);
  text('time', time(beat / roll.bps));
  if ($('play').dataset.playing !== String(playing)) {
    $('play').innerHTML = icon(playing ? 'pause' : 'play');
    $('play').dataset.playing = playing;
  }
}
function stop() {
  original.pause();
  roll?.pause();
}
function play() {
  original.pause();
  if (roll.playing) roll.pause();
  else roll.play();
}
$('play').onclick = play;
$('rewind').onclick = () => {
  stop();
  roll.seek(loop ? range[0] : 0);
};
$('loop').onclick = () => {
  loop = !loop;
  $('loop').classList.toggle('active', loop);
  setRange(...range);
};
$('orig').onclick = async () => {
  if (!original.paused) {
    original.pause();
    return;
  }
  roll.pause();
  try {
    if (loop && (roll.beat < range[0] || roll.beat >= range[1])) roll.seek(range[0]);
    original.currentTime = (roll.beat / (score.sourceBpm || doc.score.bpm)) * 60 + score.offset;
    original.playbackRate = roll.rate;
    original.volume = roll.masterGain;
    await original.play();
  } catch {
    toast('浏览器无法试听此原始格式。可先转为 WAV 或 MP3。');
  }
};
original.onplay = () => $('orig').classList.add('active');
original.onpause = () => $('orig').classList.remove('active');
original.ontimeupdate = () => {
  if (original.paused || !doc) return;
  let t = Math.max(0, ((original.currentTime - score.offset) * (score.sourceBpm || doc.score.bpm)) / 60);
  if (loop && (t < range[0] - 0.05 || t >= range[1])) {
    t = range[0];
    original.currentTime = (t * 60) / (score.sourceBpm || doc.score.bpm) + score.offset;
  }
  roll.seek(t);
};
$('minus').onclick = () => roll.zoom(0.8);
$('plus').onclick = () => roll.zoom(1.25);
$('all').onclick = () => setRange(0, roll.barLength);
$('first').onchange = $('last').onchange = () => {
  original.pause();
  const a = Math.max(1, Math.round(+val('first'))),
    b = Math.max(a, Math.round(+val('last')));
  setRange((a - 1) * 4, b * 4);
  roll.seek(range[0]);
};
for (const b of $('suggestions').children) b.onclick = () => ($('prompt').value = b.textContent);
function inspect(n) {
  sheetPreview.focus(n?.id || null);
  const box = $('inspector');
  if (!n || preview || version) {
    box.innerHTML =
      '<span class="muted">' +
      (preview || version ? '试听时暂时锁定音符编辑。' : '点击音符编辑音高、时值、力度和声部。') +
      '</span>';
    return;
  }
  const pitch =
    ['C', 'C♯', 'D', 'D♯', 'E', 'F', 'F♯', 'G', 'G♯', 'A', 'A♯', 'B'][n.p % 12] +
    (Math.floor(n.p / 12) - 1);
  const field = (k, name, min, max, step = 1) =>
    '<label>' +
    name +
    '<input type="number" data-k="' +
    k +
    '" min="' +
    min +
    '" max="' +
    max +
    '" step="' +
    step +
    '" value="' +
    n[k] +
    '"></label>';
  box.innerHTML =
    '<b>' +
    pitch +
    '</b>' +
    field('p', '音高', 21, 108) +
    field('d', '时值 / 拍', 0.25, 64, 0.25) +
    field('v', '力度', 1, 127) +
    '<label>声部<select data-k="hand">' +
    handOptions(false) +
    '</select></label><button id="del" class="link">删除</button>';
  box.querySelector('select').value = n.hand;
  for (const f of box.querySelectorAll('[data-k]'))
    f.onchange = () => {
      if (!f.checkValidity() || !f.value) {
        inspect(n);
        return;
      }
      const k = f.dataset.k,
        x = k === 'hand' ? f.value : +f.value;
      edit(score.notes.map((m) => (m.id === n.id ? { ...m, [k]: x } : m)));
    };
  $('del').onclick = () => {
    if (score.notes.length > 1) {
      edit(score.notes.filter((m) => m.id !== n.id));
      inspect(null);
    }
  };
}
function swap(next, fromRoll = false) {
  score = next;
  changed = true;
  drafts.stage(doc, score);
  if (!fromRoll) roll.load(score);
  refresh();
  buttons();
  setRange(...range);
}
function edit(notes, bpm = score.bpm, fromRoll = false) {
  if (preview || version) return;
  stack.push(score);
  if (stack.length > 40) stack.shift();
  future = [];
  swap({ ...score, notes, bpm, settings: { ...score.settings, bpm } }, fromRoll);
}
$('undo').onclick = () => {
  if (stack.length) {
    future.push(score);
    swap(stack.pop());
  }
};
$('redo').onclick = () => {
  if (future.length) {
    stack.push(score);
    swap(future.pop());
  }
};
$('tempo').onchange = () => {
  const bpm = +val('tempo');
  if (bpm >= 20 && bpm <= 300 && (roll.duration * 60) / bpm <= 620) edit(score.notes, bpm);
  else {
    $('tempo').value = score.bpm;
    toast('速度需为 20–300 BPM，且总时长不能超过约 10 分钟。');
  }
};
document.addEventListener('keydown', (e) => {
  if (
    !doc ||
    loading ||
    document.querySelector('dialog[open]') ||
    e.target.matches('input,select,textarea,button')
  )
    return;
  if (e.code === 'Space') {
    e.preventDefault();
    play();
  }
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') {
    e.preventDefault();
    $(e.shiftKey ? 'redo' : 'undo').click();
  }
});
async function save(label = '手动校订', data = {}) {
  const saved = await api(base() + '/save', {
    base: doc.rev,
    label,
    ...(changed ? { notes: score.notes, bpm: score.bpm } : {}),
    ...data,
  });
  setDoc(saved);
}
$('save').onclick = () => task('正在保存', () => save());
function msg() {
  const s = val('prompt').trim();
  if (!s) throw new Error('请先填写修改要求或留言。');
  return { text: s, start: range[0], end: range[1], hand: val('hand') };
}
$('note').onclick = () =>
  task('记下你的想法', async () => {
    await save('乐段留言', { message: msg() });
    $('prompt').value = '';
  });
function previewState() {
  stop();
  alt = false;
  roll.focus(null);
  roll.load({ ...score, notes: preview.notes });
  roll.setComparison(score.notes);
  roll.seek(preview.start);
  inspect(null);
  refresh();
  buttons();
  text('reply', preview.reply);
  const d = preview.diff;
  text(
    'details',
    d
      ? '新增 ' +
          d.added +
          ' · 移除 ' +
          d.removed +
          ' · 调整 ' +
          d.modified +
          ' 个音符。A 为当前版，B 为候选版。'
      : preview.trace.join(' · '),
  );
  $('steps').innerHTML = preview.trace.map((x) => '<li>' + esc(x) + '</li>').join('');
  $('decision').open = false;
  $('proposal').scrollIntoView({ block: 'nearest' });
}
async function requestPreview(message, mode, project, revision) {
  const result = await api(project + '/preview', { base: revision, message, config: mode });
  preview = { ...result, message, start: message.start };
  previewState();
}
$('revise').onclick = () =>
  task('正在修改选区并复核手距', async () => {
    stop();
    const message = msg();
    if (changed) await save('修改前快照');
    const project = base(), revision = doc.rev;
    try {
      await requestPreview(message, config, project, revision);
    } catch (err) {
      if (err.status !== 400 || (!config.url && !config.local_model)) throw err;
      sheet(
        '这次没有生成试听版',
        '<p>' + esc(err.message) + '</p>' +
          '<p class="muted">可关闭窗口修改要求，或只在这一次用本地规则重试。选区与版本不变，不会再次调用模型。</p>' +
          '<button class="primary" id="retryRules">仅这次用本地规则</button>',
      );
      $('retryRules').onclick = () => {
        $('sheet').close();
        return task('用本地规则生成试听版', () => requestPreview(message, {}, project, revision));
      };
    }
  });
function hear(a) {
  alt = a;
  stop();
  roll.load(alt ? score : { ...score, notes: preview.notes, bpm: preview.bpm || score.bpm });
  if (!alt) roll.setComparison(score.notes);
  roll.seek(preview.start);
  buttons();
  refresh();
  roll.play();
}
$('hearA').onclick = () => hear(true);
$('hearB').onclick = () => hear(false);
$('accept').onclick = () =>
  task('保存新版本', async () => {
    if (version) await save('恢复 v' + version, { restore: version });
    else setDoc(await api(base() + '/proposals/' + preview.proposal + '/accept', { base: doc.rev }));
    $('prompt').value = '';
  });
$('reject').onclick = () => {
  if (preview?.proposal) api(base() + '/proposals/' + preview.proposal, null, 'DELETE').catch(() => {});
  setDoc(doc);
};
$('versions').onclick = () => {
  if (!protect()) return;
  sheet(
    '历史版本',
    doc.history
      .map(
        (r) =>
          '<button class="download" data-rev="' +
          r.rev +
          '"><span>v' +
          r.rev +
          ' · ' +
          esc(r.label) +
          '<small>' +
          dateLabel(r.created) +
          '</small></span>' +
          (r.rev === doc.rev ? '当前' : '试听') +
          '</button>',
      )
      .join(''),
  );
  for (const b of $('body').children)
    b.onclick = () =>
      task('正在读取', async () => {
        const v = +b.dataset.rev;
        if (v === doc.rev) {
          $('sheet').close();
          return;
        }
        const old = await api(base() + '?rev=' + v);
        $('sheet').close();
        setDoc(doc);
        tab('assistant');
        version = v;
        preview = {
          ...old.score,
          issues: old.issues,
          start: roll.beat,
          reply: '试听 v' + v,
          trace: ['恢复会创建新版本，原有历史仍保留。'],
        };
        previewState();
        roll.load(old.score);
        roll.setComparison(score.notes);
        refresh();
      });
};
$('library').onclick = () =>
  task('正在读取本机乐谱', async () => {
    const list = await api('/api/projects');
    sheet(
      '我的乐谱',
      '<button id="restoreFile" class="border">导入工程快照 · JSON</button> <button id="editMidi" class="border">校订钢琴 MIDI</button>' +
        list
          .map(
            (p) =>
              '<div class="row"><button class="download" data-id="' +
              p.id +
              '"><span style="white-space:normal;overflow-wrap:anywhere">' +
              esc(p.title) +
              '<small>v' +
              p.rev +
              ' · ' +
              dateLabel(p.updated) +
              '</small></span>打开</button>' +
              (p.id !== doc?.id
                ? '<button data-remove="' + p.id + '" data-rev="' + p.rev + '">删除</button>'
                : '') +
              '</div>',
          )
          .join('') +
        '<p class="muted">项目与原始音频保存在本机，只有点击保存版本的编辑会写入历史。切到其他作品后可删除旧项目。</p>',
    );
    $('restoreFile').onclick = importSnapshot;
    $('editMidi').onclick = () => {
      $('sheet').close();
      pickMidi();
    };
    $('body')
      .querySelectorAll('[data-id]')
      .forEach(
        (b) =>
          (b.onclick = () => {
            if (!protect()) return;
            task('正在打开', async () => {
              const data = await api('/api/projects/' + b.dataset.id);
              $('sheet').close();
              await openStored(data);
            });
          }),
      );
    $('body')
      .querySelectorAll('[data-remove]')
      .forEach(
        (b) =>
          (b.onclick = () => {
            if (confirm('永久删除此本机项目的所有版本、留言和项目内的音频副本？'))
              task('正在删除', async () => {
                await api('/api/projects/' + b.dataset.remove + '?rev=' + b.dataset.rev, null, 'DELETE');
                drafts.remove(b.dataset.remove);
                b.parentElement.remove();
                refreshJobs();
              });
          }),
      );
  });
$('new').onclick = () => {
  if (!protect()) return;
  stop();
  text(
    'explain',
    config.local_model
      ? '本机 AI 会根据改编想法规划乐段，留空时使用本地规则。'
      : config.url
        ? '改编想法会发给 ' + config.model + ' 进行规划。转谱与生成在本机完成。'
        : '本地规则识别风格、难度和密度等关键词。可在顶部切换助手模式。',
  );
  updateSeparation();
  $('compose').showModal();
  $('compose').scrollTop = 0;
};
$('roll').addEventListener('pointerdown', () => original.pause(), true);
const chosen = new Map();
function chips() {
  $('chosen').replaceChildren();
  for (const [id, name] of chosen) {
    const b = document.createElement('button');
    b.type = 'button';
    b.textContent = name + ' ×';
    b.className = 'active';
    b.onclick = () => {
      chosen.delete(id);
      chips();
    };
    $('chosen').append(b);
  }
}
function pairSummary(m) {
  const p = m.pair;
  return (
    '旋律对齐 ' +
    p.matched +
    ' / ' +
    p.source_bars +
    ' 小节，对齐指标 ' +
    p.confidence.toFixed(2) +
    '，八度叠加 ' +
    Math.round(p.overall.octave_doubling * 100) +
    '%。' +
    (p.hand_split === 'inferred' ? '左右手按音区估计，请复核。' : '') +
    (p.confidence < 0.5 ? '旋律匹配较弱，建议核对速度和起拍。' : '')
  );
}
$('learnPair').onclick = () =>
  task('对齐两份乐谱并分析织体', async () => {
    const a = $('pairSong').files[0],
      b = $('pairPiano').files[0],
      name = val('pairName').trim();
    if (!a || !b || !name) throw new Error('请提供原曲、对应改编 MIDI 和参考名称。');
    for (const id of ['pairBpm', 'pairOffset']) if (!$(id).reportValidity()) return;
    const form = new FormData();
    form.set('source', a);
    form.set('arrangement', b);
    form.set('name', name);
    if (val('pairBpm')) form.set('bpm', val('pairBpm'));
    if (val('pairOffset')) form.set('offset', val('pairOffset'));
    const result = await api('/api/pairs', form);
    chosen.set(result.id, result.name);
    chips();
    text('pairResult', pairSummary(result));
    for (const id of ['pairSong', 'pairPiano', 'pairName', 'pairBpm', 'pairOffset']) $(id).value = '';
  });
async function lookup() {
  const q = val('lookup').trim(),
    data = await api('/api/references?q=' + encodeURIComponent(q));
  const box = $('matches');
  box.replaceChildren();
  if (!data.length)
    box.textContent = q
      ? '没有符合条件的参考谱。'
      : '还没有索引。用 python -m iori.references "本地乐谱目录" 建立后点搜索。也可直接在上方导入。';
  for (const m of data) {
    const b = document.createElement('button');
    b.type = 'button';
    b.textContent = (m.pair ? '＋ 配对 · ' : '＋ ') + m.name + ' · ' + m.density.toFixed(1) + ' 音符/拍';
    if (m.pair) b.title = pairSummary(m);
    b.onclick = () => {
      chosen.set(m.id, m.name);
      chips();
    };
    box.append(b);
  }
}
$('find').onclick = () => task('搜索本地参考谱', lookup);
$('lookup').onkeydown = (e) => {
  if (e.key === 'Enter') {
    e.preventDefault();
    $('find').click();
  }
};
$('corpus').ontoggle = () => {
  if ($('corpus').open) $('find').click();
};
const fileHint = () => text('filename', $('source').files[0]?.name || '拖入一首歌，或点击选择文件');
$('source').onchange = fileHint;
$('drop').ondragover = (e) => {
  e.preventDefault();
  $('drop').classList.add('drag');
};
$('drop').ondragleave = () => $('drop').classList.remove('drag');
$('drop').ondrop = (e) => {
  e.preventDefault();
  $('drop').classList.remove('drag');
  if (e.dataTransfer.files.length !== 1) {
    toast('请一次导入一首歌。');
    return;
  }
  $('source').files = e.dataTransfer.files;
  fileHint();
};
$('density').oninput = () => text('den', val('density'));
$('energy').oninput = () => text('eng', val('energy'));
async function generate() {
  if (!$('create').reportValidity()) return;
  if (!$('source').files.length) {
    toast('请先选择需要编配的录音或 MIDI。');
    return;
  }
  const settings = {
    bpm: +val('bpm') || null,
    style: val('style'),
    mode: val('mode'),
    difficulty: val('difficulty'),
    density: +val('density'),
    energy: +val('energy'),
    span: +val('span'),
    pedal: $('pedal').checked,
    pedal_beats: +val('period'),
    fidelity: +val('fidelity'),
    independence: +val('independence'),
    reference_strength: +val('strength'),
  };
  const form = new FormData();
  form.set('source', $('source').files[0]);
  for (const f of $('refs').files) form.append('refs', f);
  const partNames = [];
  if (val('separation') === 'parts') {
    for (const f of $('parts').querySelectorAll('input'))
      if (f.files[0]) {
        form.append('parts', f.files[0]);
        partNames.push(f.dataset.stem);
      }
    if (!partNames.length) throw new Error('请至少选择一条分轨。');
  }
  form.set(
    'options',
    JSON.stringify({
      title: val('name'),
      composer: val('composer'),
      arranger: val('arranger'),
      offset: val('offset') ? +val('offset') : null,
      partNames,
      demucs: val('separation') === 'demucs',
      prompt: val('brief'),
      indexed: [...chosen.keys()],
      config,
      settings,
    }),
  );
  const data = await api('/api/projects', form);
  $('compose').close();
  setDoc(data, true);
  $('source').value = '';
  $('name').value = '';
  $('brief').value = '';
  $('refs').value = '';
  $('composer').value = '';
  $('offset').value = '';
  $('separation').value = 'mix';
  for (const f of $('parts').querySelectorAll('input')) f.value = '';
  chosen.clear();
  chips();
  fileHint();
}
$('create').onsubmit = (e) => {
  e.preventDefault();
  task('分析旋律、和声与演奏手距', () => generate());
};

const prefKey = 'iori:arrangement-preferences';
let localPrefs = '';
try {
  localPrefs = localStorage.getItem(prefKey) || '';
} catch {}
const hasLocalAI = () => capabilities.local_model === true;
const activeMode = () => (config.local_model ? 'local' : config.url ? 'api' : 'rules');
function providerStatus() {
  const mode = activeMode();
  const label = { local: '本机 AI', rules: '本地规则', api: '外部 API' }[mode];
  $('model').innerHTML = icon('settings') + label;
  $('model').classList.toggle('active', mode === 'local');
  text(
    'runtime',
    [
      mode === 'local' ? '本机 AI 已启用' : mode === 'api' ? '已选择外部 API' : '可离线使用',
      capabilities.demucs ? '已安装六轨分离' : null,
      capabilities.pitch ? '已安装 Basic Pitch' : null,
      capabilities.blender ? 'Blender 可用' : null,
    ].filter(Boolean).join('  ·  '),
  );
}
function initProvider() {
  show('localOption', hasLocalAI());
  $('localOption').disabled = !hasLocalAI();
  config = hasLocalAI()
    ? { local_model: true, preferences: localPrefs, share_comments: false }
    : { preferences: localPrefs };
  providerStatus();
}
function configureFields() {
  const mode = val('assistantMode');
  const apiVisible = mode === 'api';
  show('apiFields', apiVisible);
  for (const id of ['url', 'llm', 'key']) $(id).disabled = !apiVisible;
  show('rememberRow', !apiVisible);
  $('remember').disabled = apiVisible;
  show('shareRow', mode !== 'rules');
  show('test', mode !== 'rules');
  text('modeHelp', {
    local: '模型在这台电脑上运行。改编要求、偏好和选区音符都留在本机，无须填写密钥。',
    rules: '用关键词和固定规则改谱，不调用模型。可试试「左手轻一点」或「右手加八度」。',
    api: '请求会发送给指定的 Chat Completions 服务，可能产生费用。这里填写的偏好会随请求发送，仅在本页生效。',
  }[mode]);
  show('apiNotice', apiVisible);
}
$('model').onclick = () => {
  $('assistantMode').value = activeMode();
  $('url').value = config.url || '';
  $('llm').value = config.model || '';
  $('key').value = config.key || '';
  $('prefs').value = config.preferences || '';
  $('share').checked = !!config.share_comments;
  try {
    $('remember').checked = !!localStorage.getItem(prefKey);
  } catch {}
  configureFields();
  $('provider').showModal();
};
$('assistantMode').onchange = () => {
  const external = val('assistantMode') === 'api';
  const wasExternal = !$('apiFields').hidden;
  // An external provider never inherits local instructions or consent to read comments.
  if (external !== wasExternal) $('prefs').value = external ? '' : localPrefs;
  for (const id of ['url', 'llm', 'key']) $(id).value = '';
  $('share').checked = false;
  configureFields();
};
$('url').oninput = () => {
  $('key').value = '';
  $('share').checked = false;
  $('prefs').value = '';
};
function readConfig() {
  const mode = val('assistantMode');
  const share = $('share').checked;
  if (mode === 'rules') return {};
  if (mode === 'local' && hasLocalAI()) {
    return { local_model: true, share_comments: share };
  }
  if (mode !== 'api') throw new Error('当前模式不可用，请重新选择工作模式。');
  const url = val('url').trim(),
    model = val('llm').trim(),
    key = val('key').trim();
  if (!url) throw new Error('请填写外部 API 的接口地址。');
  if (!model) throw new Error('请填写模型名称。');
  return { url, model, key, share_comments: share };
}
function applyConfig(next) {
  config = { ...next, preferences: val('prefs').trim() };
  if (!config.url) {
    localPrefs = config.preferences;
    try {
      if ($('remember').checked) localStorage.setItem(prefKey, localPrefs);
      else localStorage.removeItem(prefKey);
    } catch {
      toast('浏览器禁止存储，偏好只在本页生效。');
    }
  }
  providerStatus();
  $('provider').close();
}
$('test').onclick = () =>
  task('测试模型 JSON 响应', async () => {
    const result = await api('/api/test', readConfig());
    toast(result.reply);
  });
$('settings').onsubmit = (e) => {
  e.preventDefault();
  try {
    applyConfig(readConfig());
  } catch (error) {
    toast(error.message);
  }
};
$('provider').onclose = () => $('settings').reset();
function exportReady() {
  if (changed) {
    toast('请先保存当前版本再导出。');
    return false;
  }
  stop();
  return true;
}
const refreshJobs = delivery({
  $,
  api,
  sheet,
  task,
  esc,
  icon,
  current: () => doc,
  ready: exportReady,
  capabilities,
  toast,
});
function importSnapshot() {
  if (!protect()) return;
  const file = document.createElement('input');
  file.type = 'file';
  file.accept = '.json';
  file.onchange = () =>
    task('核对工程快照', async () => {
      if (!file.files[0]) return;
      const form = new FormData();
      form.set('file', file.files[0]);
      const data = await api('/api/import', form);
      $('sheet').close();
      setDoc(data, true);
      toast('已导入当前版本，原始音频和其他版本保留在原电脑上。');
    });
  file.click();
}
$('parts').innerHTML = Object.entries(instruments)
  .map(
    ([k, n]) =>
      '<label>' +
      n +
      '<input type="file" data-stem="' +
      k +
      '" accept="audio/*,.flac,.opus,.aiff"></label>',
  )
  .join('');
function updateSeparation() {
  const v = val('separation');
  show('parts', v === 'parts');
  text(
    'stemHint',
    v === 'demucs'
      ? '本机分离会占用较多时间和磁盘空间，处理期间请保留此页面。'
      : v === 'parts'
        ? '选择一至六条从同一时间开始的音频。原曲和所有附件总计最多 320 MB。'
        : '混音模式估计主旋律与和声。MIDI 文件会直接读取轨道。' +
          (capabilities.demucs ? '' : '自动分离需要安装可选模型，见安装指南。'),
  );
}
$('separation').onchange = updateSeparation;
for (const [id, label] of [
  ['fidelity', 'fid'],
  ['independence', 'ind'],
  ['strength', 'refout'],
]) {
  $(id).oninput = () => text(label, val(id));
}
$('tips').onclick = () =>
  sheet(
    '校订指南',
    '<p>空格播放或暂停。点击上方全曲缩略图定位，点击左侧琴键试听。开启循环可反复听选区。</p><p>双击空白添加，拖动音符改变起点和音高，拖动右边缘改变时值。选中后可用方向键移动，Shift + 上下键移动八度。单听声部时新增的音符归入该声部。</p><p>Shift 拖动选择乐段。Ctrl + 滚轮横向缩放，Alt + 滚轮调整行高，Shift + 滚轮左右移动。</p><p>Ctrl / ⌘ 可多选音符，C、V、D 搭配修饰键复制、粘贴或原位后方复写。点击五线谱上的音符可跳转到卷帘精调。</p><p>先保存手动校订，再导出。生成试听版会为未保存的手动修改先建快照。检查通过也需试弹。</p>',
  );
roll = new Roll($('roll'), {
  select: inspect,
  comparisonSeek: () => original.pause(),
  mix: ({ rate, gain }) => {
    original.playbackRate = rate;
    original.volume = gain;
  },
  change: (notes) => edit(notes, score.bpm, true),
  time: tick,
  range: (a, b) => {
    setRange(...(preview ? range : [a, b]));
    tab('assistant');
  },
});
task('正在打开乐谱', async () => {
  Object.assign(capabilities, await api('/api/capabilities'));
  initProvider();
  if (capabilities.demucs) {
    $('autoOption').disabled = false;
    text('autoOption', '本机自动分离 · Demucs 六轨');
  }
  const items = await api('/api/projects');
  if (items.length) await openStored(await api('/api/projects/' + items[0].id));
  else show('welcome', true);
});

function pickMidi() {
  if (!protect()) return;
  stop();
  $('pianoForm').reset();
  $('midiPicker').showModal();
}
$('openPiano').onclick = pickMidi;
$('restoreWelcome').onclick = importSnapshot;
$('startProject').onclick = () => $('new').click();
$('pianoForm').onsubmit = (e) => {
  e.preventDefault();
  task('检查钢琴声部', async () => {
    const form = new FormData();
    form.set('file', $('pianoFile').files[0]);
    form.set('mode', val('pianoMode'));
    const data = await api('/api/open-midi', form);
    $('midiPicker').close();
    setDoc(data, true);
    tab('info');
  });
};
