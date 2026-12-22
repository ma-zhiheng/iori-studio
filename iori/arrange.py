"""Piano voicing, reach diagnostics and bounded, non-mutating edit operations.

Public times are in quarter-note beats. The arranger works in integer sixteenth
notes internally. Sustain CC events are never interpreted as physical holds.
"""

from __future__ import annotations

from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import groupby, pairwise
from math import ceil, isfinite, pi, sin
from statistics import mean

from .phrases import detect_sections, retrieve_motif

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
        _clip(round(4 * c["t"]), 0, ticks - 1): (
            int(c["root"]) % 12,
            3 if c.get("minor") else 4,
        )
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
    rolling = {
        "minimal": 0.14,
        "lyrical": 0.8,
        "classical": 0.9,
        "anime": 0.52,
        "jazz": 0.16,
    }.get(settings.get("style"), 0.6)
    blend = _clip(float(settings.get("reference_strength", 50)) / 100, 0, 1)
    if references and blend > 0:

        def average(key, default, lo, hi):
            return mean(_clip(float(r.get(key, default)), lo, hi) for r in references)

        density += 0.72 * blend * (100 / 6 * average("density", 3, 0, 6) - density)
        ref_energy = (average("velocity", 76, 46, 106) - 46) * 100 / 60
        energy += 0.6 * blend * (ref_energy - energy)
        rolling += 0.90 * blend * (average("arpeggio", 0.5, 0, 1) - rolling)
        preferred = max(5, round(span + blend * (average("span", span, 0, 16) - span)))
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


@dataclass(frozen=True)
class _PairBias:
    density: float = 0
    octave: float = 0
    answer: float = 0
    motion: float = 0
    examples: int = 0


def _pair_bias(references, role, strength):
    """Bound each learned control before mixing examples, including snapshots."""
    weight = _clip(strength, 0, 100) / 100
    if not references or not weight:
        return _PairBias()
    examples = []
    for profile in references[:12]:
        pair = profile.get("pair")
        if not isinstance(pair, dict):
            continue
        overall, roles = pair.get("overall"), pair.get("roles")
        local = roles.get(role) if isinstance(roles, dict) else None
        values = dict(overall) if isinstance(overall, dict) else {}
        if isinstance(local, dict):
            values.update(local)
        if values:
            examples.append(values)
    if not examples:
        return _PairBias()

    def offset(name, lo, hi, neutral):
        bounded = []
        for example in examples:
            value = example.get(name, neutral)
            if type(value) not in (int, float) or (
                isinstance(value, float) and not isfinite(value)
            ):
                value = neutral
            bounded.append(_clip(value, lo, hi))
        return (mean(bounded) - neutral) * weight

    return _PairBias(
        density=3 * offset("density_change", -4, 4, 0),
        octave=24 * offset("octave_doubling", 0, 1, 0.25),
        answer=20 * offset("phrase_fill", 0, 1, 0.5),
        motion=3 * offset("bass_motion", 0, 12, 6),
        examples=len(examples),
    )


@dataclass(frozen=True)
class _Section:
    sid: str
    role: str
    start: int
    end: int
    motif: int
    iteration: int
    style: str
    energy: float
    density: float
    rolling: float
    octave: int
    sparse: bool
    bias: _PairBias

    def shape(self, pos):
        """A phrase envelope and a shorter swell between breaths."""
        x = (pos - self.start) / (self.end - self.start)
        local = (pos - self.start) % 32 / 32
        pulse = 4 * sin(pi * local) - 2
        curve = {
            "intro": -8 + 12 * x,
            "verse": 9 * sin(pi * x) - 5,
            "build": 21 * x - 10,
            "chorus": 5 + 5 * sin(pi * x) - 12 * x**5,
            "bridge": -5 * sin(2 * pi * x) - 2,
            "outro": 3 - 15 * x**2,
        }[self.role]
        return pulse + curve + 2 * min(2, self.iteration - 1)


