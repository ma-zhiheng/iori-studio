"""Regression tests for engraving via the public score interface."""

import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

import pymupdf

from iori.engrave import musicxml, pdf


def note(pitch, time, duration, hand="R", velocity=72):
    return dict(t=time, p=pitch, d=duration, hand=hand, v=velocity)


def piece(notes, mode="solo", pedal=True):
    return dict(
        title="海边 · Seaside & <夜>", bpm=84, notes=notes,
        settings={"mode": mode, "pedal": pedal},
    )


def test_bars_and_ties_with_independent_releases():
    # Sustained C through a chord change, barline and an early same-key retrigger.
    score = piece([note(60, 0, 6), note(64, 1, 1), note(60, 5, 1), note(35, 3.75, 1, "L")])
    xml = ET.fromstring(musicxml(score))
    assert xml.findtext("movement-title") == score["title"]
    measures = xml.findall("part/measure")
    assert len(measures) == 2
    for measure in measures:
        for staff in ("1", "2"):
            entries = measure.findall(f"note[staff='{staff}']")
            total = sum(int(n.findtext("duration")) for n in entries if n.find("chord") is None)
            assert total == 16
        assert measure.findtext("backup/duration") == "16"
    c_notes = [n for n in xml.findall("part/measure/note") if n.findtext("pitch/step") == "C"]
    assert sum(int(n.findtext("duration")) for n in c_notes) == 24
    assert sum(n.find("tie[@type='stop']") is None for n in c_notes) == 2
    assert len(xml.findall(".//tie")) == len(xml.findall(".//notations/tied"))
    assert xml.find(".//dynamics/mf") is not None
    assert xml.find(".//chord") is not None


def test_sharp_cancellation_and_beaming():
    score = piece([note(p, i * .25, .25) for i, p in enumerate([60, 61, 60, 64, 65, 67, 69, 71])],
                  pedal=False)
    root = ET.fromstring(musicxml(score))
    assert root.findtext(".//fifths") == "0"
    assert [n.text for n in root.iter("accidental")] == ["sharp", "natural"]
    assert [n.text for n in root.findall(".//beam[@number='2']")] == [
        "begin", "continue", "continue", "end",
    ] * 2
    assert not root.findall(".//pedal")


def test_duet_two_staves_each_and_shared_pedal():
    notes = [
        note(72, 0, 4), note(64, 0, 4, "L"),
        note(52, 0, 4, "R2"), note(40, 0, 4, "L2"),
    ]
    root = ET.fromstring(musicxml(piece(notes, "duet")))
    primo, secondo = root.findall("part")
    assert [n.text for n in root.iter("part-name")] == ["Primo", "Secondo"]
    assert [n.text for n in root.iter("staves")] == ["2", "2"]
    assert primo.find(".//pedal") is None
    assert [p.get("type") for p in secondo.iter("pedal")] == ["start", "change", "stop"]
    assert [n.text for n in root.iter("sign")] == ["G", "G", "F", "F"]


