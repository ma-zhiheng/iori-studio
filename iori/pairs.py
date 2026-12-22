"""Learn private, bar-aligned texture descriptors from one arrangement at a time."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import tempfile
import threading
import warnings
from collections import defaultdict
from itertools import pairwise
from pathlib import Path
from statistics import mean, median

import numpy as np

from . import listen, phrases, store
from .references import _ALIASES, _TERMS, _normalize, _rank

_WRITE = threading.Lock()


def _hands(notes, left, right):
    if len(notes) > 50_000 or max(n.end for n in notes) > 2400:
        raise ValueError("改编 MIDI 最多 2400 拍或 5 万音符，请分段导入。")
    if left is not None or right is not None:
        if left is None or right is None or left == right:
            raise ValueError("请同时提供两个不同的 MIDI 轨道序号，从 0 开始计数。")
        low = [n for n in notes if n.part[0] == left]
        high = [n for n in notes if n.part[0] == right]
        split = "explicit"
    else:
        groups = defaultdict(list)
        for n in notes:
            groups[n.part].append(n.pitch)
        if len(groups) == 2:
            lo = min(groups, key=lambda k: median(groups[k]))
            low = [n for n in notes if n.part == lo]
            high = [n for n in notes if n.part != lo]
            split = "tracks"
        else:
            warnings.warn(
                "缺少明确的两条手部轨道，按音区估计左右手，交叉手和内声部可能误判。",
                UserWarning,
                stacklevel=2,
            )
            boundary = median(n.pitch for n in notes)
            low = [n for n in notes if n.pitch < boundary]
            high = [n for n in notes if n.pitch >= boundary]
            split = "inferred"
    if not low or not high:
        raise ValueError("未找到两个有效声部，请检查左右手轨道。")
    return low, high, split


def _skyline(events, bars):
    matrix = np.zeros((bars, 16), dtype=np.int16)
    for beat, pitch in events:
        step = min(bars * 16 - 1, max(0, round(beat * 4)))
        i, j = divmod(step, 16)
        matrix[i, j] = max(pitch, matrix[i, j])
    return matrix


def _contour(events):
    # Sample the top voice, hold through gaps, then remove absolute register.
    # The first note also backfills a pickup rest for contour comparison only.
    j = np.arange(events.shape[1])
    first = np.argmax(events > 0, axis=1)
    held = np.maximum.accumulate(np.where(events > 0, j, first[:, None]), axis=1)
    sampled = np.take_along_axis(events, held, axis=1)
    return sampled - sampled[:, :1]


def _holds(onsets):
    """Hold notes briefly, without treating multi-bar rests as sustained tones."""
    values = onsets.ravel()
    positions = np.arange(values.size)
    active = np.maximum.accumulate(np.where(values > 0, positions, 0))
    return np.where(positions - active < 8, values[active], 0)


def _find_phase(original, target):
    """Test a fixed transposition and a sixteenth-phase offset on the whole song.

    Require evidence beyond pitch-class prevalence. A repeating tonic, or a
    short common melodic cell, should not support reinterpreting the grid.
    """
    if min(len(original), len(target)) < 6 or original.shape[1] != 16:
        return None
    x, y = _holds(original), _holds(target)
    candidates = []
    for lag in range(-32, 33):
        i, j = max(0, -lag), max(0, lag)
        length = min(len(x) - i, len(y) - j)
        a, b = x[i : i + length], y[j : j + length]
        both = (a > 0) & (b > 0)
        count = both.sum()
        if count < max(48, min(len(x), len(y)) * 0.35):
            continue
        a, b = a[both] % 12, b[both] % 12
        votes = np.bincount((b - a) % 12, minlength=12) / count
        key = int(votes.argmax())
        prior = (
            np.bincount(a, minlength=12)
            @ np.bincount((b - key) % 12, minlength=12)
            / count**2
        )
        lift = votes[key] - prior
        if votes[key] >= 0.29 and lift >= 0.15:
            candidates.append((float(lift), -abs(lag), lag, key))
    if not candidates:
        return None
    _, _, lag, key = max(candidates)
    shift = (lag + 7) % 16 - 7
    flat = original.ravel()
    aligned = np.zeros_like(flat)
    # Correct only the partial bar without wrapping a pickup into the tail.
    start = max(0, -shift)
    length = len(flat) - abs(shift)
    aligned[start + shift : start + shift + length] = flat[start : start + length]
    return aligned.reshape(original.shape), key, shift


def _aligned_cost(original, target, key):
    """Score the shared key and its octave equivalents on the best phase."""
    x, y = (
        _holds(original).reshape(original.shape),
        _holds(target).reshape(target.shape),
    )
    z = np.zeros((len(x), len(y)))
    for i, row in enumerate(x):
        good = (y > 0) & (row > 0)
        exact = ((y - row - key) % 12 == 0) & good
        near = np.zeros_like(exact)
        for j in (-1, 1):
            alt = np.roll(y, j, axis=1)
            alt[:, 0 if j > 0 else -1] = 0
            near |= ((alt - row - key) % 12 == 0) & (alt > 0) & good
        agreement = (
            exact.sum(axis=1) + 0.45 * (near & ~exact).sum(axis=1)
        ) / np.maximum(1, ((y > 0) | (row > 0)).sum(axis=1))
        z[i] = 1.0 - np.minimum(1.0, agreement)
    return z


def _support(original, target, matches):
    """Estimate how much of a weak contour alignment shares one transposition.

    A single held note in each bar has an identically flat local contour in
    every song. Discount chance-level agreement after the gap alignment, while
    retaining full credit for consistent transpositions after long insertions.
    """
    a = _holds(original).reshape(original.shape)[[i for i, _, _ in matches]]
    b = _holds(target).reshape(target.shape)[[j for _, j, _ in matches]]
    both = (a > 0) & (b > 0)
    count = both.sum()
    if not count:
        return 0.0
    a, b = a[both] % 12, b[both] % 12
    votes = np.bincount((b - a) % 12, minlength=12)
    key = int(votes.argmax())
    expected = (
        np.bincount(a, minlength=12) @ np.bincount((b - key) % 12, minlength=12) / count
    )
    return float(max(0, votes[key] - expected) / max(1.0, count - expected))


def _match(source, target):
    adjusted, key, phase = _find_phase(source, target) or (source, None, 0)
    aligned = _align(adjusted, target, key)
    if not aligned:
        raise ValueError("未发现相似旋律。请检查所选手部、速度和起始拍点。")
    score = sum(quality for _, _, quality in aligned) / max(len(source), len(target))
    if key is None and min(len(source), len(target)) >= 6:
        score *= math.sqrt(_support(source, target, aligned))
    return adjusted, aligned, key, phase, round(score, 4)


def _align(source, target, key=None):
    """Global monotonic bar alignment with independent insertion/deletion gaps."""
    a, b = _contour(source), _contour(target)
    m, n = len(a), len(b)
    # Evaluate each row against every arrangement bar. Memory stays O(m*n).
    cost = np.empty((m, n))
    for i in range(m):
        distance = np.minimum(1.0, abs(b - a[i]) / 5).mean(axis=1)
        disagreement = np.count_nonzero((target > 0) != (source[i] > 0), axis=1)
        union = np.count_nonzero((target > 0) | (source[i] > 0), axis=1)
        cost[i] = 0.72 * distance + 0.28 * disagreement / np.maximum(union, 1)
    if key is not None:
        # Use the stable global key to suppress unrelated local shape matches.
        # Preserve limited credit for a well-matched contour with ornaments.
        pitch = _aligned_cost(source, target, key)
        cost = 0.85 * pitch + 0.15 * np.minimum(cost, pitch)
    cost[~source.any(axis=1), :] = 1
    cost[:, ~target.any(axis=1)] = 1
    gap = 0.245
    dp = np.zeros((m + 1, n + 1))
    dp[:, 0] = np.arange(m + 1) * gap
    dp[0, :] = np.arange(n + 1) * gap
    for i in range(1, m + 1):
        row, prev = dp[i], dp[i - 1]
        for j in range(1, n + 1):
            row[j] = min(
                prev[j - 1] + cost[i - 1, j - 1], prev[j] + gap, row[j - 1] + gap
            )
    i, j = m, n
    matches = []
    while i and j:
        if dp[i, j] == dp[i - 1, j - 1] + cost[i - 1, j - 1]:
            matches.append((i - 1, j - 1, 1 - float(cost[i - 1, j - 1])))
            i -= 1
            j -= 1
        elif dp[i, j] == dp[i - 1, j] + gap:
            i -= 1
        else:
            j -= 1
    return list(reversed(matches))


def _summarize(records):
    def ratio(a, b):
        return round(sum(x[a] for x in records) / max(1, sum(x[b] for x in records)), 4)

    return {
        "bars": len(records),
        "octave_doubling": ratio("octaves", "attacks"),
        "density_change": round(mean(x["delta"] for x in records), 4),
        "phrase_fill": ratio("extra", "attacks"),
        "bass_motion": ratio("travel", "steps"),
    }


def learn(
    source,
    arrangement,
    *,
    name="Piano study",
    bpm=None,
    offset=None,
    left=None,
    right=None,
):
    """Return a deterministic anonymous profile. Only the supplied label is retained."""
    source, arrangement = Path(source), Path(arrangement)
    name = " ".join(name.split())
    if not name or len(name) > 160 or any(c in name for c in "/\\"):
        raise ValueError("请输入不含路径的简短名称，最多 160 字。")
    if arrangement.suffix.lower() not in (".mid", ".midi"):
        raise ValueError("请使用 MIDI 作为改编谱。")
    if (
        not source.is_file()
        or not arrangement.is_file()
        or source.stat().st_size > 280 * 1024**2
    ):
        raise ValueError("请使用本地文件，原曲不超过 280 MB。")
    if offset is not None and not 0 <= offset <= 60:
        raise ValueError("录音起点偏移须在 0–60 秒内。")
    notes, _ = listen._read_midi(arrangement)
    bass, treble, split = _hands(notes, left, right)
    analysis = listen.transcribe(source, bpm, offset=offset)
    m = math.ceil(analysis["beats"] / 4)
    n = math.ceil(max(x.end for x in notes) / 4)
    if not 1 <= m <= 600 or not 1 <= n <= 600:
        raise ValueError("请将乐曲分段至 600 小节以内。")
    top = _skyline(((x.start, x.pitch) for x in treble), n)
    original = _skyline(((x["t"], x["p"]) for x in analysis["melody"]), m)
    original, aligned, key, phase, confidence = _match(original, top)
    if confidence < 0.50:
        warnings.warn(
            "对齐覆盖或相似程度较低。请核对 BPM、旋律轨道与乐段。",
            UserWarning,
            stacklevel=2,
        )
    roles = {}
    for section in phrases.detect_sections(analysis):
        for index in range(int(section["start"] // 4), math.ceil(section["end"] / 4)):
            roles[index] = section["role"]
    low, high = defaultdict(list), defaultdict(list)
    for stream, groups in ((bass, low), (treble, high)):
        for note in stream:
            groups[min(n * 16 - 1, round(note.start * 4)) // 16].append(note)
    lessons, textures = defaultdict(list), defaultdict(list)
    records, accompaniment = [], []
    for i, j, _ in aligned:
        role = roles.get(i, "verse")
        attacks, bass_line = defaultdict(set), defaultdict(list)
        for note in high[j]:
            attacks[round(note.start * 4)].add(note.pitch)
        for note in low[j]:
            bass_line[round(note.start * 4)].append(note.pitch)
        steps = [abs(x - y) for x, y in pairwise(min(v) for v in bass_line.values())]
        record = {
            "attacks": len(attacks),
            "octaves": sum(
                any(p + 12 in chord for p in chord) for chord in attacks.values()
            ),
            "delta": (len(high[j]) + len(low[j]) - int(np.count_nonzero(original[i])))
            / 4,
            "extra": int(np.count_nonzero((top[j] > 0) & (original[i] == 0))),
            "travel": sum(steps),
            "steps": len(steps),
        }
        records.append(record)
        lessons[role].append(record)
        textures[role].extend(low[j])
        accompaniment.extend(low[j])
    if not accompaniment:
        raise ValueError("匹配段落缺少伴奏。请检查左手轨道。")
    features = listen.extract_reference(arrangement)
    profile = {
        "name": name,
        **{k: features[k] for k in ("density", "span", "velocity", "arpeggio")},
        "motifs": phrases.extract_motifs(accompaniment),
        "role_motifs": {
            role: phrases.extract_motifs(group) for role, group in textures.items()
        },
        "pair": {
            "matched": len(aligned),
            "source_bars": m,
            "arrangement_bars": n,
            "confidence": confidence,
            "hand_split": split,
            "overall": _summarize(records),
            "phase_steps": phase,
            "transpose_pc": key,
            "roles": {role: _summarize(rows) for role, rows in lessons.items()},
        },
    }
    content = json.dumps(profile, sort_keys=True, ensure_ascii=False, allow_nan=False)
    profile["id"] = "pair-" + hashlib.sha256(content.encode()).hexdigest()[:24]
    return profile


def _load():
    path = store.home() / "pairs.json"
    if not path.exists():
        return []
    if path.stat().st_size > 16 * 1024**2:
        raise ValueError("配对库超过读取上限。")
    try:
        profiles = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(profiles, list) or len(profiles) > 1000:
            raise ValueError
        return profiles
    except ValueError as exc:
        raise ValueError("本地配对库格式错误，请检查 pairs.json。") from exc


def add(
    source,
    arrangement,
    name="Piano study",
    bpm=None,
    offset=None,
    left=None,
    right=None,
):
    profile = learn(
        source, arrangement, name=name, bpm=bpm, offset=offset, left=left, right=right
    )
    with _WRITE:
        _save(profile)
    return profile


def _save(profile):
    items = {p["id"]: p for p in _load()}
    items[profile["id"]] = profile
    payload = json.dumps(
        list(items.values()), ensure_ascii=False, allow_nan=False
    ).encode()
    if len(items) > 1000 or len(payload) > 16 * 1024**2:
        raise ValueError("本地配对库最多 1000 条或 16 MiB，请先备份并整理。")
    folder = store.home()
    path = None
    try:
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as temp:
            path = Path(temp.name)
            temp.write(payload)
        os.replace(path, folder / "pairs.json")
    finally:
        if path is not None:
            path.unlink(missing_ok=True)


def search(q: str, limit=10):
    normalized = _normalize(q)
    terms = {_ALIASES[word] for word in _TERMS.findall(normalized)}
    required = _TERMS.sub(" ", normalized).split()
    items = [
        p for p in _load() if all(word in _normalize(p["name"]) for word in required)
    ]
    return sorted(items, key=lambda p: (-_rank(p, terms), p["name"], p["id"]))[
        : max(0, min(limit, 100))
    ]


def by_ids(ids):
    if not ids:
        return []
    lookup = {p["id"]: p for p in _load()}
    try:
        return [lookup[k] for k in dict.fromkeys(ids)]
    except KeyError as exc:
        raise ValueError("所选配对记录已失效，请重新选择。") from exc


def main():
    parser = argparse.ArgumentParser(
        description="从原曲与钢琴改编学习局部织体，保存在本机。"
    )
    actions = parser.add_subparsers(dest="command", required=True)
    new = actions.add_parser("add", help="分析一个本地配对")
    new.add_argument("source", type=Path)
    new.add_argument("arrangement", type=Path)
    new.add_argument("--name", default="Piano study")
    new.add_argument("--bpm", type=float)
    new.add_argument("--offset", type=float)
    new.add_argument("--left", type=int)
    new.add_argument("--right", type=int)
    listed = actions.add_parser("list", help="列出本地学习记录")
    listed.add_argument("query", nargs="?", default="")
    listed.add_argument("--limit", type=int, default=10)
    args = parser.parse_args()
    try:
        if args.command == "add":
            profiles = [
                add(
                    args.source,
                    args.arrangement,
                    name=args.name,
                    bpm=args.bpm,
                    offset=args.offset,
                    left=args.left,
                    right=args.right,
                )
            ]
        else:
            profiles = search(args.query, args.limit)
        for p in profiles:
            meta = p["pair"]
            print(
                f"{p['id']}  {p['name']} · 匹配 {meta['matched']}/{meta['source_bars']} 小节"
                f" · 对齐指标 {meta['confidence']:.1%} · {meta['hand_split']}"
            )
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
