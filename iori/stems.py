"""Aligned local source tracks from MIDI, a stereo mix, or separated audio.

No model is acquired during analysis. The CLI is the only network entry point.
An explicit fetch installs the optional six-source Demucs and Basic Pitch ONNX
weights outside the package. Both are checked before they are loaded.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import io
import json
import math
import os
import subprocess
import sys
import tempfile
import urllib.request
import wave
from collections import defaultdict
from contextlib import ExitStack
from functools import lru_cache
from pathlib import Path

import numpy as np
from scipy import fft, ndimage, signal

from . import listen
from .store import home

PARTS = {
    "vocals": ("人声", 53),
    "piano": ("钢琴", 0),
    "guitar": ("吉他", 25),
    "bass": ("贝斯", 33),
    "drums": ("鼓组", 0),
    "other": ("其他乐器", 48),
}
_MODELS = {
    "demucs": (
        "https://dl.fbaipublicfiles.com/demucs/hybrid_transformer/5c90dfd2-34c22ccb.th",
        "34c22ccb381c6f9fdbf324f04e1e2fe21aaaf293f5ded163a162697ff9a02ddd",
    ),
    "pitch": (
        "https://raw.githubusercontent.com/spotify/basic-pitch/main/basic_pitch/saved_models/icassp_2022/nmp.onnx",
        "2c3c1d144bfa61ad236e92e169c13535c880469a12a047d4e73451f2c059a0ec",
    ),
}


def _weight_path(key):
    directory = os.environ.get("IORI_MODELS")
    folder = Path(directory) if directory else home() / "models"
    return folder / _MODELS[key][0].rsplit("/", 1)[1]


def _check(data, key):
    if hashlib.sha256(data).hexdigest() != _MODELS[key][1]:
        raise ValueError("本地模型校验失败，请重新运行 python -m iori.stems fetch。")
    return data


@lru_cache(maxsize=8)
def _checksum(path, size, mtime_ns):
    # Re-check when a local model is replaced, not on every UI refresh.
    digest = hashlib.sha256()
    with path.open("rb") as src:
        while chunk := src.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _installed(key):
    target = _weight_path(key)
    try:
        stat = target.stat()
        return _checksum(target, stat.st_size, stat.st_mtime_ns) == _MODELS[key][1]
    except OSError:
        return False


def _fetch(key):
    target = _weight_path(key)
    target.parent.mkdir(parents=True, exist_ok=True)
    if _installed(key):
        return
    with urllib.request.urlopen(_MODELS[key][0], timeout=90) as response:
        data = _check(response.read(128 * 1024 * 1024), key)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as handle:
        handle.write(data)
    try:
        os.replace(handle.name, target)
    finally:
        Path(handle.name).unlink(missing_ok=True)


def available() -> bool:
    """Lightweight install check without importing torch into the server."""
    return _installed("demucs") and all(
        importlib.util.find_spec(name) is not None
        for name in ("demucs", "torch", "torchaudio")
    )


def pitch_available() -> bool:
    return _installed("pitch") and importlib.util.find_spec("onnxruntime") is not None


def _project_mix(parts, mix, rate, fallback):
    """In-place mixture consistency weighted by short-term stereo energy.

    A single projection after crossfading keeps the sum aligned across block
    boundaries. Silent tracks stay silent when another instrument is active.
    """
    residual = mix - np.sum(parts, axis=0)
    energy = np.einsum("sct,sct->st", parts, parts)
    ndimage.uniform_filter1d(energy, max(1, round(0.04 * rate)), axis=1, output=energy)
    np.maximum(energy, 0, out=energy)
    energy[fallback] += 1e-10
    energy /= energy.sum(axis=0)
    for channels, weight in zip(parts, energy):
        channels += residual * weight


def _demix(path: Path, folder: Path) -> None:
    """Worker process. Crossfade contextual chunks to bound peak CPU memory."""
    import torch
    from demucs.apply import apply_model
    from demucs.states import load_model

    # The published Demucs checkpoint includes Python objects. Load only the
    # bytes we just verified against the pinned project digest, never uploads.
    weights = _check(_weight_path("demucs").read_bytes(), "demucs")
    package = torch.load(io.BytesIO(weights), map_location="cpu", weights_only=False)
    model = load_model(package).eval()
    del weights, package
    device = os.environ.get("IORI_DEMUCS_DEVICE", "cpu")
    torch.set_num_threads(max(1, min(4, os.cpu_count() or 1)))
    rate = model.samplerate
    samples = listen._decode(path, sr=rate, normalize=False)
    mean = float(samples.mean())
    scale = float(samples.std())
    if not scale > 1e-7:
        raise ValueError("没有检测到声音。")
    names = list(model.sources)
    if set(names) != set(PARTS):
        raise ValueError("请选择六声部分离模型。")
    block, pad, fade = rate * 32, rate * 2, rate // 4
    cross = np.linspace(0.0, 1.0, fade, dtype=np.float32)
    tail = None
    with ExitStack() as stack, torch.inference_mode():
        writers = []
        for name in names:
            target = stack.enter_context((folder / f"{name}.wav").open("xb"))
            stream = stack.enter_context(wave.open(target, "wb"))
            stream.setparams((2, 2, rate, 0, "NONE", "none"))
            writers.append(stream)
        for start in range(0, len(samples), block):
            end = min(start + block, len(samples))
            left, right = max(0, start - pad), min(end + pad, len(samples))
            x = torch.from_numpy((samples[left:right] - mean) / scale).T
            prediction = apply_model(
                model,
                x[None],
                shifts=0,
                split=True,
                overlap=0.25,
                device=device,
                num_workers=0,
                progress=False,
            )
            data = prediction[0].cpu().numpy()[:, :, start - left : end - left + fade]
            data = data * scale + mean / len(names)
            if tail is not None:
                n = min(fade, end - start)
                data[:, :, :n] = (
                    tail[:, :, :n] * (1 - cross[:n]) + data[:, :, :n] * cross[:n]
                )
            tail = data[:, :, block:].copy()
            _project_mix(
                data[:, :, : end - start],
                samples[start:end].T,
                rate,
                names.index("other"),
            )
            for writer, channels in zip(writers, data):
                pcm = np.rint(channels[:, : end - start].T.clip(-1, 1) * 32767).astype(
                    "<i2"
                )
                writer.writeframesraw(pcm.tobytes())
            del prediction, data


def separate(path: Path, workdir: Path) -> dict[str, Path]:
    """Create six phase-aligned PCM WAVs in a caller-owned working directory."""
    path, workdir = Path(path).resolve(), Path(workdir).resolve()
    if path.suffix.lower() not in listen._AUDIO:
        raise ValueError("分离声部需要音频文件。")
    if not available():
        raise ValueError(
            "本机尚未配置 Demucs，请先安装可选依赖和模型，或自行导入分轨。"
        )
    workdir.mkdir(parents=True, exist_ok=True)
    outputs = {name: workdir / f"{name}.wav" for name in PARTS}
    if any(p.exists() for p in outputs.values()):
        raise ValueError("输出目录已有同名分轨，请换用空目录。")
    with tempfile.TemporaryDirectory(dir=workdir) as tmp:
        try:
            proc = subprocess.run(
                [sys.executable, "-m", "iori.stems", "_demix", str(path), tmp],
                timeout=3600,
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired as exc:
            raise ValueError("声部分离超时，请分段导入。") from exc
        if proc.returncode:
            if b"ModuleNotFoundError" in proc.stderr or b"ImportError" in proc.stderr:
                raise ValueError(
                    "Demucs 依赖加载失败，请核对 Python、torch、torchaudio 版本。"
                )
            raise ValueError(
                "声部分离失败，请检查模型、音频长度与设备设置，或导入已有分轨。"
            )
        for dest in outputs.values():
            (Path(tmp) / dest.name).replace(dest)
    return outputs


def _track(key, notes, *, name=None, program=None, percussion=False):
    label, number = PARTS.get(key, ("旋律", 0))
    notes = sorted(notes, key=lambda n: (n["t"], n["p"]))
    return {
        "id": key,
        "name": name or label,
        "program": number if program is None else int(program),
        "percussion": percussion or key == "drums",
        "confidence": round(float(np.mean([n["confidence"] for n in notes])), 3)
        if notes
        else 0.0,
        "notes": notes,
    }


def _events(notes, strengths):
    return [dict(n, confidence=c) for n, c in zip(notes, strengths)]


def _quantize(events, bpm, offset, beats, max_voices=8):
    """Normalize second-based candidates and merge duplicate grid attacks."""
    tick = 15 / bpm
    hits = {}
    for start, end, pitch, velocity, confidence in events:
        if (
            end <= offset
            or start >= offset + beats * 60 / bpm
            or not 21 <= pitch <= 108
        ):
            continue
        at = max(0, round((start - offset) / tick))
        if at >= 4 * beats:
            continue
        stop = min(beats * 4, at + 256, max(at + 1, round((end - offset) / tick)))
        key = (at, int(pitch))
        if key in hits and hits[key]["confidence"] >= confidence:
            continue
        hits[key] = {
            "t": at / 4,
            "d": (stop - at) / 4,
            "p": int(pitch),
            "v": max(1, min(127, round(float(velocity)))),
            "confidence": round(max(0.0, min(1.0, float(confidence))), 3),
        }
    retained, active, last = [], {}, {}
    for note in sorted(hits.values(), key=lambda n: (n["t"], -n["confidence"])):
        pos = note["t"]
        if last.get(pos, 0) >= max_voices:
            continue
        last[pos] = last.get(pos, 0) + 1
        p = note["p"] if max_voices != 1 else 0
        if p in active and active[p]["t"] + active[p]["d"] > pos:
            active[p]["d"] = pos - active[p]["t"]
        active[p] = note
        retained.append(note)
    return retained


def _midi_analysis(path, bpm):
    sources = {}
    analysis = listen._midi(path, bpm, tracks=sources)
    tracks, warnings = [], []
    total = 0
    for index, ((_, channel, program), source) in enumerate(sources.items()):
        if index >= 12 or total >= 50_000:
            warnings.append("总谱最多显示前 12 个声部及 5 万个音符。")
            break
        raw = source["events"][: 50_000 - total]
        # Pass quarter-beat units directly by using 60 BPM here.
        events = [(n.start, n.end, n.pitch, n.velocity, 1.0) for n in raw]
        notes = _quantize(events, 60, 0, analysis["beats"], 88)
        if notes:
            name = source["name"] or ("鼓组" if channel == 9 else f"声部 {index + 1}")
            tracks.append(
                _track(
                    f"midi-{index}",
                    notes,
                    name=name,
                    program=program,
                    percussion=channel == 9,
                )
            )
            total += len(notes)
    analysis.update(
        tracks=tracks,
        diagnostics={
            "mode": "midi",
            "duration": analysis["beats"] * 60 / analysis["bpm"],
            "bpmConfidence": 1.0,
            "leadConfidence": 1.0,
            "warnings": warnings,
        },
    )
    return analysis


def _pitch_session():
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    model = _check(_weight_path("pitch").read_bytes(), "pitch")
    return ort.InferenceSession(model, options, providers=["CPUExecutionProvider"])


def _engine_failure(exc):
    # Several ONNX bindings expose custom exceptions inheriting directly from
    # Exception. Let implementation bugs propagate instead of hiding them.
    return isinstance(exc, (ImportError, RuntimeError, OSError, ValueError)) or (
        type(exc).__module__.startswith("onnxruntime.")
    )


def _network_notes(session, mono, part):
    """Basic Pitch window stitching, onset detection and sustain tracing."""
    # Each ONNX window produces 172 frames, with reduced support at its
    # edges. Keep its central 112 frames and overlap the surrounding context.
    rate, hop, width = 22050, 256, 43844
    margin, keep = 30, 112
    clip = np.pad(mono, (margin * hop, width))
    blocks = np.lib.stride_tricks.sliding_window_view(clip, width)[:: keep * hop]
    key = session.get_inputs()[0].name
    outputs = []
    for i in range(0, len(blocks), 4):
        batch = np.ascontiguousarray(blocks[i : i + 4, :, None], dtype="f")
        prediction = session.run(None, {key: batch})
        out = np.stack([head[:, margin : margin + keep, :] for head in prediction[:2]])
        outputs.append(out.reshape(2, -1, 88))
    onsets, frames = np.concatenate(outputs, axis=1)[:, : math.ceil(len(mono) / hop)]
    # A frame increase can reveal soft attacks suppressed by the onset head.
    growth = np.maximum(0.0, frames - np.pad(frames, ((3, 0), (0, 0)))[:-3])
    attacks = np.maximum(onsets, 0.78 * growth)
    peak = ndimage.maximum_filter1d(attacks, 7, axis=0)
    mask = (attacks == peak) & (attacks >= (0.28 if part == "piano" else 0.32))
    starts = np.argwhere(mask)
    peaks = ndimage.maximum_filter1d(frames, 9, axis=0, origin=-4)
    # Per-window model normalization can make quiet bleed look like a clear
    # attack. Gate those predictions against the energy of the *whole* stem.
    rms = np.sqrt(np.mean(mono[: len(mono) // 441 * 441].reshape(-1, 441) ** 2, axis=1))
    floor = max(0.08 * float(np.percentile(rms, 95)), 0.008 * float(rms.max()))
    minimum = {"piano": 0.52, "guitar": 0.61, "bass": 0.62, "other": 0.55}[part]
    events = []
    for at, pitch in starts:
        index = at * hop // 441
        if index >= len(rms) or rms[index : index + 7].max() < floor:
            continue
        strength = float(peaks[at, pitch])
        if strength < 0.28 or (part == "bass" and pitch + 21 > 70):
            continue
        if part == "guitar" and pitch + 21 < 34:
            continue
        end = at + 2
        quiet = 0
        while end < min(len(frames), at + 750):
            if end >= at + 5 and mask[end, pitch] and attacks[end, pitch] >= 0.44:
                break
            quiet = quiet + 1 if frames[end, pitch] < 0.20 else 0
            if quiet >= 5:
                break
            end += 1
        end -= max(0, quiet - 1)
        if end - at < 4:
            continue
        confidence = min(0.99, 0.48 * float(attacks[at, pitch]) + 0.64 * strength)
        if confidence < minimum:
            continue
        events.append(
            (
                at * hop / rate,
                end * hop / rate,
                pitch + 21,
                26 + strength * 101,
                confidence,
            )
        )
    return events


def _spectral_notes(mono, bpm, offset, part):
    """Deterministic polyphonic estimator for configurations without ONNX.

    Isolated local maxima receive sub-bin frequency refinements. A harmonic
    sieve de-emphasizes common partials before onset and sustain grouping.
    """
    bass = part == "bass"
    sr, hop = listen.SR, listen.SR // 40
    size = 4096 if bass else 2560
    nfft = 8192 if bass else 4096
    window = np.hanning(size).astype("f")
    frames = np.lib.stride_tricks.sliding_window_view(np.pad(mono, size // 2), size)[
        ::hop
    ]
    salience = np.zeros((len(frames), 88), "f")
    lo = 21 if part != "guitar" else 34
    hi = 68 if bass else 105
    start = max(2, math.floor(440 * 2 ** ((lo - 70) / 12) * nfft / sr))
    end = math.ceil(440 * 2 ** ((hi - 68) / 12) * nfft / sr)
    for i in range(0, len(frames), 128):
        amp = abs(fft.rfft(window * frames[i : i + 128], nfft))
        mid = amp[:, start:end]
        left, right = amp[:, start - 1 : end - 1], amp[:, start + 1 : end + 1]
        ix, k = np.nonzero(
            (mid > left)
            & (mid >= right)
            & (mid > mid.max(axis=1, keepdims=True) * 0.08)
        )
        a, b, c = left[ix, k], mid[ix, k], right[ix, k]
        shift = 0.5 * (a - c) / np.minimum(-1e-8, a - 2 * b + c)
        midi = 69 + 12 * np.log2((k + start + shift) * sr / (440 * nfft))
        p = np.rint(midi).astype(int)
        valid = (p >= lo) & (p <= hi)
        values = b * (1 - 0.4 * np.abs(p - midi))
        np.maximum.at(salience, (i + ix[valid], p[valid] - 21), values[valid])
    # Remove only a proportion. A real octave may coexist with its lower tone.
    cleaned = salience.copy()
    for shift, level in (
        (12, 0.55),
        (19, 0.38),
        (24, 0.29),
        (28, 0.24),
        (31, 0.2),
        (36, 0.17),
    ):
        cleaned[:, shift:] -= level * salience[:, :-shift]
    salience = np.maximum(0.0, cleaned)
    tick = 15 / bpm
    slots = max(1, math.ceil((len(mono) / sr - offset) / tick))
    frames_per_slot = max(1, round(tick * sr / hop))
    # Center each measurement on the tick's first half to reduce pre-echo.
    smooth = ndimage.uniform_filter1d(salience, frames_per_slot, axis=0, mode="nearest")
    indices = np.rint((offset + tick * (np.arange(slots) + 0.43)) * sr / hop).astype(
        int
    )
    strengths = smooth[indices.clip(max=len(smooth) - 1)]
    loudest = strengths.max(axis=1)
    reference = max(
        1e-6, float(np.percentile(loudest, 94)), 0.18 * float(loudest.max())
    )
    candidates = (strengths >= 0.08 * reference) & (
        strengths >= 0.26 * loudest[:, None]
    )
    if bass:
        best = np.argmax(strengths, axis=1)
        candidates &= np.arange(88) == best[:, None]
    onset = candidates.copy()
    onset[1:] &= (~candidates[:-1]) | (strengths[1:] > 2.4 * strengths[:-1])
    events = []
    for i, k in np.argwhere(onset):
        j = i + 1
        while j < min(len(candidates), i + 32) and candidates[j, k] and not onset[j, k]:
            j += 1
        floor = float(strengths[i, k]) / reference
        strength = float(strengths[i, k]) / max(1e-7, float(loudest[i]))
        confidence = min(
            0.89, 0.34 * strength + 0.35 * min(1.0, floor) + 0.1 * min(2, j - i)
        )
        events.append(
            (
                offset + i * tick,
                offset + j * tick,
                21 + k,
                30 + 67 * math.sqrt(floor),
                confidence,
            )
        )
    return events


def _percussion(mono):
    """Three drum families from short-window adaptive band onset detection."""
    size, step = 1024, 160
    window = np.hanning(size).astype("f")
    frames = np.lib.stride_tricks.sliding_window_view(np.pad(mono, size // 2), size)[
        ::step
    ]
    bands = []
    for i in range(0, len(frames), 256):
        spectrum = abs(fft.rfft(frames[i : i + 256] * window))
        bands.append(np.sqrt(np.add.reduceat(spectrum**2, [2, 9, 170], axis=1)))
    level = np.concatenate(bands)
    growth = np.maximum(0, level - np.pad(level, ((2, 0), (0, 0)))[:-2])
    scale = np.maximum(0.015 * level.max(), np.percentile(growth, 98, axis=0))
    norm = growth / np.maximum(1e-5, scale)
    baseline = ndimage.uniform_filter1d(norm, size=55, axis=0)
    events = []
    for part, pitch in enumerate((36, 38, 42)):
        peaks, _ = signal.find_peaks(
            norm[:, part], distance=8, height=0.22 + 1.5 * baseline[:, part]
        )
        for peak in peaks:
            relative = float(norm[peak, part])
            if relative < 0.28 * norm[peak].max():
                continue
            if part == 1 and level[peak, 0] > 2.5 * level[peak, 1]:
                continue
            confidence = min(0.92, 0.34 + relative * 0.38)
            events.append(
                (peak / 100, peak / 100 + 0.04, pitch, 38 + relative * 48, confidence)
            )
    return events


def _harmony_from_parts(analysis, tracks):
    """Fit half-bar triads jointly to the mix estimate and pitched stems."""
    grid = np.zeros((len(analysis["chords"]), 12))
    for track in tracks:
        if track["id"] not in {"bass", "piano", "guitar", "other"}:
            continue
        weight = 1.65 if track["id"] == "bass" else 1
        for n in track["notes"]:
            start, end = n["t"], n["t"] + n["d"]
            for i in range(int(start / 2), min(len(grid), math.ceil(end / 2))):
                overlap = min(end, i * 2 + 2) - max(start, i * 2)
                grid[i, n["p"] % 12] += overlap * weight * n["confidence"]
    if not grid.any():
        return
    for i, c in enumerate(analysis["chords"]):
        for step in (0, 3 if c["minor"] else 4, 7):
            grid[i, (c["root"] + step) % 12] += 0.45
    analysis["chords"] = listen._triads(grid)


def _lead_from_voice(voice, mix, beats):
    """Bridge vocal gaps of at least two beats with original instrumental cues."""
    combined = list(voice)
    mix_index, last = 0, 0.0
    for note in [*voice, {"t": beats, "d": 0}]:
        if note["t"] - last >= 2:
            while mix_index < len(mix) and mix[mix_index]["t"] < note["t"]:
                item = mix[mix_index]
                left = max(last, item["t"])
                right = min(note["t"], item["t"] + item["d"])
                if right > left:
                    combined.append(dict(item, t=left, d=right - left))
                mix_index += 1
        last = note["t"] + note["d"]
    return sorted(combined, key=lambda n: n["t"])


def _fallback(analysis, events):
    track = _track("melody", events, name="混音主旋律", program=53)
    # Explicitly label the accompaniment as a suggestion, not a recovered stem.
    notes = []
    for chord in analysis["chords"]:
        for degree in (0, 3 if chord["minor"] else 4, 7):
            notes.append(
                {
                    "t": chord["t"],
                    "d": 2.0,
                    "p": 48 + chord["root"] + degree,
                    "v": 54,
                    "confidence": 0.25,
                }
            )
    return [track, _track("harmony", notes, name="和声建议", program=0)]


def analyze(
    path: Path,
    bpm: float | None = None,
    *,
    offset: float | None = None,
    parts: dict[str, Path] | None = None,
    demucs: bool = False,
    workdir: Path | None = None,
) -> dict:
    """Analyze original audio and optional aligned stems on a shared grid.

    `offset` is a source timestamp in seconds. Times in every returned track
    are quarter-note beats relative to that point. Caller-owned files stay local.
    """
    path = Path(path)
    if bpm is not None and not 20 <= bpm <= 300:
        raise ValueError("速度应在 20–300 BPM 之间。")
    if path.suffix.lower() in listen._MIDI:
        if parts or demucs or offset:
            raise ValueError("MIDI 已含节拍与声部，请移除音频分轨设置。")
        return _midi_analysis(path, bpm)
    if path.suffix.lower() not in listen._AUDIO:
        raise ValueError("请导入支持的音频或 MIDI 文件。")
    if parts and demucs:
        raise ValueError("请在本地自动分离与导入已有分轨中选择一项。")
    if demucs and workdir is None:
        with tempfile.TemporaryDirectory() as folder:
            return analyze(path, bpm, offset=offset, demucs=True, workdir=Path(folder))

    warnings = []
    diagnostics = {
        "mode": "demucs" if demucs else ("stems" if parts else "mix"),
        "warnings": warnings,
        "bpmOverride": bpm is not None,
        "offsetOverride": offset is not None,
    }
    analysis = listen._audio(path, bpm, offset, diagnostics=diagnostics)
    bpm, offset, beats = analysis["bpm"], analysis["offset"], analysis["beats"]
    mixed = _events(analysis["melody"], diagnostics.pop("strengths"))
    if not diagnostics["bpmOverride"] and diagnostics["bpmConfidence"] < 0.15:
        warnings.append("节拍周期性较弱，请核对速度和第一拍。")
    if demucs:
        parts = separate(path, workdir)
    if not parts:
        warnings.append(
            "原曲为混音，只有旋律估计与和声建议。导入独立分轨或使用 Demucs 可获取更多声部。"
        )
        analysis.update(tracks=_fallback(analysis, mixed), diagnostics=diagnostics)
        return analysis
    if set(parts) - set(PARTS):
        raise ValueError("分轨名不受支持。")
    parts = {key: Path(value) for key, value in parts.items()}
    if any(p.suffix.lower() not in listen._AUDIO for p in parts.values()):
        raise ValueError("分轨需要音频文件。")
    session = None
    if (
        set(parts).intersection({"piano", "guitar", "other", "bass"})
        and pitch_available()
    ):
        try:
            session = _pitch_session()
        except Exception as exc:
            if not _engine_failure(exc):
                raise
            warnings.append("Basic Pitch 加载失败，已切换为本地频谱分析。")
    diagnostics["pitchedEngine"] = "basic-pitch" if session else "spectral"
    tracks = []
    for key in PARTS:
        if key not in parts:
            continue
        label = PARTS[key][0]
        use_pitch = session is not None and key not in ("drums", "vocals")
        rate = 22050 if use_pitch else listen.SR
        raw = listen._decode(parts[key], sr=rate, normalize=False)
        delta = abs(len(raw) / rate - diagnostics["duration"])
        if delta > 0.5:
            raise ValueError(
                f"{label}分轨与原曲相差 {delta:.2f} 秒，请对齐起点与时长。"
            )
        if delta > 0.08:
            warnings.append(f"{label}分轨时长与原曲略有差异，请复核同步。")
        mono = raw.mean(axis=1)
        del raw
        level = max(abs(float(mono.max())), abs(float(mono.min())))
        if level < 1e-5:
            warnings.append(f"{label}分轨接近静音，已略过。")
            continue
        mono /= level
        if key == "vocals":
            voice = {}
            try:
                vocals = listen._audio(
                    parts[key], bpm, offset, diagnostics=voice, vocals=True
                )
            except ValueError:
                warnings.append("人声分轨未检出连续音符，采用混音旋律。")
                continue
            notes = _events(vocals["melody"], voice["strengths"])
            notes = [
                dict(n, d=min(n["d"], beats - n["t"])) for n in notes if n["t"] < beats
            ]
        else:
            if key == "drums":
                events = _percussion(mono)
            elif use_pitch:
                try:
                    events = _network_notes(session, mono, key)
                except Exception as exc:
                    if not _engine_failure(exc):
                        raise
                    events = []
                if not events:
                    warnings.append(
                        f"{label}无法获得稳定模型结果，已切换为本地频谱分析。"
                    )
                    converted = signal.resample_poly(mono, listen.SR, rate)
                    events = _spectral_notes(converted, bpm, offset, key)
            else:
                events = _spectral_notes(mono, bpm, offset, key)
            voices = {"bass": 1, "guitar": 6, "other": 4}.get(key, 8)
            notes = _quantize(events, bpm, offset, beats, voices)
        del mono
        if not notes:
            warnings.append(f"{label}分轨没有检测到可用音符。")
            continue
        if len(notes) > 50_000:
            raise ValueError(f"{label}分轨超过 5 万音符，请分段导入。")
        tracks.append(_track(key, notes))
    _harmony_from_parts(analysis, tracks)
    if tracks and tracks[0]["id"] == "vocals":
        line = _lead_from_voice(tracks[0]["notes"], mixed, beats)
        analysis["melody"] = [{k: n[k] for k in ("t", "d", "p", "v")} for n in line]
        diagnostics["leadConfidence"] = round(
            float(np.mean([n["confidence"] for n in line])), 3
        )
    else:
        tracks.insert(0, _track("melody", mixed, name="混音主旋律", program=53))
    analysis.update(tracks=tracks, diagnostics=diagnostics)
    return analysis


def compare_notes(estimated, expected, bpm, tolerance_ms=100):
    """One-to-one, same-pitch onset matching for two beat-domain note lists."""
    if not 20 <= bpm <= 300 or not 0 <= tolerance_ms <= 500:
        raise ValueError("请检查速度与起音误差范围。")
    # Compare integer nanoseconds. An inclusive 100 ms boundary must not
    # reject exact ties after converting seconds to beats and back.
    window = round(tolerance_ms * 1_000_000)
    predicted, truth = defaultdict(list), defaultdict(list)
    for source, target in ((estimated, predicted), (expected, truth)):
        for n in source:
            target[n["p"]].append(round(n["t"] * 60_000_000_000 / bpm))
    # Pair the earliest feasible onsets. Matching is monotone and cannot
    # credit a single prediction for two consecutive attacks on the same key.
    errors = []
    for key, onsets in truth.items():
        hits = sorted(predicted[key])
        pos = 0
        for t in sorted(onsets):
            while pos < len(hits) and hits[pos] < t - window:
                pos += 1
            if pos < len(hits) and hits[pos] <= t + window:
                errors.append(abs(t - hits[pos]) / 1_000_000)
                pos += 1
    n = len(errors)
    return {
        "predicted": len(estimated),
        "reference": len(expected),
        "matches": n,
        "precision": round(n / max(1, len(estimated)), 4),
        "recall": round(n / max(1, len(expected)), 4),
        "f1": round(2 * n / max(1, len(estimated) + len(expected)), 4),
        "toleranceMs": tolerance_ms,
        "meanOnsetErrorMs": round(sum(errors) / n, 3) if n else None,
    }


def _reference_onsets(path, part, bpm, offset):
    """MIDI uses grid beats. A calibration JSON uses absolute source seconds."""
    if path.suffix.lower() != ".json":
        notes, _ = listen._read_midi(path, percussion=part == "drums")
        return [{"t": n.start, "p": n.pitch} for n in notes]
    if path.stat().st_size > 16 * 1024 * 1024:
        raise ValueError("校订记录超过 16 MB，请单独导出目标声部。")
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
        rows = payload["notes"][part or "vocals"]
        if not isinstance(rows, list) or not rows or len(rows) > 50_000:
            raise ValueError
        result = []
        for start, duration, pitch, velocity in rows:
            if (
                not isinstance(start, (int, float))
                or not 0 <= start <= listen.MAX_SECONDS
                or type(pitch) is not int
                or not 0 <= pitch <= 127
            ):
                raise ValueError
            result.append({"t": (start - offset) * bpm / 60, "p": pitch})
        return result
    except (KeyError, ValueError, TypeError, RecursionError) as exc:
        raise ValueError("请提供以原曲秒数记录的校订 JSON，并检查声部名称。") from exc


def _score_window(analysis, path, part, start_seconds, tolerance):
    bpm, offset = analysis["bpm"], analysis["offset"]
    if not 0 <= start_seconds < analysis["diagnostics"]["duration"]:
        raise ValueError("评测起点必须在录音范围内。")
    truth = _reference_onsets(path, part, bpm, offset)
    pred = analysis["melody"]
    if part:
        pred = next((t["notes"] for t in analysis["tracks"] if t["id"] == part), [])

    # Keep the time-window boundary independent of the model's inferred grid.
    def selected(notes):
        return [n for n in notes if offset + n["t"] * 60 / bpm >= start_seconds - 1e-9]

    result = compare_notes(selected(pred), selected(truth), bpm, tolerance)
    return {"bpm": bpm, "offset": offset, "startSeconds": start_seconds, **result}


def _main():
    parser = argparse.ArgumentParser(description="Iori 本地分轨与转谱模型")
    sub = parser.add_subparsers(dest="command", required=True)
    setup = sub.add_parser("fetch", help="下载并校验可选模型")
    setup.add_argument("--pitch-only", action="store_true", help="只下载 Basic Pitch")
    sub.add_parser("status", help="显示可选依赖与本地模型状态")
    evaluate = sub.add_parser(
        "evaluate", help="将单个音轨与校订 MIDI 或原曲秒数 JSON 比较"
    )
    evaluate.add_argument("source", type=Path)
    evaluate.add_argument("reference", type=Path)
    evaluate.add_argument("--bpm", type=float)
    evaluate.add_argument("--offset", type=float)
    evaluate.add_argument(
        "--start-seconds",
        type=float,
        default=0.0,
        help="原曲时间轴上统一的评测起点，不改变分析网格",
    )
    evaluate.add_argument("--part", choices=list(PARTS))
    evaluate.add_argument("--stem", type=Path)
    evaluate.add_argument("--tolerance", type=int, default=100)
    worker = sub.add_parser("_demix", help=argparse.SUPPRESS)
    worker.add_argument("path", type=Path)
    worker.add_argument("folder", type=Path)
    args = parser.parse_args()
    if args.command == "_demix":
        _demix(args.path, args.folder)
        return
    if args.command == "evaluate":
        if bool(args.part) != bool(args.stem):
            parser.error("请同时提供 --part 和 --stem，或两者都省略。")
        parts = {args.part: args.stem} if args.stem else None
        try:
            a = analyze(args.source, args.bpm, offset=args.offset, parts=parts)
            result = _score_window(
                a, args.reference, args.part, args.start_seconds, args.tolerance
            )
            print(json.dumps(result))
        except (ValueError, OSError) as exc:
            parser.error(str(exc))
        return
    if args.command == "fetch":
        for key in ["pitch"] if args.pitch_only else _MODELS:
            print(f"正在准备 {key} …", flush=True)
            try:
                _fetch(key)
            except (OSError, ValueError) as exc:
                parser.error(str(exc))
    print(json.dumps({"demucs": available(), "pitch": pitch_available()}))


if __name__ == "__main__":
    _main()
