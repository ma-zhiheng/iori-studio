"""Opt-in evaluation of a configured Chat Completions provider on synthetic music."""

from __future__ import annotations

import argparse
import json
import os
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
    delta: float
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
            expected = {**note, case.field: note[case.field] + case.delta}
            target.append(observed.get(note["id"]) == expected)
        else:
            protected.append(observed.get(note["id"]) == note)
    return {
        "target": bool(target) and all(target),
        "locality": len(observed) == len(after) == len(before) and all(protected),
    }


def _evaluate(case, config):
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
        if (
            "propose" in tools
            and "local" not in tools
            and row["audit"]
            and row["target"]
            and row["locality"]
            and score == original
        ):
            row["status"] = "passed"
    except Exception:  # noqa: BLE001
        # Never echo provider messages, URLs, exception strings or model output.
        row["status"] = "request_failed"
    row["original"] = score == original
    row["elapsed_ms"] = round((perf_counter() - started) * 1000)
    return row


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument(
        "--run",
        action="store_true",
        help="Use IORI_EVAL_URL, IORI_EVAL_MODEL and IORI_EVAL_KEY. Up to 15 billable requests.",
    )
    args = parser.parse_args(argv)
    if not args.run:
        print(
            json.dumps(
                {
                    "mode": "dry-run",
                    "cases": [case.name for case in _CASES],
                    "max_requests": 15,
                    "requests_sent": 0,
                }
            )
        )
        return 0
    try:
        if len(_CASES) > 3 or agent._MAX_TURNS > 5:
            raise ValueError
        config = _config()
    except ValueError:
        print(
            json.dumps(
                {"mode": "provider", "status": "invalid_config", "requests_sent": 0}
            )
        )
        return 2
    started = perf_counter()
    rows = [_evaluate(case, config) for case in _CASES]
    passed = sum(row["status"] == "passed" for row in rows)
    print(
        json.dumps(
            {
                "mode": "provider",
                "passed": passed,
                "total": len(rows),
                "elapsed_ms": round((perf_counter() - started) * 1000),
                "cases": rows,
            }
        )
    )
    return 0 if passed == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