def _sections(analysis, settings, references, ticks):
    """Resolve partial per-section overrides without mutating any saved plan."""
    plans = {patch["id"]: patch for patch in settings.get("section_plan", [])}
    regions = analysis.get("sections") or detect_sections(analysis)
    result = []
    for section in regions:
        sid = section["id"]
        patch = {k: v for k, v in plans.get(sid, {}).items() if v is not None}
        style = patch.get("style", settings.get("style", "lyrical"))
        if style not in _CELLS:
            raise ValueError("未知编配风格")
        density, energy, _, rolling = _profile(
            {**settings, **patch, "style": style}, references
        )
        start, end = round(section["start"] * 4), round(section["end"] * 4)
        if start != (result[-1].end if result else 0) or start >= end:
            raise ValueError("乐段之间存在空隙或重叠。")
        family = section.get("motif") or sid.rstrip("0123456789")
        role = section.get("role", "verse")
        bias = _pair_bias(references, role, settings.get("reference_strength", 50))
        result.append(
            _Section(
                sid,
                role
                if role in {"intro", "verse", "build", "chorus", "bridge", "outro"}
                else "verse",
                start,
                end,
                sum(ord(c) - 65 for c in family),
                section.get("iteration", 1),
                style,
                energy,
                _clip(density + bias.density, 0, 100),
                rolling,
                _clip(int(patch.get("octave", 0)), -1, 1),
                bool(patch.get("sparse")),
                bias,
            )
        )
    if not result or result[-1].end != ticks:
        raise ValueError("乐段应覆盖旋律的完整长度。")
    return result


def _singing_register(line, bounds, octave, fidelity, bpm):
    """Correct implausible register excursions while keeping onset and pitch class.

    A one-note pitch estimate an octave too high forces travel in both
    directions. A sustained register change should usually be preserved.
    The per-note shift cost distinguishes those cases.
    """
    low, high = bounds
    if octave or fidelity >= 100:
        return [
            (t, d, p + 12 * octave if low <= p + 12 * octave <= high else p, v)
            for t, d, p, v in line
        ]
    path = []
    for i, (pos, _, pitch, _) in enumerate(line):
        costs = {}
        for target in (pitch - 12, pitch, pitch + 12):
            if not low <= target <= high:
                continue
            fee = 0 if pitch == target else 1.6 + fidelity * 0.075
            if not path:
                costs[target] = (fee, None)
                continue
            before = line[i - 1]
            ms = (pos - before[0]) * 15000 / bpm
            limit = max(7, ms / 16)
            options = []
            for prior, (cost, _) in path[-1].items():
                # Penalize changing octave lane without an audible need.
                switched = pitch - target != before[2] - prior
                excess = max(0, abs(target - prior) - limit)
                options.append((cost + 0.42 * excess**2 + switched * 1.2, prior))
            best, parent = min(options)
            costs[target] = (fee + best, parent)
        path.append(costs)
    pitch = min(path[-1], key=lambda p: path[-1][p][0])
    result = []
    for (pos, duration, _, velocity), layer in zip(reversed(line), reversed(path)):
        result.append((pos, duration, pitch, velocity))
        pitch = layer[pitch][1]
    return result[::-1]


def _shape_melody(lead, harmony, regions, duet, fidelity, bpm):
    """Honor the written top at high fidelity. Lower settings allow short fills."""
    bounds = (65, 101) if duet else (52, 96)
    adjusted = []
    for section, group in groupby(lead, lambda n: regions[n[0]]):
        adjusted.extend(
            _singing_register(list(group), bounds, section.octave, fidelity, bpm)
        )
    if fidelity >= 75 or bpm > 155:
        return adjusted

    result = []
    # Keep the original onsets. Let long held notes lead into the next pitch
    # through an unaccented, shorter chord tone instead of ornamenting rests.
    for i, (pos, length, p, v) in enumerate(adjusted):
        region = regions[pos]
        if (
            i + 1 < len(adjusted)
            and not region.sparse
            and length >= 4
            and (pos - region.start) % (4 if fidelity < 35 else 8) == 0
        ):
            target, _, after, _ = adjusted[i + 1]
            if (
                target == pos + length
                and target < region.end
                and 3 <= abs(p - after) <= 12
            ):
                duration = 2 if length >= 6 or bpm > 105 else 1
                chord = harmony[target - duration]
                tones = _window(chord, min(p, after) + 1, max(p, after) - 1)
                if tones:
                    step = min(tones, key=lambda q: abs(q - after))
                    result.append((pos, length - duration, p, v))
                    result.append((target - duration, duration, step, max(1, v - 14)))
                    continue
        result.append((pos, length, p, v))
    return result


