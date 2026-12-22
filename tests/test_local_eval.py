"""Exercise the evaluation launcher's lifecycle without a model or remote calls."""

import json
from contextlib import contextmanager

import pytest

from iori import __main__ as cli
from iori import agent, provider_eval, sidecar


def unexpected(*args, **kwargs):
    pytest.fail("Unexpected access to a model, process or external configuration")


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setattr(provider_eval, "_config", unexpected)
    monkeypatch.setattr(sidecar, "launch", unexpected)
    monkeypatch.setattr(agent, "_chat", unexpected)


def test_local_dry_run_never_loads_model(capsys):
    assert provider_eval.main(["--local-ai", "--suite", "phrasing"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["mode"] == "dry-run"
    assert result["target"] == "local-ai" and result["suite"] == "phrasing"
    assert result["requests_sent"] == 0


@pytest.mark.parametrize("suite", ["numeric", "phrasing"])
def test_local_eval_uses_one_session_even_on_failed_edits(monkeypatch, capsys, suite):
    events = []
    credentials = {
        "url": "http://127.0.0.1:1234/v1",
        "key": "sensitive-secret",
        "model": "sensitive-name",
    }

    @contextmanager
    def fake_launch(server, weights):
        assert server == cli._SERVER and weights == cli._LOCAL / "qwen.gguf"
        events.append("start")
        try:
            yield credentials
        finally:
            events.append("stop")

    def fail_edit(config, messages):
        events.append(config)
        raise ValueError(str(config))

    monkeypatch.setattr(sidecar, "launch", fake_launch)
    monkeypatch.setattr(agent, "_chat", fail_edit)
    assert provider_eval.main(["--local-ai", "--run", "--suite", suite]) == 1
    assert events == ["start", credentials, credentials, credentials, "stop"]
    captured = capsys.readouterr()
    assert not captured.err and "sensitive" not in captured.out
    assert credentials["url"] not in captured.out
    result = json.loads(captured.out)
    assert result["mode"] == "local-ai" and result["suite"] == suite
    assert result["passed"] == 0 and result["total"] == 3


def test_local_failure_reports_installation_hint_without_fallback(monkeypatch, capsys):
    @contextmanager
    def unavailable(*args):
        raise ValueError("sensitive path")
        yield

    monkeypatch.setattr(sidecar, "launch", unavailable)
    monkeypatch.setattr(agent, "revise", unexpected)
    assert provider_eval.main(["--local-ai", "--run"]) == 2
    captured = capsys.readouterr()
    assert not captured.err and "sensitive" not in captured.out
    result = json.loads(captured.out)
    assert result["mode"] == "local-ai" and result["status"] == "invalid_config"
    assert result["requests_sent"] == 0 and "qwen.gguf" in result["hint"]


@pytest.mark.parametrize("suite", ["numeric", "phrasing", "indirect", "transfer"])
def test_rule_baseline_never_loads_a_model(monkeypatch, capsys, suite):
    monkeypatch.setattr(agent, "_chat", unexpected)
    assert provider_eval.main(["--rules", "--suite", suite]) == 0
    assert json.loads(capsys.readouterr().out)["max_requests"] == 0
    status = provider_eval.main(["--rules", "--suite", suite, "--run"])
    report = json.loads(capsys.readouterr().out)
    assert report["mode"] == "rules" and report["total"] == 3
    assert all(
        row["original"] and row["tool_steps"] in (None, 0) for row in report["cases"]
    )
    assert status == (0 if report["passed"] == 3 else 1)


def test_evaluation_modes_are_exclusive():
    with pytest.raises(SystemExit):
        provider_eval.main(["--rules", "--local-ai", "--run"])
