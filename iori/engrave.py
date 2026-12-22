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
from typing import NamedTuple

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


def _clean(text, maximum=120):
    value = re.sub(r"[\x00-\x1f\ud800-\udfff\ufffe\uffff]", "", str(text or ""))
    return value.strip()[:maximum]


def _title(score):
    return _clean(score.get("title")) or "Untitled"


def _quantize(notes):
    """Sparse bars, indexed by hand. A new attack replaces a held unison."""
    events = defaultdict(dict)
    histogram = Counter()
    end = 1
    for serial, note in enumerate(notes):
        start = max(0, round(note["t"] * 4))
        finish = max(start + 1, round((note["t"] + note["d"]) * 4))
        if finish > 16 * 4096:
            raise ValueError("Score exceeds the 4096-bar export limit.")
        pitch = int(note["p"])
        hand = note["hand"]
        events[hand][start, pitch] = finish, int(note["v"]), serial
        if not note.get("percussion"):
            histogram[pitch % 12] += min(16, finish - start)

    bars = defaultdict(lambda: [dict() for _ in range(16)])
    for hand, attacks in events.items():
        next_attack = {}
        for (start, p), (finish, velocity, serial) in sorted(attacks.items(), reverse=True):
            stop = min(next_attack.get(p, finish), finish)
            next_attack[p] = start
            end = max(end, stop)
            for t in range(start, stop):
                cell = bars[hand, t // 16][t % 16]
                if len(cell) >= 24:
                    raise ValueError("单行谱表同一时刻超过 24 个音，请先拆分声部。")
                cell[p] = (start, stop, velocity, serial)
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



class _Part(NamedTuple):
    name: str
    short: str
    hands: tuple[str, ...]
    program: int = 0
    drums: bool = False
    # Guitar and bass sound one octave below written pitch.
    octave: int = 0
    pedal: bool = False


_LABELS = {
    "vocals": ("Voice", "Vox."), "melody": ("Melody", "Mel."),
    "piano": ("Piano", "Pno."), "guitar": ("Guitar", "Gtr."),
    "bass": ("Bass", "Bs."), "other": ("Other", "Oth."),
    "harmony": ("Harmony", "Hrm."), "drums": ("Drums", "Dr."),
}

# Conventional drum-kit staff positions, with separate GM playback identities.
_KIT = {
    35: ("F", 4, "Kick 2"), 36: ("F", 4, "Kick"),
    37: ("C", 5, "Side stick"), 38: ("C", 5, "Snare"),
    39: ("D", 5, "Clap"), 40: ("C", 5, "Snare 2"),
    41: ("A", 4, "Low tom"), 42: ("G", 5, "Closed hi-hat"),
    43: ("B", 4, "Floor tom"), 44: ("D", 4, "Pedal hi-hat"),
    45: ("D", 5, "Tom"), 46: ("G", 5, "Open hi-hat"),
    47: ("D", 5, "Mid tom"), 48: ("E", 5, "High tom"),
    49: ("A", 5, "Crash"), 50: ("F", 5, "Tom 1"),
    51: ("F", 5, "Ride"), 52: ("A", 5, "China"),
    53: ("F", 5, "Ride bell"), 55: ("A", 5, "Splash"),
    57: ("B", 5, "Crash 2"), 59: ("F", 5, "Ride 2"),
}
_CYMBALS = {37, 42, 44, 46, 49, 51, 52, 53, 55, 57, 59}


def _arrangement(score, part):
    duet = score["settings"]["mode"] == "duet"
    if part not in (None, "primo", "secondo") or (part and not duet):
        raise ValueError("只有四手联弹作品可以选择 Primo 或 Secondo 分谱。")
    active = bool(score["settings"].get("pedal"))
    if duet:
        parts = [
            _Part("Primo", "I", ("R", "L")),
            _Part("Secondo", "II", ("R2", "L2"), pedal=active),
        ]
        if part:
            parts = [parts[1 if part == "secondo" else 0]]
    else:
        parts = [_Part("Piano", "Pno.", ("R", "L"), pedal=active)]
    # Keep the full clock and key in both part extractions, including tacets.
    return parts, score["notes"]


def _ensemble(score):
    parts, events = [], []
    for i, track in enumerate(score.get("tracks") or [], 1):
        notes = track.get("notes")
        if not notes:
            continue
        key = _clean(track["id"], 128)
        program = max(0, min(127, int(track.get("program", 0))))
        drums = bool(track.get("percussion")) or key == "drums"
        label = _clean(track.get("name"), 19)
        # Preserve a dedicated single-hand MIDI track as one staff. Mixed piano
        # tracks use both staves. Typical left-/right-hand export names also
        # cover crossing melodies whose pitch briefly passes middle C.
        is_hand = re.search(r"\b(left|right|lh|rh)\b|[左右]手", label, re.I)
        both = min(n["p"] for n in notes) < 60 <= max(n["p"] for n in notes)
        piano = (key == "piano" or (
            key.startswith("midi-") and program < 8 and not drums and both and not is_hand
        ))
        octave = int(not drums and (key in ("guitar", "bass") or 24 <= program <= 39))
        if not label.isascii() or not label:
            family = ("Piano", "Mallets", "Organ", "Guitar", "Bass", "Strings", "Ensemble", "Brass",
                      "Reed", "Flute", "Lead", "Pad", "FX", "World", "Perc.", "FX")[program // 8]
            label = f"{'Drums' if drums else family} {i}"
        name, short = _LABELS.get(key, (label, f"T{i}"))
        hands = (f"t{i}r", f"t{i}l") if piano else (f"t{i}",)
        parts.append(_Part(name, short, hands, program, drums, octave))
        for seq, note in enumerate(notes):
            low = note.get("hand", "L" if note["p"] < 60 else "R") in ("L", "L2")
            events.append(dict(
                note, hand=hands[int(piano and low)], source=key, percussion=drums,
                id=note.get("id", f"{key}-{seq}"),
            ))
    if not events:
        raise ValueError("此项目没有可用的原曲音轨，请从音频或 MIDI 重新分析。")
    return parts, events


def _instrument(listing, n, spec, pitches):
    tag = f"P{n}"
    part = _add(listing, "score-part", id=tag)
    _add(part, "part-name", spec.name)
    if spec.name != "Piano" or spec.hands[0] != "R":
        _add(part, "part-abbreviation", spec.short)
    if spec.drums:
        drums = sorted(pitches[spec.hands[0]])
        for midi in drums:
            name = _KIT.get(midi, ("C", 5, f"GM drum {midi}"))[2]
            _add(_add(part, "score-instrument", id=f"{tag}-D{midi}"), "instrument-name", name)
        for midi in drums:
            instrument = _add(part, "midi-instrument", id=f"{tag}-D{midi}")
            _add(instrument, "midi-channel", 10)
            _add(instrument, "midi-unpitched", midi + 1)
    else:
        family = "Piano" if len(spec.hands) == 2 else spec.name
        _add(_add(part, "score-instrument", id=f"{tag}-I1"), "instrument-name", family)
        instrument = _add(part, "midi-instrument", id=f"{tag}-I1")
        _add(instrument, "midi-channel", n if n < 10 else 11 + (n - 10) % 6)
        _add(instrument, "midi-program", spec.program + 1)


def _attributes(measure, spec, pitches, fifths):
    attrs = _add(measure, "attributes")
    _add(attrs, "divisions", 4)
    _add(_add(attrs, "key"), "fifths", 0 if spec.drums else fifths)
    signature = _add(attrs, "time")
    _add(signature, "beats", 4)
    _add(signature, "beat-type", 4)
    _add(attrs, "staves", len(spec.hands))
    for staff, h in enumerate(spec.hands, 1):
        treble = statistics.median(pitches[h].elements()) + 12 * spec.octave >= 60 if pitches[h] else staff == 1
        if spec.octave:
            treble = spec.name == "Guitar" or 24 <= spec.program <= 31
        clef = _add(attrs, "clef", number=str(staff))
        _add(clef, "sign", "percussion" if spec.drums else "G" if treble else "F")
        _add(clef, "line", 2 if treble else 4)
    if spec.octave:
        trans = _add(attrs, "transpose")
        _add(trans, "chromatic", 0)
        _add(trans, "octave-change", -spec.octave)


def _legato(ticks, bar):
    """Only slur stepwise, connected phrases, never leap across a silence."""
    melody = []
    slurs = {}

    def close():
        if len(melody) >= 3:
            slurs[melody[0][2]] = "start"
            slurs[melody[-1][2]] = "stop"
        melody.clear()

    for i, chord in enumerate(ticks):
        if not chord:
            close()
            continue
        p = max(chord)
        start, stop, _, serial = chord[p]
        if start != bar * 16 + i:
            continue
        if melody and (abs(melody[-1][0] - p) not in range(1, 6) or start != melody[-1][1]):
            close()
        melody.append((p, stop, serial))
    close()
    return slurs


def _write_staff(measure, ticks, bar, staff, spell, key_accidentals, spec, pid, phrase):
    # <alter> changes sounding pitch. Printed signs reset by bar, octave and staff.
    printed = {}
    symbols = _symbols(ticks)
    slurs = _legato(ticks, bar) if phrase else {}
    for i, (tick, length, chord) in enumerate(symbols):
        now = 16 * bar + tick
        for index, pitch in enumerate(sorted(chord) or [None]):
            note = _add(measure, "note")
            tied, accidental, slur = [], None, None
            if pitch is None:
                _add(note, "rest", **({"measure": "yes"} if length == 16 else {}))
            else:
                start, stop, velocity, serial = chord[pitch]
                note.set("id", f"e{serial}t{now}")
                note.set("dynamics", str(round(100 * velocity / 90, 3)))
                if index:
                    _add(note, "chord")
                if spec.drums:
                    position = _KIT.get(pitch, ("C", 5, ""))
                    p = _add(note, "unpitched")
                    _add(p, "display-step", position[0])
                    _add(p, "display-octave", position[1])
                else:
                    p = _add(note, "pitch")
                    step, alt = spell[pitch % 12]
                    _add(p, "step", step)
                    if alt:
                        _add(p, "alter", alt)
                    octave = pitch // 12 - 1 + spec.octave
                    _add(p, "octave", octave)
                    if start == now:
                        previous = printed.get((step, octave), key_accidentals.get(step, 0))
                        if alt != previous:
                            accidental = {-1: "flat", 0: "natural", 1: "sharp"}[alt]
                        printed[step, octave] = alt
                        slur = slurs.get(serial)
                if start < now:
                    tied.append("stop")
                if now + length < stop:
                    tied.append("start")
            _add(note, "duration", length)
            for way in tied:
                _add(note, "tie", type=way)
            if pitch is not None and spec.drums:
                _add(note, "instrument", id=f"P{pid}-D{pitch}")
            _add(note, "voice", staff)
            _add(note, "type", _LENGTHS[length])
            if length in (3, 6, 12):
                _add(note, "dot")
            if accidental:
                _add(note, "accidental", accidental)
            if spec.drums and pitch in _CYMBALS:
                _add(note, "notehead", "x")
            _add(note, "staff", staff)
            if not index:
                for level, status in enumerate(_beams(symbols, i), 1):
                    _add(note, "beam", status, number=str(level))
            if tied or slur:
                notations = _add(note, "notations")
                for way in tied:
                    _add(notations, "tied", type=way)
                if slur:
                    _add(notations, "slur", type=slur, number="1")


def _dynamic(bars, hands, bar):
    strengths = [
        v for hand in hands for i, tick in enumerate(bars[hand, bar])
        for start, _, v, _ in tick.values() if start == bar * 16 + i
    ]
    if not strengths:
        return None
    level = statistics.median(strengths)
    thresholds = [(39, "pp"), (53, "p"), (66, "mp"), (80, "mf"), (98, "f"), (128, "ff")]
    return next(symbol for v, symbol in thresholds if level <= v)


def _pedal(measure, bar, end, step):
    through = min(16, end - 16 * bar)
    for tick in range(0, through + 1):
        if bar * 16 + tick == end:
            kind = "stop"
        elif tick >= through or tick % step:
            continue
        else:
            kind = "change" if tick or bar else "start"
        direction = _add(measure, "direction", placement="below")
        _add(_add(direction, "direction-type"), "pedal", type=kind, line="yes", sign="no")
        if tick:
            _add(direction, "offset", tick)
        _add(direction, "staff", 2)


def _credits(score, source):
    return (
        _clean(score.get("composer"), 100),
        "" if source else _clean(score.get("arranger"), 100),
    )


def _score(score, part=None, source=False):
    specs, events = _ensemble(score) if source else _arrangement(score, part)
    bars, end, histogram = _quantize(events)
    settings = score.get("settings", {})
    period = settings.get("pedal_beats", 2)
    if period not in (1, 2, 4):
        raise ValueError("换踏间隔支持 1、2 或 4 拍。")
    count = (end + 15) // 16
    fifths, spell, key_accidentals = _notation(histogram)
    rehearsal = {
        int(s["start"] // 4): s["id"] for s in score.get("sections", [])
        if re.fullmatch(r"[A-Z]{1,3}\d{1,3}", str(s.get("id", "")))
    }
    root = ET.Element("score-partwise", version="4.0")
    _add(root, "movement-title", _title(score))
    identification = _add(root, "identification")
    for role, name in zip(("composer", "arranger"), _credits(score, source)):
        if name:
            _add(identification, "creator", name, type=role)
    _add(_add(identification, "encoding"), "software", "Iori Studio")
    listing = _add(root, "part-list")
    pitches = defaultdict(Counter)
    for e in events:
        pitches[e["hand"]][int(e["p"])] += 1
    for n, spec in enumerate(specs, 1):
        _instrument(listing, n, spec, pitches)
    for n, spec in enumerate(specs, 1):
        piano = _add(root, "part", id=f"P{n}")
        last_dynamic, last_change = "", -2
        for bar in range(count):
            measure = _add(piano, "measure", number=str(bar + 1), id=f"m{bar + 1}p{n}")
            if not bar:
                _attributes(measure, spec, pitches, fifths)
                if n == 1:
                    bpm = score.get("sourceBpm") if source else None
                    bpm = round(float(bpm or score["bpm"]), 3)
                    tempo = _add(measure, "direction", placement="above")
                    met = _add(_add(tempo, "direction-type"), "metronome")
                    _add(met, "beat-unit", "quarter")
                    _add(met, "per-minute", f"{bpm:g}")
                    _add(tempo, "staff", 1)
                    _add(tempo, "sound", tempo=f"{bpm:g}")
            if n == 1 and len(rehearsal) > 1 and bar in rehearsal:
                section = _add(measure, "direction", placement="above")
                _add(_add(section, "direction-type"), "rehearsal", rehearsal[bar], enclosure="rectangle")
                _add(section, "staff", 1)
            symbol = _dynamic(bars, spec.hands, bar)
            if not source and symbol and symbol != last_dynamic and bar - last_change >= 2:
                direction = _add(measure, "direction", placement="below")
                _add(_add(_add(direction, "direction-type"), "dynamics"), symbol)
                _add(direction, "staff", 1)
                last_change, last_dynamic = bar, symbol
            for staff, hand in enumerate(spec.hands, 1):
                if staff > 1:
                    _add(_add(measure, "backup"), "duration", 16)
                    if spec.pedal:
                        _pedal(measure, bar, end, int(period) * 4)
                phrase = not source and hand == "R" and settings.get(
                    "legato", settings.get("style") in ("lyrical", "classical")
                )
                _write_staff(measure, bars[hand, bar], bar, staff, spell,
                             key_accidentals, spec, n, phrase)
            if bar == count - 1:
                _add(_add(measure, "barline", location="right"), "bar-style", "light-heavy")
    return root, events


def musicxml(score: dict, part: str | None = None) -> bytes:
    """Editable piano edition. Optional Primo or Secondo extraction."""
    return ET.tostring(_score(score, part)[0], encoding="utf-8", xml_declaration=True)


def source_musicxml(score: dict) -> bytes:
    """Estimated original instrumentation, kept independent from piano edits."""
    return ET.tostring(_score(score, source=True)[0], encoding="utf-8", xml_declaration=True)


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
    groups = list(root.iter(f"{ns}g"))
    rehearsal = any(group.get("class") == "reh" for group in groups)
    for group in groups:
        if "placeholder" in group.get("class", "").split():
            group.clear()
        elif group.get("class") == "tempo" and not rehearsal:
            group.set("transform", "translate(0,-95)")
    for node in root.iter():
        if node.get("stroke-width") and not node.get("stroke"):
            node.set("stroke", "#000000")
    return ET.tostring(root, encoding="utf-8")


def _set_type(page, name, title, x, y, width, size, color, align=.5):
    import pymupdf

    if not title.isascii():
        name = "cjk"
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
    offset = (width - font.text_length(title, fontsize=size)) * align
    page.insert_text((x + offset, y), title, fontname=name, fontsize=size, color=color)


def _subtitle(score, source, part):
    if source:
        return "Original instrumentation   /   Estimated transcription"
    if part:
        return f"For piano, four hands   /   {part.title()}"
    return "For piano, four hands" if score["settings"]["mode"] == "duet" else "For piano solo"


def _header(page, score, index, total, source, part):
    title = _title(score)
    width = page.rect.width
    ink = (.07, .09, .12)
    muted = (.27, .29, .34)
    composer, arranger = _credits(score, source)
    if index == 1:
        centered = 52 if composer or arranger else 63
        _set_type(page, "tiro", title, 40, centered, width - 80, 26, ink)
        label = _subtitle(score, source, part)
        _set_type(page, "tiit", label, 40, centered + 19, width - 80, 12, muted)
        if composer:
            _set_type(page, "tiro", "Music by " + composer, 42, 94, 250, 10.5, ink, align=0)
        if arranger:
            _set_type(page, "tiro", "Arranged by " + arranger, width - 292, 94, 250, 10.5, ink, align=1)
    else:
        _set_type(page, "tiro", title, 64, 36, width - 128, 10, muted)
        page.draw_line((38, 44), (width - 38, 44), color=(.74, .75, .78), width=.35)
    edition = "ORIGINAL TRACKS" if source else (part or "PIANO").upper()
    page.insert_text((38, 816), f"I O R I    /    S T U D I O       +       {edition}",
                     fontname="helv", fontsize=6.5, color=muted)
    _set_type(page, "tiro", f"{index}   /   {total}", width - 80, 816, 42, 9, muted, align=1)


def _balance(toolkit, total):
    """Avoid printing a nearly empty final sheet on short editions."""
    if 2 <= total <= 4:
        counts = [
            toolkit.renderToSVG(i).count('class="system"')
            for i in range(1, total + 1)
        ]
        cap = (sum(counts) + total - 1) // total
        if counts[-1] < cap and counts[-1] < max(counts) - 1:
            toolkit.setOptions({"systemMaxPerPage": cap})
            toolkit.redoLayout()
            # Dense sections may need more vertical room than the mean.
            if toolkit.getPageCount() > total:
                toolkit.setOptions({"systemMaxPerPage": 0})
                toolkit.redoLayout()
    return toolkit.getPageCount()


def _layout(score, part, source):
    """Run under _NATIVE_LOCK. Both the SVG and PDF use this page model."""
    import verovio

    root, events = _score(score, part, source)
    count = len(root.find("part").findall("measure"))
    staves = sum(int(x.text) for x in root.iter("staves"))
    # Let native text shaping process notation only, never user input in credits.
    root.remove(root.find("movement-title"))
    root.remove(root.find("identification"))
    # Resource lookup is thread-local, and exports run in a worker pool.
    verovio.setDefaultResourcePath(str(files("verovio") / "data"))
    toolkit = verovio.toolkit()
    study = staves <= 2 and count <= 16
    unit = max(4.5, min(9.0, 65.0 / staves))
    if source and staves >= 5:
        unit = min(unit, 7.45)
    toolkit.setOptions({
        "pageWidth": 2060, "pageHeight": max(2770, staves * 180), "pageMarginTop": 42,
        "pageMarginRight": 24, "pageMarginLeft": 58, "pageMarginBottom": 24,
        "header": "none", "footer": "none", "font": "Bravura",
        "svgTextAsPaths": True, "spacingSystem": 13 if study else 9,
        "spacingStaff": 8 if staves > 5 else 11,
        "unit": 10.2 if study else unit, "spacingLinear": .34 if study else .265,
        "minLastJustification": .47, "systemDivider": "none",
        "justifyVertically": True, "breaksNoWidow": True,
        "condense": "none",
    })
    if not toolkit.loadData(ET.tostring(root, encoding="unicode")):
        raise ValueError("无法将这份 MusicXML 排成乐谱。")
    total = toolkit.getPageCount()
    if study and total == 1:
        # Favour evenly distributed systems over an isolated final measure.
        music = toolkit.renderToSVG(1)
        groups = music.split('class="system"')[1:]
        if len(groups) > 1 and groups[-1].count('class="measure"') == 1:
            for spacing in (.37, .31, .40, .28):
                toolkit.setOptions({"spacingLinear": spacing})
                toolkit.redoLayout()
                if toolkit.getPageCount() == 1:
                    last = toolkit.renderToSVG(1).rsplit('class="system"', 1)[-1]
                    if last.count('class="measure"') > 1:
                        break
            else:
                toolkit.setOptions({"spacingLinear": .34})
                toolkit.redoLayout()
    if study and total > 1:
        toolkit.setOptions({"unit": unit, "spacingSystem": 9, "spacingLinear": .265})
        toolkit.redoLayout()
        total = toolkit.getPageCount()
    total = _balance(toolkit, total)
    if not total:
        raise ValueError("没有可导出的谱页。")
    return toolkit, events, total, count


def _page_starts(toolkit, total, count):
    """Map each page to its first beat, without rendering all the pages."""
    starts = [0]
    for page in range(2, total + 1):
        lo = starts[-1] // 4 + 2
        hi = count
        while lo < hi:
            mid = (lo + hi) // 2
            if toolkit.getPageWithElement(f"m{mid}p1") < page:
                lo = mid + 1
            else:
                hi = mid
        starts.append((lo - 1) * 4)
    return starts


def svg(score: dict, page: int = 1, source: bool = False, part: str | None = None) -> bytes:
    """One responsive notation page. Measure numbers start at 1, beats at 0."""
    with _NATIVE_LOCK:
        toolkit, events, total, count = _layout(score, part, source)
        starts = _page_starts(toolkit, total, count)
        page = min(total, max(1, page))
        drawing = ET.fromstring(_print_svg(toolkit.renderToSVG(page)))
        drawing.attrib.pop("width", None)
        drawing.attrib.pop("height", None)
        drawing.attrib.update({
            "data-page": str(page), "data-pages": str(total),
            "data-starts": ",".join(map(str, starts)),
            "data-start": str(starts[page - 1]),
            "data-end": str(starts[page] if page < total else count * 4),
        })
        for element in drawing.iter("{http://www.w3.org/2000/svg}g"):
            target = element.get("id", "")
            if element.get("class") == "measure" and (m := re.fullmatch(r"m(\d+)p\d+", target)):
                element.set("data-measure", m[1])
                element.set("data-t", str((int(m[1]) - 1) * 4))
            elif element.get("class") == "note" and (m := re.fullmatch(r"e(\d+)t\d+", target)):
                event = events[int(m[1])]
                element.attrib.update({
                    "data-id": _clean(event.get("id", m[1]), 128),
                    "data-hand": event.get("source", event["hand"]),
                    "data-t": str(event["t"]), "data-d": str(event["d"]),
                    "data-p": str(event["p"]),
                })
        return ET.tostring(drawing, encoding="utf-8")


def _pdf(score, part, source):
    import pymupdf

    with _NATIVE_LOCK, pymupdf.open() as doc:
        toolkit, _, total, _ = _layout(score, part, source)
        for index in range(1, total + 1):
            page = doc.new_page(width=595.28, height=841.89)
            _header(page, score, index, total, source, part)
            drawing_svg = _print_svg(toolkit.renderToSVG(index))
            with pymupdf.open("svg", drawing_svg) as drawing:
                fragment = drawing.convert_to_pdf()
            with pymupdf.open("pdf", fragment) as fragment_pdf:
                top = 99 if index == 1 else 59
                dest = pymupdf.Rect(38, top, 595.28 - 38, top + 694)
                page.show_pdf_page(dest, fragment_pdf, 0)
        byline = " / ".join(name for name in _credits(score, source) if name)
        title = _title(score)
        doc.set_metadata({
            "title": title, "author": byline, "creator": "Iori Studio / Verovio",
            "subject": _subtitle(score, source, part),
        })
        if not (title + byline).isascii():
            doc.subset_fonts()
        return doc.tobytes(garbage=4, deflate=True)


def pdf(score: dict, part: str | None = None) -> bytes:
    """Vector A4 piano edition or individual playing part."""
    return _pdf(score, part, source=False)


def source_pdf(score: dict) -> bytes:
    """Vector A4 estimate of the original instrumentation."""
    return _pdf(score, part=None, source=True)