def _choose_cell(style, strength, rolling, bar, second, last):
    if last:
        return "F-------"
    tier = sum(strength >= boundary for boundary in (24, 48, 78))
    if tier >= 2 and style != "minimal":
        if second and bar % 4 == 3:  # let the singer breathe
            return "F---A---"
        if style == "anime" and rolling > 0.66:
            return "B-V-U-X-"
        if style in {"classical", "lyrical"} and rolling < 0.5:
            return "B---C---"
        if second and bar % 2:
            return {
                "classical": "T-V-B-V-",
                "lyrical": "U-X-V-T-",
                "anime": "B-A--A-V",
                "jazz": "B-J---J-",
            }[style]
    return _CELLS[style][tier]


_RESPONSES = {
    "lyrical": ("B-V-U-X-", "B-T-V-U-", "U-V-T-V-", "B--U-X--"),
    "classical": ("B-V-T-V-", "T-V-B-V-", "B-T-V-U-", "B-V-U-V-"),
    "anime": ("F--A--V-", "B-A--A-V", "O-V-C-V-", "B-V--X-V"),
    "jazz": ("B--J--V-", "B-J---J-", "T--J-V--", "B--J---V"),
    "minimal": ("B---V---", "B-------", "B---T---", "F-------"),
}


def _articulate(
    region,
    start,
    strength,
    independence,
    reference_strength,
    references,
    attacks,
    accents,
    final,
    difficulty,
):
    """Build a two-beat response to vocal timing and optional reference motifs."""
    step = (start - region.start) // 8
    bar, second = divmod(step, 2)
    if region.sparse or final:
        return "B-------" if region.sparse else "F-------", False
    cell = _choose_cell(region.style, strength, region.rolling, bar, second, False)
    if step >= 1 and start + 8 == region.end and region.role != "build":
        return ("F---A---" if strength > 46 else "B-------"), False
    if strength < 24:
        return cell, False

    # A theme returns with a different answer while keeping its first stroke.
    variant = (region.motif + bar + region.iteration - 1) % 4
    if strength >= 48:
        if region.style == "anime" and region.role == "build" and strength > 70:
            cell = "O-O-O-O-"
        elif second and (region.iteration > 1 or bar % 2 == 0):
            cell = _RESPONSES[region.style][variant]

    # Derive a contour from the local melody, reversing the gesture only
    # when the player requests a relatively independent countermelody.
    motion = "arch"
    if len(attacks) >= 2:
        rises = attacks[-1][1] > attacks[0][1]
        motion = "up" if rises != (independence > 65) else "down"
    hit_count = len(cell.replace("-", ""))
    motif = None
    if references and (step * 37 + region.motif * 7) % 100 < reference_strength:
        motif = retrieve_motif(
            references,
            role=region.role,
            attacks=hit_count,
            motion=motion,
            blocks=100 * (1 - region.rolling),
            leaps=_clip(strength * 0.45 + region.bias.motion, 0, 100),
            sync=independence,
            variant=variant,
        )
    hits = [i for i, symbol in enumerate(cell) if symbol != "-"]
    if motif:
        motion = motif["motion"]
        # Respect the requested complexity even for dense reference files.
        subdiv = 1 if strength >= 78 else 2
        selected = [0] + [
            i
            for i in range(1, 8)
            if (1 << i) & motif["mask"]
            and (subdiv == 1 or i % 2 == 0 or region.style in ("anime", "jazz"))
        ]
        limit = min(8, hit_count + (reference_strength >= 70))
        hits = selected[:limit] if len(selected) >= 2 else hits

    anchors = {i for i, _ in attacks}
    if independence < 32 and anchors:
        hits = sorted({0, *anchors})[: max(1, len(hits))]
    elif independence >= 65 or (accents and not motif):
        # Candidate attack slots are ranked by percussion support and space left
        # by the melody. The downbeat always remains a harmonic reference.
        pool = [2, 4, 6] if difficulty == "easy" else list(range(1, 8))

        def priority(i):
            value = 3 * (i in hits) + 2 * (i % 2 == 0)
            value += 6 if i in accents else 0
            value -= 5 if i in anchors and independence >= 65 else 0
            return -value, i

        hits = sorted([0, *sorted(pool, key=priority)[: len(hits) - 1]])

    if not motif and 32 <= independence < 65 and not accents:
        return cell, False
    # No reference pitch is ever available here. Rebuild the lower contour
    # entirely from the destination chord's root, third, fifth and octave.
    gestures = {
        "up": "BTVUX",
        "down": "XUVTB",
        "arch": "BVXUT",
        "dip": "UVBTU",
        "wave": "BVTUV",
        "still": "BV",
    }
    gesture = gestures[motion]
    symbols = ["-"] * 8
    for j, i in enumerate(hits):
        if not j:
            symbol = cell[0] if cell[0] != "-" else "B"
        else:
            idx = round(j * (len(gesture) - 1) / max(1, len(hits) - 1))
            symbol = gesture[idx]
            if motif and motif["blocks"] >= 45 and difficulty != "easy":
                symbol = "J" if region.style == "jazz" else "A" if i % 4 else "C"
            elif not motif and region.style == "jazz" and i % 4:
                symbol = "J"
        symbols[i] = symbol
    return "".join(symbols), bool(motif)


