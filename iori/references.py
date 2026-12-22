"""Build or query a local collection of symbolic piano texture descriptors."""

from __future__ import annotations

import argparse
import hashlib
import heapq
import json
import os
import re
import tempfile
import unicodedata
import zlib
from pathlib import Path

from .listen import extract_reference
from .store import home

_FORMATS = {".mid", ".midi", ".xml", ".musicxml", ".mxl"}
_INDEX = "references.json"
_COMPOSERS = {
    "肖邦": "chopin",
    "蕭邦": "chopin",
    "萧邦": "chopin",
    "李斯特": "liszt",
    "巴赫": "bach",
    "贝多芬": "beethoven",
    "莫扎特": "mozart",
    "德彪西": "debussy",
    "拉赫玛尼诺夫": "rachmaninoff",
    "舒伯特": "schubert",
    "舒曼": "schumann",
}

# Each keyword is a ranking preference, not a genre or authorship claim.
_FEATURES = {
    "arpeggio": "分解和弦 琶音 分解音型 arpeggio arpeggios broken",
    "block": "柱式和弦 柱式 齐奏 和弦 block chords chordal",
    "dense": "高密度 密集 稠密 丰满 厚重 dense busy",
    "sparse": "低密度 疏朗 稀疏 简约 简单 轻盈 sparse simple minimal",
    "wide": "八度 大跳 宽广 大跨度 wide octave octaves",
    "close": "小跨度 紧凑 close compact",
    "soft": "柔和 轻柔 轻奏 弱奏 安静 soft gentle quiet",
    "loud": "有力 强奏 激昂 响亮 loud strong",
    "up": "上行 ascending rising",
    "down": "下行 descending falling",
    "arch": "拱形 先升后降 先上后下 arch",
    "dip": "先降后升 先下后上 dip",
    "wave": "波浪 往复 交替 alternate alternating wave",
    "offbeat": "弱拍 反拍 offbeat",
    "leaps": "跳进 leaps",
}
_ALIASES = {word: key for key, words in _FEATURES.items() for word in words.split()}
_TERMS = re.compile(
    "|".join(
        re.escape(word) if not word.isascii() else rf"\b{word}\b"
        for word in sorted(_ALIASES, key=len, reverse=True)
    )
)


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).casefold()
    text = "".join(c for c in text if not unicodedata.combining(c))
    for alias, key in _COMPOSERS.items():
        text = text.replace(alias, " " + key + " ")
    return " ".join(re.findall(r"[^\W_]+", text))


def _profile(path: Path, folder: Path) -> dict:
    item = extract_reference(path)
    label = path.stem if path.parent == folder else f"{path.parent.name} · {path.stem}"
    item["name"] = " ".join(label.split())[:160]
    raw = json.dumps(item, ensure_ascii=False, sort_keys=True, allow_nan=False)
    item["id"] = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]
    return item


def rebuild(folder: Path, *, progress: bool = False) -> dict:
    """Replace the index atomically. An empty/invalid import keeps the old one."""
    folder = Path(folder).resolve()
    if not folder.is_dir():
        raise ValueError("请指定可读取的本地谱库目录。")
    seen = {}
    stats = {"indexed": 0, "failed": 0, "pdf": 0, "duplicates": 0}
    junction = getattr(os.path, "isjunction", lambda p: False)
    scanned = 0
    for base, dirs, files in os.walk(folder, followlinks=False):
        dirs[:] = sorted(
            d for d in dirs if not d.startswith(".") and not junction(Path(base) / d)
        )
        for filename in sorted(files):
            path = Path(base) / filename
            ext = path.suffix.lower()
            if filename.startswith(".") or path.is_symlink():
                continue
            if ext == ".pdf":
                stats["pdf"] += 1
            if ext not in _FORMATS or not path.is_file():
                continue
            scanned += 1
            if progress and scanned % 100 == 0:
                print(f"正在分析第 {scanned} 份乐谱……", flush=True)
            try:
                item = _profile(path, folder)
            except (ValueError, OSError, OverflowError, zlib.error):
                stats["failed"] += 1
                continue
            if item["id"] in seen:
                stats["duplicates"] += 1
            seen[item["id"]] = item
    if not seen:
        return stats
    destination = home() / _INDEX
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=destination.parent, delete=False
        ) as tmp:
            temp_path = Path(tmp.name)
            json.dump(list(seen.values()), tmp, ensure_ascii=False, allow_nan=False)
        os.replace(temp_path, destination)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
    stats["indexed"] = len(seen)
    return stats


def _load() -> list[dict]:
    try:
        return json.loads((home() / _INDEX).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except json.JSONDecodeError as exc:
        raise ValueError("参考谱索引无法读取，请重新建立。") from exc


def _rank(item: dict, preferences: set[str]) -> float:
    arp = item["arpeggio"]
    density = min(1.0, item["density"] / 10)
    reach = min(1.0, item["span"] / 18)
    attack = item["velocity"] / 127
    scores = {
        "arpeggio": arp,
        "block": (1 - arp + density) / 2,
        "dense": density,
        "sparse": 1 - density,
        "wide": reach,
        "close": 1 - reach,
        "soft": 1 - attack,
        "loud": attack,
    }
    # Indexes built without local motifs still support the original queries.
    motifs = item.get("motifs", [])
    total = sum(m["count"] for m in motifs) or 1
    for m in motifs:
        weight = m["count"] / total
        direction = m["motion"]
        scores[direction] = scores.get(direction, 0) + weight
        scores["leaps"] = scores.get("leaps", 0) + weight * m["leaps"] / 100
        offbeat = (m["mask"] & 0b11101110).bit_count()
        ratio = offbeat / max(1, m["mask"].bit_count())
        scores["offbeat"] = scores.get("offbeat", 0) + weight * ratio
    return sum(scores.get(k, 0) for k in sorted(preferences))


def search(query: str, limit: int = 6) -> list[dict]:
    """Match all title terms and then order by the requested texture."""
    normalized = _normalize(query).replace("broken chord", "arpeggio")
    preferences = {_ALIASES[word] for word in _TERMS.findall(normalized)}
    required = _TERMS.sub(" ", normalized).split()

    def results():
        for item in _load():
            title = _normalize(item["name"])
            if all(word in title for word in required):
                yield item

    return heapq.nsmallest(
        max(0, min(limit, 100)),
        results(),
        key=lambda item: (
            -_rank(item, preferences),
            item["name"].casefold(),
            item["id"],
        ),
    )


def by_ids(ids: list[str]) -> list[dict]:
    """Resolve current profiles in request order, rejecting stale selections."""
    if not ids:
        return []
    items = {item["id"]: item for item in _load()}
    try:
        return [items[k] for k in dict.fromkeys(ids)]
    except KeyError as exc:
        raise ValueError("所选参考谱已失效，请重新搜索并选择。") from exc


def main() -> int:
    parser = argparse.ArgumentParser(
        description="建立 Iori 本地参考谱库，支持 MIDI、MusicXML 和 MXL。"
    )
    parser.add_argument("folder", type=Path, help="递归读取此文件夹，成功后替换旧索引")
    args = parser.parse_args()
    try:
        stats = rebuild(args.folder, progress=True)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(
        f"已索引 {stats['indexed']} 份，重复 {stats['duplicates']} 份，读取失败 {stats['failed']} 份。"
    )
    if stats["pdf"]:
        print(f"跳过 {stats['pdf']} 份 PDF。请先转为 MIDI 或 MusicXML。")
    if not stats["indexed"]:
        print("没有可用的参考谱，原索引保持不变。")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
