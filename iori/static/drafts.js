// Browser-only recovery for manual edits. A draft is bound to a particular
// saved revision. It is never a revision itself and never enters model context.
const DB = 'iori-studio-recovery';
const TABLE = 'manual';
const HANDS = new Set(['R', 'L', 'R2', 'L2']);
const validId = (id) => typeof id === 'string' && id.length > 0 && id.length <= 128;
const validRev = (rev) => Number.isSafeInteger(rev) && rev > 0;

function project(doc, current = true) {
  const id = doc?.id,
    rev = doc?.rev ?? doc?.revision;
  if (!validId(id) || !validRev(rev)) return null;
  if (current && doc.latest != null && doc.latest !== rev) return null;
  return { id, rev };
}

// Whitelist on write *and* read. Avoid spreading score objects (including
// potentially large source tracks), extensions on notes, or provider options.
function snapshot(score, solo = false) {
  const bpm = score?.bpm,
    input = score?.notes;
  if (
    !Number.isFinite(bpm) ||
    bpm < 20 ||
    bpm > 300 ||
    !Array.isArray(input) ||
    !input.length ||
    input.length > 30000
  )
    return null;
  const ids = new Set(),
    notes = [];
  for (const { id, t, d, p, v, hand } of input) {
    if (
      !validId(id) ||
      ids.has(id) ||
      !HANDS.has(hand) ||
      (solo && hand.endsWith('2')) ||
      !Number.isFinite(t) ||
      !Number.isInteger(t * 4) ||
      t < 0 ||
      t > 3200 ||
      !Number.isFinite(d) ||
      !Number.isInteger(d * 4) ||
      d < 0.25 ||
      d > 64 ||
      !Number.isInteger(p) ||
      p < 21 ||
      p > 108 ||
      !Number.isInteger(v) ||
      v < 1 ||
      v > 127 ||
      ((t + d) * 60) / bpm > 620
    )
      return null;
    ids.add(id);
    notes.push({ id, t, d, p, v, hand });
  }
  return { notes, bpm };
}

function open(factory) {
  return new Promise((resolve) => {
    const request = (factory ?? globalThis.indexedDB).open(DB, 1);
    let settled = false;
    const finish = (db) => {
      if (settled) {
        db?.close();
        return;
      }
      settled = true;
      clearTimeout(timeout);
      resolve(db);
    };
    // An older tab might block the upgrade. Don't block the score picker.
    const timeout = setTimeout(() => finish(null), 2000);
    request.onblocked = request.onerror = () => finish(null);
    request.onupgradeneeded = () => {
      const db = request.result;
      if (!db.objectStoreNames.contains(TABLE)) db.createObjectStore(TABLE, { keyPath: 'id' });
    };
    request.onsuccess = () => finish(request.result);
  });
}

// A read/compare/write must use one transaction: a late discard from one tab
// should not erase edits based on a newer revision in another tab.
function transact(db, id, visit) {
  return new Promise((resolve) => {
    const tx = db.transaction(TABLE, 'readwrite');
    let result = null;
    const timer = setTimeout(() => {
      try {
        tx.abort();
      } catch {
        /* already completed */
      }
      resolve(null);
    }, 4000);
    tx.oncomplete = () => {
      clearTimeout(timer);
      resolve(result);
    };
    tx.onerror = tx.onabort = () => {
      clearTimeout(timer);
      resolve(null);
    };
    const store = tx.objectStore(TABLE),
      request = store.get(id);
    request.onsuccess = () => {
      try {
        result = visit(store, request.result);
      } catch {
        tx.abort();
      }
    };
  });
}

export class Drafts {
  constructor(factory) {
    this.factory = factory;
    this.pending = Promise.resolve();
  }

  // Serialize even before the database has opened. These operations can be
  // issued without await from the edit handler, undo, save and project picker.
  run(id, visit) {
    const job = this.pending
      .then(async () => {
        if (!this.db) {
          const db = await open(this.factory);
          if (!db) return null;
          this.db = db;
          db.onversionchange = db.onclose = () => {
            if (this.db === db) this.db = null;
            db.close();
          };
        }
        return transact(this.db, id, visit);
      })
      .catch(() => null);
    // Do not retain a previous get() result in the queue.
    this.pending = job.then(() => {});
    return job;
  }

  async stage(doc, score) {
    const key = project(doc);
    if (!key) return false;
    let data;
    try {
      data = snapshot(score, score.settings?.mode === 'solo');
    } catch {
      return false;
    }
    if (!data) return false;
    const savedAt = Date.now();
    return !!(await this.run(key.id, (store, old) => {
      if (old?.rev > key.rev || (old?.rev === key.rev && old.savedAt > savedAt)) return false;
      store.put({ ...key, ...data, savedAt });
      return true;
    }));
  }

  async get(doc) {
    const key = project(doc);
    if (!key) return null;
    const solo = doc.score?.settings?.mode === 'solo';
    return this.run(key.id, (store, old) => {
      if (!old || old.rev > key.rev) return null;
      if (old.rev === key.rev && Number.isSafeInteger(old.savedAt)) {
        const data = snapshot(old, solo);
        if (data) return { ...data, savedAt: old.savedAt };
      }
      // A successful server commit may have preceded an interrupted discard.
      store.delete(key.id);
      return null;
    });
  }

  async discard(doc) {
    const key = project(doc, false);
    if (!key) return false;
    return !!(await this.run(key.id, (store, old) => {
      if (old?.rev === key.rev) store.delete(key.id);
      return true;
    }));
  }

  async remove(id) {
    if (!validId(id)) return false;
    return !!(await this.run(id, (store) => {
      store.delete(id);
      return true;
    }));
  }
}
