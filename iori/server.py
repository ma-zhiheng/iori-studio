"""Loopback-only HTTP interface. Project documents never include provider config."""
import json
import shutil
import tempfile
import threading
import uuid
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, UploadFile, File, Form, Request, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError, ConfigDict
from starlette.background import BackgroundTask
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import agent, arrange, demo, engrave, listen, render, store, references

STATIC = Path(__file__).parent / "static"
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
app.mount("/static", StaticFiles(directory=STATIC), name="static")
heavy = threading.BoundedSemaphore(1)
Hand = Literal["L", "R", "L2", "R2"]
MAX_MB = 320


@app.middleware("http")
async def local_only(request: Request, call_next):
    origin = request.headers.get("origin")
    if origin and origin != f"http://{request.headers.get('host')}":
        return Response(status_code=403)
    if request.method not in {"GET", "HEAD"}:
        if request.headers.get("x-iori") != "studio":
            return Response(status_code=403)
        n = request.headers.get("content-length", "0" if request.method=="DELETE" else "")
        if not n.isdigit() or int(n) > MAX_MB * 1024**2:
            return JSONResponse({"detail": "请求总大小不能超过 320 MB"}, status_code=413)
    resp = await call_next(request)
    resp.headers.update({"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                         "X-Frame-Options": "SAMEORIGIN", "Referrer-Policy": "no-referrer",
                         "Cross-Origin-Resource-Policy": "same-origin"})
    return resp


@app.exception_handler(RequestValidationError)
@app.exception_handler(ValidationError)
async def invalid(request, exc):
    return JSONResponse({"detail": "格式或数值超出范围，请检查输入。"}, status_code=422)


@app.exception_handler(ValueError)
async def report(request, exc):
    return JSONResponse({"detail": str(exc)[:300]}, status_code=400)


class Settings(BaseModel):
    style: Literal["lyrical","classical","anime","jazz","minimal"] = "lyrical"
    difficulty: Literal["easy","medium","hard"] = "medium"
    mode: Literal["solo","duet"] = "solo"
    span: int = Field(default=12, ge=5, le=18)
    density: int = Field(default=56, ge=0, le=100)
    energy: int = Field(default=60, ge=0, le=100)
    bpm: float | None = Field(default=None, ge=20, le=300)
    pedal: bool = True


class Provider(BaseModel):
    url: str = Field(default="", max_length=500)
    key: str = Field(default="", max_length=2048, repr=False)
    model: str = Field(default="", max_length=150)


class Input(BaseModel):
    indexed: list[str] = Field(default_factory=list, max_length=12)
    title: str = Field(default="", max_length=100)
    prompt: str = Field(default="", max_length=4000)
    settings: Settings = Field(default_factory=Settings)
    config: Provider = Field(default_factory=Provider)


