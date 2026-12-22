"""Procedural hand poses shared by Blender and headless tests.

Units are centimetres. A pianist faces +Y. A0 is on the viewer's left.
This is a motion planner for visualization, not a pedagogical fingering.
"""

import math
from bisect import bisect_right
from collections import defaultdict
from itertools import combinations

KEY = 2.35
DARK = (1, 3, 6, 8, 10)
HINGE = 15.8
THROW = 0.065  # radians, giving ~10 mm of travel at the key lip
REST = (-5.85, -2.30, -0.06, 2.10, 4.2)
REACH = (2.0, 4.1, 4.7, 4.02, 2.84)


def _centers():
    white = -26
    for p in range(21, 109):
        if p % 12 in DARK:
            yield (
                p,
                KEY
                * (white + {1: -0.055, 3: 0.055, 6: -0.075, 10: 0.075}.get(p % 12, 0)),
            )
        else:
            yield p, KEY * (white + 0.5)
            white += 1


X = dict(_centers())


def _ease(x):
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


def _blend(a, b, u):
    return tuple(x + (y - x) * u for x, y in zip(a, b))


def travel(onset, end, t):
    """A key bottoms at note-on and springs up at release."""
    return _ease((t - onset + 0.055) / 0.055) * (1 - _ease((t - end) / 0.065))


def restrikes(events):
    """Reserve up to 120 ms for the spring return and next downstroke.

    A notation tie or a legato grid can leave adjacent note-off/note-on
    times identical. This only changes the geometry, never MIDI/audio.
    """
    upcoming = {}
    physical = []
    for on, off, pitch, velocity, hand in reversed(events):
        nxt = upcoming.get(pitch, math.inf)
        if nxt > on:
            off = max(on + 0.4 * (min(off, nxt) - on), min(off, nxt - 0.12))
            upcoming[pitch] = on
            physical.append((on, off, pitch, velocity, hand))
    return physical[::-1]


def depression(strikes):
    """Normalized, continuous key motion even on very close repeats."""
    points = {}
    for i, (on, off, _) in enumerate(strikes):
        prev = strikes[i - 1][1] if i else -math.inf
        nxt = strikes[i + 1][0] if i + 1 < len(strikes) else math.inf
        down = min(0.055, 0.45 * (on - prev))
        up = min(0.065, 0.55 * (nxt - off))
        points.update({on - down: 0.0, on: 1.0, off: 1.0, off + up: 0.0})
    return sorted(points.items())


def _choices(chord, sign):
    pitches = sorted(chord, reverse=sign < 0)[:5]
    for digits in combinations(range(5), len(pitches)):
        assignment = dict(zip(pitches, digits))
        centers = [X[p] - sign * REST[f] for p, f in assignment.items()]
        wrist = sum(centers) / len(centers)
        stretch = sum((c - wrist) ** 2 for c in centers)
        # Keep thumb and pinkie on white keys where the reach permits.
        cost = stretch * 0.052 + sum(
            (0.32 if p % 12 in DARK else 0.12)
            for p, f in assignment.items()
            if f in (0, 4)
        )
        yield wrist, cost, assignment


def _motion_cost(prev, cur, active, x, dt):
    wrist, paid, old, _ = prev
    lost = sum(p in old and old[p] != f for p, f in cur.items() if p in active)
    reuse = sum(f in old.values() and p not in old for p, f in cur.items())
    return paid + lost * 300 + (reuse * 0.45 + abs(wrist - x) * 0.14) / (dt + 0.22)


