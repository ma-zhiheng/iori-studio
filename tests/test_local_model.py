"""The UI can request the child model without ever learning its key."""

import json
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient

from iori import __main__ as cli
from iori import agent, render, sidecar
from iori.server import app
from iori.walkthrough import _score


class FakeRuntime(dict):
    def alive(self):
        return True


RUNTIME = FakeRuntime(
    url="http://127.0.0.1:43123/v1", key="ephemeral-test-only", model="private-model"
)
LOCAL = {"local_model": True, "preferences": "适当留白"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("IORI_HOME", str(tmp_path))
    monkeypatch.setattr(app.state, "local_provider", None, raising=False)
    with TestClient(app, headers={"Host": "localhost", "x-iori": "studio"}) as c:
        yield c


def test_model_must_be_started_and_selected(client, monkeypatch):
    assert client.get("/api/capabilities").json()["local_model"] is False
    assert client.post("/api/test", json=LOCAL).status_code == 400
    assert (
        client.post(
            "/api/projects", data={"options": json.dumps({"config": LOCAL})}
        ).status_code
        == 400
    )
    app.state.local_provider = RUNTIME
    for field in ("url", "model", "key"):
        response = client.post("/api/test", json={**LOCAL, field: "external"})
        assert response.status_code == 400
        assert "external" not in response.text
    received = []
    monkeypatch.setattr(
        agent, "_chat", lambda config, messages: received.append(config) or {"ok": True}
    )
    assert client.post("/api/test", json={}).status_code == 400
    external = {"model": "custom", "key": "explicit", "url": "https://example.org/v1"}
    assert client.post("/api/test", json=external).status_code == 200
    assert len(received) == 1
    assert all(received[0][k] == v for k, v in external.items())


def test_dead_process_does_not_receive_requests(client, monkeypatch):
    app.state.local_provider = FakeRuntime(RUNTIME)
    monkeypatch.setattr(app.state.local_provider, "alive", lambda: False)
    monkeypatch.setattr(
        agent, "_chat", lambda *_: pytest.fail("Reused a dead endpoint")
    )
    assert client.get("/api/capabilities").json()["local_model"] is False
    assert client.post("/api/test", json=LOCAL).status_code == 400


def test_credentials_are_not_exported(client, monkeypatch, tmp_path):
    app.state.local_provider = RUNTIME
    calls = []
    replies = iter(
        [
            {"ok": True},
            {"settings": {"style": "anime"}, "section_plan": []},
            {"tool": "propose", "ops": [{"kind": "dynamics", "value": -5}]},
        ]
    )

    def model(config, messages):
        assert all(config[k] == v for k, v in RUNTIME.items())
        assert config["preferences"] == LOCAL["preferences"]
        assert RUNTIME["key"] not in str(messages)
        calls.append(1)
        return next(replies)

    def checked(response):
        assert response.status_code == 200, response.status_code
        assert all(v not in response.text for v in RUNTIME.values())
        return response.json()

    monkeypatch.setattr(agent, "_chat", model)
    assert checked(client.get("/api/capabilities"))["local_model"] is True
    checked(client.post("/api/test", json=LOCAL))
    source = {**_score(), "title": "Study", "bpm": 90}
    doc = checked(
        client.post(
            "/api/projects",
            data={
                "options": json.dumps(
                    {"config": LOCAL, "prompt": "动漫风格", "settings": {"bpm": 90}}
                )
            },
            files={"source": ("study.mid", render.midi(source), "audio/midi")},
        )
    )
    assert doc["score"]["settings"]["style"] == "anime"
    url = "/api/projects/" + doc["id"]
    message = {"start": 0, "end": 16, "hand": "R", "text": "所有右手音符力度减 5"}
    draft = checked(
        client.post(
            url + "/preview", json={"base": 1, "config": LOCAL, "message": message}
        )
    )
    assert draft["tools"] == ["propose"]
    saved = checked(
        client.post(
            url + "/proposals/" + draft["proposal"] + "/accept", json={"base": 1}
        )
    )
    assert saved["rev"] == 2 and saved["score"]["notes"] == draft["notes"]
    assert len(calls) == 3
    assert RUNTIME["key"].encode() not in (tmp_path / "studio.sqlite").read_bytes()


@pytest.mark.parametrize("enabled", [False, True])
def test_cli_model_lifetime(client, monkeypatch, enabled):
    history = []

    @contextmanager
    def launch(server, model):
        assert server == cli._SERVER and model == cli._LOCAL / "qwen.gguf"
        history.append("started")
        try:
            yield RUNTIME
        finally:
            history.append("stopped")

    def run(instance, **kwargs):
        assert kwargs["host"] == "127.0.0.1"
        assert instance.state.local_provider == (RUNTIME if enabled else None)
        history.append("running")
        raise KeyboardInterrupt

    monkeypatch.setattr(sidecar, "launch", launch)
    monkeypatch.setattr(cli.uvicorn, "run", run)
    with pytest.raises(KeyboardInterrupt):
        cli.main(["--no-browser", "--port", "0"] + (["--local-ai"] if enabled else []))
    assert history == (["started", "running", "stopped"] if enabled else ["running"])
    assert app.state.local_provider is None


def test_custom_model_path_requires_explicit_mode():
    with pytest.raises(SystemExit, match="2"):
        cli.main(["--gguf", "model.gguf"])
