"""Musical invariants, including scoped edits on the shared piano keyboard."""

from collections import defaultdict
from copy import deepcopy

import pytest

from iori.arrange import arrange, audit, transform


def phrase():
    return {
        "bpm": 112,
        "beats": 16,
        "melody": [
            {"t": i, "d": 1, "v": 78, "p": p}
            for i, p in enumerate(
                [72, 74, 76, 79, 81, 76, 74, 72, 71, 74, 72, 71, 69, 67, 71, 72]
            )
        ],
        "chords": [
            {"t": i * 4, "root": r, "minor": r == 9} for i, r in enumerate([0, 9, 7, 0])
        ],
    }


@pytest.mark.parametrize("mode", ["solo", "duet"])
@pytest.mark.parametrize("style", ["anime", "lyrical", "classical", "jazz", "minimal"])
@pytest.mark.parametrize("difficulty", ["easy", "medium", "hard"])
def test_registers_and_preservation(mode, style, difficulty):
    s = {
        "mode": mode,
        "style": style,
        "span": 9,
        "difficulty": difficulty,
        "density": 86,
    }
    piece = phrase()
    take = arrange(piece, s)
    assert {n["hand"] for n in take} == (
        {"R", "L"} if mode == "solo" else {"R", "L", "R2", "L2"}
    )
    assert len({n["id"] for n in take}) == len(take)
    assert not [x for x in audit(take, s) if x["code"] != "jump"]
    assert take == arrange(piece, s)
    by_attack = defaultdict(list)
    for n in take:
        assert n["t"] * 4 % 1 == n["d"] * 4 % 1 == 0
        assert n["d"] > 0 and 0 <= n["t"] < n["t"] + n["d"] <= piece["beats"]
        if n["hand"] == "R":
            by_attack[n["t"]].append(n["p"])
    assert [max(ps) for ps in by_attack.values()] == [n["p"] for n in piece["melody"]]


def test_low_voice_locks_out_held_lower_keys():
    piece = phrase()
    piece["melody"][1].update(t=0.25, p=52)
    s = {"style": "anime", "density": 100, "span": 12, "difficulty": "hard"}
    assert not [x for x in audit(arrange(piece, s), s) if x["code"] != "jump"]


def test_reference_adapts_texture_and_velocity():
    s = {"style": "lyrical", "density": 53, "energy": 50, "span": 12}
    sparse = {"name": "a", "density": 1, "velocity": 45, "span": 6, "arpeggio": 0.0}
    busy = {"name": "b", "density": 6, "velocity": 90, "span": 12, "arpeggio": 0.9}
    a, b = (arrange(phrase(), s, [ref]) for ref in [sparse, busy])
    assert len(a) < len(b)
    assert max(n["v"] for n in a) < max(n["v"] for n in b)


def test_register_planning_uses_available_time_without_changing_chord_tones():
    from iori.arrange import _voice_bass

    strokes = [(0, 1, [36], 70), (1, 1, [51], 60), (2, 1, [36], 72)]
    fast = _voice_bass(strokes, [70, 70, 70], 12, 120, "hard")
    assert [grip[0] for grip in fast] == [36, 39, 36]
    slow = _voice_bass(strokes, [70, 70, 70], 12, 45, "hard")
    assert [grip[0] for grip in slow] == [36, 51, 36]
    assert not [
        hint
        for hint in audit(
            [_note(p[0], i / 4, 0.25) for i, p in enumerate(fast)], {"bpm": 120}
        )
        if hint["code"] == "jump"
    ]


def test_sustained_import_splits_at_the_editor_limit():
    piece = {"melody": [{"t": 0, "d": 81, "p": 67}]}
    line = [n for n in arrange(piece, {"style": "minimal"}) if n["hand"] == "R"]
    assert [n["d"] for n in line] == [64, 17]


def _note(key, when, duration=1, hand="L"):
    return {
        "id": f"{key}/{when}",
        "t": when,
        "d": duration,
        "p": key,
        "v": 70,
        "hand": hand,
    }


def test_audit_distinguishes_hold_from_touch_and_flags_crossings():
    take = [
        _note(36, 0, 2),
        _note(52, 1),
        _note(52, 1.5, hand="R"),
        _note(54, 1.5),
        _note(36, 2),
    ]
    codes = {(x["code"], x["t"]) for x in audit(take, {"span": 12})}
    assert ("span", 1) in codes
    assert ("crossing", 1.5) in codes
    assert ("overlap", 1.5) in codes
    assert ("overlap", 2) not in codes


def test_edit_scope_is_onset_based_and_input_is_immutable():
    original = [_note(49, 0), _note(77, 0, hand="R"), _note(50, 1)]
    untouched = deepcopy(original)
    region = {"hand": "L", "start": 0, "end": 1}
    edited = transform(original, dict(region, kind="dynamics", value=-10))
    assert original == untouched
    assert edited[0] == dict(original[0], v=60)
    assert edited[1:] == untouched[1:]
    assert transform(original, dict(region, kind="erase")) == original[1:]
    assert transform(original, dict(region, kind="transpose", value=-2))[0]["p"] == 47
    with pytest.raises(ValueError):
        transform(original, dict(region, kind="transpose", value=-60))


def test_duration_and_octave_operations_respect_other_notes():
    line = [_note(40, 0, 0.25), _note(42, 0.75), _note(54, 1, hand="R")]
    expanded = transform(line, {"kind": "extend", "value": 2, "end": 2, "hand": "L"})
    assert [n["d"] for n in expanded] == [0.75, 1.25, 1]
    cut = transform(expanded, {"kind": "shorten", "value": 0.5, "hand": "L"})
    assert [n["d"] for n in cut] == [0.25, 0.75, 1]
    doubled = transform(line, {"kind": "octaves", "value": 1, "hand": "L"})
    assert [n["p"] for n in doubled] == [40, 52, 42, 54]
    assert not audit(doubled, {})
    thinned = transform(doubled, {"kind": "thin", "value": 2, "hand": "L"})
    assert [n["p"] for n in thinned] == [40, 52, 54]
