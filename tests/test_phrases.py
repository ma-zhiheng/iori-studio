"""Phrase and texture tests. No imported recording is required for normal CI."""

import itertools
import json
import os
from collections import Counter, defaultdict
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

from iori.arrange import arrange, audit
from iori.demo import seaside
from iori.listen import extract_reference, transcribe
from iori.phrases import detect_sections, extract_motifs, retrieve_motif


def _line(notes, hand, lo, hi):
    return [n for n in notes if n["hand"] == hand and lo <= n["t"] < hi]


def _blocks(sections):
    return [(s["id"], s["start"], s["end"]) for s in sections]


def test_demo_opening_returns_with_alternate_cadence():
    song = seaside()
    form = detect_sections(song)
    assert _blocks(form) == [("A1", 0, 16), ("B1", 16, 32), ("A2", 32, 48)]
    assert [s["role"] for s in form] == ["verse", "chorus", "outro"]
    assert form[-1]["iteration"] == 2
    shifted = deepcopy(song)
    for n in shifted["melody"][16:]:
        if n["t"] >= 32:
            n["p"] += 2
    assert _blocks(detect_sections(shifted)) == _blocks(form)


def test_identical_motif_returns_with_a_changed_response():
    song = seaside()
    short = [n for n in song["melody"] if n["t"] < 16]
    song["melody"] = [*short, *(dict(n, t=n["t"] + 16) for n in short)]
    song["beats"] = 32
    chords = song["chords"][:4]
    song["chords"] = [*chords, *(dict(c, t=c["t"] + 16) for c in chords)]
    assert _blocks(detect_sections(song)) == [("A1", 0, 16), ("A2", 16, 32)]
    notes = arrange(song, {"density": 75, "style": "anime"})

    def signature(lo, hand):
        return [(n["t"] - lo, n["p"]) for n in _line(notes, hand, lo, lo + 8)]

    assert signature(0, "L") != signature(16, "L")
    assert {t for t, _ in signature(0, "R")} == {t for t, _ in signature(16, "R")}


@pytest.mark.parametrize("bars", [1, 2, 5, 6, 11, 17, 24, 35, 97])
def test_sections_cover_all_beats_even_with_irregular_endings(bars):
    song = {
        "beats": bars * 4 - 0.25,
        "melody": [
            {"t": i * 4, "d": 0.5, "p": 70 + i % 7, "v": 85} for i in range(bars)
        ],
    }
    form = detect_sections(song)
    assert len({s["id"] for s in form}) == len(form)
    assert form[0]["start"] == 0 and form[-1]["end"] == song["beats"]
    assert all(x["end"] == y["start"] for x, y in itertools.pairwise(form))
    assert all(s["start"] < s["end"] for s in form)
    assert all(0 <= s["density"] <= 100 and 0 <= s["energy"] <= 100 for s in form)


def test_scoped_plan_changes_only_requested_section():
    source = seaside()
    source["sections"] = detect_sections(source)
    raw = deepcopy(source)
    base = {"style": "lyrical", "density": 70, "fidelity": 100}
    first = arrange(source, base)
    override = {
        "id": "B1",
        "octave": 1,
        "style": "minimal",
        "sparse": True,
        "energy": 22,
    }
    trace = []
    second = arrange(source, {**base, "section_plan": [override]}, trace=trace)
    assert len(trace) == 3 and "伴奏留白" in trace[1]
    assert source == raw
    assert [n for n in first if not 16 <= n["t"] < 32] == [
        n for n in second if not 16 <= n["t"] < 32
    ]
    assert len(_line(second, "L", 16, 32)) < len(_line(first, "L", 16, 32))
    source_top = [n["p"] for n in source["melody"] if 16 <= n["t"] < 32]
    assert [n["p"] for n in _line(second, "R", 16, 32)] == [p + 12 for p in source_top]


def test_independence_and_fidelity_have_measurable_effects():
    song = seaside()
    config = {"style": "anime", "density": 62}
    free = arrange(song, dict(config, fidelity=0))
    strict = arrange(song, dict(config, fidelity=100))
    original = {(n["t"], n["p"]) for n in song["melody"]}
    assert original <= {(n["t"], n["p"]) for n in strict if n["hand"] == "R"}
    assert len({n["t"] for n in free if n["hand"] == "R"}) > len(original)

    def coincidences(i):
        take = arrange(song, dict(config, independence=i))
        r, l = ({n["t"] for n in take if n["hand"] == h} for h in ("R", "L"))
        return len(l & r) / len(l)

    assert coincidences(0) > coincidences(100)


