// Node 22.7+; run from the repository root with: node --test tests/editor.mjs
// The editor's musical operations, clock and page mapping don't need a DOM.
import test from 'node:test';
import assert from 'node:assert/strict';
import { Roll } from '../iori/static/roll.js';
import { Notation } from '../iori/static/notation.js';

const opening = [
  { id: 'bass', hand: 'L', t: 0, d: 1, p: 48, v: 74 },
  { id: 'lead', hand: 'R', t: 0, d: 1, p: 72, v: 91 },
  { id: 'answer', hand: 'R', t: 1, d: 0.5, p: 74, v: 86 },
  { id: 'tail', hand: 'L', t: 6, d: 1, p: 21, v: 65 },
];

function editor() {
  const changes = [],
    notices = [],
    ticks = [];
  const empty = () => {};
  const roll = Object.assign(Object.create(Roll.prototype), {
    cb: { change: (notes) => changes.push(notes) },
    changes,
    notices,
    ticks,
    notes: structuredClone(opening),
    bpm: 60,
    rate: 1,
    playing: false,
    selected: null,
    ids: new Set(),
    grid: 0.25,
    hand: 'all',
    duet: false,
    width: 800,
    height: 450,
    row: 10,
    unit: 50,
    top: 80,
    left: 0,
    beat: 0,
    loop: { start: 0, end: 1, enabled: false },
    clipboard: [],
    redraw: empty,
    updateTools: empty,
    audition: empty,
    notice: (text) => notices.push(text),
    piano: { ctx: { currentTime: 0 }, tick: (...args) => ticks.push(args), sound: empty },
    canvas: {
      focus: empty,
      setPointerCapture: empty,
      getBoundingClientRect: () => ({ left: 0, top: 0 }),
    },
  });
  roll.updateDuration();
  return roll;
}
const point = (r, t, p, ctrlKey = false) => ({
  clientX: r.x(t),
  clientY: r.y(p) + r.row / 2,
  isPrimary: true,
  pointerId: 2,
  button: 0,
  ctrlKey,
});

test('multi-note edits are single transactions, with immutable callback snapshots', () => {
  const r = editor();
  r.action('region');
  assert.deepEqual([...r.ids], ['bass', 'lead']);
  r.action('oct-');
  r.action('v+');
  r.action('t+');
  assert.equal(r.changes.length, 3);
  assert.equal(r.changes[0][0].p, 36);
  assert.equal(r.changes[0][0].v, 74);
  assert.equal(r.changes[0][0].t, 0);
  assert.deepEqual(
    r.group().map((n) => [n.t, n.p, n.v]),
    [
      [0.25, 36, 80],
      [0.25, 60, 97],
    ],
  );
  assert.deepEqual(r.notes.slice(-2), opening.slice(-2));
});

test('a constrained block stays intact, including MIDI 21, 108 and the time origin', () => {
  const r = editor();
  r.action('all');
  r.action('p-');
  r.action('t-');
  assert.equal(r.changes.length, 0);
  r.notes[1].p = 101;
  r.action('oct+');
  assert.equal(r.notes[1].p, 108);
  assert.equal(r.notes[0].p, 55);
  r.action('delete');
  assert.equal(r.notes.length, 4);
});

test('copy, paste, duplicate preserve onset distances and create fresh identities', () => {
  const r = editor();
  r.solo('R');
  r.action('all');
  r.action('copy');
  r.action('paste');
  assert.equal(r.changes.length, 0, 'reject duplicate attack on same key');
  r.seek(3);
  r.action('paste');
  assert.deepEqual(
    r.group().map((n) => [n.t, n.p]),
    [
      [3, 72],
      [4, 74],
    ],
  );
  r.action('repeat');
  assert.deepEqual(
    r.group().map((n) => [n.t, n.p]),
    [
      [4.5, 72],
      [5.5, 74],
    ],
  );
  assert.equal(new Set(r.notes.map((n) => n.id)).size, 8);
  r.action('cut');
  assert.equal(r.notes.length, 6);
  assert.equal(r.ids.size, 0);
});

test('align quantizes onsets only and edits are disabled during preview', () => {
  const r = editor();
  r.focus('answer');
  r.action('t+');
  r.grid = 0.5;
  r.action('align');
  assert.deepEqual(r.notes[2], { ...opening[2], t: 1.5 });
  r.frozen = true;
  for (const op of ['delete', 'p-', 'v-', 'repeat', 't+']) r.action(op);
  assert.equal(r.changes.length, 2);
});

test('marquee drag, move, cancel and resize a block using pointer events', () => {
  const r = editor();
  r.pointerdown(point(r, 0.02, 78, true));
  r.pointermove(point(r, 0.95, 42, true));
  r.pointerup(point(r, 0.95, 42, true));
  assert.deepEqual([...r.ids], ['bass', 'lead']);
  r.pointerdown(point(r, 0.3, 72));
  r.pointermove(point(r, 0.8, 74));
  assert.equal(r.group()[0].p, 50);
  r.pointercancel({ pointerId: 2 });
  assert.deepEqual(r.notes, opening);
  r.pointerdown(point(r, 0.94, 72));
  r.pointermove(point(r, 1.44, 72));
  r.pointerup(point(r, 1.44, 72));
  assert.deepEqual(
    r.group().map((n) => n.d),
    [1.5, 1.5],
  );
  assert.equal(r.changes.length, 1);
});

