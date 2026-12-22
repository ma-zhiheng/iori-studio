"""Reviewable candidates, separate from durable revisions and browser edits.

Only the server can construct an agent revision. Acceptance refers to the exact
candidate auditioned, never to a second model call or a client-supplied diff.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import json
from threading import Lock
from time import monotonic
from uuid import uuid4
import zlib

from fastapi import HTTPException

from . import store
from .schema import validate_notes

_TTL = 1800
_MAX_ITEMS = 24
_MAX_BYTES = 32 * 1024**2


@dataclass(frozen=True)
class Candidate:
    project: str
    base: int
    deadline: float
    body: bytes


_pending: OrderedDict[str, Candidate] = OrderedDict()
_lock = Lock()


def _expire(now):
    while _pending and next(iter(_pending.values())).deadline <= now:
        _pending.popitem(last=False)


def stage(pid, base, message, notes, result):
    # No config, API credentials, HTTP responses or arbitrary provider fields.
    data = dict(
        notes=notes,
        message=message.model_dump(),
        trace=result["trace"],
        diff=result["diff"],
        tools=result.get("tools", []),
    )
    packed = zlib.compress(
        json.dumps(
            data, ensure_ascii=False, allow_nan=False, separators=(",", ":")
        ).encode(),
        3,
    )
    if len(packed) > _MAX_BYTES:
        raise ValueError("候选乐谱过大，请缩小选区。")
    with _lock:
        now = monotonic()
        _expire(now)
        while (
            len(_pending) >= _MAX_ITEMS
            or sum(len(p.body) for p in _pending.values()) + len(packed) > _MAX_BYTES
        ):
            _pending.popitem(last=False)
        key = uuid4().hex
        _pending[key] = Candidate(pid, base, now + _TTL, packed)
        return key


def discard(pid, key=None):
    with _lock:
        for k, v in list(_pending.items()):
            if v.project == pid and (key is None or k == key):
                del _pending[k]


def accept(pid, key, base):
    with _lock:
        _expire(monotonic())
        candidate = _pending.get(key)
        if not candidate or candidate.project != pid:
            raise HTTPException(410, "候选版已失效，请重新生成。")
        if base != candidate.base:
            raise HTTPException(409, "此提案对应其他版本，请重新打开项目。")
    data = json.loads(zlib.decompress(candidate.body))
    # The transaction in store.save compares base again, including concurrent
    # accepts from different tabs that read the same revision.
    doc = store.read(pid)
    if doc["latest"] != base:
        raise HTTPException(409, "乐谱已被更新，请在最新版本上重新生成。")
    score = doc["score"]
    score["notes"] = data["notes"]
    score["comments"].append({**data["message"], "rev": base + 1})
    score["trace"] = [*score.get("trace", []), f"校订 · v{base + 1}", *data["trace"]][
        -1000:
    ]
    score["receipts"] = [
        *score.get("receipts", []),
        {"rev": base + 1, "base": base, "tools": data["tools"], "diff": data["diff"]},
    ][-200:]
    validate_notes(score)
    saved = store.save(score, "采纳助手提案", pid, base)
    discard(pid, key)
    return saved
