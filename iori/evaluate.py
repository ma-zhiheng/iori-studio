"""Reproducible, local symbolic arrangement ablations. Run python -m iori.evaluate."""

import argparse
import json
from collections import Counter
from itertools import combinations
from statistics import mean
from types import SimpleNamespace

from .arrange import arrange, audit
from .phrases import extract_motifs

STYLES = ("lyrical", "classical", "anime", "jazz", "minimal")
MODES = ("solo", "duet")
SETTINGS = {
    "difficulty": "hard",
    "span": 12,
    "density": 66,
    "energy": 62,
    "fidelity": 100,
    "reference_strength": 100,
    "independence": 45,
    "pedal": True,
}
# Independent test inputs. Time values within a bar are in sixteenth notes.
# Each row specifies tempo, tonic, onset offsets and a cyclic pitch contour.
SOURCES = {
    "cantabile": (76, 60, (0, 6, 8, 12), (4, 7, 9, 7, 2, 4, 0)),
    "offbeats": (104, 62, (0, 3, 6, 10, 14), (7, 5, 4, 9, 11, 12)),
    "runs": (128, 65, (0, 2, 4, 5, 6, 8, 10, 12, 14), (0, 2, 4, 5, 7, 9, 11, 9)),
    "leaps": (152, 67, (0, 1, 4, 7, 8, 10, 12), (0, 14, 11, 7, 12, 9, 4, 5)),
}
# The scoring target is defined *before* retrieval, independently of its output.
# Offsets within a two-beat cell. Every role lasts four bars.
TARGETS = {"verse": (0, 2, 6), "chorus": (0, 2, 4, 6), "outro": (0, 4)}
CELLS = 8
HARD = ("invalid", "overlap", "span", "fingers")


def fixture(name):
    bpm, tonic, offsets, contour = SOURCES[name]
    melody, chords, sections = [], [], []
    for i, role in enumerate(TARGETS):
        start = 2 * CELLS * i
        sections.append(
            {
                "id": "ABC"[i] + "1",
                "role": role,
                "start": start,
                "end": start + 2 * CELLS,
            }
        )
        for bar, degree in enumerate((0, 9, 5, 7) if i < 2 else (5, 2, 7, 0)):
            t = start + 4 * bar
            chords.append(
                {"t": t, "root": (tonic + degree) % 12, "minor": degree in (2, 9)}
            )
            for a, b in zip(offsets, (*offsets[1:], 16), strict=True):
                p = tonic + contour[len(melody) % len(contour)]
                melody.append(
                    {"t": t + a / 4, "d": (b - a) / 4, "p": p, "v": (70, 92, 64)[i]}
                )
    return {
        "bpm": bpm,
        "beats": sections[-1]["end"],
        "melody": melody,
        "chords": chords,
        "sections": sections,
    }


def treatments():
    """Turn synthetic dyads into the same descriptors used for score imports."""
    notes, local = [], {}
    for i, (role, offsets) in enumerate(TARGETS.items()):
        part = [
            SimpleNamespace(
                start=(i * CELLS + cell) * 2 + step / 4,
                pitch=45 + 2 * j + interval,
                part=0,
            )
            for cell in range(CELLS)
            for j, step in enumerate(offsets)
            for interval in (0, 7)
        ]
        notes.extend(part)
        local[role] = extract_motifs(part)
    summary = {
        "density": len(notes) / (2 * CELLS * len(TARGETS)),
        "span": 7,
        "velocity": 80,
        "arpeggio": 0,
    }
    static = dict(summary, motifs=extract_motifs(notes))
    roles = list(local)
    rotated = {key: local[roles[(i + 1) % len(roles)]] for i, key in enumerate(roles)}
    return {
        "none": [],
        "summary": [summary],
        "static": [static],
        "role": [dict(static, role_motifs=local)],
        "rotated": [dict(static, role_motifs=rotated)],
    }


