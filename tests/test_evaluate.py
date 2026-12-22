"""The evaluation protocol must detect both missing and misplaced information."""

import json

import pytest

from iori import evaluate as bench


def test_top_line_requires_both_onset_and_pitch_class():
    notes = [
        {"hand": "R", "p": 72, "t": 0},
        {"hand": "R", "p": 64, "t": 0},
        {"hand": "L", "p": 76, "t": 0},
        {"hand": "R", "p": 65, "t": 1.25},
    ]
    assert bench.lead_hits(notes, [{"p": 60, "t": 0}]) == 1
    assert bench.lead_hits(notes, [{"p": 64, "t": 0}]) == 0
    assert bench.lead_hits(notes, [{"p": 65, "t": 1}]) == 0


def test_two_beat_cells_collapse_simultaneous_keys_and_switch_hands():
    notes = [
        {"hand": "L", "t": 0},
        {"hand": "L", "t": 0},
        {"hand": "L", "t": 1.75},
        {"hand": "R2", "t": 2.0},
        {"hand": "L2", "t": 2.5},
    ]
    assert bench.cells(notes, "solo")[:2] == [129, 0]
    assert bench.cells(notes, "duet")[:2] == [0, 1]


def test_reference_arms_differ_only_in_available_descriptors():
    arms = bench.treatments()
    assert not arms["none"]
    summary, static, role, rotated = (
        arms[k][0] for k in ("summary", "static", "role", "rotated")
    )
    assert {k: v for k, v in static.items() if k != "motifs"} == summary
    for item in (role, rotated):
        assert {k: v for k, v in item.items() if k != "role_motifs"} == static
        assert sorted(m[0]["mask"] for m in item["role_motifs"].values()) == [
            17,
            69,
            85,
        ]
    for key in bench.TARGETS:
        assert role["role_motifs"][key] != rotated["role_motifs"][key]


@pytest.fixture(scope="module")
def report():
    return bench.evaluate()


def test_transfer_and_style_contrasts(report):
    assert report["takes"] == 200
    rows = report["transfer"]
    for row in rows.values():
        assert row["cells"] == 960
        assert row["jaccard"] == pytest.approx(
            sum(row["by_role"].values()) / 3, abs=1e-6
        )
        assert 0 <= row["exact"] / row["cells"] <= row["jaccard"] + 1e-6 <= 1.000001
    assert rows["role"]["jaccard"] > rows["static"]["jaccard"] > rows["none"]["jaccard"]
    assert rows["role"]["jaccard"] > rows["rotated"]["jaccard"]
    variation = report["style_variation"]
    assert 0 < variation["different"] < variation["comparisons"] == 1920


@pytest.mark.parametrize("mode", ("solo", "duet"))
def test_playability_and_lead_recall(report, mode):
    result = report["modes"][mode]
    assert result["takes"] == result["full_cast"] == 100
    assert result["hits"] == result["onsets"] == 7500
    assert result["violations"] == result["crossing"] == 0
    assert (
        result["jump"] > 0
    )  # Deliberate rapid jumps in the source survive full fidelity.


def test_cli_json_repeats_the_experiment(capsys, report):
    bench.main(["--json"])
    assert json.loads(capsys.readouterr().out) == report