def test_engrave_in_workers_preserves_symbols_and_cjk():
    # Verovio data paths are thread-local. Exercise a different thread than the
    # one where the module was first imported, as in the FastAPI threadpool.
    import verovio

    assert verovio.toolkit().getVersion()
    notes = [note(64 + i % 7, i * .5, .5) for i in range(64)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        editions = list(pool.map(pdf, [piece(notes), piece(notes, "duet")]))
    for data in editions:
        with pymupdf.open("pdf", data) as doc:
            first = doc[0]
            assert piece([])["title"] in first.get_text()
            # A broken <use> import can leave the staff and stems intact while
            # stripping every clef and note head. Count filled vector outlines.
            assert len([kind for kind, *_ in first.get_bboxlog() if kind == "fill-path"]) >= 64
            assert first.rect.width < first.rect.height


def test_duet_parts_share_the_score_clock_key_and_credits():
    from iori.engrave import svg
    score = piece([note(72, 0, 1), note(43, 6, 2, "L2")], mode="duet")
    score["composer"] = "A & B"
    score["arranger"] = "ライター"
    score["settings"]["pedal_beats"] = 1
    primo = ET.fromstring(musicxml(score, part="primo"))
    secondo = ET.fromstring(musicxml(score, part="secondo"))
    assert len(primo.findall("part")) == len(secondo.findall("part")) == 1
    assert len(primo.findall("part/measure")) == len(secondo.findall("part/measure")) == 2
    assert primo.findtext(".//fifths") == secondo.findtext(".//fifths")
    assert primo.findtext(".//creator[@type='composer']") == "A & B"
    assert secondo.findtext(".//creator[@type='arranger']") == "ライター"
    assert primo.find(".//pedal") is None
    assert len(secondo.findall(".//pedal[@type='change']")) == 7
    page = ET.fromstring(svg(score, part="secondo"))
    assert {x.get("data-hand") for x in page.iter() if x.get("data-hand")} == {"L2"}


def test_estimated_score_uses_source_tempo_transposition_and_drum_map():
    from iori.engrave import source_musicxml, source_pdf
    score = piece([note(96, 0, 1)])
    score["sourceBpm"] = 115.75
    score["tracks"] = [
        {"id": "vocals", "program": 53, "notes": [note(69, 0, 1)]},
        {"id": "bass", "program": 33, "notes": [note(36, 0, 2)]},
        {"id": "piano", "program": 0, "notes": [note(53, 0, 1, "L"), note(64, 0, 1)]},
        {"id": "drums", "percussion": True, "notes": [note(36, 0, .5), note(42, 0, .5)]},
    ]
    root = ET.fromstring(source_musicxml(score))
    voice, bass, piano, drums = root.findall("part")
    assert voice.find(".//sound").get("tempo") == "115.75"
    assert bass.findtext(".//octave-change") == "-1"
    assert bass.findtext(".//pitch/octave") == "3"
    assert piano.findtext(".//staves") == "2"
    assert drums.findtext(".//clef/sign") == "percussion"
    assert drums.find(".//pitch") is None and len(drums.findall(".//unpitched")) == 2
    assert [i.text for i in root.iter("midi-unpitched")] == ["37", "43"]
    assert root.find(".//pedal") is None
    with pymupdf.open("pdf", source_pdf(score)) as doc:
        assert "Estimated transcription" in doc[0].get_text()


def test_svg_measures_notes_and_page_ranges():
    from iori.engrave import svg
    notes = [dict(note(60 + i % 12, i * .5, .5), id=f'p{i}"<&') for i in range(256)]
    score = piece(notes)
    page = ET.fromstring(svg(score))
    total = int(page.get("data-pages"))
    starts = [int(b) for b in page.get("data-starts").split(",")]
    assert total > 1 and len(starts) == total
    assert page.get("viewBox") and int(page.get("data-end")) == starts[1]
    assert page.find(".//*[@data-measure='1']") is not None
    mapped = next(x for x in page.iter() if x.get("data-id") == notes[0]["id"])
    assert mapped.get("data-p") == "60" and mapped.get("data-hand") == "R"
    last = ET.fromstring(svg(score, page=999))
    assert int(last.get("data-page")) == total
    assert int(last.get("data-start")) == starts[-1]
    assert int(last.get("data-end")) == 128


def test_legato_does_not_span_a_rest():
    notes = [note(p, t, 1) for t, p in [(0, 60), (1, 62), (2, 64), (4, 65), (6, 66), (7, 64)]]
    score = piece(notes)
    score["settings"]["style"] = "lyrical"
    score["sections"] = [{"id": "A1", "start": 0}, {"id": "B1", "start": 4}]
    root = ET.fromstring(musicxml(score))
    assert [s.get("type") for s in root.iter("slur")] == ["start", "stop"]
    assert [s.text for s in root.iter("rehearsal")] == ["A1", "B1"]
