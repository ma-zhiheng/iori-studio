import json
import sys

import mido
import pytest

from iori import references


def _fixture(path, keys, velocity=80):
    path.parent.mkdir(parents=True, exist_ok=True)
    midi = mido.MidiFile()
    track = midi.add_track()
    for group in keys:
        for p in group:
            track.append(mido.Message("note_on", note=p, velocity=velocity))
        for i, p in enumerate(group):
            track.append(mido.Message("note_off", note=p, time=0 if i else 240))
    midi.save(path)


@pytest.fixture
def library(tmp_path, monkeypatch):
    monkeypatch.setenv("IORI_HOME", str(tmp_path / "state"))
    folder = tmp_path / "private-music"
    _fixture(folder / "Chopin" / "A.MID", [(60,), (64,), (67,), (72,)], 45)
    _fixture(folder / "Chopin" / "B.midi", [(48, 55, 60), (50, 57, 62)], 100)
    _fixture(folder / "李斯特" / "辉煌.mid", [(48, 64), (50, 66)])
    (folder / "bad.mid").write_bytes(b"broken")
    (folder / "scan.PDF").write_bytes(b"%PDF")
    return folder


def test_scan_and_rank(library):
    stats = references.rebuild(library)
    assert stats == {"indexed": 3, "failed": 1, "duplicates": 0, "pdf": 1}
    assert len(references.search("")) == 3
    assert references.search("无此作品") == []
    assert references.search("Chopin 琶音")[0]["name"] == "Chopin · A"
    assert references.search("肖邦分解和弦")[0]["name"] == "Chopin · A"
    assert references.search("chopin DENSE", 1)[0]["name"] == "Chopin · B"
    assert references.search("Chopin 柔和")[0]["name"] == "Chopin · A"
    assert references.search("肖邦 柱式和弦")[0]["name"] == "Chopin · B"
    assert references.search("liszt")[0]["name"] == "李斯特 · 辉煌"
    assert references.search("八度")[0] == references.search("wide")[0]
    saved = (library.parent / "state" / "references.json").read_text(encoding="utf-8")
    assert "private-music" not in saved and ".mid" not in saved.lower()
    assert set(json.loads(saved)[0]) == {
        "id",
        "name",
        "density",
        "span",
        "velocity",
        "arpeggio",
        "motifs",
    }
    motifs = references.search("肖邦 琶音")[0]["motifs"]
    assert motifs == [{"mask": 85, "motion": "up", "blocks": 0, "leaps": 0, "count": 1}]


def test_stable_ids_and_empty_refresh(library, tmp_path):
    assert references.search("") == []
    assert references.by_ids([]) == []
    references.rebuild(library)
    a, b = references.search("Chopin")
    references.rebuild(library)
    assert references.by_ids([b["id"], a["id"], b["id"]]) == [b, a]
    other = tmp_path / "empty"
    other.mkdir()
    assert references.rebuild(other)["indexed"] == 0
    assert references.by_ids([a["id"]]) == [a]
    _fixture(other / "New.mid", [(52,), (59,)])
    references.rebuild(other)
    assert references.search("New")[0]["name"] == "New"
    with pytest.raises(ValueError):
        references.by_ids([a["id"]])


def test_cli_reports_unsupported_pdf(library, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["iori.references", str(library)])
    assert references.main() == 0
    assert "PDF" in capsys.readouterr().out


def test_search_ranks_local_motif_shapes(library):
    _fixture(library / "Chopin" / "Desc.mid", [(84,), (76,), (68,), (60,)])
    _fixture(library / "Chopin" / "Wave.mid", [(60,), (67,), (64,), (67,)])
    references.rebuild(library)
    assert references.search("肖邦上行")[0]["name"] == "Chopin · A"
    assert references.search("chopin descending")[0]["name"] == "Chopin · Desc"
    assert references.search("肖邦跳进")[0]["name"] == "Chopin · Desc"
    result = references.search("肖邦往复")[0]
    assert result["name"] == "Chopin · Wave"
    assert references.by_ids([result["id"]])[0]["motifs"] == result["motifs"]


def test_existing_indexes_with_summary_features_still_load(library):
    references.rebuild(library)
    state = library.parent / "state" / "references.json"
    items = json.loads(state.read_text(encoding="utf-8"))
    for item in items:
        item.pop("motifs")
    state.write_text(json.dumps(items), encoding="utf-8")
    assert references.search("Chopin 琶音")[0]["name"] == "Chopin · A"
    assert len(references.search("肖邦上行")) == 2
