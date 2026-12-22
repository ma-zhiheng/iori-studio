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
