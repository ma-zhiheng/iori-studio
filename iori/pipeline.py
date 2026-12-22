"""Compose reusable, portable scores from locally analysed music."""

import shutil
import uuid
from pathlib import Path
from . import agent, arrange, demo, listen, phrases, references, stems, store, pairs
from .schema import Settings, validate_notes


def stage(upload, folder, max_mb=280):
    if not upload.filename or (upload.size or 0) > max_mb * 1024**2:
        raise ValueError(f"单个文件不能超过 {max_mb} MB")
    ext = Path(upload.filename).suffix.lower()
    if not ext or not ext[1:].isalnum() or len(ext) > 12:
        raise ValueError("请保留正确的文件扩展名")
    path = Path(folder) / (uuid.uuid4().hex + ext)
    with path.open("wb") as dest:
        shutil.copyfileobj(upload.file, dest)
    return path


def miniature():
    a = demo.seaside()
    a["tracks"] = [
        dict(
            id="melody",
            name="主旋律",
            program=0,
            percussion=False,
            confidence=1,
            notes=a["melody"],
        )
    ]
    a["diagnostics"] = dict(
        mode="demo",
        bpmConfidence=1,
        leadConfidence=1,
        duration=a["beats"] * 60 / a["bpm"],
        warnings=[],
    )
    return a


def build(opts, analysis, title, profiles):
    """Never merge the entire input object into a stored project."""
    analysis["sections"] = phrases.detect_sections(analysis)
    settings = opts.settings.model_dump(exclude_none=True)
    settings.setdefault("bpm", analysis["bpm"])
    plan = agent.plan(
        analysis, settings, profiles, opts.prompt, opts.config.model_dump()
    )
    settings = Settings.model_validate(plan["settings"]).model_dump(exclude_none=True)
    trace = list(plan["trace"])
    notes = arrange.arrange(analysis, settings, profiles, trace=trace)
    score = {
        **analysis,
        "title": opts.title.strip() or title,
        "bpm": settings["bpm"],
        "composer": opts.composer.strip(),
        "arranger": opts.arranger.strip(),
        "settings": settings,
        "notes": notes,
        "references": profiles,
        "comments": [],
        "prompt": opts.prompt,
        "sourceBpm": analysis["bpm"],
        "offset": analysis.get("offset", 0),
        "summary": plan["reply"],
        "trace": trace[-1000:],
        "lead": len(analysis["melody"]),
    }
    validate_notes(score)
    return score


def persist(score, audio, separated):
    """Move staged files under random private names. Roll back partial imports."""
    moved = []

    def keep(path):
        dst = store.home() / (uuid.uuid4().hex + path.suffix.lower())
        path.replace(dst)
        moved.append(dst)
        return dst.name

    try:
        return store.save(
            score,
            "初版改编",
            source=keep(audio) if audio else None,
            tracks={k: keep(v) for k, v in separated.items()},
        )
    except Exception:
        for path in moved:
            path.unlink(missing_ok=True)
        raise


def ingest(opts, tmp, source, parts, refs, heavy):
    if len(refs) + len(opts.indexed) > 12:
        raise ValueError("每次最多选择 12 份参考谱。")
    if len(parts) != len(opts.partNames) or len(set(opts.partNames)) != len(parts):
        raise ValueError("请为每份分轨指定不同的乐器。")
    if (parts or opts.demucs) and (not source or (parts and opts.demucs)):
        raise ValueError("请导入原曲，并选择已有分轨或自动分离其中一种。")
    indexed = list(dict.fromkeys(opts.indexed))
    single = references.by_ids([k for k in indexed if not k.startswith("pair-")])
    paired = pairs.by_ids([k for k in indexed if k.startswith("pair-")])
    resolved = {v["id"]: v for v in single + paired}
    profiles = [resolved[k] for k in indexed]
    for ref in refs:
        profile = listen.extract_reference(stage(ref, tmp, 12))
        profile["name"] = Path(ref.filename).stem[:90]
        profiles.append(profile)
    audio = None
    separated = {}
    if source:
        path = stage(source, tmp)
        if path.suffix in {".midi", ".mid"}:
            if parts or opts.demucs:
                raise ValueError("MIDI 会直接读取音轨，无需分离或导入其他分轨。")
        else:
            audio = path
        with heavy:
            separated = {k: stage(f, tmp) for k, f in zip(opts.partNames, parts)}
            if opts.demucs:
                separated = stems.separate(path, Path(tmp) / "separated")
            analysis = stems.analyze(
                path, opts.settings.bpm, offset=opts.offset, parts=separated or None
            )
            if opts.demucs:
                analysis["diagnostics"]["mode"] = "demucs"
        title = Path(source.filename).stem[:100]
    else:
        analysis = miniature()
        title = "校订练习"
    score = build(opts, analysis, title, profiles)
    return persist(score, audio, separated)


def recover(snapshot):
    score = snapshot.model_dump(exclude_none=True)
    validate_notes(score)
    score.update(lead=len(score["melody"]), sections=[])
    score["settings"]["bpm"] = score["bpm"]
    score.setdefault("sourceBpm", score["bpm"])
    score.setdefault("beats", max(n["t"] + n["d"] for n in score["notes"]))
    if score["melody"]:
        score["sections"] = phrases.detect_sections(score)
    score["diagnostics"] = dict(
        mode="snapshot", warnings=["已从工程快照恢复。录音和其他版本保留在原电脑上。"]
    )
    return store.save(score, "导入工程快照")