def _plan(notes, sign):
    """Viterbi over ordered fingerings of each sounding chord.

    Keeping a held key on its old finger is the strongest preference.
    Subsequent costs discourage abrupt wrist leaps and repeated uses of
    one finger on neighbouring notes. The state count is at most ten.
    """
    attacks = defaultdict(dict)
    for t, off, p, v in notes:
        attacks[t][p] = (off, v)
    active = {}
    layers = []
    last_time = None
    for t, fresh in sorted(attacks.items()):
        active = {p: n for p, n in active.items() if n[0] > t and p not in fresh}
        # On overfull chords give visible fingers to new attacks first.
        visible = list(dict.fromkeys([*fresh, *active]))[:5]
        options = []
        for x, cost, cur in _choices(visible, sign):
            weight, index = 0.0, -1
            if layers:
                dt = max(0.07, t - last_time)
                weight, index = min(
                    (_motion_cost(prev, cur, active, x, dt), i)
                    for i, prev in enumerate(layers[-1][1])
                )
            options.append((x, weight + cost, cur, index))
        layers.append((t, options))
        last_time = t
        active.update(fresh)
    idx = min(range(len(layers[-1][1])), key=lambda i: layers[-1][1][i][1])
    result = []
    for t, layer in reversed(layers):
        x, _, fingering, idx = layer[idx]
        fresh = [(p, fingering[p], *n) for p, n in attacks[t].items() if p in fingering]
        result.append((t, x, fresh))
    return result[::-1]


class Hand:
    def __init__(self, notes, right):
        self.sign = 1 if right else -1
        self.wrist = []
        self.tips = [[] for _ in range(5)]
        for t, x, attacks in _plan(notes, self.sign):
            black = sum(p % 12 in DARK for p, *_ in attacks) / len(attacks)
            energy = max(v for *_, v in attacks) / 127
            self.wrist.append(
                (t, (x, -10.95 + 2.42 * black, 4.40 + 0.58 * black), energy)
            )
            for p, f, off, v in attacks:
                seq = self.tips[f]
                if seq:
                    seq[-1][1] = min(t, seq[-1][1])
                dark = p % 12 in DARK
                y = 8.08 + 0.43 * (REACH[f] - 3) if dark else REACH[f]
                seq.append([t, off, X[p], y, 1.26 if dark else 0.0])

    def center(self, now):
        i = max(0, bisect_right(self.wrist, now, key=lambda e: e[0]) - 1)
        start, w, v = self.wrist[i]
        if i + 1 < len(self.wrist):
            end, nxt, _ = self.wrist[i + 1]
            span = min(0.37, end - start)
            k = _ease((now - end + span + 0.026) / span)
            w = _blend(w, nxt, k)
            lift = 4 * k * (1 - k) * min(1.65, abs(w[0] - nxt[0]) * 0.28)
        else:
            lift = 0.0
        return (
            w[0],
            w[1],
            w[2] + lift - 0.39 * v * math.exp(-(((now - start - 0.024) / 0.058) ** 2)),
        )

    def fingertip(self, finger, now, wrist):
        """Interpolate between release, airborne position and the next key."""
        rest = (
            wrist[0] + self.sign * REST[finger],
            REACH[finger] + 0.38 * (wrist[1] + 11),
            1.75 + (wrist[2] - 4.1) * 0.45,
        )
        strikes = self.tips[finger]
        i = bisect_right(strikes, now, key=lambda e: e[0])
        prev = strikes[i - 1] if i else None
        nxt = strikes[i] if i < len(strikes) else None

        def contact(n):
            on, off, x, y, z = n
            return x, y, z + 0.65 + (y - HINGE) * math.sin(THROW * travel(on, off, now))

        if prev and now <= prev[1]:
            return contact(prev)
        if prev and nxt and nxt[0] - prev[1] < 0.265:
            u = _ease((now - prev[1]) / max(0.001, nxt[0] - prev[1]))
            x, y, z = _blend(contact(prev), contact(nxt), u)
            return x, y, z + 4 * u * (1 - u) * 1.55
        if nxt and now > nxt[0] - 0.18:
            return _blend(rest, contact(nxt), _ease((now - nxt[0] + 0.18) / 0.14))
        if prev:
            return _blend(contact(prev), rest, _ease((now - prev[1]) / 0.115))
        return rest
