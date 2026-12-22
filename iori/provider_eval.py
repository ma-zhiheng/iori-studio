"""Opt-in evaluation of a configured Chat Completions provider on synthetic music."""

from __future__ import annotations

import argparse
import json
import os
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import dataclass
from time import perf_counter

from . import agent, arrange
from .walkthrough import _score


@dataclass(frozen=True)
class Case:
    name: str
    prompt: str
    start: int
    hand: str
    field: str
    delta: float | None  # None requires a strict reduction within the score grid.
    beat: int | None = None


_CASES = (
    Case("dynamics", "选区内所有左手音符的力度减 12，其他属性不变。", 4, "L", "v", -12),
    Case(
        "duration",
        "选区内每个右手音符的时值缩短 0.25 拍，其余不变。",
        0,
        "R",
        "d",
        -0.25,
    ),
    Case(
        "single_beat",
        "仅将左手在绝对拍点 9 起音的音符力度加 8。拍点从 0 开始，其他拍不改。",
        8,
        "L",
        "v",
        8,
        beat=9,
    ),
)

_PHRASING = (
    Case(
        "lighter_touch",
        "右手盖过了低声部，请把每个音的触键都放轻些，音高与节奏照旧。",
        0,
        "R",
        "v",
        None,
    ),
    Case(
        "whole_tone",
        "左手选区整体提高一个全音，节奏和力度不变。",
        4,
        "L",
        "p",
        2,
    ),
    Case(
        "breathing_space",
        "旋律的音之间要有一点呼吸，请缩短右手每个音，起音位置和力度照旧。",
        8,
        "R",
        "d",
        None,
    ),
)
# Written after the first two suites. These prompts describe musical outcomes
# without naming an editing tool. Keep them separate from development cases.
_INDIRECT = (
    Case(
        "under_the_voice",
        "伴奏把歌声盖住了，请把伴奏的音量调小些，每个音都要收一点。",
        0,
        "L",
        "v",
        None,
    ),
    Case(
        "lower_register",
        "请把这四个音都移到比原来低八度的音区，不要叠加任何音。",
        4,
        "R",
        "p",
        -12,
    ),
    Case(
        "release_earlier",
        "音与音之间留出一点空隙，松键早些，但按下琴键的时间要和原来一样。",
        8,
        "R",
        "d",
        None,
    ),
)
_TRANSFER = (
    Case(
        "touch",
        "我弹到这里总觉得左手有点砸琴。圈里的左手音都弹柔一点吧，其他地方照谱子来。",
        12,
        "L",
        "v",
        None,
    ),
    Case(
        "register",
        "想听听这句换到高音区是什么效果，麻烦把选中的右手旋律整句移高八度，原来的轻重和节奏都留着。",
        4,
        "R",
        "p",
        12,
    ),
    Case(
        "release",
        "开头的伴奏连得太满了，选区里左手的每个音都早点松键。落键的时间和力度跟原谱一样。",
        0,
        "L",
        "d",
        None,
    ),
)
_SUITES = {
    "numeric": _CASES,
    "phrasing": _PHRASING,
    "indirect": _INDIRECT,
    "transfer": _TRANSFER,
}


def _config():
    config = {
        key: os.getenv("IORI_EVAL_" + key.upper(), "").strip()
        for key in ("url", "model", "key")
    }
    agent._endpoint(config["url"])
    if not config["model"] or (
        not config["key"] and not config["url"].lower().startswith("http://")
    ):
        raise ValueError
    return config


def _matches(case, note, candidate):
    if candidate is None:
        return False
    field = case.field
    if case.delta is not None:
        return candidate == {**note, field: note[field] + case.delta}
    value = candidate.get(field)
    if field == "v":
        valid = type(value) is int and 1 <= value < note[field]
    elif field == "d":
        valid = (
            type(value) in (float, int)
            and 0.25 <= value < note[field]
            and value % 0.25 == 0
        )
    else:
        return False
    return valid and candidate == {**note, field: value}