def _voicing(symbol, root, third, strength, roll):
    # Octave-equivalent bass root in C2..B2, with inversions in the upper part.
    intervals = {
        "B": (0,),
        "T": (third,),
        "V": (7,),
        "U": (12,),
        "X": (12 + third,),
        "F": (0, 7) if strength >= 30 else (0,),
        "O": (0, 12),
        "C": (third, 7, 12),
        "A": (7, 12),
        "J": (third, 10),
    }[symbol]
    if roll > 0.63 and symbol == "A":
        intervals = (12,)
    return [36 + root + step for step in intervals]


def _window(chord, lo, hi):
    """Close-position inversion within a fixed keyboard lane."""
    root, third = chord
    pcs = {root, (root + third) % 12, (root + 7) % 12}
    return [p for p in range(lo, hi + 1) if p % 12 in pcs]


def _duet_bass(root, third, region, width, strength, second):
    """Independent walking or sustained Secondo bass below the response line."""
    bass = 29 + (root - 5) % 12
    if width < 6 or region.sparse or region.style == "minimal" or strength < 48:
        return [(0, width, bass)]
    if region.style == "jazz":
        reply, at = root + (7 if second else third), 4
    elif region.style == "anime" and (second or region.role == "chorus"):
        reply, at = root + 7, 4 if strength > 70 else 5
    elif region.style == "classical" and second:
        reply, at = root + third, 4
    elif region.style == "lyrical" and second and region.iteration > 1:
        reply, at = root + 7, 4
    else:
        return [(0, width, bass)]
    return [(0, at, bass), (at, width - at, 29 + (reply - 5) % 12)]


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
        cap = min(66, min(ceiling[pos : pos + length]))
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

                options = []
                for j, (before, prev_grip, prev_center, _) in enumerate(previous):
                    leap = abs(prev_center - center)
                    repeat = prev_grip == grip and strokes[i - 1][2] != pitches
                    travel = 0.22 * max(0, leap - limit) ** 2
                    options.append((before + travel + (3 if repeat else 0), j))
                previous_cost, parent = min(options)
                penalty += previous_cost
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