def lead_hits(notes, melody):
    """Count an onset once, even if the correct pitch doubles in other hands."""
    top = {}
    for n in notes:
        if n["hand"] == "R":
            t = n["t"]
            top[t] = max(n["p"], top.get(t, 0))
    return sum(n["t"] in top and top[n["t"]] % 12 == n["p"] % 12 for n in melody)


def cells(notes, mode):
    """Encode rhythm for the hand receiving retrieved motifs, ignoring voicing."""
    hand = "L" if mode == "solo" else "R2"
    masks = [0] * (CELLS * len(TARGETS))
    for n in notes:
        if n["hand"] == hand:
            i, slot = divmod(round(4 * n["t"]), 8)
            masks[i] |= 1 << slot
    return masks


def _transfer(values):
    return {
        "cells": len(values),
        "jaccard": round(mean(values), 6),
        "exact": values.count(1),
        "by_role": {
            role: round(
                mean(v for j, v in enumerate(values) if j // CELLS % len(TARGETS) == i),
                6,
            )
            for i, role in enumerate(TARGETS)
        },
    }


def evaluate():
    """Compare matched settings, retaining denominators and the raw checks."""
    conditions = treatments()
    expected = [
        sum(1 << j for j in offsets)
        for offsets in TARGETS.values()
        for _ in range(CELLS)
    ]
    scores = {key: [] for key in conditions}
    safety = {mode: Counter() for mode in MODES}
    variation = Counter()
    for name in SOURCES:
        source = fixture(name)
        for mode in MODES:
            hands = {"L", "R"} if mode == "solo" else {"L", "R", "L2", "R2"}
            base = {}
            for style in STYLES:
                settings = dict(SETTINGS, mode=mode, style=style, bpm=source["bpm"])
                for key, refs in conditions.items():
                    take = arrange(source, settings, refs)
                    masks = cells(take, mode)
                    if key == "none":
                        base[style] = masks
                    scores[key].extend(
                        (a & b).bit_count() / (a | b).bit_count()
                        for a, b in zip(masks, expected, strict=True)
                    )
                    tally = safety[mode]
                    tally["takes"] += 1
                    tally["notes"] += len(take)
                    tally["hits"] += lead_hits(take, source["melody"])
                    tally["onsets"] += len(source["melody"])
                    tally["full_cast"] += {n["hand"] for n in take} == hands
                    tally.update(w["code"] for w in audit(take, settings))
            for a, b in combinations(base.values(), 2):
                variation["comparisons"] += len(a)
                variation["different"] += sum(x != y for x, y in zip(a, b, strict=True))

    for tally in safety.values():
        tally["violations"] = sum(tally[key] for key in HARD)
        for key in (*HARD, "jump", "crossing"):
            tally.setdefault(key, 0)
    return {
        "settings": SETTINGS,
        "sources": list(SOURCES),
        "styles": list(STYLES),
        "modes": safety,
        "takes": sum(t["takes"] for t in safety.values()),
        "style_variation": variation,
        "transfer": {key: _transfer(values) for key, values in scores.items()},
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--json", action="store_true", help="Print a machine-readable report."
    )
    args = parser.parse_args(argv)
    result = evaluate()
    if args.json:
        print(json.dumps(result, indent=2))
        return
    print(f"Symbolic benchmark | {result['takes']} arrangements")
    for key, row in result["transfer"].items():
        print(
            f"{key:8s}  onset Jaccard {row['jaccard']:.4f}  exact {row['exact']}/{row['cells']}"
        )
    var = result["style_variation"]
    print(f"Style pairs | differing cells {var['different']}/{var['comparisons']}")
    for mode, row in result["modes"].items():
        print(
            f"{mode:8s}  lead {row['hits']}/{row['onsets']}  violations {row['violations']}"
            f"  jumps {row['jump']}  crossings {row['crossing']}"
        )


if __name__ == "__main__":
    main()
