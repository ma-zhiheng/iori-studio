"""Only exercise local scripted providers. Do not inherit any real evaluation credentials."""

import json
import threading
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
    assert data["requests_sent"] == 0
    assert data["max_requests"] == 15
    with pytest.raises(SystemExit):
        provider_eval.main(["--r"])


def test_invalid_config_cannot_fall_back_to_rules(monkeypatch, capsys):
    def unexpected(*args):
        pytest.fail("Invalid credentials should never start the agent")

    monkeypatch.setattr(agent, "revise", unexpected)
    assert provider_eval.main(["--run"]) == 2
    assert json.loads(capsys.readouterr().out)["requests_sent"] == 0


@pytest.mark.parametrize("scenario", ["correct", "wrong_scope", "never_propose"])
def test_live_path_with_local_stub(monkeypatch, capsys, scenario):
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
            elif len(msgs) == 2:
                op = {
                    4: {"kind": "dynamics", "value": -12},
                    0: {"kind": "shorten", "value": 0.25},
                    8: {"kind": "dynamics", "value": 8},
                }[ctx["start"]]
                if ctx["start"] == 8 and scenario == "correct":
                    op.update(start=9, end=10)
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
            status = provider_eval.main(["--run"])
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
    assert result["total"] == 3 and result["elapsed_ms"] >= 0
    rows = result["cases"]
    assert all(row["original"] and row["elapsed_ms"] >= 0 for row in rows)
    if scenario == "never_propose":
        assert status == 1 and result["passed"] == 0 and len(calls) == 15
        assert all(
            row["status"] == "request_failed" and row["tool_steps"] is None
            for row in rows
        )
    else:
        assert len(calls) == 6
        assert all(
            row["tool_steps"] == 2 and row["target"] and row["audit"] for row in rows
        )
        if scenario == "correct":
            assert status == 0 and result["passed"] == 3
            assert all(row["locality"] for row in rows)
        else:
            assert status == 1 and result["passed"] == 2
            assert not rows[-1]["locality"]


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
