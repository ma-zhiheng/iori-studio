"""Only exercise local scripted providers. Do not inherit any real evaluation credentials."""

import json
import threading
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from iori import agent, provider_eval


@pytest.fixture(autouse=True)
def no_credentials(monkeypatch):
    for key in ("URL", "MODEL", "KEY"):
        monkeypatch.delenv("IORI_EVAL_" + key, raising=False)


def test_dry_run(monkeypatch, capsys):
    def unexpected(*args):
        pytest.fail("Dry run must not access config or start the agent")

    monkeypatch.setattr(provider_eval, "_config", unexpected)
    monkeypatch.setattr(agent, "revise", unexpected)
    assert provider_eval.main([]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["mode"] == "dry-run"
    assert data["suite"] == "numeric"
    assert data["cases"] == ["dynamics", "duration", "single_beat"]
    assert data["requests_sent"] == 0
    assert data["max_requests"] == 15
    assert provider_eval.main(["--suite", "phrasing"]) == 0
    extra = json.loads(capsys.readouterr().out)
    assert extra["suite"] == "phrasing"
    assert extra["cases"] == ["lighter_touch", "whole_tone", "breathing_space"]
    assert extra["requests_sent"] == 0 and extra["max_requests"] == 15
    with pytest.raises(SystemExit):
        provider_eval.main(["--r"])
    with pytest.raises(SystemExit):
        provider_eval.main(["--suite", "all", "--run"])


def test_invalid_config_cannot_fall_back_to_rules(monkeypatch, capsys):
    def unexpected(*args):
        pytest.fail("Invalid credentials should never start the agent")

    monkeypatch.setattr(agent, "revise", unexpected)
    assert provider_eval.main(["--run"]) == 2
    assert json.loads(capsys.readouterr().out)["requests_sent"] == 0


@pytest.mark.parametrize(
    ("suite", "scenario"),
    [
        ("numeric", "correct"),
        ("numeric", "wrong_scope"),
        ("numeric", "never_propose"),
        ("phrasing", "correct"),
        ("phrasing", "never_propose"),
    ],
)
def test_live_path_with_local_stub(monkeypatch, capsys, suite, scenario):
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            msgs = body["messages"]
            ctx = json.loads(msgs[1]["content"])
            calls.append(
                (self.path, self.headers.get("Authorization"), body["model"], ctx)
            )
            if scenario == "never_propose":
                call = {"tool": "inspect"}
            elif scenario == "wrong_scope" and ctx["start"] == 9:
                op = {"kind": "dynamics", "start": 8, "end": 12, "value": 8}
                call = {"tool": "propose", "ops": [op]}
            elif suite == "phrasing" and len(msgs) == 2:
                op = {
                    0: {"kind": "dynamics", "value": -8},
                    4: {"kind": "transpose", "value": 2},
                    8: {"kind": "shorten", "value": 0.5},
                }[ctx["start"]]
                call = {"tool": "propose", "ops": [op]}
            elif len(msgs) == 2:
                op = {
                    4: {"kind": "dynamics", "value": -12},
                    0: {"kind": "shorten", "value": 0.25},
                    9: {"kind": "dynamics", "value": 8},
                }[ctx["start"]]
                call = {"tool": "propose", "ops": [op]}
            else:
                call = {"tool": "finish"}
            message = {"role": "assistant", "content": json.dumps(call)}
            data = json.dumps(
                {"choices": [{"message": message}], "private": "sensitive-body"}
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        monkeypatch.setenv("IORI_EVAL_URL", f"http://127.0.0.1:{server.server_port}/v1")
        monkeypatch.setenv("IORI_EVAL_MODEL", "sensitive-model")
        monkeypatch.setenv("IORI_EVAL_KEY", "sensitive-key")
        thread = threading.Thread(
            target=server.serve_forever, args=(0.02,), daemon=True
        )
        thread.start()
        try:
            status = provider_eval.main(["--run", "--suite", suite])
        finally:
            server.shutdown()
            thread.join()
    captured = capsys.readouterr()
    assert "sensitive" not in captured.out and "127.0.0.1" not in captured.out
    assert not captured.err
    assert all(
        path == "/v1/chat/completions"
        and auth == "Bearer sensitive-key"
        and model == "sensitive-model"
        and "recent_comments" not in ctx
        and "notes" not in ctx
        for path, auth, model, ctx in calls
    )
    result = json.loads(captured.out)
    assert result["suite"] == suite
    assert result["total"] == 3 and result["elapsed_ms"] >= 0
    if suite == "numeric":
        assert calls[-1][3]["start"] == 9 and calls[-1][3]["end"] == 9.25
        assert calls[-1][3]["count"] == 1
    rows = result["cases"]
    assert all(row["original"] and row["elapsed_ms"] >= 0 for row in rows)
    if scenario == "never_propose":
        assert status == 1 and result["passed"] == 0 and len(calls) == 15
        assert all(
            row["status"] == "request_failed" and row["tool_steps"] is None
            for row in rows
        )
    elif scenario == "wrong_scope":
        assert status == 1 and result["passed"] == 2 and len(calls) == 7
        assert all(
            row["status"] == "passed" and row["tool_steps"] == 1 for row in rows[:2]
        )
        assert rows[-1]["status"] == "request_failed"
        assert rows[-1]["target"] is None and rows[-1]["locality"] is None
    else:
        steps = 1
        assert len(calls) == 3 * steps
        assert all(
            row["tool_steps"] == steps and row["target"] and row["audit"]
            for row in rows
        )
        assert status == 0 and result["passed"] == 3
        assert all(row["locality"] for row in rows)


def test_independent_scorer_detects_an_extra_beat_even_on_target_hit():
    case = provider_eval._CASES[-1]
    original = provider_eval._score()["notes"]
    edited = deepcopy(original)
    for n in edited:
        if n["hand"] == "L" and 8 <= n["t"] < 12:
            n["v"] += 8
    assert provider_eval._check(case, original, edited) == {
        "target": True,
        "locality": False,
    }


@pytest.mark.parametrize(
    ("index", "delta", "wrong"), [(0, -9, 1), (1, 2, 1), (2, -0.25, -0.1)]
)
def test_phrasing_checks_every_note_and_preserves_other_attributes(index, delta, wrong):
    case = provider_eval._PHRASING[index]
    original = provider_eval._score()["notes"]
    edited = deepcopy(original)
    selected = [
        n
        for n in edited
        if n["hand"] == case.hand and case.start <= n["t"] < case.start + 4
    ]
    assert len(selected) == 4
    for n in selected:
        n[case.field] += delta
    assert provider_eval._check(case, original, edited) == {
        "target": True,
        "locality": True,
    }
    selected[-1]["t"] += 0.25
    assert not provider_eval._check(case, original, edited)["target"]
    selected[-1]["t"] -= 0.25
    selected[-1][case.field] -= delta
    assert not provider_eval._check(case, original, edited)["target"]
    selected[-1][case.field] += wrong
    assert not provider_eval._check(case, original, edited)["target"]


def test_error_is_redacted(monkeypatch, capsys):
    def failure(*args):
        raise RuntimeError("sensitive error, model, URL and key")

    monkeypatch.setenv("IORI_EVAL_URL", "http://127.0.0.1:1234/v1")
    monkeypatch.setenv("IORI_EVAL_MODEL", "sensitive-model")
    monkeypatch.setattr(agent, "revise", failure)
    assert provider_eval.main(["--run"]) == 1
    captured = capsys.readouterr()
    assert not captured.err and "sensitive" not in captured.out
    assert json.loads(captured.out)["passed"] == 0
