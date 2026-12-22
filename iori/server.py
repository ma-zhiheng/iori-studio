"""Loopback-only HTTP interface. Project documents never include provider config."""

import shutil
import tempfile
import threading
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, UploadFile, File, Form, Request, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from starlette.background import BackgroundTask
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import (
    agent,
    arrange,
    delivery,
    engrave,
    jobs,
    pipeline,
    pairs,
    proposals,
    render,
    store,
    references,
    stems,
)
from .schema import (
    Input,
    Acceptance,
    Note,
    Provider,
    RequestEdit,
    Revision,
    SheetRequest,
    Snapshot,
    StemID,
    validate_notes,
)

STATIC = Path(__file__).parent / "static"
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
app.mount("/static", StaticFiles(directory=STATIC), name="static")
heavy = threading.BoundedSemaphore(1)
MAX_MB = 320


@app.middleware("http")
async def local_only(request: Request, call_next):
    origin = request.headers.get("origin")
    if origin and origin != f"http://{request.headers.get('host')}":
        return Response(status_code=403)
    if request.method not in {"GET", "HEAD"}:
        if request.headers.get("x-iori") != "studio":
            return Response(status_code=403)
        n = request.headers.get(
            "content-length", "0" if request.method == "DELETE" else ""
        )
        if not n.isdigit() or int(n) > MAX_MB * 1024**2:
            return JSONResponse(
                {"detail": "请求总大小不能超过 320 MB"}, status_code=413
            )
    resp = await call_next(request)
    resp.headers.update(
        {
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "SAMEORIGIN",
            "Referrer-Policy": "no-referrer",
            "Cross-Origin-Resource-Policy": "same-origin",
        }
    )
    return resp


@app.exception_handler(RequestValidationError)
@app.exception_handler(ValidationError)
async def invalid(request, exc):
    return JSONResponse({"detail": "格式或数值超出范围，请检查输入。"}, status_code=422)


@app.exception_handler(ValueError)
async def report(request, exc):
    return JSONResponse({"detail": str(exc)[:300]}, status_code=400)


def with_audit(data):
    score = data["score"]
    data["issues"] = arrange.audit(score["notes"], score["settings"])
    return data


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/references")
def library(q: str = ""):
    return [
        {k: v for k, v in profile.items() if k not in ("motifs", "role_motifs")}
        for profile in pairs.search(q[:150], limit=6)
        + references.search(q[:150], limit=10)
    ]


@app.post("/api/pairs")
def learn_pair(
    source: UploadFile = File(...),
    arrangement: UploadFile = File(...),
    name: str = Form(..., min_length=1, max_length=90),
    bpm: float | None = Form(default=None, ge=20, le=300),
    offset: float | None = Form(default=None, ge=0, le=60),
):
    with tempfile.TemporaryDirectory(dir=store.home()) as tmp, heavy:
        profile = pairs.add(
            pipeline.stage(source, tmp),
            pipeline.stage(arrangement, tmp, 2),
            name=name.strip(),
            bpm=bpm,
            offset=offset,
        )
        return {k: v for k, v in profile.items() if k in {"id", "name", "pair"}}


def _local_provider():
    provider = getattr(app.state, "local_provider", None)
    return provider if provider and provider.alive() else None


@app.get("/api/capabilities")
def capabilities():
    return {
        "local_model": bool(_local_provider()),
        "blender": render.has_blender(),
        "demucs": stems.available(),
        "pitch": stems.pitch_available(),
    }


def _resolve(config: Provider) -> Provider:
    """The browser selects a mode. It never needs our private endpoint or key."""
    if not config.local_model:
        return config
    if config.url or config.model or config.key:
        raise ValueError("本机 AI 模式不能同时设置外部模型接口。")
    runtime = _local_provider()
    if not runtime:
        raise ValueError("本机 AI 未启动，请使用 --local-ai 启动或切换到本地规则。")
    return config.model_copy(update=runtime)


@app.post("/api/test")
def test_provider(config: Provider):
    return agent.test_connection(_resolve(config).model_dump())


@app.post("/api/import")
def restore_snapshot(file: UploadFile = File(...)):
    if (file.size or 0) > 32 * 1024**2:
        raise ValueError("工程快照应小于 32 MB。")
    snap = Snapshot.model_validate_json(file.file.read())
    return with_audit(pipeline.recover(snap))


@app.get("/api/projects")
def projects():
    return store.projects()


@app.post("/api/projects")
def create(
    options: str = Form("{}"),
    source: UploadFile | None = File(None),
    refs: list[UploadFile] | None = File(None),
    parts: list[UploadFile] | None = File(None),
):
    opts = Input.model_validate_json(options)
    opts.config = _resolve(opts.config)
    with tempfile.TemporaryDirectory(dir=store.home()) as tmp:
        return with_audit(
            pipeline.ingest(opts, tmp, source, parts or [], refs or [], heavy)
        )


@app.get("/api/projects/{pid}")
def project(pid: str, rev: int | None = None):
    return with_audit(store.read(pid, rev))


