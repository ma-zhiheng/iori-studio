"""Song form and transposition-invariant piano texture retrieval.

Input analysis uses quarter-note beats. Reference descriptors summarize
unordered two-beat fragments; they contain no pitches or absolute positions.
"""

from __future__ import annotations

import itertools
from collections import Counter, defaultdict
from dataclasses import dataclass
from math import ceil
from statistics import mean, median

ROLE_NAMES = {
    "intro": "前奏",
    "verse": "主歌",
    "build": "预副歌",
    "chorus": "副歌",
    "bridge": "桥段",
    "outro": "尾声",
}


def _scale(value):
    return max(0, min(100, round(value)))


@dataclass(frozen=True)
class _Bar:
    onsets: frozenset[int]
    contour: tuple[int, ...]
    register: float
    density: int
    energy: int
    breath: float


def _bars(analysis, length):
    """Combine melody phrasing with the source texture, when available."""
    n_bars = ceil(length / 4)
    lines = [[] for _ in range(n_bars)]
    backing = Counter()
    for n in analysis["melody"]:
        i = int(n["t"] // 4)
        if 0 <= i < n_bars:
            lines[i].append(n)
    for track in analysis.get("tracks", ()):
        for n in track.get("notes", ()):
            backing[int(n["t"] // 4)] += n.get("v", 72) / 96
    bars = []
    last_release = 0
    for i, raw in enumerate(lines):
        line = sorted(raw, key=lambda n: n["t"])
        onsets = frozenset(round(n["t"] * 4) % 16 for n in line)
        pitches = [n["p"] for n in line]
        velocities = [n.get("v", 76) for n in line]
        # Compare intervals, so a return in another key can share a motif.
        contour = tuple(max(-8, min(8, b - a)) for a, b in itertools.pairwise(pitches))
        register = mean(pitches) if pitches else 60
        energy = _scale(
            0.65 * (mean(velocities) if line else 20)
            + 0.55 * (register - 62)
            + min(16, backing[i] * 0.6)
        )
        density = _scale(9 * len(onsets) + min(20, backing[i] * 0.8))
        if line:
            last_release = max(last_release, max(n["t"] + n["d"] for n in line))
        breath = min(1.0, max(0.0, (i + 1) * 4 - last_release))
        bars.append(_Bar(onsets, contour, register, density, energy, breath))
    return bars


def _segments(bars):
    """Prefer four/eight-bar phrases, allow irregular lengths at strong breaks."""
    count = len(bars)
    if count <= 5:
        return [(0, count)]
    best = {0: (0.0, None)}
    for end in range(2, count + 1):
        candidates = []
        for size in range(2, min(8, end) + 1):
            start = end - size
            if start not in best:
                continue
            # A conspicuous breath, jump in intensity or change in articulation
            # is often a better cut than an arbitrary multiple of four.
            gain = 0.0
            if start:
                a, b = bars[start - 1], bars[start]
                gain = (
                    0.85 * a.breath
                    + abs(a.energy - b.energy) / 60
                    + abs(a.density - b.density) / 90
                    + min(1.0, abs(a.register - b.register) / 18)
                )
                gain = min(2.4, gain)
            preferred = 4 if count < 24 else 8
            cost = 0.85 + 0.18 * abs(preferred - size) + (0.66 if size % 4 else 0)
            if start and start % 4 == 0:
                cost -= 0.28
            candidates.append((best[start][0] + cost - gain, start))
        best[end] = min(candidates)
    result = []
    while count:
        previous = best[count][1]
        result.append((previous, count))
        count = previous
    return result[::-1]


def _similarity(a, b):
    scores = []
    for x, y in zip(a, b):
        union = x.onsets | y.onsets
        rhythm = len(x.onsets & y.onsets) / len(union) if union else 1
        n = max(len(x.contour), len(y.contour))
        tune = (
            (
                sum(max(0.0, 1 - abs(p - q) / 4) for p, q in zip(x.contour, y.contour))
                / n
            )
            if n
            else 1
        )
        scores.append(0.42 * rhythm + 0.58 * tune)
    full = sum(scores) / max(len(a), len(b))
    # A phrase may return with a new cadence, keeping its distinctive pickup.
    if len(scores) >= 4 and scores[0] > 0.92 and scores[1] > 0.48:
        return 0.60 * full + 0.40 * scores[0]
    return full


def _code(index):
    """Alphabetic motif labels continue after Z for long pieces."""
    label = ""
    while True:
        label = chr(65 + index % 26) + label
        index = index // 26 - 1
        if index < 0:
            return label


def detect_sections(analysis: dict) -> list[dict]:
    """Estimate contiguous sections and repeated phrase families from notes.

    Roles are hypotheses for orchestration. The beat boundaries and unique
    section IDs, rather than the translated role names, identify each edit.
    """
    ending = max((n["t"] + n["d"] for n in analysis["melody"]), default=0.0)
    length = max(float(analysis.get("beats", 0)), ending)
    if length <= 0:
        return []
    if length > 3264:
        raise ValueError("乐曲过长，请分段分析。")
    bars = _bars(analysis, length)
    sections = []
    families = []
    occurrences = Counter()
    for first, last in _segments(bars):
        segment = bars[first:last]
        similarity, index = max(
            (
                (_similarity(candidate, segment), i)
                for i, candidate in enumerate(families)
            ),
            default=(0.0, 0),
        )
        if similarity < 0.72:
            index = len(families)
            families.append(segment)
        motif = _code(index)
        occurrences[motif] += 1
        sections.append(
            {
                "id": motif + str(occurrences[motif]),
                "motif": motif,
                "iteration": occurrences[motif],
                "start": first * 4,
                "end": min(length, last * 4),
                "energy": _scale(mean(b.energy for b in segment)),
                "density": _scale(mean(b.density for b in segment)),
            }
        )

    intensity = [0.65 * s["energy"] + 0.35 * s["density"] for s in sections]
    typical = median(intensity)
    peak = max(intensity)
    for i, section in enumerate(sections):
        value = intensity[i]
        repeated = occurrences[section["motif"]] > 1
        if len(sections) == 1:
            role = "verse"
        elif i == 0 and value + 8 < typical:
            role = "intro"
        elif i == len(sections) - 1 and (value + 8 < peak or bars[-1].density < 15):
            role = "outro"
        elif (
            (value >= peak - 3 and peak - min(intensity) > 5)
            or (value == peak and value - typical > 1)
            or (repeated and value >= typical + 2)
        ):
            role = "chorus"
        elif i > 0 and i + 1 < len(sections) and intensity[i + 1] - value > 9:
            role = "build"
        elif 0 < i < len(sections) - 1 and not repeated and value < typical - 5:
            role = "bridge"
        else:
            role = "verse"
        section.update(role=role, label=ROLE_NAMES[role])
    return sections


def _motion(steps):
    """Coarse direction only. Exact intervals never leave the importer."""
    moving = [delta for delta in steps if delta]
    if not moving:
        return "still"
    turns = sum(a * b < 0 for a, b in itertools.pairwise(moving))
    if turns > 1:
        return "wave"
    if turns:
        return "arch" if moving[0] > 0 else "dip"
    return "up" if moving[0] > 0 else "down"


def extract_motifs(notes) -> list[dict]:
    """Describe up to twelve recurrent textures from parsed MIDI/XML notes.

    Group simultaneous key attacks within the same track/staff, then compare
    chord centres. Weight recurring shapes, not their chronological order.
    """
    groups = defaultdict(lambda: defaultdict(list))
    for n in notes:
        step = max(0, round(4 * n.start))
        groups[n.part, step // 8][step % 8].append(n.pitch)
    counts = Counter()
    for attacks in groups.values():
        if len(attacks) < 2:
            continue
        times = sorted(attacks)
        centres = [(min(attacks[t]) + max(attacks[t])) / 2 for t in times]
        steps = [b - a for a, b in itertools.pairwise(centres)]
        mask = sum(1 << t for t in times)
        blocks = _scale(100 * sum(len(a) >= 2 for a in attacks.values()) / len(times))
        leaps = _scale(100 * sum(abs(i) >= 7 for i in steps) / len(steps))
        counts[mask, _motion(steps), blocks, leaps] += 1
    return [
        {
            "mask": mask,
            "motion": motion,
            "blocks": blocks,
            "leaps": leaps,
            "count": counts[mask, motion, blocks, leaps],
        }
        for mask, motion, blocks, leaps in sorted(
            counts, key=lambda k: (-counts[k], k)
        )[:12]
    ]


def retrieve_motif(
    profiles, *, attacks, motion, blocks, leaps, sync, variant=0, role=None
):
    """Find a close texture for a local musical query, without absolute pitches.

    The query describes one two-beat cell. Each profile is already a short list
    of frequent motifs. Rotation among close matches keeps repeated phrases
    recognizable without repeating one accompaniment verbatim. A paired
    example may describe separate verse and chorus textures.
    """
    candidates = []
    seen = set()
    for profile in profiles[:12]:
        local = (profile.get("role_motifs") or {}).get(role)
        for m in (local or profile.get("motifs", ()))[:12]:
            mask = int(m["mask"])
            key = (mask, m["motion"], m["blocks"], m["leaps"])
            if not 1 <= mask <= 255 or key in seen:
                continue
            seen.add(key)
            offbeat = 100 * (mask & 0b11101110).bit_count() / mask.bit_count()
            cost = (
                1.35 * abs(attacks - mask.bit_count())
                + 0.018 * abs(blocks - m["blocks"])
                + 0.012 * abs(leaps - m["leaps"])
                + 0.012 * abs(sync - offbeat)
                + (0 if motion == m["motion"] else 0.7)
                - 0.04 * min(int(m["count"]), 6)
            )
            candidates.append((cost, m))
    if not candidates:
        return None
    candidates.sort(key=lambda pair: pair[0])
    shortlist = [m for cost, m in candidates[:3] if cost < candidates[0][0] + 0.65]
    return shortlist[variant % len(shortlist)]