def test_singing_register_preserves_intervals_but_can_repair_an_octave_outlier():
    song = {
        "bpm": 120,
        "beats": 4,
        "melody": [
            {"t": i / 4, "d": 0.25, "p": p} for i, p in enumerate([66, 86, 67, 69])
        ],
    }

    def melody(fidelity):
        take = arrange(song, {"style": "minimal", "fidelity": fidelity})
        return [n["p"] for n in take if n["hand"] == "R"]

    assert melody(100) == [66, 86, 67, 69]
    assert melody(88) == [66, 74, 67, 69]


def test_overlap_in_source_does_not_shorten_sections():
    source = {
        "beats": 4,
        "melody": [{"t": 0, "p": 63, "d": 6}, {"t": 2, "p": 67, "d": 1}],
    }
    source["sections"] = detect_sections(source)
    take = arrange(source, {})
    assert max(n["t"] + n["d"] for n in take) == source["sections"][-1]["end"] == 6


def test_secondo_has_independent_bass_motion_and_primo_keeps_the_top_line():
    song = seaside()
    settings = {"mode": "duet", "density": 75, "difficulty": "hard"}
    straight = arrange(song, dict(settings, style="minimal"))
    walking = arrange(song, dict(settings, style="jazz"))
    assert _line(straight, "R", 0, 48) == _line(walking, "R", 0, 48)
    assert len(_line(straight, "L2", 0, 48)) < len(_line(walking, "L2", 0, 48))
    assert not audit(walking, settings)


def test_track_accents_can_place_accompaniment_notes():
    song = seaside()
    cfg = {"style": "lyrical", "density": 53, "difficulty": "medium"}
    bare = arrange(song, cfg)
    song["tracks"] = [
        {
            "id": "drums",
            "percussion": True,
            "notes": [{"t": 0.75, "p": 36, "d": 0.25, "v": 120}],
        }
    ]
    with_drum = arrange(song, cfg)
    assert 0.75 not in {n["t"] for n in _line(bare, "L", 0, 2)}
    assert 0.75 in {n["t"] for n in _line(with_drum, "L", 0, 2)}


def test_profile_discards_absolute_timing_and_pitches():
    def fragment(positions, keys):
        return [
            SimpleNamespace(start=t, part=(0, 1), pitch=p)
            for t, p in zip(positions, keys)
        ]

    up = fragment([0, 0.5, 1, 1.5], [48, 52, 55, 60])
    shifted = fragment([8, 8.5, 9, 9.5], [54, 58, 61, 66])
    assert extract_motifs(up) == extract_motifs(shifted)
    assert extract_motifs([*up, *shifted]) == [
        {"mask": 85, "motion": "up", "blocks": 0, "leaps": 0, "count": 2}
    ]
    down = fragment([0, 0.75, 1.5], [80, 72, 64])
    target = retrieve_motif(
        [{"motifs": extract_motifs(up)}, {"motifs": extract_motifs(down)}],
        attacks=3,
        motion="down",
        blocks=0,
        leaps=100,
        sync=67,
    )
    assert target["motion"] == "down" and target["mask"] == 73


def test_local_reference_texture_controls_rhythm_and_can_be_bypassed():
    song = seaside()
    config = {"style": "anime", "density": 62, "fidelity": 100}
    arp = {"mask": 85, "motion": "up", "blocks": 0, "leaps": 0, "count": 2}
    block = {"mask": 73, "motion": "wave", "blocks": 67, "leaps": 0, "count": 1}
    off = dict(config, reference_strength=0)
    assert arrange(song, off, [{"motifs": [arp]}]) == arrange(song, off)

    def performance(motif):
        log = []
        result = arrange(
            song, dict(config, reference_strength=100), [{"motifs": [motif]}], trace=log
        )
        assert "参考音型" in log[0]
        return result

    a, b = performance(arp), performance(block)
    assert _line(a, "R", 0, 48) == _line(b, "R", 0, 48)
    assert 0.5 in {n["t"] for n in _line(a, "L", 0, 2)}
    assert 0.75 in {n["t"] for n in _line(b, "L", 0, 2)}


