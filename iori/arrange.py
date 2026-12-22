"""Piano voicing, reach diagnostics and bounded, non-mutating edit operations.

Public times are in quarter-note beats. The arranger works in integer sixteenth
notes internally. Sustain CC events are never interpreted as physical holds.
"""

from __future__ import annotations

from bisect import bisect_left
from collections import Counter, defaultdict
from itertools import groupby
from math import ceil, isfinite
from statistics import mean


HANDS = ("L2", "R2", "L", "R")  # low to high on a shared keyboard


def _clip(value, lo, hi):
    return max(lo, min(value, hi))


def _order(n):
    return n["t"], n["hand"], n["p"]


def _lead(raw, duet):
    # Keep the contour in a single register when possible. A four-hand piece
    # needs enough room for three lower parts, so the Primo can move up.
    melody = {}
    for n in raw:
        pos = max(0, round(4 * n["t"]))
        pitch = int(n["p"])
        key = int(n.get("v", 80)), pitch
        if pos not in melody or key > melody[pos][:2]:
            melody[pos] = (*key, max(1, round(4 * (n["t"] + n["d"])) - pos))
    if not melody:
        raise ValueError("未找到可改编的旋律。")
    low, high = (65, 101) if duet else (52, 96)
    pitches = sorted(n[1] for n in melody.values())
    shift = 12 * max(0, ceil((low - pitches[len(pitches) // 10]) / 12))
    ordered = sorted(melody)
    result = []
    for i, pos in enumerate(ordered):
        v, p, length = melody[pos]
        if i + 1 < len(ordered):
            length = min(length, ordered[i + 1] - pos)
        p += shift
        while p < low:
            p += 12
        while p > high:
            p -= 12
        # Very long sustained input notes must remain editable as well.
        for offset in range(0, min(length, 10001), 256):
            result.append((pos + offset, min(length - offset, 256), p, v))
    return result


def _harmony(chords, ticks, first):
    changes = {
        _clip(round(4 * c["t"]), 0, ticks - 1):
        (int(c["root"]) % 12, 3 if c.get("minor") else 4)
        for c in chords
    }
    current = changes[min(changes)] if changes else (first % 12, 4)
    grid = []
    for pos in range(ticks):
        current = changes.get(pos, current)
        grid.append(current)
    return grid


def _profile(settings, references):
    """Blend the user's controls with aggregated, unpitched style descriptors."""
    density = float(settings.get("density", 52))
    energy = float(settings.get("energy", 58))
    span = int(settings.get("span", 12))
    rolling = {"minimal": .14, "lyrical": .8, "classical": .9,
               "anime": .52, "jazz": .16}.get(settings.get("style"), .6)
    if references:
        def average(key, default, lo, hi):
            return mean(_clip(float(r.get(key, default)), lo, hi) for r in references)

        density = .64 * density + 6 * average("density", 3, 0, 6)
        energy = .7 * energy + .5 * (average("velocity", 76, 46, 106) - 46)
        rolling = .55 * rolling + .45 * average("arpeggio", .5, 0, 1)
        preferred = round(.5 * span + .5 * average("span", 9, 0, 16))
        span = min(preferred, span)
    return _clip(density, 0, 100), _clip(energy, 0, 100), _clip(span, 1, 24), rolling


# Two-beat cells on a sixteenth grid. Each character is either an attack
# or a continuation. Local chord changes start a new cell.
_CELLS = {
    #        sparse        steady          animated       crest
    "lyrical": ("B-------", "B---A---", "B-V-U-X-", "B-V-X-U-"),
    "classical": ("B-------", "B---V---", "B-V-T-V-", "BUVUTUVU"),
    "anime": ("B-------", "F---A---", "B--A--V-", "O-V-A-V-"),
    "jazz": ("B-------", "B-----J-", "B--J--V-", "B--J-V-J"),
    "minimal": ("B-------", "B-------", "F---V---", "B---C---"),
}


def _choose_cell(style, strength, rolling, bar, second, last):
    if last:
        return "F-------"
    tier = sum(strength >= boundary for boundary in (24, 48, 78))
    if tier >= 2 and style != "minimal":
        if second and bar % 4 == 3:  # let the singer breathe
            return "F---A---"
        if style == "anime" and rolling > .66:
            return "B-V-U-X-"
        if style in {"classical", "lyrical"} and rolling < .5:
            return "B---C---"
        if second and bar % 2:
            return {"classical": "T-V-B-V-", "lyrical": "U-X-V-T-",
                    "anime": "B-A--A-V", "jazz": "B-J---J-"}[style]
    return _CELLS[style][tier]


def _voicing(symbol, root, third, strength, roll):
    # Octave-equivalent bass root in C2..B2, with inversions in the upper part.
    intervals = {
        "B": (0,), "T": (third,), "V": (7,), "U": (12,), "X": (12 + third,),
        "F": (0, 7) if strength >= 30 else (0,), "O": (0, 12),
        "C": (third, 7, 12), "A": (7, 12), "J": (third, 10),
    }[symbol]
    if roll > .63 and symbol == "A":
        intervals = (12,)
    return [36 + root + step for step in intervals]


def _window(chord, lo, hi):
    """Close-position inversion within a fixed keyboard lane."""
    root, third = chord
    pcs = {root, (root + third) % 12, (root + 7) % 12}
    return [p for p in range(lo, hi + 1) if p % 12 in pcs]


def _voice_bass(strokes, ceiling, span, bpm, difficulty):
    """Choose a register for each LH stroke jointly, preserving pitch classes.

    The best local voicing can strand the next fast leap. Keep one path per
    feasible octave, charge changes to written register and excessive travel,
    then backtrack once. Only the left hand moves, never the melody.
    """
    if not strokes:
        return []
    comfort = {"easy": 7, "medium": 10, "hard": 14}[difficulty]
    path = []
    previous = []
    for i, (pos, length, pitches, _) in enumerate(strokes):
        cap = min(66, min(ceiling[pos:pos + length]))
        written = [p for p in pitches if p - pitches[0] <= span]
        layer = []
        for octave in range(-2, 3):
            keys = [p + 12 * octave for p in written]
            if keys[0] < 28 or keys[0] > cap:
                continue
            grip = [p for p in keys if p <= cap]
            center = (grip[0] + grip[-1]) / 2
            penalty = 1.6 * abs(octave) + 5 * (len(keys) - len(grip))
            if pos % 8 == 0 and octave > 0:
                penalty += 2  # preserve anchoring bass notes
            if previous:
                ms = (pos - strokes[i - 1][0]) * 15000 / bpm
                limit = min(comfort, ms / 15)

                def cost(j):
                    before, prev_grip, prev_center, _ = previous[j]
                    leap = abs(prev_center - center)
                    repeat = prev_grip == grip and strokes[i - 1][2] != pitches
                    return before + .22 * max(0, leap - limit) ** 2 + (3 if repeat else 0)

                parent = min(range(len(previous)), key=cost)
                penalty += cost(parent)
            else:
                parent = 0
            layer.append((penalty, grip, center, parent))
        path.append(layer)
        previous = layer

    choice = min(range(len(previous)), key=lambda j: previous[j][0])
    result = []
    for layer in reversed(path):
        _, grip, _, choice = layer[choice]
        result.append(grip)
    return result[::-1]


def arrange(analysis: dict, settings: dict, references: list[dict] | None = None) -> list[dict]:
    """Generate editable notes on a 16th-note grid, with no pedal holds.

    Melody is voiced first. Each lower hand respects all upper keys sounding
    during its *whole* stroke, not just the keys pressed at its onset.
    """
    duet = settings.get("mode") == "duet"
    difficulty = settings.get("difficulty", "medium")
    style = settings.get("style", "lyrical")
    if style not in _CELLS:
        raise ValueError("未知编配风格")
    lead = _lead(analysis["melody"], duet)
    ticks = max(round(analysis.get("beats", 0) * 4), lead[-1][0] + lead[-1][1])
    if ticks > 4 * 2500:
        raise ValueError("请分段改编超过 2500 拍的曲目。")
    harmony = _harmony(analysis.get("chords", []), ticks, lead[0][2])
    density, energy, span, rolling = _profile(settings, references)
    if difficulty == "easy":
        span = min(span, 7)
    # The top register is reserved for melody and its supporting harmony.
    ceiling = [108] * ticks
    output = []

    def emit(hand, pos, length, pitches, velocity):
        limit = min(ceiling[pos:pos + length])
        grip = []
        for pitch in pitches:
            if not 21 <= pitch <= limit or pitch in grip:
                continue
            if grip and max(abs(pitch - p) for p in grip) > span:
                continue
            grip.append(pitch)
        for i, pitch in enumerate(grip):
            output.append({
                "id": f"{hand}-{pos}-{pitch}",
                "t": pos / 4, "d": length / 4, "p": pitch, "hand": hand,
                "v": _clip(round(velocity - (0 if i == 0 else 10)), 1, 127),
            })
        if grip:
            ceiling[pos:pos + length] = [min(grip) - 2] * length

    touch = defaultdict(list)
    for pos, _, _, v in lead:
        touch[pos // 16].append(v)
    # Dynamics follow the original performance with an eight-bar phrase arc.
    def arc(bar):
        local = mean(touch.get(bar, [62]))
        return (local - 75) * .22 + (-5, -2, 0, -3, 1, 4, 7, 2)[bar % 8]

    level = {"easy": -22, "medium": 0, "hard": 18}[difficulty]
    bpm = settings.get("bpm") or analysis.get("bpm") or 100
    level -= max(0, bpm - 130) * .24
    for pos, length, pitch, v in lead:
        shape = arc(pos // 16)
        grip = [pitch]
        root, third = harmony[pos]
        if not duet and difficulty != "easy" and style != "minimal" and pos % 4 == 0:
            power = density + level + shape
            if power >= 74 and style == "anime" and pitch >= 66 and span >= 12:
                grip.append(pitch - 12)
            elif power >= 50 and (pos % 8 == 0 or length >= 4):
                inner = _window((root, third), max(52, pitch - min(7, span)), pitch - 3)
                if inner:
                    grip.append(inner[-1])
        emit("R", pos, length, grip, 26 + v * .54 + energy * .27 + shape)

    bass = []
    starts = [t for t in range(ticks) if t % 8 == 0 or harmony[t] != harmony[t - 1]]
    for start, end in zip(starts, starts[1:] + [ticks]):
        bar, second = start // 16, start % 16 >= 8
        shape = arc(bar)
        strength = density + level + shape
        if difficulty == "easy":
            strength = min(strength, 47)
        if difficulty != "hard" or bpm > 125:
            strength = min(strength, 77)
        last = end == ticks and ticks > 8
        cell = _choose_cell(style, strength, rolling, bar, second, last)
        width = end - start
        root, third = harmony[start]
        v = 46 + .31 * energy + shape - (4 if second else 0)
        if duet:
            # Primo left: a delayed answer to the melody. Secondo left anchors
            # the root while its right hand plays a moving inner voice.
            upper = _window(harmony[start], 55, 63)
            lower = _window(harmony[start], 43, 53)
            delay = 0 if last or width <= 2 else (2 if style in {"anime", "jazz"} else width // 2)
            answer = upper[-2:] if strength > 47 else upper[-1:]
            emit("L", start + delay, width - delay, answer, v - 5)
        hits = [i for i, symbol in enumerate(cell[:width]) if symbol != "-"]
        for index, (a, b) in enumerate(zip(hits, hits[1:] + [width])):
            symbol = cell[a]
            accent = 5 if a == 0 else 0 if a == 4 else -4
            if duet:
                idx = (index + second + (bar % 2)) % len(lower)
                pitches = lower[:2] if symbol in "JACF" else [lower[idx]]
                emit("R2", start + a, b - a, pitches, v + accent - 7)
            else:
                pitches = _voicing(symbol, root, third, strength, rolling)
                bass.append((start + a, b - a, pitches, v + accent))
        if duet:
            root_bass = 29 + (root - 5) % 12
            emit("L2", start, width, [root_bass], v + 2)
    for stroke, grip in zip(bass, _voice_bass(bass, ceiling, span, bpm, difficulty)):
        start, duration, _, velocity = stroke
        emit("L", start, duration, grip, velocity)
    return sorted(output, key=_order)


def _octaves(notes, selected, direction):
    """Add one octave per selected attack without doubling occupied keys."""
    result = list(notes)
    taken = {n["id"] for n in notes}
    # Each sorted list contains (attack, latest release of all preceding
    # notes including that attack). This also handles overlapping imports.
    blocked = defaultdict(list)
    latest_added = {}
    for note in notes:
        seq = blocked[note["p"]]
        end = note["t"] + note["d"]
        seq.append((note["t"], max(end, seq[-1][1]) if seq else end))
    for _, group in groupby(filter(selected, notes), lambda n: (n["t"], n["hand"])):
        chord = list(group)
        # Add above the lowest note or below the highest to avoid opening
        # an already voiced chord beyond an octave.
        low, high = chord[0]["p"], chord[-1]["p"]
        if high - low >= 12 or len(chord) >= 5:
            continue
        src = chord[0 if direction >= 0 else -1]
        p = low + 12 if direction >= 0 else high - 12
        t, end = src["t"], src["t"] + src["d"]
        seq = blocked[p]
        i = bisect_left(seq, (end,))
        if not 21 <= p <= 108 or latest_added.get(p, 0) > t or (i and seq[i - 1][1] > t):
            continue
        prefix = "oct-" + src["id"][:110]
        new_id = prefix
        k = 0
        while new_id in taken:
            k += 1
            new_id = f"{prefix}-{k}"
        taken.add(new_id)
        latest_added[p] = end
        result.append(dict(src, id=new_id, p=p, v=max(1, src["v"] - 9)))
    return sorted(result, key=_order)


def audit(notes: list[dict], settings: dict) -> list[dict]:
    """Flag physical-key problems and abrupt shifts, including held inner notes.

    'jump' and 'crossing' are prompts to listen and try the passage, not errors.
    'span' is a chromatic interval, not a measured physical hand width.
    """
    span = int(settings.get("span", 12))
    bpm = _clip(float(settings.get("bpm") or 100), 20, 400)
    active = {}
    previous = {}
    issues = []
    for t, group in groupby(sorted(notes, key=_order), lambda n: n["t"]):
        active = {p: n for p, n in active.items() if n["t"] + n["d"] > t + 1e-7}
        attacks = defaultdict(list)

        def warn(h, code, message):
            issues.append({"hand": h, "code": code, "t": t, "message": message})

        for n in group:
            h, p = n["hand"], n["p"]
            if h not in HANDS or not 21 <= p <= 108 or n["d"] <= 0 or t < 0 or not 1 <= n["v"] <= 127:
                warn(h, "invalid", "检查音域、时值、手部与力度。")
                continue
            if p in active:
                warn(h, "overlap", f"MIDI {p} 尚未松键就再次按下。")
            active[p] = n
            attacks[h].append(p)
        held = defaultdict(list)
        for p, n in active.items():
            held[n["hand"]].append(p)
        for h, keys in attacks.items():
            sounding = held[h]
            if sounding:
                width = max(sounding) - min(sounding)
                if len(sounding) > 5:
                    warn(h, "fingers", f"单手同时按下 {len(sounding)} 个琴键。")
                if width > span:
                    warn(h, "span", f"持键跨度 {width} 个半音，超过设定的 {span}。")
            center = (min(keys) + max(keys)) / 2
            if h in previous:
                before, old_center = previous[h]
                steps = abs(center - old_center)
                ms = (t - before) * 60000 / bpm
                if steps >= max(9, span) and ms < steps * 12:
                    warn(h, "jump", f"约 {ms:.0f} 毫秒内移动 {steps:g} 个半音，建议试弹。")
            previous[h] = t, center
        sounding_hands = [h for h in HANDS if held[h]]
        for low, high in zip(sounding_hands, sounding_hands[1:]):
            if (low in attacks or high in attacks) and max(held[low]) > min(held[high]):
                warn(low, "crossing", f"{low} 和 {high} 音区交叠，检查交叉手。")
    return issues


def transform(notes: list[dict], op: dict) -> list[dict]:
    """Return an edit of attacks within [start, end), leaving the input intact.

    transpose: semitones, dynamics: velocity delta, shorten/extend: beat delta,
    octaves: sign controls above/below, thin: drop each nth attack per hand.
    """
    kind = op["kind"]
    hand = op.get("hand", "all")
    if hand != "all" and hand not in HANDS:
        raise ValueError("未知手部")
    if kind not in {"transpose", "dynamics", "extend", "shorten", "octaves", "thin", "erase"}:
        raise ValueError("不支持的编辑操作")
    start, end = float(op.get("start", 0)), float(op.get("end", float("inf")))
    if not 0 <= start < end:
        raise ValueError("请指定有效的起止拍")
    value = float(op.get("value", {"thin": 2, "extend": .25, "shorten": .25}.get(kind, 0)))
    if not isfinite(value):
        raise ValueError("无效的编辑参数")

    def selected(note):
        return start <= note["t"] < end and hand in ("all", note["hand"])

    ordered = sorted((dict(n) for n in notes), key=_order)
    if kind == "octaves":
        return _octaves(ordered, selected, value)
    next_start = {}
    next_by_hand = {}
    if kind == "extend":
        for key, _ in groupby(reversed(ordered), lambda n: (n["t"], n["hand"])):
            t, h = key
            next_start[key] = next_by_hand.get(h, end)
            next_by_hand[h] = t
    counts = Counter()
    prev = None
    result = []
    for n in ordered:
        if selected(n):
            t, h = n["t"], n["hand"]
            if kind == "erase":
                continue
            if kind == "thin":
                if prev != (t, h):
                    counts[h] += 1
                    prev = t, h
                if counts[h] % _clip(round(value), 2, 8) == 0:
                    continue
            elif kind == "transpose":
                n["p"] += round(value)
                if not 21 <= n["p"] <= 108:
                    raise ValueError("移调超出钢琴的 88 键音域")
            elif kind == "dynamics":
                n["v"] = _clip(n["v"] + round(value), 1, 127)
            elif kind in {"shorten", "extend"}:
                delta = max(1, round(abs(value) * 4)) / 4
                if kind == "shorten":
                    n["d"] = max(.25, n["d"] - delta)
                else:
                    room = min(64, min(end, next_start[t, h]) - t)
                    room = int(room * 4) / 4
                    n["d"] += _clip(room - n["d"], 0, delta)
        result.append(n)
    return sorted(result, key=_order)
