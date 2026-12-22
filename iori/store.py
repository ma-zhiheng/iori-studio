"""Local, immutable score revisions with optimistic locking."""
import json
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from fastapi import HTTPException


def home():
    p = Path(os.environ.get("IORI_HOME", Path(__file__).resolve().parents[1] / "local"))
    p.mkdir(exist_ok=True, parents=True)
    return p


@contextmanager
def db():
    conn = sqlite3.connect(home() / "studio.sqlite", timeout=8)
    conn.row_factory = sqlite3.Row
    try:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS pieces(
                id TEXT PRIMARY KEY, title TEXT, updated REAL, rev INTEGER, source TEXT);
            CREATE TABLE IF NOT EXISTS revisions(
                id TEXT, rev INTEGER, body TEXT, label TEXT, created REAL, PRIMARY KEY(id,rev));
        """)
        with conn:
            yield conn
    finally:
        conn.close()


def projects():
    with db() as con:
        return [dict(r) for r in con.execute(
            "SELECT id,title,rev,updated FROM pieces ORDER BY updated DESC")]


def read(pid, rev=None):
    with db() as con:
        meta = con.execute("SELECT * FROM pieces WHERE id=?", (pid,)).fetchone()
        if meta is None:
            raise HTTPException(404, "找不到本机项目")
        rev = rev or meta["rev"]
        row = con.execute("SELECT body FROM revisions WHERE id=? AND rev=?", (pid,rev)).fetchone()
        if not row:
            raise HTTPException(404, "找不到这个版本")
        history = [dict(r) for r in con.execute(
            "SELECT rev,label,created FROM revisions WHERE id=? ORDER BY rev DESC", (pid,))]
        return dict(id=pid, rev=rev, latest=meta["rev"], score=json.loads(row[0]),
                    history=history, audio=bool(meta["source"]))


def save(score, label, pid=None, base=None, source=None):
    now = time.time()
    with db() as con:
        if pid is None:
            pid, base = uuid.uuid4().hex, 0
            con.execute("INSERT INTO pieces VALUES(?,?,?,?,?)", (pid,score["title"],now,0,source))
        update = con.execute("UPDATE pieces SET rev=rev+1, updated=?, title=? WHERE id=? AND rev=?",
                             (now,score["title"],pid,base))
        if update.rowcount != 1:
            raise HTTPException(409, "已有更新版本，请重新打开项目后再修改。")
        con.execute("INSERT INTO revisions VALUES(?,?,?,?,?)", (
            pid,base+1,json.dumps(score,ensure_ascii=False,allow_nan=False),label,now))
    return read(pid,base+1)


def source_file(pid):
    with db() as con:
        row = con.execute("SELECT source FROM pieces WHERE id=?", (pid,)).fetchone()
        if not row or not row[0]:
            raise HTTPException(404, "无原始音频")
        return home() / row[0]


def remove(pid, rev):
    with db() as con:
        row = con.execute("SELECT source FROM pieces WHERE id=?", (pid,)).fetchone()
        if con.execute("DELETE FROM pieces WHERE id=? AND rev=?", (pid,rev)).rowcount != 1:
            raise HTTPException(409, "项目已更新或不存在")
        con.execute("DELETE FROM revisions WHERE id=?", (pid,))
    if row[0]:
        (home() / row[0]).unlink(missing_ok=True)
