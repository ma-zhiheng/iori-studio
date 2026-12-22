"""No provider traffic. Mock the transport, including model turn boundaries."""
import json

import httpx
import pytest

from iori import agent

CONFIG = {"key": "fake-test-secret", "url": "https://example.org/v1", "model": "chosen"}
ANALYSIS = {"beats": 8, "melody": [{"p": 71}, {"p": 73}]}


@pytest.fixture
def score():
    return {
        "title": "unpublished-title",
        "settings": {"mode": "solo", "span": 12, "bpm": 80, "energy": 45, "style": "lyrical"},
        "notes": [
            {"id": f"{h}-{t}", "hand": h, "p": p, "t": t, "d": 0.5, "v": 65}
            for t in range(8) for h, p in [("L", 43), ("R", 76)]
        ],
        "references": [{"name": "private-filename", "velocity": 80}],
    }


@pytest.fixture
def mock_api(monkeypatch):
    def install(responses):
        requests = []
        replies = iter(responses)

        def respond(request):
            assert str(request.url) == CONFIG["url"] + "/chat/completions"
            assert request.headers["authorization"] == "Bearer " + CONFIG["key"]
            body = request.content.decode()
            for private in ("unpublished-title", "private-filename", CONFIG["key"], "L-3", "R-7"):
                assert private not in body
            payload = json.loads(body)
            assert payload["model"] == CONFIG["model"]
            requests.append(payload)
            response = next(replies)
            if isinstance(response, int):
                return httpx.Response(response, text=CONFIG["key"], headers={"Location": "http://elsewhere/"})
            content = response if isinstance(response, str) else json.dumps(response)
            return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

        real_client = httpx.Client

        def client(**kw):
            assert kw["follow_redirects"] is False
            return real_client(transport=httpx.MockTransport(respond), **kw)

        monkeypatch.setattr(agent.httpx, "Client", client)
        return requests
    return install


@pytest.mark.parametrize("url", [
    "http://provider.test", "file:///etc/passwd", "https://me@x.com", "https://a.b?key=X",
    "http://localhost.other/v1", "https://host/v1#frag", "http://127.0.0.1:0",
])
def test_bad_endpoints(url):
    with pytest.raises(ValueError):
        agent._endpoint(url)


def test_local_endpoint():
    assert agent._endpoint("http://[::1]:2010/v1/") == "http://[::1]:2010/v1/chat/completions"
    assert agent._endpoint("http://localhost/chat/completions") == "http://localhost/chat/completions"


def test_offline_plan(score):
    settings = score["settings"]
    plan = agent.plan(ANALYSIS, settings, [], "热血动漫，初学，无踏板", {})
    assert plan["settings"] == {**settings, "energy": 82, "style": "anime", "pedal": False, "difficulty": "easy"}
    assert settings["style"] == "lyrical"


def test_remote_plan_whitelist(mock_api, score):
    mock_api([{"settings": {"mode": "duet", "energy": 180, "style": "classical",
                            "span": 32, "pedal": True, "difficulty": "hard"}}])
    settings = score["settings"]
    result = agent.plan(ANALYSIS, settings, score["references"], "more classical", CONFIG)
    assert result["settings"] == {**settings, "style": "classical", "pedal": True, "difficulty": "hard"}


def test_offline_edits(score):
    before = json.dumps(score)
    edits = agent.revise(score, "左手轻一点，右手加八度", 2, 4, "all", {})
    assert json.dumps(score) == before
    assert len(edits["notes"]) == 18
    assert [n["v"] for n in edits["notes"] if n["hand"] == "L"] == [65, 65, 53, 53, 65, 65, 65, 65]
    shifted = agent.revise(score, "transpose down 2", 0, 2, "R", {})
    assert [n["p"] for n in shifted["notes"] if n["hand"] == "R"][:3] == [74, 74, 76]
    assert len(agent.revise(score, "左手简化", 0, 4, "L", {})["notes"]) == 14


@pytest.mark.parametrize("prompt", ["右手轻一点", "帮我写一首新歌", "升高13半音", ""])
def test_invalid_offline(prompt, score):
    with pytest.raises(ValueError):
        agent.revise(score, prompt, 0, 1, "L", {})


def test_tool_loop_and_self_correction(mock_api, score):
    requests = mock_api([
        {"tool": "inspect"},
        {"tool": "audit"},
        {"tool": "propose", "ops": [{"kind": "dynamics", "hand": "R", "value": 4}]},
        {"tool": "propose", "ops": [{"kind": "dynamics", "hand": "L", "value": -9}]},
        {"tool": "finish"},
    ])
    result = agent.revise(score, "左手轻一点", 1, 3, "L", CONFIG)
    assert len(requests) == 5
    assert json.loads(requests[1]["messages"][-1]["content"])["result"]["notes"] == [
        [1, 0.5, 43, 65, "L"], [2, 0.5, 43, 65, "L"]]
    assert "error" in json.loads(requests[3]["messages"][-1]["content"])["result"]
    assert [n["id"] for n in result["notes"] if n["v"] != 65] == ["L-1", "L-2"]


@pytest.mark.parametrize("op", [
    {"kind": "erase", "value": 1},
    {"kind": "thin", "value": 1},
    {"kind": "transpose", "value": -25},
    {"kind": "transpose", "value": 1, "start": -1},
    {"kind": "dynamics", "value": 4, "end": 7},
    {"kind": "extend", "value": 0.3},
    {"kind": "extend", "value": "0.5"},
    {"kind": "dynamics", "value": True},
])
def test_no_unsafe_tools(mock_api, score, op):
    requests = mock_api([{"tool": "propose", "ops": [op]}] * 5)
    with pytest.raises(ValueError):
        agent.revise(score, "edit", 0, 2, "L", CONFIG)
    assert len(requests) == 5


def test_playability_guard(score):
    score["settings"]["span"] = 9
    with pytest.raises(ValueError, match="手部跨度"):
        agent.revise(score, "左手加八度", 1, 2, "L", {})


@pytest.mark.parametrize("reply", [307, 401, 429, "malformed", "", CONFIG["key"]])
def test_bad_reply_redaction(mock_api, score, reply):
    requests = mock_api([reply])
    with pytest.raises(ValueError) as exc:
        agent.revise(score, "softer", 1, 3, "L", CONFIG)
    assert CONFIG["key"] not in str(exc.value)
    assert len(requests) == 1