test('slower listening and metronome use one hardware clock without changing tempo', () => {
  const r = editor();
  Object.assign(r, { rate: 0.5, playing: true, from: 0, startTime: 0.02, _metronome: true });
  r.preparePass(0, 0.02);
  assert.equal(r.pass.events[2].at, 2.02);
  r.schedule();
  assert.deepEqual(r.ticks, [[0.02, true]]);
  r.piano.ctx.currentTime = 1.91;
  r.schedule();
  assert.deepEqual(r.ticks[1], [2.02, false]);
  assert.equal(r.bpm, 60);
  assert.equal(r.position(), 0.945);
  r.setLoop(0, 1, false);
  r.loop.enabled = true;
  r.piano.ctx.currentTime = 3.02;
  assert.equal(r.position(), 0.5);
});

test('score jumps directly to correct page on a long seek, and stops when hidden', () => {
  const requested = [];
  const view = Object.assign(Object.create(Notation.prototype), {
    visible: true,
    follow: true,
    svg: {},
    page: 1,
    pages: 5,
    beat: 0,
    measures: [],
    starts: [0, 16, 28, 56, 80],
    bounds: new Map([[1, [0, 16]]]),
    request: (n) => requested.push(n),
  });
  view.time(79, true);
  assert.deepEqual(requested, [4]);
  view.visible = false;
  view.time(85, true);
  assert.deepEqual(requested, [4]);
  view.visible = true;
  view.follow = false;
  view.time(89, true);
  assert.deepEqual(requested, [4]);
});

test('A/B overlays distinguish edits and removals without injecting audible ghosts', () => {
  const r = editor();
  r.notes = [
    { ...opening[0], v: 56 },
    { ...opening[1], p: 77 },
    { ...opening[2], id: 'new' },
    { ...opening[3], comment: 'annotation only' },
  ];
  const untouched = structuredClone(r.notes);
  r.setComparison([...opening].reverse());
  const diff = r.comparison;
  assert.deepEqual(diff.stops, [0, 1]);
  assert.deepEqual(
    diff.changed.map((n) => n.id),
    ['bass', 'lead'],
  );
  assert.deepEqual(
    diff.inserted.map((n) => n.id),
    ['new'],
  );
  assert.deepEqual(
    diff.deleted.map((n) => n.id),
    ['answer'],
  );
  assert.deepEqual(
    diff.outlines.map((o) => o.kind),
    ['before', 'removed'],
  );
  assert.equal(diff.edits.get('bass').prior.v, 74);
  r.preparePass(0, 0.02);
  assert.equal(r.pass.events.length, 4);
  assert.equal(
    r.pass.events.some((e) => e.n.id === 'answer'),
    false,
  );
  r.toggleComparison(false);
  assert.equal(r.overlay, false);
  assert.equal(r.jumpChange(1), 0);
  assert.equal(r.overlay, true);
  assert.equal(r.jumpChange(1), 1);
  assert.equal(r.jumpChange(1), 0);
  assert.equal(r.jumpChange(-1), 1);
  assert.deepEqual(r.notes, untouched);
  assert.equal(r.changes.length, 0);
  r.setComparison(null);
  assert.equal(r.overlay, false);
  assert.equal(r.comparison, null);
  assert.equal(r.jumpChange(), undefined);
});

test('a removed last bar remains reachable without extending the performance', () => {
  const r = editor();
  const old = [...opening, { ...opening[0], t: 44, id: 'coda' }];
  r.setComparison(old);
  assert.equal(r.extent, 45);
  assert.equal(r.jumpChange(), 44);
  assert.equal(r.duration, 7);
  assert.equal(r.selected, null);
  assert.equal(r.beat, 7);
  assert(r.left <= 44 && r.left + r.visible >= 44);
  r.setComparison(opening);
  assert.equal(r.comparison.stops.length, 0);
  assert.equal(r.extent, 7);
  assert.equal(r.overlay, false);
});

test('comparison markers draw at compact zoom, including altered onset and hand', () => {
  const r = editor();
  r.notes[0].t = 0.25;
  r.notes[1].hand = 'L';
  r.notes[2].d = 0.25;
  r.notes.pop();
  r.notes.push({ ...opening[0], t: 2, d: 0.25, id: 'new' });
  r.setComparison(opening);
  r.hover = r.notes[1];
  r.row = 5;
  r.unit = 12;
  let drawn = '';
  r.g = new Proxy(
    {
      measureText: () => ({ width: 86 }),
      fillText: (s) => {
        drawn += s;
      },
    },
    { get: (target, key) => target[key] ?? ((...args) => assert(!args.some(Number.isNaN))) },
  );
  r.draw();
  assert.match(drawn, /右手 → 左手/);
  assert.deepEqual(r.comparison.stops, [0, 0.25, 1, 2, 6]);
  r.seek(1.25);
  assert.equal(r.jumpChange(-1), 1);
  r.seek(1.25);
  assert.equal(r.jumpChange(1), 2);
});

test('switching back to A clears the visual diff and leaves a loop intact on seek', () => {
  const r = editor();
  r.notes[3].v = 63;
  r.setComparison(opening);
  r.halt = () => {
    r.playing = false;
  };
  r.pause = r.halt;
  r.loop.enabled = true;
  r.playing = true;
  assert.equal(r.jumpChange(), 6);
  assert.equal(r.playing, false);
  assert.deepEqual(r.loop, { start: 0, end: 1, enabled: true });
  r.load({ title: 'A', notes: opening, bpm: 80 });
  assert.equal(r.comparison, null);
  assert.equal(r.overlay, false);
  assert.deepEqual(r.notes, opening);
});
