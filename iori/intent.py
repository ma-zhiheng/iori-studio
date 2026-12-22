"""Small, auditable constraints for literal edits. No model or task fixtures."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal

# Reserve an explicit, zero-based coordinate. A generic "beat 2" can also
# mean beat 2 in every bar, so it must not silently turn into an absolute one.
_LABEL = re.compile(r"绝对拍点|absolute\s+beats?(?![a-z])", re.IGNORECASE)
_NUMBER = r"(?:\d+(?:\.\d+)?|\.\d+)"
_BEAT = re.compile(
    rf"(?:{_LABEL.pattern})\s*(?:[为=:：]\s*)?({_NUMBER})", re.IGNORECASE
)
_CLAUSE = r"[,，。；;!?！？\n]|\.(?!\d)"
_EXCLUDE = re.compile(
    r"除|以外|之外|跳过|保留|保持|不变|照旧|原样|不(?:要|能|许)?[修改动碰变]|[勿别][修改动碰]|"
    r"\b(?:except|excluding|exclude[ds]?|skip|keep|preserve|leave|unchanged|untouched|not|don['’]t)\b",
    re.IGNORECASE,
)
# A second numeric token can follow punctuation, a conjunction or a range
# marker. Do not mistake the first value of a list for the sole target.
_MORE_NUMBERS = re.compile(
    r"\s*(?:(?:[、,，;；/&＋+～~–—]|和|与|及|或|至|到|and|or|to)\s*)?(?:第\s*)?[+\-−]?(?:\d|\.\d)",
    re.IGNORECASE,
)
_RANGE = re.compile(
    r"\s*(?:至|到|[–—~～\-−/、]|\.{2}|起(?!音)|以后|之前|之后|以前|"
    r"(?:to|through|until|onwards?)\b|[Ee][+\-]?\d)",
    re.IGNORECASE,
)
_VELOCITY = re.compile(
    rf"(?:力度|velocity)\s*(?:值\s*)?(减小?|减少|降低|加|增加|提高|[+\-−])\s*([+\-−]?{_NUMBER})",
    re.IGNORECASE,
)
_DURATION = re.compile(
    rf"(缩短|延长|拉长|shorten|extend)\s*(?:(?:时值|duration)\s*)?(?:by\s+)?([+\-−]?{_NUMBER})\s*(拍|beats?\b)?",
    re.IGNORECASE,
)


def _grid_value(token):
    # A long off-grid decimal can round to a valid quarter beat as a float.
    value = float(token)
    if not (value >= 0 and value % 0.25 == 0 and Decimal(token) == value):
        raise ValueError("拍数必须非负，按 0.25 拍对齐。")
    return value


def single_onset(text, scope):
    """Intersect one explicit onset with the selected quarter-beat grid."""
    labels = list(_LABEL.finditer(text))
    if not labels:
        return scope
    # Once an absolute coordinate is requested, malformed input must never
    # fall back to editing the entire selection.
    hit = _BEAT.match(text, labels[0].start())
    if len(labels) != 1 or not hit:
        raise ValueError("请指定一个非负的绝对拍点，按 0.25 拍对齐。")
    before = re.split(_CLAUSE, text[: hit.start()])[-1]
    tail = text[hit.end() :]
    if (
        _MORE_NUMBERS.match(tail)
        or _RANGE.match(tail)
        or re.search(
            r"从|早于|晚于|\b(?:from|before|after|between|until|since)\b",
            before,
            re.IGNORECASE,
        )
    ):
        raise ValueError("一次只支持一个绝对拍点。多个拍点请分次修改或框选范围。")
    after = re.split(_CLAUSE, tail, maxsplit=1)[0]
    # "9，勿动" excludes 9. "9，保持其他拍不动" does not.
    isolated_exclusion = re.match(
        r"\s*[,，:：]\s*(?:请)?(?:保持原样|保持不变|不变|除外|(?:不要|别|勿|不)[动改碰]|"
        r"unchanged\b|untouched\b|excluded\b)",
        tail,
        re.IGNORECASE,
    )
    if _EXCLUDE.search(before) or _EXCLUDE.search(after) or isolated_exclusion:
        raise ValueError("请用选区保留排除的拍点，或正向指定要改的绝对拍点。")
    beat = _grid_value(hit[1])
    a, b, hand = scope
    if not a <= beat < b:
        raise ValueError("绝对拍点必须在选区内，按 0.25 拍对齐。")
    return beat, min(b, beat + 0.25), hand


def without_coordinates(text):
    return _BEAT.sub("", text)


def velocity_delta(text):
    match = _VELOCITY.search(text)
    if match:
        rest = text[match.end() :]
        if (
            not match[2].isdecimal()
            or len(match[2]) > 3
            or not 1 <= int(match[2]) <= 40
            or re.match(r"\s*(?:[%％]|[eE][+\-]?\d)", rest)
            or _MORE_NUMBERS.match(rest)
        ):
            raise ValueError("力度改变量须为 1 至 40 的整数，请明确加减方向。")
        return (
            -1 if match[1] in {"减", "减小", "减少", "降低", "-", "−"} else 1
        ) * int(match[2])
    return None


def duration_delta(text):
    match = _DURATION.search(text)
    if match:
        if (
            not match[3]
            or match[2][0] in "+-−"
            or _MORE_NUMBERS.match(text[match.end() :])
        ):
            raise ValueError("请用正数明确缩短或延长的拍数。")
        value = _grid_value(match[2])
        if not 0.25 <= value <= 2:
            raise ValueError("时值改变量须为 0.25 至 2 拍。")
        return (
            "shorten" if match[1].lower() in ("缩短", "shorten") else "extend",
            value,
        )
    return None


@dataclass(frozen=True)
class Requirement:
    kind: str
    value: float

    def check(self, ops):
        # An allowed tool with the wrong semantics still fails the task.
        if not isinstance(ops, list) or len(ops) != 1 or not isinstance(ops[0], dict):
            raise ValueError("请按数值要求提交单一操作。")
        value = ops[0].get("value")
        if (
            ops[0].get("kind") != self.kind
            or type(value) not in (int, float)
            or value != self.value
        ):
            raise ValueError(
                f"请保留起音，按请求使用 {self.kind}，value={self.value:g}。"
            )

    def complete(self, selected, after):
        """Prove a uniform scalar edit across the entire selected voice.

        Note identities, scope and simultaneous keys are checked by _apply.
        A lengthening can hit the next attack, so keep it in the review loop.
        """
        if not selected or self.kind not in ("dynamics", "shorten", "transpose"):
            return False
        by_id = {n["id"]: n for n in after}
        if len(by_id) != len(after):
            return False
        for note in selected:
            if self.kind == "dynamics":
                expected = dict(note, v=max(1, min(127, note["v"] + self.value)))
            elif self.kind == "transpose":
                expected = dict(note, p=note["p"] + self.value)
            else:
                expected = dict(note, d=max(0.25, note["d"] - self.value))
            if by_id.get(note["id"]) != expected:
                return False
        return True


def explicit_delta(parts):
    """Only recognise a single affirmative clause with one numeric delta."""
    edit = [
        clean
        for part, negative in parts
        if not negative
        and (clean := without_coordinates(part).strip())
        and not re.fullmatch(r"拍点从\s*[0零]\s*开始", clean)
    ]
    if len(edit) != 1:
        return None
    text = edit[0]
    if re.search(
        r"渐强|渐弱|重复|八度|琶音|移调|半音|简化|提前|推迟|并且|同时|以及|"
        r"\b(?:and|transpose|crescendo|arpeggiate|octave|shift)\b",
        text,
        re.IGNORECASE,
    ):
        return None
    if len(_DURATION.findall(text)) + len(_VELOCITY.findall(text)) != 1:
        return None
    delta = velocity_delta(text)
    if delta is not None:
        return Requirement("dynamics", delta)
    return Requirement(*duration_delta(text))
