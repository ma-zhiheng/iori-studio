"""Bounded, cancellable export worker. Large renders survive closing the tab."""

import atexit
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field

from . import delivery, render, store

Bar = Annotated[int, Field(ge=1, le=816, strict=True)]


class JobRequest(BaseModel):
    rev: int = Field(ge=1)
    bars: tuple[Bar, Bar] | None = None
    height: Literal[720, 1080] = 720
    kind: Literal["mp3", "mp4", "zip", "blend", "blender"]


_lock = threading.RLock()
_queue = threading.Semaphore(1)
_jobs = {}


def _public(job):
    return {k: v for k, v in job.items() if not k.startswith("_")}


def _find(jid):
    if jid not in _jobs:
        raise HTTPException(404, "任务已过期或本机服务已重启。")
    return _jobs[jid]


def _finish(jid):
    with _lock:
        job = _jobs.pop(jid, None)
        if job:
            timer = job.get("_expiry")
            if timer:
                timer.cancel()
            try:
                job["_tmp"].cleanup()
            except OSError:
                pass


def _windows_tree(proc):
    """Group the renderer and future FFmpeg/Blender children before stdin.

    Windows may deny taskkill in restricted desktops even for our own worker.
    Assignment is best-effort since some hosts disallow nested job objects.
    """
    if os.name != "nt":
        return None
    import ctypes

    kernel = ctypes.WinDLL("kernel32")
    kernel.CreateJobObjectW.restype = ctypes.c_void_p
    handle = ctypes.c_void_p(kernel.CreateJobObjectW(None, None))
    if handle:
        if kernel.AssignProcessToJobObject(handle, ctypes.c_void_p(int(proc._handle))):
            return kernel, handle
        kernel.CloseHandle(handle)
    return None


def _stop(job):
    proc = job.get("_proc")
    if proc and proc.poll() is None:
        if os.name == "nt":
            tree = job.get("_tree")
            if not tree or not tree[0].TerminateJobObject(tree[1], 1):
                try:
                    subprocess.run(
                        ["taskkill.exe", "/PID", str(proc.pid), "/T", "/F"],
                        capture_output=True,
                        check=False,
                        creationflags=subprocess.CREATE_NO_WINDOW,
                        timeout=10,
                    )
                except (OSError, subprocess.TimeoutExpired):
                    pass
                if proc.poll() is None:
                    proc.kill()
            proc.wait(timeout=10)
        else:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass


def _shutdown():
    for jid, job in list(_jobs.items()):
        _stop(job)
        _finish(jid)


def _worker(jid, score):
    tree = None
    with _queue:
        try:
            with _lock:
                if jid not in _jobs:
                    return
                job = _jobs[jid]
                dest = Path(job["_tmp"].name) / job["name"]
                # Keep large scratch WAVs and render intermediates inside the
                # job. A forced process-tree cancellation skips Python cleanup.
                env = os.environ.copy()
                for name in ("TMP", "TEMP", "TMPDIR"):
                    env[name] = str(dest.parent)
                # An ASGI launcher may have imported us from another directory.
                # Resolve the same checkout in the child, not a different iori.
                proc = subprocess.Popen(
                    [
                        sys.executable,
                        *(["-E"] if sys.flags.ignore_environment else []),
                        *(["-s"] if sys.flags.no_user_site else []),
                        "-m",
                        "iori.jobs",
                        job["kind"],
                        str(job["height"]),
                        str(dest),
                    ],
                    cwd=Path(__file__).resolve().parents[1],
                    env=env,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=os.name != "nt",
                )
                tree = _windows_tree(proc)
                job.update(_proc=proc, _tree=tree, state="running")
            proc.communicate(json.dumps(score, ensure_ascii=False).encode())
            with _lock:
                if jid not in _jobs:
                    return
                if proc.returncode or not dest.is_file() or not dest.stat().st_size:
                    error = dest.with_suffix(".error")
                    raise ValueError(
                        error.read_text("utf8")
                        if error.exists()
                        else "导出中断，请检查磁盘空间、依赖与输入长度。"
                    )
                job.update(state="ready", size=dest.stat().st_size)
        except Exception as exc:  # noqa: BLE001 - the queue must always expose a terminal state
            with _lock:
                if jid in _jobs:
                    _jobs[jid].update(state="failed", error=str(exc)[:300])
        finally:
            # Removal can race the worker finishing. Never allocate a one-hour
            # timer for a job the user has already cancelled.
            with _lock:
                if tree:
                    tree[0].CloseHandle(tree[1])
                if jid in _jobs:
                    _jobs[jid].pop("_tree", None)
                    timer = threading.Timer(3600, _finish, args=(jid,))
                    timer.daemon = True
                    _jobs[jid]["_expiry"] = timer
                    timer.start()


def submit(pid, data):
    score = store.read(pid, data.rev)["score"]
    name, mime = delivery.filename(data.kind, data.rev, data.height)
    if data.bars:
        if data.kind == "zip":
            raise ValueError("作品包始终包含整份乐谱。请单独导出选段。")
        first, last = data.bars
        score = render.excerpt(score, first, last)
        path = Path(name)
        name = f"{path.stem}-bars-{first}-{last}{path.suffix}"
    with _lock:
        if (
            len(_jobs) >= 12
            or sum(j["state"] in {"queued", "running"} for j in _jobs.values()) >= 4
        ):
            raise HTTPException(429, "导出任务已满，请等候或清理已完成的任务。")
        jid = uuid.uuid4().hex
        job = dict(
            id=jid,
            pid=pid,
            title=score["title"],
            name=name,
            created=time.time(),
            state="queued",
            _tmp=tempfile.TemporaryDirectory(prefix="iori-job-"),
            _mime=mime,
            **data.model_dump(),
        )
        _jobs[jid] = job
        threading.Thread(target=_worker, args=(jid, score), daemon=True).start()
        return _public(job)


def listing():
    with _lock:
        return [_public(j) for j in reversed(list(_jobs.values()))]


def download(jid):
    with _lock:
        job = _find(jid)
        if job["state"] != "ready":
            raise HTTPException(409, "任务尚未完成。")
        path = Path(job["_tmp"].name) / job["name"]
        if not path.is_file():
            _finish(jid)
            raise HTTPException(404, "导出文件已被清理，请重新导出。")
        return path, job["_mime"]


def cancel(jid):
    with _lock:
        _stop(_find(jid))
        _finish(jid)
        return {"ok": True}


if __name__ == "__main__":
    kind, height, filename = sys.argv[1:]
    target = Path(filename)
    try:
        delivery.file(json.load(sys.stdin.buffer), kind, target, int(height))
    except ValueError as exc:
        target.with_suffix(".error").write_text(str(exc)[:300], "utf8")
        sys.exit(1)
else:
    atexit.register(_shutdown)
