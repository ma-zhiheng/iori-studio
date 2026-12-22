"""Render a saved Iori score without running a server or contacting a model."""

import argparse
import subprocess
import tempfile
from pathlib import Path

from pydantic import ValidationError

from . import render
from .schema import Snapshot, validate_notes

MAX_SNAPSHOT_BYTES = 32 * 1024 * 1024


def load_score(path: Path) -> dict:
    with path.open("rb") as src:
        data = src.read(MAX_SNAPSHOT_BYTES + 1)
    if len(data) > MAX_SNAPSHOT_BYTES:
        raise ValueError("项目快照超过 32 MiB，请先分段。")
    try:
        score = Snapshot.model_validate_json(data).model_dump()
    except ValidationError as exc:
        error = exc.errors(include_input=False, include_url=False)[0]
        field = ".".join(map(str, error["loc"])) or "JSON"
        raise ValueError(f"快照字段 {field} 无效。{error['msg']}") from exc
    validate_notes(score)
    return score


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m iori.recital", description=__doc__)
    parser.add_argument(
        "snapshot", type=Path, help="JSON snapshot exported by Iori Studio"
    )
    parser.add_argument(
        "-o", "--output", required=True, type=Path, help="Output .blend or .mp4"
    )
    parser.add_argument(
        "--bars",
        metavar=("FIRST", "LAST"),
        nargs=2,
        type=int,
        help="Render only these bars (one-based, inclusive); example: --bars 25 32",
    )
    parser.add_argument("--height", type=int, choices=(720, 1080), default=1080)
    parser.add_argument(
        "--roll",
        action="store_true",
        help="Render an MP4 keyboard roll without Blender",
    )
    parser.add_argument(
        "--force", action="store_true", help="Replace an existing output on success"
    )
    args = parser.parse_args(argv)
    output = args.output
    ext = output.suffix.lower()
    if ext not in (".mp4", ".blend") or args.roll and ext != ".mp4":
        parser.error("请导出 .mp4 或 .blend 文件。--roll 仅支持 .mp4。")
    if output.resolve() == args.snapshot.resolve():
        parser.error("输出文件不能覆盖输入快照。")
    if output.exists() and not args.force:
        parser.error("输出文件已存在。如需覆盖，请加 --force。")
    try:
        score = load_score(args.snapshot)
        if args.bars:
            score = render.excerpt(score, *args.bars)
        export = render.blend if ext == ".blend" else render.blender_video
        if args.roll:
            export = render.video
        output.parent.mkdir(parents=True, exist_ok=True)
        # Stage on the target filesystem so a failed render never replaces a good export.
        with tempfile.TemporaryDirectory(dir=output.parent, prefix=".iori-") as scratch:
            candidate = Path(scratch) / ("render" + ext)
            export(score, candidate, args.height)
            if not candidate.stat().st_size:
                raise ValueError("导出文件为空。")
            if output.exists() and not args.force:
                raise ValueError("输出文件在渲染期间已被创建，未覆盖。")
            candidate.replace(output)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"{exc}\n")
    print(output.resolve())


if __name__ == "__main__":
    main()
