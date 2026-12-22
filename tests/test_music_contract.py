"""Regressions found during model-assisted editing, with deterministic peers."""

import json
from copy import deepcopy

import httpx
import pytest

from iori import agent, phrasing
from iori.walkthrough import _score


@pytest.mark.parametrize(
    ("text", "steps"),
    [
        ("升高两个全音", 4),
        ("降低一个全音", -2),
        ("下移三半音", -3),
        ("transpose up a whole step", 2),
        ("down three semitones", -3),
    ],
)
def test_chromatic_intervals(text, steps):
    assert phrasing.interval(text) == steps
    music = _score()
    proposal = agent.revise(music, text, 0, 4, "R", {})
    original = {n["id"]: n for n in music["notes"]}
    for n in proposal["notes"]:
        before = original[n["id"]]
        assert n == (
            dict(before, p=before["p"] + steps)
            if n["hand"] == "R" and n["t"] < 4
            else before
        )


def test_multiple_edits_are_not_reduced_to_one():
    for text in ("力度减 7，每个音缩短半拍", "左手轻一点，右手延长", "移调后简化"):
        assert phrasing.direction(list(agent._edit_parts(text))) is None


@pytest.mark.parametrize(
    ("prompt", "bad", "good"),
    [
        (
            "左手每个音都轻一点",
            {"kind": "dynamics", "value": 6},
            {"kind": "dynamics", "value": -8},
        ),
        (
            "左手整体升一个全音",
            {"kind": "transpose", "value": 1},
            {"kind": "transpose", "value": 2},
        ),
        (
            "选区左手所有起音力度减 7",
            {"kind": "dynamics", "value": -7, "end": 2},
            {"kind": "dynamics", "value": -7},
        ),
        (
            "每个音的时值缩短一些，力度不变",
            {"kind": "thin", "value": 2},
            {"kind": "shorten", "value": 0.25},
        ),
    ],
)
def test_invalid_first_attempt_never_writes_to_the_score(
    monkeypatch, prompt, bad, good
):
    music = _score()
    before = deepcopy(music)
    calls = iter([bad, good])

    def reply(config, messages):
        op = next(calls)
        if op is good:
            assert "error" in json.loads(messages[-1]["content"])["result"]
        return {"tool": "propose", "ops": [op]}

    monkeypatch.setattr(agent, "_chat", reply)
    result = agent.revise(music, prompt, 0, 4, "L", {"url": "stub"})
    assert result["tools"] == ["propose", "rejected", "propose"]
    assert result["diff"]["modified"] == 4 and music == before


def test_single_bar_and_hand_narrow_the_wider_panel(monkeypatch):
    calls = iter(
        [
            {"tool": "propose", "ops": [{"kind": "dynamics", "value": -7}]},
            {
                "tool": "propose",
                "ops": [{"kind": "dynamics", "value": -7, "hand": "L"}],
            },
            {
                "tool": "propose",
                "ops": [
                    {"kind": "dynamics", "value": -7, "hand": "L", "start": 4, "end": 8}
                ],
            },
            {"tool": "finish"},
        ]
    )
    monkeypatch.setattr(agent, "_chat", lambda *_: next(calls))
    result = agent.revise(_score(), "第2小节左手力度减7", 0, 16, "all", {"url": "stub"})
    assert result["tools"].count("rejected") == 2
    assert result["diff"]["modified"] == 4
    assert result["diff"]["hands"] == ["L"] and result["diff"]["start"] == 4


def test_repeated_valid_proposal_does_not_consume_five_turns(monkeypatch):
    proposal = {
        "tool": "propose",
        "ops": [{"kind": "dynamics", "value": -5, "hand": "L"}],
    }
    monkeypatch.setattr(agent, "_chat", lambda *_: proposal)
    result = agent.revise(
        _score(), "左手轻一点，右手不动", 0, 4, "all", {"url": "stub"}
    )
    assert result["tools"] == ["propose", "propose"]
    assert result["notes"][0]["v"] == 65


def test_local_decoder_format_is_not_imposed_on_other_backends(monkeypatch):
    ctor = httpx.Client
    bodies = []

    def serve(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(
            200, json={"choices": [{"message": {"content": '{"ok":true}'}}]}
        )

    monkeypatch.setattr(
        agent.httpx,
        "Client",
        lambda **kwargs: ctor(transport=httpx.MockTransport(serve), **kwargs),
    )
    for local in [True, False]:
        agent.test_connection(
            {"url": "http://localhost/v1", "model": "test", "local_model": local}
        )
    assert bodies[0]["response_format"] == {"type": "json_object"}
    assert "response_format" not in bodies[1]


def test_echoed_controls_cannot_override_an_explicit_brief(monkeypatch):
    monkeypatch.setattr(agent, "_chat", lambda *_: {"settings": {"style": "lyrical"}})
    analysis = {
        "beats": 16,
        "melody": [{"p": 65}],
        "sections": [
            {"id": "A", "start": 0, "end": 8, "role": "verse"},
            {"id": "B", "start": 8, "end": 16, "role": "chorus"},
        ],
    }
    plan = agent.plan(
        analysis,
        {"style": "lyrical"},
        [],
        "主歌留白，副歌加大力度，动漫风格",
        {"url": "stub"},
    )
    assert plan["settings"]["style"] == "anime"
    a, b = plan["settings"]["section_plan"]
    assert a["sparse"] and b["energy"] > a["energy"]


@pytest.mark.parametrize(
    ("prompt", "field", "delta"),
    [
        ("左手提前松键", "d", -0.25),
        ("音量调低", "v", -12),
        ("下移一个八度", "p", -12),
        ("右手抬指早一点", "d", -0.25),
        ("音量调大", "v", 12),
        ("移高八度", "p", 12),
    ],
)
def test_performance_vocabulary(prompt, field, delta):
    music = _score()
    hand = "R" if "右手" in prompt else "L"
    take = agent.revise(music, prompt, 0, 4, hand, {})
    old = {n["id"]: n for n in music["notes"]}
    for note in take["notes"]:
        expected = dict(old[note["id"]])
        if expected["hand"] == hand and expected["t"] < 4:
            expected[field] += delta
        assert note == expected


def test_doubling_is_distinct_from_moving_the_melody():
    take = agent.revise(_score(), "右手加低八度", 0, 4, "R", {})
    assert take["diff"]["added"] == 4
    assert take["diff"]["modified"] == 0


@pytest.mark.parametrize("qualifier", ["轻重和节奏留着", "沿用原来的轻重", "注意轻重变化"])
def test_noun_referring_to_dynamics_does_not_soften_the_melody(qualifier):
    take = agent.revise(_score(), "移高一个八度，" + qualifier, 0, 4, "R", {})
    assert take["diff"]["pitch"] == 4 and take["diff"]["velocity"] == 0
