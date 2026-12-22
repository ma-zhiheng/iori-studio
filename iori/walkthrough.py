"""Exercise the real editing loop against a temporary scripted Chat Completions peer."""

from __future__ import annotations

import argparse
import json
import threading
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, HTTPServer

from . import agent, arrange

_NOTICE = "本机脚本回放。未连接真实模型，无需密钥，不计费。"
_PROMPT = "第 2 小节左手力度减 12，每个音缩短四分之一拍，右手保持不变。"
_SCOPE = {"start": 4, "end": 8, "hand": "L"}
_CALLS = [
    {"tool": "inspect"},
    {"tool": "propose", "ops": [{"kind": "dynamics", "value": -12, "hand": "R"}]},
    {"tool": "propose", "ops": [{"kind": "dynamics", "value": -12, "end": 9}]},
    {
        "tool": "propose",
        "ops": [
            {"kind": "dynamics", "value": -12},
            {"kind": "shorten", "value": 0.25},
        ],
    },
    {"tool": "finish"},
]


def _score():
    """Four bars with contrasting bass and melody, including the end boundary."""
    left = [48, 55, 52, 55, 45, 52, 48, 52, 41, 48, 45, 48, 43, 50, 47, 48]
    right = [72, 76, 74, 72, 69, 72, 76, 79, 77, 76, 72, 69, 71, 74, 67, 72]
    notes = []
    for beat, (bass, lead) in enumerate(zip(left, right, strict=True)):
        for hand, pitch in (("L", bass), ("R", lead)):
            notes.append(
                {
                    "id": f"{hand}-{beat}",
                    "hand": hand,
                    "t": beat,
                    "d": 1,
                    "p": pitch,
                    "v": (66 if hand == "L" else 84) + (4 if beat % 4 == 0 else 0),
                }
            )
    return {"settings": {"mode": "solo", "span": 12, "bpm": 90}, "notes": notes}


def _provider(events):
    """Record actual per-turn feedback. Stop rather than script a fake recovery."""

    class Handler(BaseHTTPRequestHandler):
        timeout = 3

        def log_message(self, *args):
            pass

        def do_POST(self):
            if self.path != "/v1/chat/completions" or self.headers.get("Authorization"):
                self.send_error(400)
                return
            try:
                size = int(self.headers["Content-Length"])
                if not 0 < size <= 131072:
                    raise ValueError
                payload = json.loads(self.rfile.read(size))
                messages = payload["messages"]
                turn = len(events)
                if payload["model"] != "iori-script" or len(messages) != 2 + 2 * turn:
                    raise ValueError
                last = json.loads(messages[-1]["content"])
                if turn:
                    feedback = last["result"]
                    events[-1]["feedback"] = feedback
                    # No correction if the previous request silently escaped the guard.
                    if turn in (2, 3) and "error" not in feedback:
                        raise ValueError
                    if turn == 4 and feedback.get("changed") != 4:
                        raise ValueError
                elif any(last[k] != v for k, v in _SCOPE.items()):
                    raise ValueError
                call = _CALLS[turn]
            except (IndexError, KeyError, TypeError, ValueError):
                self.send_error(422)
                return
            events.append({"call": deepcopy(call)})
            message = {"role": "assistant", "content": json.dumps(call)}
            data = json.dumps({"choices": [{"message": message}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    return Handler


def run():
    score = _score()
    original = deepcopy(score)
    events = []
    with HTTPServer(("127.0.0.1", 0), _provider(events)) as server:
        thread = threading.Thread(
            target=server.serve_forever, args=(0.05,), daemon=True
        )
        thread.start()
        try:
            config = {
                "url": f"http://127.0.0.1:{server.server_port}/v1",
                "model": "iori-script",
            }
            result = agent.revise(score, _PROMPT, **_SCOPE, config=config)
        finally:
            server.shutdown()
            thread.join()
    before = original["notes"]
    after = result["notes"]
    right = [n for n in before if n["hand"] == "R"]
    outside = [n for n in before if not 4 <= n["t"] < 8]
    left = [n for n in before if n["hand"] == "L" and 4 <= n["t"] < 8]
    edited = {n["id"]: n for n in after}
    inspected = [[n[k] for k in ("t", "d", "p", "v", "hand")] for n in left]
    if len(events) != 5:
        raise ValueError("回放没有完成五轮请求。")
    # Independently compare the entire note set, including notes the model never saw.
    checks = {
        "inspection_scoped": events[0]["feedback"].get("notes") == inspected,
        "hand_rejected": bool(events[1]["feedback"].get("error")),
        "time_rejected": bool(events[2]["feedback"].get("error")),
        "diff_roundtrip": events[3]["feedback"].get("diff") == result["diff"],
        "original_unchanged": original == score,
        "right_unchanged": all(edited.get(n["id"]) == n for n in right),
        "outside_unchanged": all(edited.get(n["id"]) == n for n in outside),
        "same_note_ids": len(edited) == len(before) == len(after)
        and set(edited) == {n["id"] for n in before},
        "request_fulfilled": all(
            edited.get(n["id"]) == dict(n, v=n["v"] - 12, d=n["d"] - 0.25) for n in left
        ),
        "clean_audit": not arrange.audit(after, original["settings"]),
    }
    rows = [
        {
            "beat": n["t"],
            "pitch": n["p"],
            "velocity": [n["v"], edited[n["id"]]["v"]],
            "duration": [n["d"], edited[n["id"]]["d"]],
        }
        for n in left
        if n["id"] in edited
    ]
    return {
        "mode": "scripted-loopback",
        "notice": _NOTICE,
        "passed": all(checks.values()),
        "prompt": _PROMPT,
        "scope": dict(_SCOPE),
        "events": events,
        "tools": result["tools"],
        "checks": checks,
        "diff": result["diff"],
        "changes": rows,
        "protected": {"right_hand": len(right), "outside_selection": len(outside)},
    }


def _display(report):
    print(_NOTICE)
    if "error" in report:
        print("回放中断。", report["error"])
        return
    print(report["prompt"])
    print(
        "1. 查谱。左手选区为第 4 至第 8 拍（从 0 计，不含第 8 拍），"
        f"读到 {report['events'][0]['feedback']['count']} 个音符。"
    )
    for index, reason in ((1, "试改右手"), (2, "试把选区延长到第 9 拍")):
        feedback = report["events"][index]["feedback"]
        print(f"{index + 1}. {reason}。{feedback.get('error', '未收到拒绝。')}")
    print("4. 按反馈收窄范围，生成试听候选。")
    for row in report["changes"]:
        v, w = row["velocity"]
        d, e = row["duration"]
        print(
            f"   拍点 {row['beat']}   MIDI {row['pitch']}   力度 {v} → {w}   时值 {d} → {e} 拍"
        )
    if report["passed"]:
        print(
            f"5. 复核通过。右手 {report['protected']['right_hand']} 个音符和选区外 "
            f"{report['protected']['outside_selection']} 个音符均未改变。原稿未写入磁盘。"
        )
    else:
        print("5. 复核失败。", [k for k, ok in report["checks"].items() if not ok])


def main(argv=None):
    parser = argparse.ArgumentParser(description=_NOTICE)
    parser.add_argument("--json", action="store_true", help="输出完整的调用与验证记录")
    args = parser.parse_args(argv)
    try:
        report = run()
    except (ValueError, OSError) as exc:
        report = {
            "mode": "scripted-loopback",
            "notice": _NOTICE,
            "passed": False,
            "error": str(exc),
        }
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        _display(report)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
