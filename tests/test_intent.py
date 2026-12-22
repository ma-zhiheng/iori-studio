"""Literal edit constraints, using synthetic music and an in-process model stub."""

import json

import pytest

from iori import agent, intent


@pytest.fixture
def score():
    return {
        "settings": {"mode": "solo", "span": 12, "bpm": 90},
        "notes": [
            {"id": str(i), "hand": "L", "p": 48 + i, "t": t, "v": 70, "d": 0.5}
            for i, t in enumerate((8, 9, 9, 9.25, 10))
        ],
    }


def test_absolute_onset_is_half_open_and_bounded():
    scope = (0, 10, "L2")
    assert intent.single_onset("第 2 拍轻一些", scope) == scope
    assert intent.single_onset("beat 2 softer", scope) == scope
    assert intent.single_onset("Absolute Beat: 0", scope) == (0, 0.25, "L2")
    assert intent.single_onset("绝对拍点为 9.250，右手不变", scope) == (9.25, 9.5, "L2")
    assert intent.single_onset("绝对拍点9", (8, 9.1, "all")) == (9, 9.1, "all")
    assert intent.single_onset("力度加 8 仅限绝对拍点9，保持其他拍不动", scope) == (
        9,
        9.25,
        "L2",
    )


@pytest.mark.parametrize(
    "instruction",
    [
        "除了绝对拍点 9",
        "跳过绝对拍点9",
        "不要动绝对拍点 9",
        "绝对拍点9保持不变",
        "绝对拍点 9 的所有音符不要动",
        "绝对拍点9除外",
        "绝对拍点 9 以外",
        "绝对拍点9，勿改",
        "except absolute beat 9",
        "leave absolute beat 9 alone",
        "absolute beat 9 unchanged",
        "absolute beat 9 is excluded",
        "绝对拍点9到10",
        "绝对拍点9–10",
        "绝对拍点 9 ～ 10",
        "绝对拍点9以后",
        "absolute beats 9 through 10",
        "after absolute beat 9",
        "绝对拍点9、10",
        "绝对拍点9，10",
        "绝对拍点 9 和 10",
        "absolute beat 9, 10",
        "absolute beat 9 and 10",
        "绝对拍点9及绝对拍点10",
        "绝对拍点",
        "绝对拍点 -1",
        "绝对拍点 −0.25",
        "绝对拍点负一",
        "absolute beat 9/2",
        "absolute beat 9e-1",
        "绝对拍点9.25.5",
        "绝对拍点9.25000000000000001",
        "绝对拍点9.1",
        "绝对拍点12",
        "绝对拍点7.75",
    ],
)
def test_ambiguous_scope_never_edits_or_contacts_model(score, monkeypatch, instruction):
    def unexpected(*args):
        pytest.fail("The host must refuse the scope before any proposal")

    monkeypatch.setattr(agent, "_chat", unexpected)
    monkeypatch.setattr(agent, "_local_ops", unexpected)
    for config in ({}, {"url": "stub"}):
        with pytest.raises(ValueError, match="拍"):
            agent.revise(score, f"{instruction}，力度减 8", 8, 12, "L", config)


def test_local_transpose_uses_interval_not_coordinate(score):
    result = agent.revise(score, "绝对拍点 9 左手升高 4 个半音", 8, 12, "L", {})
    assert [n["p"] for n in result["notes"]] == [48, 53, 54, 51, 52]


@pytest.mark.parametrize(
    ("text", "kind", "value"),
    [
        ("右手力度减小 12，其他属性不变", "dynamics", -12),
        ("左手力度增加 40", "dynamics", 40),
        ("velocity − 8", "dynamics", -8),
        ("每个音力度值降低 1", "dynamics", -1),
        ("绝对拍点为 9.25，力度加 8", "dynamics", 8),
        ("时值缩短 0.25 拍，其余不变", "shorten", 0.25),
        ("shorten duration by .5 beats", "shorten", 0.5),
        ("延长时值 2 拍", "extend", 2),
        ("extend by 1 beat", "extend", 1),
    ],
)
def test_single_numeric_instruction(text, kind, value):
    requirement = intent.explicit_delta(agent._edit_parts(text))
    assert requirement == intent.Requirement(kind, value)
    requirement.check([{"kind": kind, "value": value}])


@pytest.mark.parametrize(
    "text",
    [
        "力度 + 1.5",
        "力度减 8%",
        "力度加 41",
        "力度增加 0",
        "力度减 -8",
        "力度减 10 到 12",
        "缩短 0.1 拍",
        "缩短 0.25 秒",
        "延长 -1 拍",
        "extend by 2.25 beats",
    ],
)
def test_bad_scalar_never_falls_back_to_a_default(score, text):
    with pytest.raises(ValueError):
        intent.explicit_delta(agent._edit_parts(text))
    with pytest.raises(ValueError):
        agent.revise(score, text, 8, 12, "L", {})


@pytest.mark.parametrize(
    "text",
    [
        "不要力度加 8",
        "左手力度加 8，右手力度减 8",
        "力度加8并且缩短0.5拍",
        "力度加8再升高两个半音",
        "transpose up and velocity +8",
        "右手轻一点",
    ],
)
def test_no_uniform_constraint_for_ambiguous_or_compound_request(text):
    assert intent.explicit_delta(agent._edit_parts(text)) is None


def test_requirement_checks_operation_and_every_target_field(score):
    rule = intent.Requirement("dynamics", 1)
    op = {"kind": "dynamics", "value": 1}
    for ops in (None, [], [op, op], [dict(op, kind="shift")], [dict(op, value=True)]):
        with pytest.raises(ValueError):
            rule.check(ops)
    selected = score["notes"]
    expected = [dict(n, v=71) for n in selected]
    assert rule.complete(selected, expected[::-1])
    assert not rule.complete([], expected)
    assert not rule.complete(selected, expected[:-1])
    assert not rule.complete(selected, expected + [expected[-1]])
    assert not rule.complete(selected, [dict(expected[0], d=1), *expected[1:]])
    assert not intent.Requirement("extend", 0.25).complete(selected, expected)


def test_shorten_proof_respects_grid_floor_and_onsets(score):
    selected = [
        dict(n, d=d)
        for n, d in zip(score["notes"], (0.25, 0.5, 0.75, 1, 1.5), strict=True)
    ]
    rule = intent.Requirement("shorten", 0.5)
    after = [
        dict(n, d=d) for n, d in zip(selected, (0.25, 0.25, 0.25, 0.5, 1), strict=True)
    ]
    assert rule.complete(selected, after)
    after[-1]["t"] += 0.25
    assert not rule.complete(selected, after)


def test_model_must_correct_numeric_error_before_early_finish(score, monkeypatch):
    prompt = "仅将左手在绝对拍点 9 起音的音符力度加 8。拍点从 0 开始，其他拍不改。"
    replies = iter([("dynamics", -8), ("shorten", 0.25), ("dynamics", 8)])

    def model(config, messages):
        context = json.loads(messages[1]["content"])
        assert (context["start"], context["end"], context["count"]) == (9, 9.25, 2)
        assert context["numeric_constraint"] == {"kind": "dynamics", "value": 8}
        kind, value = next(replies)
        return {"tool": "propose", "ops": [{"kind": kind, "value": value}]}

    monkeypatch.setattr(agent, "_chat", model)
    result = agent.revise(score, prompt, 8, 12, "L", {"url": "stub"})
    assert result["tools"] == ["propose", "rejected"] * 2 + ["propose"]
    assert result["notes"] == [
        dict(n, v=78) if n["t"] == 9 else n for n in score["notes"]
    ]
