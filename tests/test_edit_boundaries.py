"""Regression tests for scoped performance edits on short synthetic scores."""

from copy import deepcopy

import pytest

from iori import agent, arrange


def note(pitch, t=0, hand="L", duration=1):
    return {
        "id": f"{hand}-{pitch}-{t}",
        "hand": hand,
        "t": t,
        "p": pitch,
        "d": duration,
        "v": 70,
    }


def score(*notes, mode="solo"):
    return {
        "settings": {"mode": mode, "span": 12, "bpm": 90},
        "notes": list(notes),
    }


@pytest.fixture
def duet():
    return score(
        note(30, hand="L2"),
        note(45, hand="R2"),
        note(50),
        note(70, hand="R"),
        mode="duet",
    )


def test_existing_span_can_improve_but_cannot_get_worse():
    music = score(note(40, duration=3), note(57, 1))
    with pytest.raises(ValueError, match="跨度"):
        agent.revise(music, "升高一个八度", 1, 2, "L", {})
    result = agent.revise(music, "降低一个半音", 1, 2, "L", {})
    assert arrange.audit(result["notes"], music["settings"])[0]["width"] == 16
    assert music["notes"][1]["p"] == 57


def test_existing_finger_warning_cannot_cover_more_held_keys():
    held = [note(p, duration=2) for p in range(40, 45)]
    music = score(*held, note(45, 1))
    assert arrange.audit(music["notes"], music["settings"])[0]["count"] == 6
    with pytest.raises(ValueError, match="持键"):
        agent.revise(music, "下方加八度", 1, 2, "L", {})


def test_same_count_cannot_hide_a_different_key_collision():
    music = score(note(40, duration=3), note(45, duration=3), note(40, 1))
    with pytest.raises(ValueError, match="重叠"):
        agent.revise(music, "升高5个半音", 1, 2, "L", {})
    repaired = agent.revise(music, "升高2个半音", 1, 2, "L", {})
    assert not arrange.audit(repaired["notes"], music["settings"])
    # A velocity change may also leave the original collision untouched.
    softer = agent.revise(music, "轻一点", 1, 2, "L", {})
    assert softer["diff"]["velocity"] == 1


@pytest.mark.parametrize(
    "prompt",
    [
        "右手不变，轻一点",
        "轻一点，保持右手不动",
        "keep the right hand unchanged, softer",
        "keep right hand untouched and make the left hand softer",
    ],
)
def test_implicit_edit_respects_explicit_hand_lock(prompt):
    music = score(note(40), note(70, hand="R"))
    take = agent.revise(music, prompt, 0, 4, "all", {})
    assert take["diff"]["hands"] == ["L"]
    assert take["notes"][0]["v"] == 58
    assert take["notes"][1] == music["notes"][1]


def test_locked_bar_does_not_prevent_editing_another_bar():
    music = score(note(40), note(42, 4))
    take = agent.revise(music, "第1小节左手不变，第2小节左手轻一点", 0, 8, "L", {})
    assert [n["v"] for n in take["notes"]] == [70, 58]
    selected = agent.revise(music, "第1小节左手不变，轻一点", 4, 8, "L", {})
    assert selected["notes"] == take["notes"]
    with pytest.raises(ValueError):
        agent.revise(music, "左手不变，左手加强", 0, 8, "all", {})


@pytest.mark.parametrize(
    ("prompt", "hands"),
    [
        ("第二位演奏者双手轻一点", ["L2", "R2"]),
        ("第二位演奏者轻一点", ["L2", "R2"]),
        ("第一位演奏者左手轻一点", ["L"]),
        ("secondo left hand softer", ["L2"]),
        ("secondo left and right hands softer", ["L2", "R2"]),
        ("primo softer", ["L", "R"]),
        ("R2轻一点", ["R2"]),
        ("第二位保持不变，轻一点", ["L", "R"]),
    ],
)
def test_player_qualifier_limits_implicit_or_explicit_hands(duet, prompt, hands):
    result = agent.revise(duet, prompt, 0, 4, "all", {})
    assert result["diff"]["hands"] == hands
    assert all(n["v"] == (58 if n["hand"] in hands else 70) for n in result["notes"])


def test_player_ordinal_is_not_an_occurrence_number(duet):
    duet["sections"] = [{"id": "A1", "role": "chorus", "start": 0, "end": 4}]
    take = agent.revise(duet, "第二位演奏者副歌左手轻一点", 0, 4, "all", {})
    assert take["diff"]["hands"] == ["L2"]


def test_reject_ambiguous_or_incompatible_pianists(duet):
    with pytest.raises(ValueError):
        agent.revise(duet, "第一位演奏者左手轻一点", 0, 4, "L2", {})
    with pytest.raises(ValueError):
        agent.revise(duet, "第二位左手和第一位右手轻一点", 0, 4, "all", {})
    duet["sections"] = [{"id": "L2", "role": "chorus", "start": 0, "end": 4}]
    with pytest.raises(ValueError):
        agent.revise(duet, "L2 轻一点", 0, 4, "all", {})
    with pytest.raises(ValueError):
        agent.revise(score(note(40)), "L2 轻一点", 0, 4, "all", {})


@pytest.mark.parametrize(
    "prompt", ["右手不要动，轻一点", "softer, keep right hand unchanged"]
)
def test_model_cannot_ignore_explicit_protection(monkeypatch, prompt):
    music = score(note(40), note(70, hand="R"))
    original = deepcopy(music)
    reduce = {"kind": "dynamics", "value": -12}
    replies = iter(
        [
            {"tool": "propose", "ops": [reduce]},
            {"tool": "propose", "ops": [{**reduce, "hand": "L"}]},
            {"tool": "finish"},
        ]
    )
    monkeypatch.setattr(agent, "_chat", lambda *args: next(replies))
    result = agent.revise(music, prompt, 0, 4, "all", {"url": "mock"})
    assert "rejected" in result["tools"]
    assert result["diff"]["hands"] == ["L"]
    assert music == original


def test_model_cannot_move_notes_into_locked_bar():
    music = score(note(40, 3.75))
    with pytest.raises(ValueError, match="保留"):
        agent._apply(
            music,
            [{"kind": "shift", "value": 0.25}],
            (0, 8, "L"),
            [],
            protected=[(4, 8, "L")],
        )
