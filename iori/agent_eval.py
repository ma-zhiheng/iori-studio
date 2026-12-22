"""Run a deterministic behavioural benchmark with python -m iori.agent_eval."""
from __future__ import annotations

from copy import deepcopy
import json

from . import agent, arrange, demo, phrases


def _fixture():
    """Two bars with sustained thirds, a bass pulse and one note outside scope."""
    settings = dict(mode="solo", style="anime", difficulty="hard", bpm=84,
                    density=65, energy=54, pedal=True, span=12)
    notes = [{"id": f"{t}-{p}", "t": t, "d": 1, "p": p, "v": 70, "hand": side}
             for t in range(9) for side, p in [("L", 43), ("R", 72), ("R", 76)]]
    return {"settings": settings, "notes": notes}


def evaluate():
    doc = _fixture()
    result = []

    def check(title, phrase, hand, expected, source=doc, start=0, end=8):
        before = deepcopy(source)
        try:
            edited = agent.revise(source, phrase, start, end, hand, {})["notes"]
        except ValueError:
            result.append(dict(case=title, passed=expected is None and source == before))
            return

        def selected(n):
            return start <= n["t"] < end and n["hand"] == hand

        def protected(notes):
            return {n["id"]: n for n in notes if not selected(n)}

        target = [n for n in edited if selected(n)]
        hard = {"span", "fingers", "invalid", "overlap"}
        issues = arrange.audit(edited, source["settings"])
        success = (source == before and protected(edited) == protected(before["notes"])
                   and not any(i["code"] in hard for i in issues)
                   and expected is not None and bool(target) and expected(target))
        result.append(dict(case=title, passed=success))

    check("dynamic balance", "左手不要太响，右手不变", "L", lambda ns: max(n["v"] for n in ns) < 70)
    check("melodic transposition", "transpose up 2", "R", lambda ns: {n["p"] for n in ns} == {74, 78})
    check("octave doubling", "叠加八度", "L", lambda ns: len(ns) == 16 and {n["p"] for n in ns} == {43, 55})
    check("phrase build", "渐强", "R", lambda ns: ns[0]["v"] < ns[-1]["v"])
    check("staccato", "shorter", "L", lambda ns: all(n["d"] == .75 for n in ns))
    check("pulse", "八分音符细分", "L", lambda ns: [n["t"] for n in ns] == [k / 2 for k in range(16)])
    check("space", "简化左手", "L", lambda ns: [n["t"] for n in ns] == [0, 2, 4, 6])
    check("rolled attack", "下行琶音", "R", lambda ns: ns[0]["p"] == 76 and ns[1]["t"] == .25)
    check("one bar", "第2小节左手力度+8", "L", lambda ns: [n["v"] for n in ns] == [70]*4 + [78]*4)
    check("no edit", "不要给左手加八度", "L", None)
    check("reject pitch overflow", "升高24个半音", "R", None)
    check("reject other hand", "右手强一些", "L", None)
    check("reject out-of-scope movement", "提前半拍", "R", None)
    melody = demo.seaside()
    melody["sections"] = phrases.detect_sections(melody)
    melody["settings"] = doc["settings"]
    melody["notes"] = arrange.arrange(melody, melody["settings"])
    reference = [(n["t"], n["p"]) for n in melody["notes"] if n["hand"] == "L" and 16 <= n["t"] < 32]
    check("rewrite selected bass", "重新编配古典伴奏", "L",
          lambda ns: [(n["t"], n["p"]) for n in ns] != reference, melody, 16, 32)
    return {"mode": "offline", "passed": sum(r["passed"] for r in result),
            "total": len(result), "cases": result}


if __name__ == "__main__":
    report = evaluate()
    print(json.dumps(report, indent=2))
    raise SystemExit(int(report["passed"] != report["total"]))
