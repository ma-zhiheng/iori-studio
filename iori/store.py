"""Local, immutable score revisions with optimistic locking."""

import json
import os
import sqlite3
import time
import uuid
import zlib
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
            CREATE TABLE IF NOT EXISTS tracks(
                id TEXT, instrument TEXT, filename TEXT, PRIMARY KEY(id,instrument));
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
        return [
            dict(r)
            for r in con.execute(
                "SELECT id,title,rev,updated FROM pieces ORDER BY updated DESC"
            )
        ]


def _revision(value):
    # Python integers are unbounded. SQLite bindings are signed 64-bit.
    if value is not None and not 1 <= value <= 2**63 - 1:
        raise HTTPException(404, "找不到这个版本")


def read(pid, rev=None):
    _revision(rev)
    with db() as con:
        meta = con.execute("SELECT * FROM pieces WHERE id=?", (pid,)).fetchone()
        if meta is None:
            raise HTTPException(404, "找不到本机项目")
        rev = meta["rev"] if rev is None else rev
        row = con.execute(
            "SELECT body FROM revisions WHERE id=? AND rev=?", (pid, rev)
        ).fetchone()
        if not row:
            raise HTTPException(404, "找不到这个版本")
        history = [
            dict(r)
            for r in con.execute(
                "SELECT rev,label,created FROM revisions WHERE id=? ORDER BY rev DESC",
                (pid,),
            )
        ]
        # Pre-0.2 revisions were uncompressed SQLite TEXT.
        body = zlib.decompress(row[0]) if isinstance(row[0], bytes) else row[0]
        folder = home()
        tracks = [
            instrument
            for instrument, name in con.execute(
                "SELECT instrument, filename FROM tracks WHERE id=?", (pid,)
            )
            if (folder / name).is_file()
        ]
        return dict(
            id=pid,
            rev=rev,
            latest=meta["rev"],
            score=json.loads(body),
            stems=tracks,
            history=history,
            audio=bool(meta["source"] and (folder / meta["source"]).is_file()),
        )


def save(score, label, pid=None, base=None, source=None, tracks=None):
    if pid is not None:
        _revision(base)
    now = time.time()
    with db() as con:
        if pid is None:
            pid, base = uuid.uuid4().hex, 0
            con.execute(
                "INSERT INTO pieces VALUES(?,?,?,?,?)",
                (pid, score["title"], now, 0, source),
            )
            con.executemany(
                "INSERT INTO tracks VALUES(?,?,?)",
                [(pid, k, v) for k, v in (tracks or {}).items()],
            )
        update = con.execute(
            "UPDATE pieces SET rev=rev+1, updated=?, title=? WHERE id=? AND rev=?",
            (now, score["title"], pid, base),
        )
        if update.rowcount != 1:
            raise HTTPException(409, "已有更新版本，请重新打开项目后再修改。")
        con.execute(
            "INSERT INTO revisions VALUES(?,?,?,?,?)",
            (
                pid,
                base + 1,
                zlib.compress(
                    json.dumps(
                        score,
                        ensure_ascii=False,
                        allow_nan=False,
                        separators=(",", ":"),
                    ).encode(),
                    3,
                ),
                label,
                now,
            ),
        )
    return read(pid, base + 1)


def source_file(pid, instrument=None):
    with db() as con:
        row = con.execute("SELECT source FROM pieces WHERE id=?", (pid,)).fetchone()
        if instrument:
            row = con.execute(
                "SELECT filename FROM tracks WHERE id=? AND instrument=?",
                (pid, instrument),
            ).fetchone()
        if not row or not row[0]:
            raise HTTPException(404, "无原始音频")
        path = home() / row[0]
        if not path.is_file():
            raise HTTPException(404, "录音文件已移除，乐谱仍可编辑。")
        return path


def remove(pid, rev):
    """Refuse a locked Windows recording *before* permanently deleting its score.

    Move files beside their originals while the DB transaction is open. If any
    move or commit fails, restore already moved files, leaving the score usable.
    """
    _revision(rev)
    folder = home()
    moved = []
    try:
        with db() as con:
            row = con.execute("SELECT source FROM pieces WHERE id=?", (pid,)).fetchone()
            deleted = con.execute(
                "DELETE FROM pieces WHERE id=? AND rev=?", (pid, rev)
            ).rowcount
            if deleted != 1:
                raise HTTPException(409, "项目已更新或不存在")
            names = [f[0] for f in con.execute("SELECT filename FROM tracks WHERE id=?", (pid,))]
            if row[0]:
                names.append(row[0])
            for name in names:
                original = folder / name
                if original.parent != folder or original.name != name:
                    raise ValueError("项目音频路径异常，已停止删除。")
                if original.is_file():
                    # Windows allows renaming a read-only file but not unlinking
                    # it. Refuse while rollback is still possible.
                    if os.name == "nt" and not os.access(original, os.W_OK):
                        raise PermissionError("read-only audio")
                    staged = folder / (".remove-" + uuid.uuid4().hex)
                    original.rename(staged)
                    moved.append((original, staged))
            con.execute("DELETE FROM tracks WHERE id=?", (pid,))
            con.execute("DELETE FROM revisions WHERE id=?", (pid,))
    except Exception as exc:
        for original, staged in reversed(moved):
            staged.rename(original)
        if isinstance(exc, PermissionError):
            raise HTTPException(409, "录音文件仍在使用或为只读，请先关闭文件或检查写入权限。") from exc
        raise
    for _, staged in moved:
        staged.unlink(missing_ok=True)
