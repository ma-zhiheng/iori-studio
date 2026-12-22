"""Deterministic exports for a single immutable revision."""

import json
from pathlib import Path
from typing import Literal
from zipfile import ZIP_DEFLATED, ZipFile

from . import engrave, render

Kind = Literal[
    "pdf",
    "musicxml",
    "mid",
    "json",
    "mp3",
    "mp4",
    "source-pdf",
    "source-musicxml",
    "source-mid",
    "primo-pdf",
    "primo-musicxml",
    "secondo-pdf",
    "secondo-musicxml",
    "blend",
    "blender",
    "zip",
]
TYPES = {
    "pdf": "application/pdf",
    "musicxml": "application/vnd.recordare.musicxml+xml",
    "mid": "audio/midi",
    "json": "application/json",
    "mp3": "audio/mpeg",
    "mp4": "video/mp4",
    "zip": "application/zip",
    "blend": "application/octet-stream",
}


def filename(kind, rev, height):
    suffix = kind.split("-")[-1]
    prefix = "iori-v" + str(rev)
    if "-" in kind:
        prefix += "-" + kind.split("-")[0]
    if kind in {"blender", "mp4"}:
        prefix += f"-{kind}-{height}p"
        suffix = "mp4"
    return f"{prefix}.{suffix}", TYPES[suffix]


def document(score, kind):
    if kind.startswith("source-"):
        if not score.get("tracks"):
            raise ValueError("此版本未保存原曲音轨，请重新导入原曲。")
        return {
            "source-pdf": engrave.source_pdf,
            "source-musicxml": engrave.source_musicxml,
            "source-mid": render.source_midi,
        }[kind](score)
    if kind == "json":
        return json.dumps(score, ensure_ascii=False, indent=2, allow_nan=False).encode()
    if kind == "mid":
        return render.midi(score)
    part, _, ext = kind.rpartition("-")
    if part and score["settings"]["mode"] != "duet":
        raise ValueError("只有四手联弹可以导出分谱。")
    return {"pdf": engrave.pdf, "musicxml": engrave.musicxml}[ext](
        score, part=part or None
    )


def file(score, kind, dest: Path, height):
    if kind == "zip":
        formats = ["pdf", "musicxml", "mid"]
        if score.get("tracks"):
            formats += ["source-pdf", "source-musicxml", "source-mid"]
        if score["settings"]["mode"] == "duet":
            formats += [
                "primo-pdf",
                "secondo-pdf",
                "primo-musicxml",
                "secondo-musicxml",
            ]
        with ZipFile(dest, "w", ZIP_DEFLATED, compresslevel=3) as zf:
            for fmt in formats:
                name, _, ext = fmt.rpartition("-")
                zf.writestr(f"{name or 'piano'}.{ext}", document(score, fmt))
            mp3 = dest.with_name("piano.mp3")
            render.mp3(score, mp3)
            zf.write(mp3, mp3.name)
    elif kind == "mp3":
        render.mp3(score, dest)
    elif kind in {"mp4", "blender", "blend"}:
        {"mp4": render.video, "blender": render.blender_video, "blend": render.blend}[
            kind
        ](score, dest, height)
    else:
        dest.write_bytes(document(score, kind))
