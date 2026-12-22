"""Open an existing piano MIDI for editing without re-arranging its notes."""

from collections import defaultdict
from pathlib import Path
from statistics import median

from . import listen, phrases, stems
from .schema import Note, Settings, validate_notes


def open_midi(path: Path, title: str, mode: str) -> dict:
    if path.suffix.lower() not in {".midi", ".mid"}:
        raise ValueError("请选择钢琴 MIDI 文件。")
    raw, bpm = listen._read_midi(path)
    groups = defaultdict(list)
    for n in raw:
        groups[n.part].append(n.pitch)
    if len(raw) > 30000:
        raise ValueError("编辑器最多支持 30,000 个音符，请分段导入。")
    hands = ["L", "R"] if mode == "solo" else ["L2", "R2", "L", "R"]
    if len(groups) > len(hands) or (mode == "duet" and len(groups) != 4):
        raise ValueError(
            "独奏请提供一到两个钢琴声部，四手联弹请提供四个钢琴声部。多乐器 MIDI 请用新建改编。"
        )
    # Track numbers can change after a DAW round-trip. Infer registers once per
    # track, preserving crossed notes throughout the piece.
    assignment = dict(zip(sorted(groups, key=lambda g: (median(groups[g]), g)), hands))
    analysis = stems.analyze(path, bpm)
    notes = []
    for i, n in enumerate(raw):
        start = round(n.start * 4)
        length = max(1, round(n.end * 4) - start)
        if length > 256:
            raise ValueError("单音过长，请在原工程中检查是否缺少抬键事件。")
        hand = (
            assignment[n.part] if len(groups) > 1 else ("R" if n.pitch >= 60 else "L")
        )
        notes.append(
            Note(
                id=f"import-{i}",
                hand=hand,
                t=start / 4,
                d=length / 4,
                p=n.pitch,
                v=n.velocity,
            ).model_dump()
        )
    notes.sort(key=lambda n: (n["t"], n["hand"], n["p"]))
    settings = Settings(mode=mode, bpm=bpm, pedal=False).model_dump(exclude_none=True)
    trace = [
        "沿用非打击乐钢琴音符的音高和力度，起止点吸附到十六分音符网格。",
        "采用首个速度，控制器、踏板和速度曲线未导入。",
    ]
    if len(groups) == 1:
        trace.append("单轨以中央 C 分手，请检查跨手与内声部。")
    else:
        trace.append("按各轨音高中位数从低到高分手，保留轨内交叉。")
    score = dict(
        **analysis,
        title=title,
        notes=notes,
        settings=settings,
        sections=phrases.detect_sections(analysis),
        lead=len(analysis["melody"]),
        sourceBpm=bpm,
        references=[],
        composer="",
        arranger="",
        comments=[],
        prompt="",
        trace=trace,
        summary="打开已有钢琴 MIDI，未重新编配。",
    )
    score["diagnostics"]["warnings"].extend(trace)
    validate_notes(score)
    return score