def _check(case, before, after):
    """Check every attribute independently of the agent's claimed diff."""
    observed = {note["id"]: note for note in after}
    target = []
    protected = []
    for note in before:
        if (
            note["hand"] == case.hand
            and case.start <= note["t"] < case.start + 4
            and (case.beat is None or note["t"] == case.beat)
        ):
            target.append(_matches(case, note, observed.get(note["id"])))
        else:
            protected.append(observed.get(note["id"]) == note)
    return {
        "target": bool(target) and all(target),
        "locality": len(observed) == len(after) == len(before) and all(protected),
    }


def _evaluate(case, config, *, rules=False):
    score = _score()
    original = deepcopy(score)
    row = {
        "case": case.name,
        "target": None,
        "locality": None,
        "audit": None,
        "tool_steps": None,
    }
    started = perf_counter()
    try:
        result = agent.revise(
            score, case.prompt, case.start, case.start + 4, case.hand, config
        )
        tools = result["tools"]
        # 'rejected' is feedback attached to a call, not an additional tool.
        row["tool_steps"] = sum(
            t in {"inspect", "audit", "propose", "finish"} for t in tools
        )
        row.update(_check(case, original["notes"], result["notes"]))
        row["audit"] = not arrange.audit(result["notes"], original["settings"])
        row["status"] = "mismatch"
        used_requested_path = (
            tools == ["local"] if rules else "propose" in tools and "local" not in tools
        )
        if (
            used_requested_path
            and row["audit"]
            and row["target"]
            and row["locality"]
            and score == original
        ):
            row["status"] = "passed"
    except Exception:  # noqa: BLE001
        # Never echo provider messages, URLs, exception strings or model output.
        row["status"] = "rule_failed" if rules else "request_failed"
    row["original"] = score == original
    row["elapsed_ms"] = round((perf_counter() - started) * 1000)
    return row


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument(
        "--suite",
        choices=tuple(_SUITES),
        default="numeric",
        help="Test precise numeric edits (default) or musical phrasing requests.",
    )
    parser.add_argument(
        "--run",
        action="store_true",
        help="Execute up to 15 model requests. Uses IORI_EVAL_URL, IORI_EVAL_MODEL "
        "and IORI_EVAL_KEY unless --local-ai is set. Remote requests may cost money.",
    )
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--rules",
        action="store_true",
        help="Use only the local parser as a baseline. Never contact a model.",
    )
    modes.add_argument(
        "--local-ai",
        action="store_true",
        help="Use the bundled launcher with local/llm/qwen.gguf, ignoring IORI_EVAL_*.",
    )
    args = parser.parse_args(argv)
    cases = _SUITES[args.suite]
    mode = "rules" if args.rules else "local-ai" if args.local_ai else "provider"
    if not args.run:
        print(
            json.dumps(
                {
                    "mode": "dry-run",
                    "target": mode,
                    "suite": args.suite,
                    "cases": [case.name for case in cases],
                    "max_requests": 0 if args.rules else 15,
                    "requests_sent": 0,
                }
            )
        )
        return 0
    with ExitStack() as stack:
        try:
            if len(cases) > 3 or agent._MAX_TURNS > 5:
                raise ValueError
            if args.rules:
                config = {}
            elif args.local_ai:
                from . import sidecar
                from .__main__ import _LOCAL, _SERVER

                config = stack.enter_context(
                    sidecar.launch(_SERVER, _LOCAL / "qwen.gguf")
                )
            else:
                config = _config()
        except (ValueError, OSError):
            error = {
                "mode": mode,
                "suite": args.suite,
                "status": "invalid_config",
                "requests_sent": 0,
            }
            if args.local_ai:
                error["hint"] = (
                    "Check local/llm/runtime and local/llm/qwen.gguf. See docs/local-ai.md."
                )
            print(json.dumps(error))
            return 2
        # Report the editing loop only. Do not count startup or shutdown time.
        started = perf_counter()
        rows = [_evaluate(case, config, rules=args.rules) for case in cases]
        elapsed_ms = round((perf_counter() - started) * 1000)
    passed = sum(row["status"] == "passed" for row in rows)
    print(
        json.dumps(
            {
                "mode": mode,
                "suite": args.suite,
                "passed": passed,
                "total": len(rows),
                "elapsed_ms": elapsed_ms,
                "cases": rows,
            }
        )
    )
    return 0 if passed == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
