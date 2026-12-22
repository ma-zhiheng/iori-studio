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


def test_connection_real_loopback_without_project_or_auth():
    from http.server import BaseHTTPRequestHandler, HTTPServer
    import threading

    requests = []

    class FakeProvider(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append((self.path, request, self.headers.get("Authorization")))
            replies = [{"ok": True}, {"settings": {"style": "jazz"}},
                       {"tool": "inspect"}, {"tool": "propose", "ops": [{"kind": "dynamics", "value": -5}]},
                       {"tool": "finish"}]
            response = {"choices": [{"message": {"content": json.dumps(replies[len(requests)-1])}}]}
            body = json.dumps(response).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with HTTPServer(("127.0.0.1", 0), FakeProvider) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            cfg = {"url": f"http://127.0.0.1:{server.server_port}/v1", "model": "local",
                   "preferences": "private musical preference"}
            assert agent.test_connection(cfg)["trace"]
            settings = agent.plan(ANALYSIS, {}, [], "jazz", cfg)["settings"]
            assert settings == {"style": "jazz"}
            doc = {"settings": settings, "notes": [{"id": "a", "t": 0, "d": 1, "p": 59, "v": 70, "hand": "L"}]}
            assert agent.revise(doc, "softer", 0, 4, "L", cfg)["notes"][0]["v"] == 65
        finally:
            server.shutdown()
            worker.join(timeout=3)
    assert len(requests) == 5
    assert all(path == "/v1/chat/completions" and not auth for path, _, auth in requests)
    assert "private musical preference" not in json.dumps(requests[0])
    assert "private musical preference" in json.dumps(requests[1])


@pytest.fixture
def piece():
    from iori import demo, arrange, phrases
    a = demo.seaside()
    a["sections"] = phrases.detect_sections(a)
    settings = dict(mode="solo", style="anime", difficulty="hard", bpm=84,
                    density=65, energy=54, pedal=True, span=12)
    return {**a, "settings": settings, "notes": arrange.arrange(a, settings)}


def test_no_charge_on_blank_prompt(piece):
    result = agent.plan(piece, piece["settings"], [], " ", CONFIG)
    assert result["settings"] == piece["settings"]


def test_role_planning_and_preferences(piece):
    cfg = {"preferences": "古典，密度50，主歌柔和"}
    plan = agent.plan(piece, piece["settings"], [], "爵士，副歌强烈饱满，尾声留白", cfg)
    settings = plan["settings"]
    assert settings["style"] == "jazz"
    assert settings["density"] == 50
    verse, chorus, outro = settings["section_plan"]
    assert verse["energy"] == 28
    assert chorus["energy"] == 82 and chorus["density"] == 82
    assert outro["sparse"] is True


def test_provider_section_whitelist(mock_api, piece):
    requests = mock_api([{"settings": {"energy": True, "difficulty": "easy"},
                          "section_plan": [{"id": "A1", "energy": 50, "octave": 1, "hand": "R2",
                                            "style": "classical", "sparse": False, "density": -5}]}])
    original = piece["settings"]
    plan = agent.plan(piece, original, [{"motifs": ["hidden-fragment"]}], "new arrangement", CONFIG)
    assert "hidden-fragment" not in json.dumps(requests)
    patch = plan["settings"]["section_plan"][0]
    assert patch["octave"] == 1 and patch["energy"] == 50 and patch["style"] == "classical"
    assert patch["density"] >= 0 and "hand" not in patch
    assert plan["settings"]["energy"] == original["energy"]


def test_bad_provider_section(mock_api, piece):
    mock_api([{"settings": {}, "section_plan": [{"id": "NotASection"}]}])
    with pytest.raises(ValueError):
        agent.plan(piece, piece["settings"], [], "edit", CONFIG)


def test_regenerate_respects_other_hands_and_boundary(piece):
    result = agent.revise(piece, "副歌重新编配古典左手伴奏，保持右手不变", 0, 48, "all", {})
    assert result["diff"]["hands"] == ["L"]
    assert result["diff"]["added"] + result["diff"]["removed"] > 0

    def untouched(notes):
        return [n for n in notes if not (16 <= n["t"] < 32 and n["hand"] == "L")]
    assert untouched(result["notes"]) == untouched(piece["notes"])


def test_explicit_hands_and_negation(score):
    result = agent.revise(score, "左手不要太响，右手不变", 0, 4, "all", {})
    assert result["diff"]["hands"] == ["L"] and result["diff"]["velocity"] == 4
    with pytest.raises(ValueError):
        agent.revise(score, "保持右手不动，左手不要加八度", 0, 8, "all", {})


def test_roll_and_subdivide_without_lost_note_endings(score):
    score["notes"] = [{"id": str(i), "t": 0, "d": 2, "v": 70, "p": p, "hand": "R"}
                      for i, p in enumerate((60, 64, 67))]
    down = agent.revise(score, "右手下行琶音", 0, 2, "R", {})
    assert [n["p"] for n in down["notes"]] == [67, 64, 60]
    assert all(n["t"] + n["d"] == 2 for n in down["notes"])
    pulsed = agent.revise(score, "细分成八分音符", 0, 2, "R", {})
    assert len(pulsed["notes"]) == 12
    assert len({n["id"] for n in pulsed["notes"]}) == 12


def test_crescendo_and_movement(score):
    change = agent.revise(score, "第2小节右手渐强", 0, 8, "all", {})
    velocities = [n["v"] for n in change["notes"] if n["hand"] == "R"]
    assert velocities[:5] == [65] * 5 and velocities[-1] == 85
    shifted = agent.revise(score, "右手推迟半拍", 1, 4, "R", {})
    assert shifted["diff"]["onset"] == 3 and shifted["diff"]["start"] == 1
    assert [n["t"] for n in shifted["notes"] if n["id"] == "R-1"] == [1.5]
    with pytest.raises(ValueError):
        agent.revise(score, "提前半拍", 0, 4, "R", {})


@pytest.mark.parametrize("opt_in", [False, True])
def test_comments_private_and_scoped(mock_api, score, opt_in):
    score["comments"] = [{"text": "unrelated", "start": 0, "end": 3, "hand": "R"},
                         {"text": "context-eligible", "start": 1, "end": 2, "hand": "L"}]
    requests = mock_api([{"tool": "propose", "ops": [{"kind": "dynamics", "value": 6}]}, {"tool": "finish"}])
    agent.revise(score, "louder", 1, 3, "L", {**CONFIG, "share_comments": opt_in})
    payload = json.dumps(requests)
    assert ("context-eligible" in payload) is opt_in and "unrelated" not in payload


def test_local_comment_reuse(score):
    score["comments"] = [{"text": "左手轻一点", "start": 1, "end": 4, "hand": "L"}]
    assert agent.revise(score, "按上条留言改", 1, 3, "L", {})["diff"]["velocity"] == 2
    with pytest.raises(ValueError):
        agent.revise(score, "按上条留言改", 1, 3, "R", {})
