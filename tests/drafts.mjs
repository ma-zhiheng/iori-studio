import test from 'node:test';
import assert from 'node:assert/strict';
import { Drafts } from '../iori/static/drafts.js';

// In-memory IndexedDB adapter for the module's single-store transactions.
// Request callbacks are asynchronous, including the first upgrade and open.
function database({ blocked = false, quota = false } = {}) {
  const rows = new Map();
  let created = false;
  const db = {
    objectStoreNames: { contains: () => created },
    createObjectStore() {
      created = true;
    },
    close() {},
    transaction() {
      let aborted = false;
      const tx = {
        abort() {
          aborted = true;
          tx.onabort();
        },
        objectStore() {
          return {
            get(id) {
              const req = {};
              queueMicrotask(() => {
                req.result = structuredClone(rows.get(id));
                req.onsuccess();
                if (!aborted) queueMicrotask(() => tx.oncomplete());
              });
              return req;
            },
            put(row) {
              if (quota) {
                tx.abort();
                return;
              }
              rows.set(row.id, structuredClone(row));
            },
            delete(id) {
              rows.delete(id);
            },
          };
        },
      };
      return tx;
    },
  };
  return {
    rows,
    db,
    open() {
      const req = {};
      queueMicrotask(() => {
        if (blocked) {
          req.onblocked();
          return;
        }
        req.result = db;
        if (!created) req.onupgradeneeded();
        req.onsuccess();
      });
      return req;
    },
  };
}

const doc = { id: 'project', rev: 4, latest: 4 };
const newer = { ...doc, rev: 5, latest: 5 };
const note = { id: 'n1', t: 1, d: 0.75, p: 72, v: 103, hand: 'R' };
const score = { bpm: 81, notes: [note] };

test('a fresh session can recover only an immutable, whitelisted musical snapshot', async () => {
  const db = database(),
    session = new Drafts(db);
  const edited = {
    bpm: 81,
    notes: [{ ...note, annotation: 'private' }],
    title: 'private',
    prompt: 'private',
    config: { key: 'private' },
    comments: ['private'],
  };
  const saved = session.stage(doc, edited);
  edited.notes[0].p = 69;
  assert.equal(await saved, true);
  const serialized = db.rows.get(doc.id);
  assert.deepEqual(Object.keys(serialized).sort(), ['bpm', 'id', 'notes', 'rev', 'savedAt']);
  assert.deepEqual(serialized.notes, [note]);
  assert.equal(JSON.stringify(serialized).includes('private'), false);
  const resumed = new Drafts(db);
  const draft = await resumed.get(doc);
  assert.deepEqual(draft, { ...score, savedAt: serialized.savedAt });
  draft.notes[0].v = 1;
  assert.deepEqual((await resumed.get(doc)).notes, [note]);
});

test('consecutive edits, save and delete preserve order without waiting on stage', async () => {
  const db = database(),
    session = new Drafts(db);
  session.stage(doc, score);
  session.stage(doc, { ...score, bpm: 85 });
  assert.equal((await session.get(doc)).bpm, 85);
  session.stage(doc, score);
  session.discard(doc);
  assert.equal(await session.get(doc), null);
  session.stage(doc, score);
  session.stage({ ...doc, id: 'another' }, score);
  session.remove(doc.id);
  assert.equal(await session.get(doc), null);
  assert.equal(db.rows.size, 1);
  assert.equal(db.rows.has('another'), true);
});

test('stale tabs cannot replace or remove drafts from a later saved revision', async () => {
  const db = database(),
    session = new Drafts(db);
  await session.stage(newer, score);
  assert.equal(await session.get(doc), null);
  assert.equal(await session.stage(doc, score), false);
  assert.equal(await session.stage({ ...newer, latest: 6 }, score), false);
  assert.equal(await session.get({ ...newer, latest: 6 }), null);
  await session.discard(doc);
  assert.equal((await session.get(newer)).bpm, 81);
  assert.equal(await session.get({ ...newer, rev: 6, latest: 6 }), null);
  assert.equal(db.rows.size, 0);
});

test('disabled access, blocked upgrades and failed writes never prevent editing', async () => {
  for (const db of [
    {
      open() {
        throw new Error('disabled');
      },
    },
    database({ blocked: true }),
    database({ quota: true }),
  ]) {
    const session = new Drafts(db);
    assert.equal(await session.stage(doc, score), false);
    assert.equal(await session.get(doc), null);
    assert.equal(typeof (await session.remove(doc.id)), 'boolean');
  }
});

test('reject invalid or corrupted drafts, including a second pianist in solo mode', async () => {
  const db = database(),
    session = new Drafts(db);
  for (const invalid of [
    {},
    { bpm: 100, notes: [] },
    { ...score, bpm: NaN },
    { ...score, notes: [null] },
    { ...score, notes: [note, note] },
    { ...score, notes: [{ ...note, p: 256 }] },
    { ...score, notes: [{ ...note, hand: 'L2' }], settings: { mode: 'solo' } },
  ]) {
    assert.equal(await session.stage(doc, invalid), false);
  }
  assert.equal(db.rows.size, 0);
  db.rows.set(doc.id, { ...doc, ...score, savedAt: Date.now(), notes: [{ ...note, p: 0 }] });
  assert.equal(await session.get(doc), null);
  assert.equal(db.rows.size, 0);
});