@app.get("/api/projects/{pid}/audio")
def original(pid: str, track: StemID | None = None):
    return FileResponse(store.source_file(pid, track))


@app.delete("/api/projects/{pid}")
def remove(pid: str, rev: int):
    store.remove(pid, rev)
    proposals.discard(pid)
    for job in jobs.listing():
        if job["pid"] == pid:
            jobs.cancel(job["id"])
    return {"ok": True}


@app.post("/api/projects/{pid}/save")
def save(pid: str, edit: Revision):
    score = store.read(pid, edit.restore or edit.base)["score"]
    if edit.title:
        score["title"] = edit.title.strip() or score["title"]
    if edit.credits:
        score.update(edit.credits.model_dump())
    if edit.trace:
        score["trace"] = [
            *score.get("trace", []),
            "校订 · v" + str(edit.base + 1),
            *[x[:500] for x in edit.trace],
        ][-1000:]
    if edit.notes is not None:
        score["notes"] = sorted(
            [n.model_dump() for n in edit.notes],
            key=lambda n: (n["t"], n["hand"], n["p"]),
        )
    if edit.bpm is not None:
        score["bpm"] = score["settings"]["bpm"] = edit.bpm
    if edit.message:
        if edit.message.end <= edit.message.start:
            raise ValueError("选区为空")
        score["comments"].append({**edit.message.model_dump(), "rev": edit.base + 1})
    validate_notes(score)
    return with_audit(store.save(score, edit.label, pid, edit.base))


@app.post("/api/projects/{pid}/preview")
def preview(pid: str, data: RequestEdit):
    doc = store.read(pid, data.base)
    msg, score = data.message, doc["score"]
    if data.base != doc["latest"]:
        raise HTTPException(409, "已有新版本，请重新打开。")
    result = agent.revise(
        score, msg.text, msg.start, msg.end, msg.hand, _resolve(data.config).model_dump()
    )
    notes = [Note.model_validate(n).model_dump() for n in result["notes"]]
    validate_notes({**score, "notes": notes})
    issues = arrange.audit(notes, score["settings"])
    key = proposals.stage(pid, data.base, msg, notes, result)
    return {**result, "proposal": key, "issues": issues}


@app.post("/api/projects/{pid}/proposals/{key}/accept")
def accept(pid: str, key: str, data: Acceptance):
    return with_audit(proposals.accept(pid, key, data.base))


@app.delete("/api/projects/{pid}/proposals/{key}")
def reject(pid: str, key: str):
    proposals.discard(pid, key)
    return {"ok": True}


@app.post("/api/projects/{pid}/sheet")
def notation(pid: str, data: SheetRequest):
    score = store.read(pid, data.base)["score"]
    if not data.source:
        if data.notes is not None:
            score["notes"] = [n.model_dump() for n in data.notes]
        if data.bpm:
            score["bpm"] = data.bpm
        validate_notes(score)
    with heavy:
        page = engrave.svg(score, page=data.page, source=data.source, part=data.part)
    return Response(page, media_type="image/svg+xml")


@app.post("/api/projects/{pid}/jobs")
def submit(pid: str, data: jobs.JobRequest):
    if data.kind in {"blend", "blender"} and not render.has_blender():
        raise ValueError("请安装 Blender 并在本机设置 IORI_BLENDER_EXE。")
    return jobs.submit(pid, data)


@app.get("/api/jobs")
def queue():
    return jobs.listing()


@app.delete("/api/jobs/{jid}")
def cancel(jid: str):
    return jobs.cancel(jid)


@app.get("/api/jobs/{jid}/download")
def download(jid: str):
    path, mime = jobs.download(jid)
    return FileResponse(path, media_type=mime, filename=path.name)


@app.get("/api/projects/{pid}/export/{kind}")
def export(
    pid: str, kind: delivery.Kind, rev: int, height: Literal["720", "1080"] = "720"
):
    score = store.read(pid, rev)["score"]
    name, mime = delivery.filename(kind, rev, height)
    headers = {"Content-Disposition": f'inline; filename="{name}"'}
    with heavy:
        if kind not in {"mp3", "mp4", "zip", "blend", "blender"}:
            return Response(
                delivery.document(score, kind), media_type=mime, headers=headers
            )
        folder = Path(tempfile.mkdtemp(prefix="iori-export-"))
        dest = folder / name
        try:
            delivery.file(score, kind, dest, int(height))
            return FileResponse(
                dest,
                filename=name,
                media_type=mime,
                background=BackgroundTask(shutil.rmtree, folder),
            )
        except Exception:
            shutil.rmtree(folder, ignore_errors=True)
            raise


@app.post("/api/open-midi")
def open_piano_midi(
    file: UploadFile = File(...), mode: Literal["solo", "duet"] = Form("solo")
):
    from .import_score import open_midi

    with tempfile.TemporaryDirectory(dir=store.home()) as tmp:
        path = pipeline.stage(file, tmp, 2)
        score = open_midi(path, Path(file.filename).stem[:100], mode)
        return with_audit(store.save(score, "导入钢琴 MIDI"))
