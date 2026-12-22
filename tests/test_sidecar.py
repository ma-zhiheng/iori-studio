"""No executable, model, credentials or listening server is needed for these tests."""

import os
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest

from iori import sidecar


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    server = tmp_path / "llama-server.exe"
    model = tmp_path / "测试 模型.GGUF"
    server.touch()
    model.touch()
    state = SimpleNamespace(
        server=server, model=model, process=Mock(), attempts=0, scenario="ok"
    )
    state.process.poll.return_value = None

    def start(args, **kwargs):
        state.argv = args
        state.options = kwargs
        state.file = Path(args[args.index("--api-key-file") + 1])
        state.key = state.file.read_text("ascii").strip()
        if os.name != "nt":
            assert state.file.stat().st_mode & 0o077 == 0
        assert not any(state.key in arg for arg in args)
        assert state.key not in kwargs["env"].values()
        if state.scenario == "spawn":
            raise OSError("sensitive-error")
        return state.process

    def respond(request):
        port = int(state.argv[state.argv.index("--port") + 1])
        assert request.url.host == "127.0.0.1" and request.url.port == port
        if request.url.path == "/health":
            state.attempts += 1
            if state.scenario == "timeout" or state.attempts == 1:
                raise httpx.ConnectError("sensitive-error")
            if state.attempts == 2:
                return httpx.Response(503)
            if state.scenario == "redirect":
                return httpx.Response(
                    302, headers={"Location": "https://invalid.invalid/"}
                )
            if state.scenario == "malformed":
                return httpx.Response(200, text="sensitive-error")
            return httpx.Response(200, json={"status": "ok"})
        assert request.url.path == "/v1/models"
        assert request.headers["Authorization"] == "Bearer " + state.key
        alias = "other" if state.scenario == "mismatch" else "qwen-iori"
        return httpx.Response(200, json={"data": [{"id": alias}]})

    client_class = httpx.Client

    def client(**options):
        assert options["trust_env"] is False and options["follow_redirects"] is False
        return client_class(transport=httpx.MockTransport(respond), **options)

    monkeypatch.setattr(sidecar.httpx, "Client", client)
    monkeypatch.setattr(sidecar.subprocess, "Popen", start)
    monkeypatch.setattr(sidecar.time, "sleep", lambda _: None)
    return state


def test_launch_is_local_ephemeral_and_scoped(runtime, monkeypatch, capsys):
    r = runtime
    for name in (
        "IORI_EVAL_KEY",
        "OPENAI_API_KEY",
        "LLAMA_ARG_API_KEY",
        "HF_TOKEN",
        "HTTPS_PROXY",
    ):
        monkeypatch.setenv(name, "do-not-forward")
    with sidecar.launch(r.server, r.model) as cfg:
        args = r.argv
        assert args[0] == str(r.server.resolve())
        assert not r.file.exists() and len(r.key) > 30
        assert r.attempts == 3
        assert r.options["stdout"] == r.options["stderr"] == subprocess.DEVNULL
        assert "do-not-forward" not in r.options["env"].values()
        assert r.options["creationflags"] == (
            subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        )
        assert set(args) >= {
            "--no-webui",
            "--offline",
            "--no-agent",
            "--no-mmproj",
            "--no-slots",
        }
        for opt, value in {
            "--model": str(r.model.resolve()),
            "--host": "127.0.0.1",
            "--alias": "qwen-iori",
            "--cors-origins": "localhost",
            "--threads": "6",
            "--threads-batch": "8",
            "--parallel": "1",
            "--ctx-size": "6144",
            "--n-predict": "384",
            "--temp": "0",
            "--seed": "42",
        }.items():
            assert args[args.index(opt) + 1] == value
        port = int(args[args.index("--port") + 1])
        assert 0 < port < 65536
        assert cfg == {
            "local_model": True,
            "url": f"http://127.0.0.1:{port}/v1",
            "key": r.key,
            "model": "qwen-iori",
        }
        r.process.terminate.assert_not_called()
    r.process.terminate.assert_called_once()
    r.process.wait.assert_called_once()
    r.process.kill.assert_not_called()
    assert not r.file.parent.exists()
    log = capsys.readouterr()
    assert not log.out and not log.err


@pytest.mark.parametrize(
    "scenario", ["spawn", "exited", "redirect", "malformed", "mismatch", "timeout"]
)
def test_failed_start_always_cleans_up(runtime, monkeypatch, scenario):
    r = runtime
    r.scenario = scenario
    if scenario == "exited":
        r.process.poll.return_value = 1
    if scenario == "timeout":
        ticks = iter([0, 1, 200])
        monkeypatch.setattr(
            sidecar,
            "time",
            SimpleNamespace(monotonic=lambda: next(ticks), sleep=lambda _: None),
        )
    with (
        pytest.raises(ValueError, match="本地模型") as exc,
        sidecar.launch(r.server, r.model),
    ):
        pytest.fail("Unexpected successful launch")
    assert not r.file.parent.exists()
    assert "sensitive-error" not in str(exc.value) and r.key not in str(exc.value)
    if scenario in ("spawn", "exited"):
        r.process.terminate.assert_not_called()
    else:
        r.process.terminate.assert_called_once()
        r.process.wait.assert_called_once()


def test_user_error_preserved_and_stubborn_process_reaped(runtime):
    r = runtime
    r.process.wait.side_effect = [subprocess.TimeoutExpired("test", 5), 0]
    with (
        pytest.raises(OSError, match="studio failed"),
        sidecar.launch(r.server, r.model),
    ):
        raise OSError("studio failed")
    r.process.kill.assert_called_once()
    assert r.process.wait.call_count == 2
    assert not r.file.parent.exists()


def test_new_key_each_launch(runtime):
    r = runtime
    with sidecar.launch(r.server, r.model) as first:
        previous = first["key"]
    with sidecar.launch(r.server, r.model) as second:
        assert second["key"] != previous


@pytest.mark.parametrize("code", [0, 1])
def test_provider_detects_unexpected_exit(runtime, code):
    r = runtime
    with sidecar.launch(r.server, r.model) as provider:
        assert isinstance(provider, dict) and provider.alive()
        assert set(provider) == {"url", "key", "model", "local_model"}
        r.process.poll.return_value = code
        assert not provider.alive()
    r.process.terminate.assert_not_called()


def test_job_handle_closes_after_child_even_when_startup_fails(runtime, monkeypatch):
    events = []

    def bind(process, stack):
        stack.callback(events.append, "close job")
        return True

    monkeypatch.setattr(sidecar, "_bind_windows_job", bind)
    runtime.process.wait.side_effect = lambda timeout: events.append("wait")
    runtime.scenario = "mismatch"
    with pytest.raises(ValueError), sidecar.launch(runtime.server, runtime.model):
        pytest.fail("invalid model should fail the startup check")
    assert events == ["wait", "close job"]


def test_files_checked_before_launch(runtime, tmp_path):
    r = runtime
    for server, model in (
        (tmp_path, r.model),
        (r.server, r.server),
        (r.server, tmp_path / "missing.gguf"),
    ):
        with pytest.raises(ValueError, match="请选择"), sidecar.launch(server, model):
            pytest.fail("Should not start")
    assert not hasattr(r, "argv")