def test_paired_profile_retrieves_matching_role_before_global_texture():
    arp = {"mask": 85, "motion": "up", "blocks": 0, "leaps": 0, "count": 2}
    blocks = {"mask": 73, "motion": "wave", "blocks": 67, "leaps": 0, "count": 1}
    profile = {"motifs": [arp], "role_motifs": {"chorus": [blocks], "verse": []}}
    args = {"attacks": 4, "motion": "up", "blocks": 0, "leaps": 0, "sync": 50}
    assert retrieve_motif([profile], role="chorus", **args) == blocks
    assert retrieve_motif([profile], role="verse", **args) == arp
    assert retrieve_motif([profile], role="bridge", **args) == arp
    cfg = {"density": 68, "reference_strength": 100}
    original = arrange(seaside(), cfg, [{"motifs": [arp]}])
    changed = arrange(seaside(), cfg, [profile])
    assert _line(original, "L", 16, 32) != _line(changed, "L", 16, 32)
    assert _line(original, "L", 0, 16) == _line(changed, "L", 0, 16)


def test_paired_style_is_bounded_role_aware_and_optional():
    song = seaside()
    cfg = {
        "style": "lyrical",
        "density": 63,
        "reference_strength": 100,
        "difficulty": "hard",
        "span": 12,
    }
    neutral = {
        "density_change": 0,
        "octave_doubling": 0.25,
        "phrase_fill": 0.5,
        "bass_motion": 6,
    }
    high = {
        "density_change": 4,
        "octave_doubling": 1,
        "phrase_fill": 1,
        "bass_motion": 12,
    }

    def pair(stats):
        return [{"pair": {"overall": neutral, "roles": {"chorus": stats}}}]

    take = arrange(song, cfg, pair(high))
    baseline = arrange(song, cfg, pair(neutral))
    assert _line(take, "R", 0, 16) == _line(baseline, "R", 0, 16)
    assert _line(take, "R", 16, 32) != _line(baseline, "R", 16, 32)
    assert take == arrange(song, cfg, pair({k: 1e10 for k in high}))
    assert baseline == arrange(song, cfg, pair({k: float("nan") for k in high}))
    assert not audit(take, cfg)
    off = {**cfg, "reference_strength": 0}
    assert arrange(song, off, pair(high)) == arrange(song, off)
    small = {**cfg, "span": 7}
    assert not audit(arrange(song, small, pair(high)), small)


def test_arrangement_matrix():
    """Optional local acceptance run: set IORI_EVAL_SOURCE and IORI_EVAL_REFS.

    Scores stay in memory. The report contains only counts; use pytest -s
    for machine-readable JSON without logging paths or imported titles.
    """
    source = os.environ.get("IORI_EVAL_SOURCE")
    paths = os.environ.get("IORI_EVAL_REFS", "").split(os.pathsep)
    refs = [extract_reference(Path(p)) for p in paths if p]
    analysis = transcribe(Path(source)) if source else seaside()
    analysis["sections"] = detect_sections(analysis)
    original = {(n["t"], n["p"] % 12) for n in analysis["melody"]}
    report = []
    signatures = {}
    for mode in ("solo", "duet"):
        for style in ("lyrical", "classical", "jazz", "anime", "minimal"):
            config = {
                "style": style,
                "difficulty": "hard",
                "mode": mode,
                "span": 12,
                "bpm": analysis["bpm"],
                "density": 72,
                "energy": 62,
                "reference_strength": 65,
                "fidelity": 100,
            }
            take = arrange(analysis, config, refs)
            by_hand = {n["hand"] for n in take}
            assert by_hand == ({"R", "L"} if mode == "solo" else {"R", "L", "R2", "L2"})
            issues = audit(take, config)
            hard = [hint for hint in issues if hint["code"] != "jump"]
            assert not hard
            upper = {}
            patterns = defaultdict(set)
            for n in take:
                if n["hand"] == "R":
                    upper[n["t"]] = max(n["p"], upper.get(n["t"], 0))
                else:
                    bar, slot = divmod(round(4 * n["t"]), 16)
                    patterns[bar].add((n["hand"], slot))
            actual = {(t, p % 12) for t, p in upper.items()}
            assert actual == original
            signatures[mode, style] = {b: frozenset(k) for b, k in patterns.items()}
            report.append(
                {
                    "style": style,
                    "mode": mode,
                    "notes": len(take),
                    "lead_attacks": len(original),
                    "lead_recall": len(actual & original) / len(original),
                    "rule_violations": len(hard),
                    "jumps": dict(Counter(h["hand"] for h in issues)),
                    "sections": len(analysis["sections"]),
                    "bar_patterns": len(set(signatures[mode, style].values())),
                }
            )
    for row in report:
        baseline = signatures[row["mode"], "minimal"]
        pattern = signatures[row["mode"], row["style"]]
        row["bars_changed_vs_minimal"] = sum(
            pattern.get(b) != baseline.get(b) for b in baseline.keys() | pattern.keys()
        )
    print(json.dumps(report))
