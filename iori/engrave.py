"""Piano engraving. One 4/4 bar is 16 ticks. Original attacks survive chord changes.

MusicXML is also the source of the printed edition. Rendering it instead of
laying out a second set of notes keeps ties, rests and enharmonics consistent.
"""

from __future__ import annotations

import re
import statistics
import threading
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from importlib.resources import files

_NATIVE_LOCK = threading.Lock()
_LENGTHS = {
    16: "whole", 12: "half", 8: "half", 6: "quarter", 4: "quarter",
    3: "eighth", 2: "eighth", 1: "16th",
}
_NATURAL = dict(C=0, D=2, E=4, F=5, G=7, A=9, B=11)


def _add(parent, tag, text=None, **attributes):
    node = ET.SubElement(parent, tag, attributes)
    if text is not None:
        node.text = str(text)
    return node


def _title(score):
    name = re.sub(r"[\x00-\x1f\ud800-\udfff\ufffe\uffff]", "", str(score.get("title", "")))
    return name.strip()[:120] or "Untitled"


def _quantize(notes):
    """Sparse bars, indexed by hand. A new attack replaces a held unison."""
    events = defaultdict(dict)
    histogram = Counter()
    end = 1
    for note in notes:
        start = max(0, round(note["t"] * 4))
        finish = max(start + 1, round((note["t"] + note["d"]) * 4))
        if finish > 16 * 4096:
            raise ValueError("Score exceeds the 4096-bar export limit.")
        pitch = int(note["p"])
        hand = note["hand"]
        events[hand][start, pitch] = finish, int(note["v"])
        histogram[pitch % 12] += min(16, finish - start)

    bars = defaultdict(lambda: [dict() for _ in range(16)])
    for hand, attacks in events.items():
        next_attack = {}
        for (start, p), (finish, velocity) in sorted(attacks.items(), reverse=True):
            stop = min(next_attack.get(p, finish), finish)
            next_attack[p] = start
            end = max(end, stop)
            for t in range(start, stop):
                bars[hand, t // 16][t % 16][p] = (start, stop, velocity)
    return bars, end, histogram


def _notation(histogram):
    """Prefer spellings with few printed accidentals, then simpler keys."""
    def cost(fifths):
        scale = {(7 * fifths + n) % 12 for n in _NATURAL.values()}
        penalty = 0.018 * abs(fifths) * sum(histogram.values())
        return sum(v for k, v in histogram.items() if k not in scale) + penalty

    fifths = min(range(-5, 6), key=cost)
    spell = {pc: (step, 0) for step, pc in _NATURAL.items()}
    alt = -1 if fifths < 0 else 1
    for pc, (step, _) in list(spell.items()):
        spell.setdefault((pc + alt) % 12, (step, alt))
    order = "BEADGCF" if fifths < 0 else "FCGDAEB"
    key_accidentals = {step: alt for step in order[:abs(fifths)]}
    return fifths, spell, key_accidentals


def _cut(start: int, end: int, is_rest: bool):
    """Split syncopations at metric boundaries unless a dot is unambiguous."""
    while start < end:
        for size in _LENGTHS:
            if size > end - start or (is_rest and size in (3, 6, 12)):
                continue
            if start % (size if size not in (3, 6, 12) else size * 2 // 3) == 0:
                break
        yield start, size
        start += size


def _symbols(ticks):
    out = []
    i = 0
    while i < 16:
        stop = i + 1
        while stop < 16 and ticks[stop] == ticks[i]:
            stop += 1
        out.extend((j, d, ticks[i]) for j, d in _cut(i, stop, not ticks[i]))
        i = stop
    return out


def _beams(symbols, i):
    t, d, chord = symbols[i]
    if not chord or d > 3:
        return

    def adjacent(j, limit):
        if not 0 <= j < len(symbols):
            return False
        start, size, pitches = symbols[j]
        return bool(pitches) and size <= limit and start // 4 == t // 4

    left = adjacent(i - 1, 3)
    right = adjacent(i + 1, 3)
    if left or right:
        yield "continue" if left and right else "end" if left else "begin"
        if d == 1:
            before = adjacent(i - 1, 1)
            after = adjacent(i + 1, 1)
            if before or after:
                yield "continue" if before and after else "end" if before else "begin"
            else:
                yield "backward hook" if left else "forward hook"


def _write_staff(measure, bars, hand, bar, staff, spell, key_accidentals):
    # MusicXML <alter> only changes sounding pitch. Engravers need explicit
    # <accidental> signs, reset independently at each bar, octave and staff.
    printed = {}
    symbols = _symbols(bars[hand, bar])
    for i, (tick, length, chord) in enumerate(symbols):
        now = 16 * bar + tick
        for index, pitch in enumerate(sorted(chord) or [None]):
            note = _add(measure, "note")
            tied = []
            accidental = None
            if pitch is None:
                _add(note, "rest", **({"measure": "yes"} if length == 16 else {}))
            else:
                start, stop, velocity = chord[pitch]
                note.set("dynamics", str(round(100 * velocity / 90)))
                if index:
                    _add(note, "chord")
                p = _add(note, "pitch")
                step, alt = spell[pitch % 12]
                _add(p, "step", step)
                if alt:
                    _add(p, "alter", alt)
                octave = pitch // 12 - 1
                _add(p, "octave", octave)
                if start == now:
                    previous = printed.get((step, octave), key_accidentals.get(step, 0))
                    if alt != previous:
                        accidental = {-1: "flat", 0: "natural", 1: "sharp"}[alt]
                    printed[step, octave] = alt
                if start < now:
                    tied.append("stop")
                if now + length < stop:
                    tied.append("start")
            _add(note, "duration", length)
            for way in tied:
                _add(note, "tie", type=way)
            _add(note, "voice", staff)
            _add(note, "type", _LENGTHS[length])
            if length in (3, 6, 12):
                _add(note, "dot")
            if accidental:
                _add(note, "accidental", accidental)
            _add(note, "staff", staff)
            if not index:
                for level, status in enumerate(_beams(symbols, i), 1):
                    _add(note, "beam", status, number=str(level))
            if tied:
                notations = _add(note, "notations")
                for way in tied:
                    _add(notations, "tied", type=way)


def _dynamic(bars, hands, bar):
    strengths = [
        v for hand in hands for i, tick in enumerate(bars[hand, bar])
        for start, _, v in tick.values() if start == bar * 16 + i
    ]
    if not strengths:
        return None
    level = statistics.median(strengths)
    thresholds = [(39, "pp"), (53, "p"), (66, "mp"), (80, "mf"), (98, "f"), (128, "ff")]
    return next(symbol for v, symbol in thresholds if level <= v)


def _score(score):
    bars, end, histogram = _quantize(score["notes"])
    count = (end + 15) // 16
    fifths, spell, key_accidentals = _notation(histogram)
    duet = score["settings"]["mode"] == "duet"
    parts = [("Primo", "R", "L"), ("Secondo", "R2", "L2")] if duet else [("Piano", "R", "L")]
    root = ET.Element("score-partwise", version="4.0")
    _add(root, "movement-title", _title(score))
    _add(_add(_add(root, "identification"), "encoding"), "software", "Iori Studio")
    listing = _add(root, "part-list")
    for n, (label, _, _) in enumerate(parts, 1):
        part = _add(listing, "score-part", id=f"P{n}")
        _add(part, "part-name", label)
        if duet:
            _add(part, "part-abbreviation", "I" if n == 1 else "II")
        _add(_add(part, "score-instrument", id=f"P{n}-I1"), "instrument-name", "Piano")
        instrument = _add(part, "midi-instrument", id=f"P{n}-I1")
        _add(instrument, "midi-channel", n)
        _add(instrument, "midi-program", 1)
    for n, (_, right, left) in enumerate(parts, 1):
        hands = (right, left)
        part = _add(root, "part", id=f"P{n}")
        last_dynamic, last_change = "", -2
        for bar in range(count):
            measure = _add(part, "measure", number=str(bar + 1))
            if not bar:
                attrs = _add(measure, "attributes")
                _add(attrs, "divisions", 4)
                _add(_add(attrs, "key"), "fifths", fifths)
                signature = _add(attrs, "time")
                _add(signature, "beats", 4)
                _add(signature, "beat-type", 4)
                _add(attrs, "staves", 2)
                for staff, h in enumerate(hands, 1):
                    pitches = [e["p"] for e in score["notes"] if e["hand"] == h]
                    treble = statistics.median(pitches) >= 60 if pitches else staff == 1
                    clef = _add(attrs, "clef", number=str(staff))
                    _add(clef, "sign", "G" if treble else "F")
                    _add(clef, "line", 2 if treble else 4)
                if n == 1:
                    bpm = round(score["bpm"])
                    tempo = _add(measure, "direction", placement="above")
                    met = _add(_add(tempo, "direction-type"), "metronome")
                    _add(met, "beat-unit", "quarter")
                    _add(met, "per-minute", bpm)
                    _add(tempo, "staff", 1)
                    _add(tempo, "sound", tempo=str(bpm))

            symbol = _dynamic(bars, hands, bar)
            if symbol and symbol != last_dynamic and bar - last_change >= 2:
                direction = _add(measure, "direction", placement="below")
                _add(_add(_add(direction, "direction-type"), "dynamics"), symbol)
                _add(direction, "staff", 1)
                last_change, last_dynamic = bar, symbol
            _write_staff(measure, bars, right, bar, 1, spell, key_accidentals)
            _add(_add(measure, "backup"), "duration", 16)
            if score["settings"].get("pedal") and n == len(parts):
                changes = [(0, "change" if bar else "start")]
                if end - 16 * bar > 8:
                    changes.append((8, "change"))
                if bar == count - 1:
                    changes.append((end - 16 * bar, "stop"))
                for tick, kind in changes:
                    direction = _add(measure, "direction", placement="below")
                    _add(_add(direction, "direction-type"), "pedal", type=kind, line="yes", sign="no")
                    if tick:
                        _add(direction, "offset", tick)
                    _add(direction, "staff", 2)
            _write_staff(measure, bars, left, bar, 2, spell, key_accidentals)
            if bar == count - 1:
                _add(_add(measure, "barline", location="right"), "bar-style", "light-heavy")
    return root


def musicxml(score: dict) -> bytes:
    """Write an editable 4/4 MusicXML 4.0 score, including linked piano staves."""
    return ET.tostring(_score(score), encoding="utf-8", xml_declaration=True)


def _print_svg(svg):
    """Flatten Verovio's nested viewport and CSS for the PDF SVG importer."""
    ns = "{http://www.w3.org/2000/svg}"
    ET.register_namespace("", ns[1:-1])
    ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
    root = ET.fromstring(svg)
    frame = root.find(f"{ns}svg")
    if frame is not None:
        root.set("viewBox", frame.attrib["viewBox"])
        root.remove(frame)
        root.extend(frame)
    for group in root.iter(f"{ns}g"):
        if "placeholder" in group.get("class", "").split():
            group.clear()
        elif group.get("class") == "tempo":
            group.set("transform", "translate(0,-95)")
    for node in root.iter():
        if node.get("stroke-width") and not node.get("stroke"):
            node.set("stroke", "#000000")
    return ET.tostring(root, encoding="utf-8")


def _set_type(page, name, title, x, y, width, size, color):
    import pymupdf

    font = pymupdf.Font(name)
    if name == "cjk":
        name = "ioCJK"
        page.insert_font(fontname=name, fontbuffer=font.buffer)
    dots = "..."
    size = max(size * .65, min(size, width / max(.01, font.text_length(title, fontsize=1))))
    if font.text_length(title, fontsize=size) > width:
        while title and font.text_length(title + dots, fontsize=size) > width:
            title = title[:-1]
        title += dots
    offset = (width - font.text_length(title, fontsize=size)) / 2
    page.insert_text((x + offset, y), title, fontname=name, fontsize=size, color=color)


def _header(page, score, index, total):
    title = _title(score)
    width = page.rect.width
    title_face = "tiro" if title.isascii() else "cjk"
    ink = (.07, .09, .12)
    muted = (.27, .29, .34)
    if index == 1:
        _set_type(page, title_face, title, 40, 65, width - 80, 26, ink)
        subtitle = "For piano, four hands" if score["settings"]["mode"] == "duet" else "For piano solo"
        _set_type(page, "tiit", subtitle, 40, 84, width - 80, 12, muted)
    else:
        _set_type(page, title_face, title, 64, 36, width - 128, 10, muted)
        page.draw_line((38, 44), (width - 38, 44), color=(.74, .75, .78), width=.35)
    page.insert_text((38, 816), "I O R I    /    S T U D I O", fontname="helv", fontsize=6.5, color=muted)
    _set_type(page, "tiro", f"{index}   /   {total}", width - 67, 816, 30, 9, muted)


def _balance(toolkit, total):
    """Avoid printing a nearly empty final sheet on short editions."""
    if 2 <= total <= 4:
        counts = [
            toolkit.renderToSVG(i).count('class="system"')
            for i in range(1, total + 1)
        ]
        cap = (sum(counts) + total - 1) // total
        if counts[-1] + 1 < cap:
            toolkit.setOptions({"systemMaxPerPage": cap})
            toolkit.redoLayout()
            # Dense sections may need more vertical room than the mean.
            if toolkit.getPageCount() > total:
                toolkit.setOptions({"systemMaxPerPage": 0})
                toolkit.redoLayout()
    return toolkit.getPageCount()


def pdf(score: dict) -> bytes:
    """Engrave a vector A4 edition from the same MusicXML as the score export."""
    import pymupdf
    import verovio

    xml = musicxml(score).decode("utf-8")
    # Verovio and MuPDF share some state between calls. Serialize native work.
    with _NATIVE_LOCK, pymupdf.open() as doc:
        # Resource lookup is thread-local and FastAPI exports use worker threads.
        verovio.setDefaultResourcePath(str(files("verovio") / "data"))
        toolkit = verovio.toolkit()
        # Give short solo pieces a larger staff and extra room for phrasing.
        study = score["settings"]["mode"] == "solo" and max(
            (n["t"] + n["d"] for n in score["notes"]), default=0
        ) <= 64
        toolkit.setOptions({
            "pageWidth": 2060, "pageHeight": 2770, "pageMarginTop": 42,
            "pageMarginRight": 14, "pageMarginLeft": 58, "pageMarginBottom": 24,
            "header": "none", "footer": "none", "font": "Bravura",
            "svgTextAsPaths": True, "spacingSystem": 13 if study else 9, "spacingStaff": 10,
            "unit": 10.2 if study else 9.0, "spacingLinear": .34 if study else .25,
            "minLastJustification": .47, "systemDivider": "none",
            "justifyVertically": True, "breaksNoWidow": True,
        })
        if not toolkit.loadData(xml):
            raise ValueError("MusicXML could not be engraved")
        total = toolkit.getPageCount()
        if study and total > 1:
            toolkit.setOptions({"unit": 9.0, "spacingSystem": 9, "spacingLinear": .25})
            toolkit.redoLayout()
            total = toolkit.getPageCount()
        total = _balance(toolkit, total)
        if not total:
            raise ValueError("No pages to export")
        for index in range(1, total + 1):
            page = doc.new_page(width=595.28, height=841.89)
            _header(page, score, index, total)
            svg = _print_svg(toolkit.renderToSVG(index))
            with pymupdf.open("svg", svg) as drawing:
                fragment = drawing.convert_to_pdf()
            with pymupdf.open("pdf", fragment) as fragment_pdf:
                top = 99 if index == 1 else 59
                dest = pymupdf.Rect(38, top, 595.28 - 38, top + 694)
                page.show_pdf_page(dest, fragment_pdf, 0)
        doc.set_metadata({"title": _title(score), "creator": "Iori Studio / Verovio"})
        if not _title(score).isascii():
            doc.subset_fonts()
        return doc.tobytes(garbage=4, deflate=True)
