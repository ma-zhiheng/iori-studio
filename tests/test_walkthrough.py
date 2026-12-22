"""Regression tests for the end-to-end scripted musical edit demonstration."""

import json
import os
import subprocess
import sys

import pytest

from iori import walkthrough


def test_json_cli_no_credentials_or_user_projects(tmp_path):
    home = tmp_path / "unused"
    result = subprocess.run(
        [sys.executable, "-m", "iori.walkthrough", "--json"],
        env={
            **os.environ,
            "IORI_HOME": str(home),
            "OPENAI_API_KEY": "unused-test-key",
            "OPENAI_BASE_URL": "https://invalid.invalid",
            "HTTPS_PROXY": "http://127.0.0.1:1",
            "HTTP_PROXY": "http://127.0.0.1:1",
            "NO_PROXY": "",
        },
        capture_output=True,
        check=True,
        text=True,
        timeout=30,
    )
    assert not home.exists()
    assert "unused-test-key" not in result.stdout + result.stderr
    report = json.loads(result.stdout)
    assert (
        report["mode"] == "scripted-loopback" and "未连接真实模型" in report["notice"]
    )
    assert report["passed"] and all(report["checks"].values())
    assert report["tools"] == [
        "inspect",
        "propose",
        "rejected",
        "propose",
        "rejected",
        "propose",
        "finish",
    ]
    assert report["scope"] == {"start": 4, "end": 8, "hand": "L"}
    inspection, bad_hand, bad_end, fixed, done = report["events"]
    assert len(inspection["feedback"]["notes"]) == 4
    assert all(4 <= n[0] < 8 and n[-1] == "L" for n in inspection["feedback"]["notes"])
    assert bad_hand["call"]["ops"][0]["hand"] == "R" and bad_hand["feedback"]["error"]
    assert bad_end["call"]["ops"][0]["end"] > 8 and bad_end["feedback"]["error"]
    assert fixed["feedback"]["diff"] == report["diff"]
    assert fixed["feedback"]["changed"] == 4 and done["call"]["tool"] == "finish"
    assert report["diff"] == {
        "hands": ["L"],
        "start": 4,
        "end": 8,
        "added": 0,
        "removed": 0,
        "modified": 4,
        "pitch": 0,
        "onset": 0,
        "velocity": 4,
        "duration": 4,
    }
    assert report["protected"] == {"right_hand": 16, "outside_selection": 24}
    assert [n["beat"] for n in report["changes"]] == [4, 5, 6, 7]
    for row in report["changes"]:
        assert row["duration"] == [1, 0.75]
        assert row["velocity"][0] - row["velocity"][1] == 12


def test_console_output(capsys):
    assert walkthrough.main([]) == 0
    text = capsys.readouterr().out
    assert "本机脚本回放" in text and "未连接真实模型" in text
    assert "复核通过" in text and "右手 16" in text and "选区外 24" in text


@pytest.mark.parametrize(
    ("victim", "failed"),
    [
        ("R-5", "right_unchanged"),
        ("L-8", "outside_unchanged"),
        ("L-4", "request_fulfilled"),
    ],
)
def test_does_not_trust_unchanged_diff_on_return(monkeypatch, capsys, victim, failed):
    revise = walkthrough.agent.revise

    def regress(*args, **kwargs):
        candidate = revise(*args, **kwargs)
        # Reproduce a regression after the engine has already reported the correct diff.
        next(n for n in candidate["notes"] if n["id"] == victim)["v"] -= 1
        return candidate

    monkeypatch.setattr(walkthrough.agent, "revise", regress)
    assert walkthrough.main(["--json"]) == 1
    result = json.loads(capsys.readouterr().out)
    assert not result["passed"] and not result["checks"][failed]


def test_recovery_needs_a_real_rejection(monkeypatch, capsys):
    # A replaced first proposal now *obeys* the scope. The scripted callback
    # must stop if it did not actually receive the expected rejection.
    calls = list(walkthrough._CALLS)
    calls[1] = {
        "tool": "propose",
        "ops": [{"kind": "dynamics", "hand": "L", "value": 4}],
    }
    monkeypatch.setattr(walkthrough, "_CALLS", calls)
    assert walkthrough.main(["--json"]) == 1
    result = json.loads(capsys.readouterr().out)
    assert not result["passed"] and "422" in result["error"]