def arrange(
    analysis: dict,
    settings: dict,
    references: list[dict] | None = None,
    *,
    trace: list[str] | None = None,
) -> list[dict]:
    """Generate editable notes on a 16th-note grid, with no pedal holds.

    Melody is voiced first. Each lower hand respects all upper keys sounding
    during its *whole* stroke, not just the keys pressed at its onset.
    """
    duet = settings.get("mode") == "duet"
    difficulty = settings.get("difficulty", "medium")
    independence = _clip(int(settings.get("independence", 45)), 0, 100)
    fidelity = _clip(int(settings.get("fidelity", 88)), 0, 100)
    reference_strength = _clip(int(settings.get("reference_strength", 50)), 0, 100)
    bpm = settings.get("bpm") or analysis.get("bpm") or 100
    lead = _lead(analysis["melody"], duet)
    # Overlapping source releases may outlast the monophonic reduction. Keep
    # the original endpoint in sync with form detection and source playback.
    ticks = max(
        round(analysis.get("beats", 0) * 4),
        lead[-1][0] + lead[-1][1],
        max(round((n["t"] + n["d"]) * 4) for n in analysis["melody"]),
    )
    if ticks > 4 * 3200:
        raise ValueError("请分段改编超过 3200 拍的曲目。")
    harmony = _harmony(analysis.get("chords", []), ticks, lead[0][2])
    _, _, span, _ = _profile(settings, references)
    sections = _sections(analysis, settings, references, ticks)
    regions = [s for s in sections for _ in range(s.end - s.start)]
    lead = _shape_melody(lead, harmony, regions, duet, fidelity, bpm)
    if difficulty == "easy":
        span = min(span, 7)
    # The top register is reserved for melody and its supporting harmony.
    ceiling = [108] * ticks
    output = []

    def emit(hand, pos, length, pitches, velocity):
        limit = min(ceiling[pos : pos + length])
        grip = []
        for pitch in pitches:
            if not 21 <= pitch <= limit or pitch in grip:
                continue
            if grip and max(abs(pitch - p) for p in grip) > span:
                continue
            grip.append(pitch)
        for i, pitch in enumerate(grip):
            output.append(
                {
                    "id": f"{hand}-{pos}-{pitch}",
                    "t": pos / 4,
                    "d": length / 4,
                    "p": pitch,
                    "hand": hand,
                    "v": _clip(round(velocity - (0 if i == 0 else 10)), 1, 127),
                }
            )
        if grip:
            ceiling[pos : pos + length] = [min(grip) - 2] * length

    pulse = set()
    for track in analysis.get("tracks", ()):
        if track.get("percussion") or track.get("id") == "bass":
            pulse.update(round(n["t"] * 4) for n in track["notes"] if n["v"] >= 82)
    melody_keys = {pos: p for pos, _, p, _ in lead}
    level = {"easy": -22, "medium": 0, "hard": 18}[difficulty]
    level -= max(0, bpm - 130) * 0.24
    for pos, length, pitch, v in lead:
        region = regions[pos]
        shape = region.shape(pos)
        grip = [pitch]
        root, third = harmony[pos]
        if (
            not duet
            and difficulty != "easy"
            and region.style != "minimal"
            and not region.sparse
            and pos % 4 == 0
        ):
            power = region.density + level + shape
            double = region.style == "anime" or region.bias.octave >= 10
            if (
                power + region.bias.octave >= 74
                and double
                and pitch >= 66
                and span >= 12
            ):
                grip.append(pitch - 12)
            elif power >= 50 and (pos % 8 == 0 or length >= 4):
                inner = _window((root, third), max(52, pitch - min(7, span)), pitch - 3)
                if inner:
                    grip.append(inner[-1])
        emit("R", pos, length, grip, 26 + v * 0.54 + region.energy * 0.27 + shape)

    bass = defaultdict(list)
    matches = Counter()
    accompaniment = Counter()
    starts = [
        t
        for t in range(ticks)
        if t % 8 == 0 or t == regions[t].start or harmony[t] != harmony[t - 1]
    ]
    for start, end in zip(starts, starts[1:] + [ticks]):
        region = regions[start]
        bar = (start - region.start) // 16
        second = start % 16 >= 8
        shape = region.shape(start)
        strength = region.density + level + shape
        attacks = [
            (t - start, melody_keys[t]) for t in range(start, end) if t in melody_keys
        ]
        if len(attacks) <= 1:
            strength += region.bias.answer
        if region.sparse:
            strength = min(strength, 20)
        if difficulty == "easy":
            strength = min(strength, 47)
        if difficulty != "hard" or bpm > 125:
            strength = min(strength, 77)
        last = end == ticks and ticks > 8
        accents = {t - start for t in range(start, end) if t in pulse}
        cell, used = _articulate(
            region,
            start,
            strength,
            independence,
            reference_strength,
            references,
            attacks,
            accents,
            last,
            difficulty,
        )
        if used:
            matches[region.sid] += 1
        width = end - start
        root, third = harmony[start]
        v = (
            46
            + 0.31 * region.energy
            + shape
            - (4 if second else 0)
            - (9 if region.sparse else 0)
        )
        if duet:
            # Primo left: a delayed answer to the melody. Secondo left anchors
            # the root while its right hand plays a moving inner voice.
            upper = _window(harmony[start], 55, 63)
            lower = _window(harmony[start], 43, 53)
            delay = (
                0
                if last or width <= 2
                else (2 if region.style in {"anime", "jazz"} else width // 2)
            )
            if independence < 32 and attacks:
                delay = attacks[0][0]
            elif independence >= 65 and width > 2:
                delay = next(
                    (i for i in range(2, width, 2) if start + i not in melody_keys),
                    delay,
                )
            answer = upper[-2:] if strength > 47 else upper[-1:]
            if not (region.sparse and second and not last):
                emit("L", start + delay, width - delay, answer, v - 5)
        hits = [i for i, symbol in enumerate(cell[:width]) if symbol != "-"]
        accompaniment[region.sid] += len(hits)
        for index, (a, b) in enumerate(zip(hits, hits[1:] + [width])):
            symbol = cell[a]
            accent = (5 if a == 0 else 0 if a == 4 else -4) + (4 if a in accents else 0)
            if duet:
                # Carry a retrieved gesture through the shared middle register.
                lane = {"B": 0, "T": 1, "V": 2, "U": 3, "X": 4}.get(symbol, index)
                idx = min(len(lower) - 1, round(lane * (len(lower) - 1) / 4))
                if second and (bar + region.iteration) % 2 == 0:
                    idx = len(lower) - 1 - idx
                pitches = lower[:2] if symbol in "JACF" else [lower[idx]]
                emit("R2", start + a, b - a, pitches, v + accent - 7)
            else:
                pitches = _voicing(symbol, root, third, strength, region.rolling)
                bass[region.sid].append((start + a, b - a, pitches, v + accent))
        if duet:
            for a, length, pitch in _duet_bass(
                root, third, region, width, strength, second
            ):
                emit("L2", start + a, length, [pitch], v + (2 if not a else -4))
    for region in sections:
        # Solve each section independently, keeping local edits local.
        strokes = bass[region.sid]
        grips = _voice_bass(strokes, ceiling, span, bpm, difficulty)
        for i, ((start, duration, _, velocity), grip) in enumerate(zip(strokes, grips)):
            if i + 1 < len(grips) and settings.get("pedal", True) and duration >= 4:
                travel = abs(mean(grips[i + 1]) - mean(grip))
                if travel >= 10 and duration * 15000 / bpm <= 530:
                    duration -= 1  # free a sixteenth to move while the damper sustains
            emit("L", start, duration, grip, velocity)
        if trace is not None:
            style = {
                "lyrical": "抒情",
                "classical": "古典",
                "anime": "动漫",
                "minimal": "极简",
                "jazz": "爵士",
            }[region.style]
            part = "第二演奏者右手" if duet else "左手"
            details = [style, f"{part} {accompaniment[region.sid]} 组起音"]
            if region.sparse:
                details.append("伴奏留白")
            if region.octave:
                details.append(f"旋律 {region.octave:+d} 八度")
            if matches[region.sid]:
                details.append(f"匹配参考音型 {matches[region.sid]} 次")
            if region.bias.examples:
                details.append(f"参考 {region.bias.examples} 组原曲与改编对照")
            trace.append(f"{region.sid} · " + "，".join(details))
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
        if (
            not 21 <= p <= 108
            or latest_added.get(p, 0) > t
            or (i and seq[i - 1][1] > t)
        ):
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

        def warn(h, code, message, when=t, **detail):
            issues.append({"hand": h, "code": code, "t": when, "message": message, **detail})

        for n in group:
            h, p = n["hand"], n["p"]
            if (
                h not in HANDS
                or not 21 <= p <= 108
                or n["d"] <= 0
                or t < 0
                or not 1 <= n["v"] <= 127
            ):
                warn(h, "invalid", "检查音域、时值、手部与力度。")
                continue
            if p in active:
                warn(h, "overlap", f"MIDI {p} 尚未松键就再次按下。", pitch=p)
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
                    warn(h, "fingers", f"单手同时按下 {len(sounding)} 个琴键。", count=len(sounding))
                if width > span:
                    warn(h, "span", f"持键跨度 {width} 个半音，超过设定的 {span}。", width=width)
            center = (min(keys) + max(keys)) / 2
            if h in previous:
                before, old_center = previous[h]
                steps = abs(center - old_center)
                ms = (t - before) * 60000 / bpm
                if steps >= max(9, span) and ms < steps * 12:
                    warn(
                        h,
                        "jump",
                        f"约 {ms:.0f} 毫秒内移动 {steps:g} 个半音，建议试弹。",
                    )
            previous[h] = t, center
        sounding_hands = [h for h in HANDS if held[h]]
        for low, high in pairwise(sounding_hands):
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
    if kind not in {
        "transpose",
        "dynamics",
        "extend",
        "shorten",
        "octaves",
        "thin",
        "erase",
    }:
        raise ValueError("不支持的编辑操作")
    start, end = float(op.get("start", 0)), float(op.get("end", float("inf")))
    if not 0 <= start < end:
        raise ValueError("请指定有效的起止拍")
    value = float(
        op.get("value", {"thin": 2, "extend": 0.25, "shorten": 0.25}.get(kind, 0))
    )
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
                    n["d"] = max(0.25, n["d"] - delta)
                else:
                    room = min(64, min(end, next_start[t, h]) - t)
                    room = int(room * 4) / 4
                    n["d"] += _clip(room - n["d"], 0, delta)
        result.append(n)
    return sorted(result, key=_order)
