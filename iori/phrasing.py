"""Interpret a few unambiguous musical units and directions, keeping the model's choice of touch."""

from __future__ import annotations

import re
from dataclasses import dataclass

_UNIT = re.compile(
    r"(升高?|提高|上移|降低?|下移|上行|下行)\s*([一二两三四五六七八九十]|\d+)?\s*个?\s*(全音|半音)"
    r"|\b(up|down|raise|lower)\s+(?:by\s+)?(?:(a|one|two|three|\d+)\s+)?"
    r"(whole[- ]?(?:step|tone)s?|semi[- ]?tones?|half[- ]?steps?)\b",
    re.I,
)
_COUNTS = dict(zip("一二三四五六七八九十", range(1, 11), strict=True))
_COUNTS.update({"两": 2, "one": 1, "two": 2, "three": 3, "a": 1})

_RELEASE = r"(?:松键|离键|放开琴键|收键|放键|抬指|松手|抬手|release)"
_VOLUME = r"(?:音量|音响|力度|响度|volume)"


def normalize(text):
    """Translate player vocabulary into edit terms, preserving voice and bar labels.

    Releasing earlier changes duration, not onset. Moving an octave changes
    pitch while doubling adds a second key. Keep these distinctions upstream
    of both the rule parser and the constraints supplied to a model.
    """
    for timing, term in [
        (r"提前|早(?:一?点|些)?|earlier", "缩短"),
        (r"延后|推迟|晚(?:一?点|些)?|later", "延长"),
    ]:
        text = re.sub(
            rf"{_RELEASE}\s*(?:{timing})|(?:{timing})\s*{_RELEASE}",
            term,
            text,
            flags=re.I,
        )
    for change, term in [
        (r"调小|小些|小一点|调低|下调|减小|降低|减弱|reduce|lower", "轻一点"),
        (r"调大|大些|大一点|调高|上调|增大|提高|增强|增加|raise|increase", "重一点"),
    ]:
        text = re.sub(
            rf"(?:{change})\s*(?:the\s+)?{_VOLUME}(?!\s*\d)|{_VOLUME}\s*(?:{change})(?!\s*\d)",
            term,
            text,
            flags=re.I,
        )
    # An explicit request for doubling takes precedence over a register word.
    if not re.search(r"叠|加|补|同时|双音|doubl|add", text, re.I):
        text = re.sub(
            r"(?:降低?|下移|下行|移低|低)\s*(?:一(?:个)?)?八度|\b(?:down (?:an? )?octave|an octave lower)\b",
            "下移12个半音",
            text,
            flags=re.I,
        )
        text = re.sub(
            r"(?:升高?|提高|上移|上行|移高|高)\s*(?:一(?:个)?)?八度|\b(?:up (?:an? )?octave|an octave higher)\b",
            "上移12个半音",
            text,
            flags=re.I,
        )
    return text


def interval(text):
    """Map explicit chromatic steps to semitones. A scale degree has no fixed size."""
    match = _UNIT.search(text.lower())
    if not match:
        return None
    direction, count, unit = match.groups()[:3] if match[1] else match.groups()[3:]
    count = count or "1"
    steps = int(count) if count.isdigit() else _COUNTS[count]
    value = steps * (2 if unit == "全音" or unit.startswith("whole") else 1)
    if not 1 <= value <= 12:
        raise ValueError("每次移调限 1 至 12 个半音。")
    return -value if direction.startswith(("降", "下", "down", "lower")) else value


@dataclass(frozen=True)
class Direction:
    kind: str
    sign: int
    exact: int | None = None

    def hint(self):
        if self.exact is not None:
            return {"kind": self.kind, "value": self.exact}
        return {"kind": self.kind, "sign": "negative" if self.sign < 0 else "positive"}

    def check(self, ops):
        if isinstance(ops, list) and len(ops) == 1 and isinstance(ops[0], dict):
            op = ops[0]
            v = op.get("value")
            if (
                op.get("kind") == self.kind
                and type(v) in (int, float)
                and self.sign * v > 0
                and (self.exact is None or self.exact == v)
            ):
                return
        value = (
            f"value={self.exact}"
            if self.exact is not None
            else ("value<0" if self.sign < 0 else "value>0")
        )
        raise ValueError(f"仅使用 {self.kind}，{value}。其他属性保持不变。")


def direction(parts):
    """A single direct instruction only. Leave open-ended or compound work to audition."""
    active = "，".join(p for p, neg in parts if not neg)
    if re.search(
        # Literal velocity changes already go through explicit_delta. When
        # they arrive here alongside another edit, do not discard that edit.
        r"(?:力度|velocity)\s*值?\s*(?:减小?|减少|降低|加|增加|提高|[+\-−])\s*\d|"
        r"重编|改编|渐强|渐弱|八度|琶音|重复|和弦|精简|简化|提前|推迟|移位|加花|"
        r"\b(?:crescendo|octave|arpeggiate|shift|regenerate|thin|subdivide|simplify)\b",
        active,
        re.I,
    ):
        return None
    directions = []
    for kind, sign, pattern in [
        (
            "dynamics",
            -1,
            r"轻一|放轻|减弱|弱一|调轻|轻些|轻点|减小力度|降低力度|\b(?:softer|quieter|soften)\b",
        ),
        (
            "dynamics",
            1,
            r"响一|重一|加重|增强力度|加大力度|强一|\b(?:louder|stronger)\b",
        ),
        ("shorten", 1, r"缩短|短一|短些|断奏|跳音|\b(?:shorten|shorter|staccato)\b"),
        ("extend", 1, r"延长|拉长|长一|\b(?:extend|longer)\b"),
    ]:
        if re.search(pattern, active, re.I):
            directions.append(Direction(kind, sign))
    if len(_UNIT.findall(active)) > 1:
        return None
    value = interval(active)
    if value is not None:
        directions.append(Direction("transpose", 1 if value > 0 else -1, value))
    elif re.search(r"升高|降低音高|移调|半音|全音|\btranspose\b", active, re.I):
        return None
    return directions[0] if len(directions) == 1 else None