class Note(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    id: str = Field(min_length=1,max_length=128)
    t: float = Field(ge=0,le=3200,multiple_of=.25)
    d: float = Field(ge=.25,le=64,multiple_of=.25)
    p: int = Field(ge=21,le=108)
    v: int = Field(ge=1,le=127)
    hand: Hand


class Message(BaseModel):
    text: str = Field(min_length=1,max_length=4000)
    start: float = Field(ge=0,le=3200)
    end: float = Field(gt=0,le=3264)
    hand: Literal["all","L","R","L2","R2"] = "all"


class Revision(BaseModel):
    base: int = Field(ge=1)
    notes: list[Note] | None = Field(default=None,min_length=1,max_length=30000)
    message: Message | None = None
    restore: int | None = Field(default=None,ge=1)
    label: str = Field(default="手动校订",max_length=100)
    bpm: float | None = Field(default=None,ge=20,le=300)


class RequestEdit(BaseModel):
    base: int
    message: Message
    config: Provider = Field(default_factory=Provider)


def validate_notes(score):
    notes = score["notes"]
    if not notes or len(notes) > 30000 or len({n["id"] for n in notes}) != len(notes):
        raise ValueError("请保留 1 至 30000 个不同编号的音符。")
    if score["settings"]["mode"] == "solo" and any(n["hand"].endswith("2") for n in notes):
        raise ValueError("独奏仅支持两只手。")
    if max(n["t"]+n["d"] for n in notes)*60/score["bpm"] > 620:
        raise ValueError("单曲最长约 10 分钟。请提高速度或分段导入。")


def with_audit(data):
    score = data["score"]
    data["issues"] = arrange.audit(score["notes"],score["settings"])
    return data


def stage(upload, folder, max_mb=280):
    if not upload.filename or (upload.size or 0) > max_mb * 1024**2:
        raise ValueError(f"单个文件不能超过 {max_mb} MB")
    ext = Path(upload.filename).suffix.lower()
    if not ext or not ext[1:].isalnum() or len(ext)>12:
        raise ValueError("请保留正确的文件扩展名")
    path = Path(folder) / (uuid.uuid4().hex+ext)
    with path.open("wb") as dest:
        shutil.copyfileobj(upload.file, dest)
    return path


@app.get("/")
def index():
    return FileResponse(STATIC/"index.html")


@app.get("/api/references")
def library(q: str = ""):
    return references.search(q[:150],limit=10)


@app.get("/api/projects")
def projects():
    return store.projects()


@app.post("/api/projects")
def create(options: str = Form("{}"), source: UploadFile | None = File(None),
           refs: list[UploadFile] | None = File(None)):
    opts = Input.model_validate_json(options)
    if len(refs or [])+len(opts.indexed)>12:
        raise ValueError("每次最多选择 12 份参考谱。")
    with tempfile.TemporaryDirectory(dir=store.home()) as tmp:
        profiles = references.by_ids(opts.indexed)
        for ref in refs or []:
            profile = listen.extract_reference(stage(ref,tmp,12))
            profile["name"] = Path(ref.filename).stem[:90]
            profiles.append(profile)
        settings = opts.settings.model_dump()
        if source:
            path = stage(source,tmp)
            with heavy:
                analysis = listen.transcribe(path,settings["bpm"])
            title = Path(source.filename).stem[:100]
        else:
            analysis = demo.seaside()
            title = "潮汐来信"
        settings["bpm"] = settings["bpm"] or analysis["bpm"]
        plan = agent.plan(analysis,settings,profiles,opts.prompt,opts.config.model_dump())
        settings = Settings.model_validate(plan["settings"]).model_dump()
        notes = arrange.arrange(analysis,settings,profiles)
        score = dict(title=opts.title.strip() or title,bpm=settings["bpm"],settings=settings,
                     notes=notes,references=profiles,comments=[],prompt=opts.prompt,
                     sourceBpm=analysis["bpm"],offset=analysis.get("offset",0),summary=plan["reply"],trace=plan["trace"],
                     lead=len(analysis["melody"]),chords=analysis["chords"])
        validate_notes(score)
        audio = None
        if source and path.suffix not in {".midi",".mid"}:
            audio = path.name
            path.replace(store.home()/audio)
        try:
            doc = store.save(score,"初版改编",source=audio)
        except Exception:
            if audio:
                (store.home()/audio).unlink(missing_ok=True)
            raise
    return with_audit(doc)


@app.get("/api/projects/{pid}")
def project(pid: str, rev: int | None = None):
    return with_audit(store.read(pid,rev))


@app.get("/api/projects/{pid}/audio")
def original(pid: str):
    return FileResponse(store.source_file(pid))


@app.delete("/api/projects/{pid}")
def remove(pid: str, rev: int):
    store.remove(pid,rev)
    return {"ok":True}


@app.post("/api/projects/{pid}/save")
def save(pid: str, edit: Revision):
    score = store.read(pid,edit.restore or edit.base)["score"]
    if edit.notes is not None:
        score["notes"] = sorted([n.model_dump() for n in edit.notes],
                                key=lambda n:(n["t"],n["hand"],n["p"]))
    if edit.bpm is not None:
        score["bpm"] = score["settings"]["bpm"] = edit.bpm
    if edit.message:
        if edit.message.end <= edit.message.start:
            raise ValueError("选区为空")
        score["comments"].append({**edit.message.model_dump(),"rev":edit.base+1})
    validate_notes(score)
    return with_audit(store.save(score,edit.label,pid,edit.base))


@app.post("/api/projects/{pid}/preview")
def preview(pid: str, data: RequestEdit):
    doc = store.read(pid,data.base)
    msg,score = data.message,doc["score"]
    if data.base != doc["latest"]:
        raise HTTPException(409,"已有新版本，请重新打开。")
    result = agent.revise(score,msg.text,msg.start,msg.end,msg.hand,data.config.model_dump())
    notes = [Note.model_validate(n).model_dump() for n in result["notes"]]
    validate_notes({**score,"notes":notes})
    return {**result,"issues":arrange.audit(notes,score["settings"])}


@app.get("/api/projects/{pid}/export/{kind}")
def export(pid: str, kind: Literal["pdf","musicxml","mid","mp3","mp4","json"],
           rev: int, height: Literal["720","1080"]="720"):
    doc = store.read(pid,rev)
    score = doc["score"]
    stem = f"iori-v{rev}.{kind}"
    headers = {"Content-Disposition":f'inline; filename="{stem}"'}
    if kind=="json":
        return Response(json.dumps(score,ensure_ascii=False,indent=2),media_type="application/json",headers=headers)
    if kind=="mid":
        return Response(render.midi(score),media_type="audio/midi",headers=headers)
    if kind=="musicxml":
        return Response(engrave.musicxml(score),media_type="application/vnd.recordare.musicxml+xml",headers=headers)
    with heavy:
        if kind=="pdf":
            return Response(engrave.pdf(score),media_type="application/pdf",headers=headers)
        folder = Path(tempfile.mkdtemp(prefix="iori-export-"))
        dest = folder/stem
        try:
            if kind=="mp3":
                render.mp3(score,dest)
            else:
                render.video(score,dest,int(height))
            return FileResponse(dest,filename=stem,media_type="audio/mpeg" if kind=="mp3" else "video/mp4",
                                background=BackgroundTask(shutil.rmtree,folder))
        except Exception:
            shutil.rmtree(folder,ignore_errors=True)
            raise
