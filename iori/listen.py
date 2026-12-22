"""Small, CPU-only first pass from audio or MIDI to a 4/4 lead sheet.

The signal path is deterministic and runs locally. It estimates a *single*
salient voice, not instrument stems. All public times except offset are beats.
"""

from __future__ import annotations

import io
import math
import subprocess
import zipfile
from collections import defaultdict, deque
from pathlib import Path
from typing import NamedTuple
from xml.etree import ElementTree as ET

import imageio_ffmpeg
import mido
import numpy as np
from scipy import fft

from .phrases import extract_motifs

SR = 16_000
FPS = 50
MAX_SECONDS = 600
MAX_NOTE_BEATS = 2400
SUBDIVISIONS = 4
_AUDIO = {
    ".mp3": "mp3",
    ".flac": "flac",
    ".wav": "wav",
    ".m4a": "mov",
    ".aac": "aac",
    ".ogg": "ogg",
    ".opus": "ogg",
    ".aiff": "aiff",
    ".webm": "matroska",
}
_MIDI = {".mid", ".midi"}
_XML = {".musicxml", ".xml", ".mxl"}


class _Note(NamedTuple):
    start: float
    end: float
    pitch: int
    velocity: int
    part: tuple


def _decode(path: Path, *, sr: int = SR, normalize: bool = True) -> np.ndarray:
    # Explicit demuxer prevents guessing a playlist or fetching URLs in it.
    args = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-v",
        "error",
        "-nostdin",
        "-protocol_whitelist",
        "file",
        "-f",
        _AUDIO[path.suffix.lower()],
        "-i",
        str(path.resolve()),
        "-map",
        "0:a:0",
        "-t",
        str(MAX_SECONDS + 1),
        "-vn",
        "-ac",
        "2",
        "-ar",
        str(sr),
        "-f",
        "f32le",
        "pipe:1",
    ]
    try:
        out = subprocess.run(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=90,
            check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (subprocess.SubprocessError, OSError) as exc:
        raise ValueError("无法解码音频，请检查格式和文件完整性。") from exc
    raw = np.frombuffer(out.stdout, dtype="<f4").reshape(-1, 2)
    if len(raw) > MAX_SECONDS * sr:
        raise ValueError("单次分析支持最长 10 分钟音频，请分段导入。")
    if len(raw) < sr // 2 or not np.isfinite(raw).all():
        raise ValueError("音频过短或无效，请提供至少半秒的有效录音。")
    if not normalize:
        return raw
    peak = max(abs(float(raw.min())), abs(float(raw.max())))
    if peak < 1e-6:
        raise ValueError("没有检测到声音。")
    return raw / peak


def _features(audio: np.ndarray):
    """Stereo centre-biased harmonic salience, full-mix chroma and onset flux."""
    nfft = 4096
    window = np.hanning(1536).astype("f")
    samples = np.pad(audio, ((len(window) // 2, len(window) // 2), (0, 0)))
    frames = np.lib.stride_tricks.sliding_window_view(samples, len(window), axis=0)[
        :: SR // FPS
    ]
    pitches = np.arange(39, 94)
    fundamental = 440 * 2 ** ((pitches - 69) / 12)
    bins = fundamental[:, None] * np.arange(1, 7) * nfft / SR
    # Search a small tolerance band for detuned sources and singing vibrato.
    index = np.rint(bins[..., None] * [0.98, 1, 1.02]).astype(int)
    index = np.minimum(index, nfft // 2)
    weights = (bins < nfft // 2 - 1) * np.array([1, 0.71, 0.54, 0.41, 0.3, 0.2], "f")
    prior = np.exp(-0.5 * ((pitches - 68) / 16) ** 2).astype("f")
    freqs = np.arange(15, 350) * SR / nfft
    keys = np.rint(69 + 12 * np.log2(freqs / 440)).astype(int)
    chroma_map = np.eye(12, dtype="f")[keys % 12] * (220 / freqs[:, None]) ** 0.33
    chroma_map = chroma_map.astype("f")
    salience, chroma, bands = [], [], []
    for start in range(0, len(frames), 256):
        spec = fft.rfft(frames[start : start + 256] * window, n=nfft)
        mid = abs(spec[:, 0] + spec[:, 1])
        side = abs(spec[:, 0] - spec[:, 1])
        full = mid + 0.55 * side
        focused = (mid + 0.12 * side) * (0.18 + 0.82 * mid / (mid + side + 0.01))
        harmonic = np.sqrt(focused[:, index].max(axis=-1))
        strength = (harmonic * weights).sum(axis=2)
        # A missing fundamental is allowed, but avoid octave-down ghosts.
        strength *= 0.24 + 0.76 * np.minimum(
            1, harmonic[:, :, 0] / (0.33 * strength + 1e-6)
        )
        salience.append(strength * (0.28 + 0.72 * prior))
        peak = full[:, 15:350]
        peak = np.where((peak > full[:, 14:349]) & (peak >= full[:, 16:351]), peak, 0)
        chroma.append(peak @ chroma_map)
        bands.append(
            np.sqrt(
                np.add.reduceat(
                    full, [10, 25, 48, 84, 150, 270, 500, 850, 1300], axis=1
                )
            )
        )
    bands = np.concatenate(bands)
    bands /= np.maximum(0.001, np.percentile(bands, 96, axis=0))
    flux = np.maximum(0, bands - np.roll(bands, 2, axis=0)).mean(axis=1)
    flux[:2] = 0
    return pitches, np.concatenate(salience), np.concatenate(chroma), flux


def _tempo(flux: np.ndarray) -> float:
    """Combine Fourier periodicity with inter-onset lag to resolve subdivisions."""
    if len(flux) < 2 * FPS or flux.max() <= 1e-6:
        return 120.0
    nfft = 2**17
    spectrum = abs(fft.rfft(flux - flux.mean(), nfft))
    ac = fft.irfft(spectrum**2, nfft)[: 4 * FPS]
    ac = ac / max(1e-8, ac[0])
    speeds = np.arange(60.0, 190.0, 0.05)
    lag = FPS * 60 / speeds
    bins = np.arange(len(spectrum))
    power = sum(
        w * np.interp(h * nfft / lag, bins, spectrum)
        for h, w in ((1, 1), (2, 0.81), (3, 0.4), (4, 0.5))
    )
    corr = np.interp(lag, np.arange(len(ac)), ac) + 0.5 * np.interp(
        2 * lag, np.arange(len(ac)), ac
    )
    prior = np.exp(-0.5 * ((speeds - 112) / 58) ** 2)
    scores = (power / max(power.max(), 1e-6) + 0.72 * corr) * prior
    best = float(speeds[scores.argmax()])
    return float(round(best)) if abs(best - round(best)) < 0.19 else round(best, 2)


def _best_path(score: np.ndarray, cost: np.ndarray) -> np.ndarray:
    """Viterbi decoding with memory bounded by time × states."""
    trace = np.zeros(score.shape, dtype=np.uint8)
    acc = score[0]
    for i in range(1, len(score)):
        step = acc[:, None] - cost
        trace[i] = step.argmax(axis=0)
        acc = step.max(axis=0) + score[i]
    result = np.empty(len(score), dtype=int)
    result[-1] = acc.argmax()
    for i in range(len(score) - 1, 0, -1):
        result[i - 1] = trace[i, result[i]]
    return result


def _triads(chroma: np.ndarray) -> list[dict]:
    # Two beats per observation, major/minor vocabulary, chord-change penalty.
    template = np.zeros((24, 12))
    for i in range(24):
        template[i, (i + np.array([0, 4 if i < 12 else 3, 7])) % 12] = [1.12, 1, 0.9]
    # Remove the broadband noise pedestal before normalizing each cell.
    chroma = np.maximum(0, chroma - np.percentile(chroma, 25, axis=1, keepdims=True))
    chroma = chroma / np.maximum(1e-6, chroma.sum(axis=1, keepdims=True))
    likelihood = chroma @ template.T
    key = np.argmax(likelihood.sum(axis=0))
    scale = [0, 2, 4, 5, 7, 9, 11] if key < 12 else [0, 2, 3, 5, 7, 8, 10]
    likelihood += 0.009 * template[:, (key + np.array(scale)) % 12].sum(axis=1)
    chosen = _best_path(likelihood, 0.075 * (1 - np.eye(24)))
    return [
        {"t": i * 2, "root": int(j % 12), "minor": bool(j >= 12)}
        for i, j in enumerate(chosen)
    ]


def _phase(flux, salience, tick, duration):
    # Prefer beat phase over sub-beat phase when there is a quiet lead-in.
    # Never skip a significant pickup to get a tidier first bar.
    offset = 0.0
    for period in (4 * tick, tick):
        pulse = flux @ np.exp(2j * np.pi * np.arange(len(flux)) / (FPS * period))
        phase = (np.angle(pulse) * period / (2 * np.pi)) % period
        if min(phase, period - phase) < 0.025:
            break
        if (
            phase < duration - 0.25
            and salience[: round(phase * FPS)].max() < 0.1 * salience.max()
        ):
            offset = float(phase)
            break
    return offset


def _pulse_strength(flux, bpm):
    """Normalized onset autocorrelation, not a probability of correct tempo."""
    if len(flux) < FPS * 2:
        return 0.0
    env = flux - np.mean(flux)
    lag = round(FPS * 60 / bpm)
    if lag >= len(env):
        return 0.0
    a, b = env[lag:], env[:-lag]
    return round(
        float(
            np.clip((a @ b) / max(1e-8, np.linalg.norm(a) * np.linalg.norm(b)), 0, 1)
        ),
        3,
    )


def _audio(
    path: Path,
    bpm: float | None,
    offset: float | None = None,
    *,
    diagnostics: dict | None = None,
    vocals: bool = False,
) -> dict:
    audio = _decode(path)
    duration = len(audio) / SR
    pitch, salience, chroma, flux = _features(audio)
    bpm = bpm or _tempo(flux)
    tick = 60 / bpm / SUBDIVISIONS
    if offset is None:
        offset = _phase(flux, salience, tick, duration)
    if not 0 <= offset <= duration - 0.25:
        raise ValueError("第一拍的位置必须在录音内，且至少保留 0.25 秒。")
    count = max(1, round((len(audio) / SR - offset) / tick))
    cut = np.rint((offset + np.arange(count + 1) * tick) * FPS).astype(int)
    cut[-1] = len(salience)
    # Singing attacks often begin with an unpitched consonant. Look one frame
    # later for pitch evidence without changing the shared beat positions.
    if vocals:
        cut[:-1] = np.minimum(cut[:-1] + 1, len(salience) - 1)
    volume = salience.max(axis=1)
    level = max(1e-6, float(np.percentile(volume, 93)), 0.25 * float(volume.max()))
    if level < 0.01:
        raise ValueError("没有识别出可用的音高。")
    salience = salience / np.maximum(volume[:, None], 0.12 * level)
    score = np.add.reduceat(salience, cut[:-1], axis=0) / np.diff(cut)[:, None]
    energy = np.add.reduceat(volume, cut[:-1]) / np.diff(cut) / level
    # A separated vocal track contains residual backing bleed and breaths.
    rest = np.clip(1.6 - energy * (4 if vocals else 7), 0.17, 1.6)
    transition = np.abs(np.subtract.outer(pitch, pitch))
    cost = np.full((len(pitch) + 1, len(pitch) + 1), 0.11)
    cost[:-1, :-1] = (transition > 0) * (
        (0.055 if vocals else 0.05) + 0.009 * np.minimum(transition, 16)
    )
    cost[-1, -1] = 0
    line = _best_path(np.column_stack((score, rest)), cost)
    notes = []
    onset_threshold = max(np.percentile(flux, 86) * 1.7, 0.24 * flux.max())
    for i, state in enumerate(line):
        if state == len(pitch):
            continue
        p = int(pitch[state])
        start = cut[i]
        attack = (
            i > 0
            and flux[max(0, start - 1) : start + 3].max() > onset_threshold
            and volume[start : start + 3].max()
            > 1.12 * volume[max(0, start - 3) : start].min()
        )
        if (
            i
            and line[i - 1] == state
            and notes[-1]["d"] < 4
            and not (attack and notes[-1]["d"] >= 0.5)
        ):
            notes[-1]["d"] += 0.25
        else:
            notes.append(
                {
                    "t": i * 0.25,
                    "d": 0.25,
                    "p": p,
                    "v": min(112, round(42 + 52 * energy[i])),
                }
            )
    if not notes:
        raise ValueError("没有识别出连续音符。")
    beats = 4 * math.ceil(count / 16)
    seconds = np.arange(len(chroma)) / FPS
    cells = ((seconds - offset) * bpm / 120).astype(int)
    grid = np.zeros((beats // 2, 12))
    valid = seconds >= offset
    np.add.at(grid, cells[valid].clip(0, len(grid) - 1), chroma[valid])
    if diagnostics is not None:
        # Salience contrast and local energy flag notes for review. The scale
        # has no calibration against a population of recordings.
        second = np.partition(score, -2, axis=1)[:, -2]
        best = score[np.arange(len(line)), line.clip(max=len(pitch) - 1)]
        confidence = np.clip(
            0.38 + 0.32 * np.minimum(1, energy * 1.6) + 0.62 * (best - second),
            0.05,
            0.99,
        )
        strengths = []
        for note in notes:
            start = int(note["t"] * 4)
            end = start + int(note["d"] * 4)
            strengths.append(round(float(confidence[start:end].mean()), 3))
        diagnostics.update(
            duration=round(duration, 5),
            bpmConfidence=_pulse_strength(flux, bpm),
            strengths=strengths,
            leadConfidence=round(float(np.mean(strengths)), 3),
        )
    return {
        "bpm": bpm,
        "melody": notes,
        "chords": _triads(grid),
        "beats": beats,
        "offset": offset,
    }


class _MidiReader(io.BytesIO):
    """Bound consecutive high-bit bytes while mido reads variable integers."""

    _high = 0

    def read(self, size=-1):
        data = super().read(size)
        self._high = self._high + 1 if size == 1 and data and data[0] >= 128 else 0
        if self._high > 16:
            raise ValueError("非法的 MIDI 可变长度字段。")
        return data


def _read_midi(
    path: Path, *, tracks: dict | None = None, percussion: bool = False
) -> tuple[list[_Note], float]:
    if path.stat().st_size > 2_000_000:
        raise ValueError("MIDI 文件过大，请选取一个较短的乐段。")
    try:
        midi = mido.MidiFile(file=_MidiReader(path.read_bytes()))
    except Exception as exc:
        raise ValueError("MIDI 解析失败，请检查文件。") from exc
    if midi.type == 2 or midi.ticks_per_beat <= 0:
        raise ValueError("请使用以节拍为单位的标准 0 类或 1 类 MIDI。")
    notes = []
    tempos = []
    for track_no, track in enumerate(midi.tracks):
        tick = 0
        held = defaultdict(deque)
        programs = defaultdict(int)
        for msg in track:
            tick += msg.time
            if tick > 1_000_000 * midi.ticks_per_beat:
                raise ValueError("异常的 MIDI 时间范围。")
            if msg.type == "set_tempo" and msg.tempo > 0:
                tempos.append((tick, 60_000_000 / msg.tempo))
            if msg.type == "program_change":
                programs[msg.channel] = msg.program
            if msg.type not in ("note_on", "note_off"):
                continue
            key = (msg.channel, msg.note)
            if msg.type == "note_on" and msg.velocity:
                held[key].append((tick, msg.velocity))
            elif held[key]:
                start, vel = held[key].popleft()
                if tick > start and 21 <= msg.note <= 108:
                    note = _Note(
                        start / midi.ticks_per_beat,
                        tick / midi.ticks_per_beat,
                        msg.note,
                        vel,
                        (track_no, msg.channel),
                    )
                    if tracks is not None:
                        key = (track_no, msg.channel, programs[msg.channel])
                        if key not in tracks:
                            tracks[key] = {"name": track.name[:80], "events": []}
                        tracks[key]["events"].append(note)
                    if (msg.channel == 9) == percussion:
                        notes.append(note)
    if not notes:
        if percussion:
            raise ValueError("鼓组参考 MIDI 需要在第 10 通道包含打击乐。")
        raise ValueError("MIDI 中没有识别到有效的非打击乐音符。")
    tempo = min(tempos)[1] if tempos else 120.0
    return sorted(notes), round(max(20.0, min(tempo, 300.0)), 3)


def _midi(path: Path, bpm: float | None, tracks: dict | None = None) -> dict:
    notes, tempo = _read_midi(path, tracks=tracks)
    beats = 4 * math.ceil(max(n.end for n in notes) / 4)
    if beats > MAX_NOTE_BEATS or len(notes) > 50_000:
        raise ValueError("MIDI 超过 2400 拍或 5 万音符，请分段导入。")

    # Integrate notes over half-bars. A difference array handles long sustains.
    cells = np.zeros((beats // 2 + 1, 12))
    skyline = {}
    for note in notes:
        t = min(beats * 4 - 1, round(note.start * 4))
        if t not in skyline or note.pitch > skyline[t].pitch:
            skyline[t] = note
        lo, hi = int(note.start / 2), int(note.end / 2)
        weight = math.sqrt(note.velocity) * (1.3 if note.pitch < 55 else 1)
        pc = note.pitch % 12
        cells[lo, pc] += (2 - note.start % 2) * weight
        cells[hi, pc] -= (2 - note.end % 2) * weight
        cells[lo + 1, pc] += (note.start % 2) * weight
        if hi + 1 < len(cells):
            cells[hi + 1, pc] -= (note.end % 2) * weight
    harmony = _triads(np.maximum(0, cells.cumsum(axis=0)[:-1]))
    melody = []
    for t, note in skyline.items():
        if melody:
            prev = melody[-1]
            if prev["t"] + prev["d"] > t / 4:
                if note.pitch < prev["p"]:
                    continue
                prev["d"] = t / 4 - prev["t"]
        duration = min(256, max(1, round(note.end * 4) - t))
        melody.append(
            {"t": t / 4, "d": duration / 4, "p": note.pitch, "v": note.velocity}
        )
    return {
        "bpm": bpm or tempo,
        "melody": melody,
        "chords": harmony,
        "beats": beats,
        "offset": 0.0,
    }


def transcribe(
    path: Path, bpm: float | None = None, *, offset: float | None = None
) -> dict:
    """Estimate fixed-pulse lead notes and half-bar triads, or reduce a MIDI.

    Specify bpm to override tempo detection. MIDI uses its first tempo by default
    and preserves symbolic beat positions. Audio offsets are in source seconds.
    """
    path = Path(path)
    if bpm is not None:
        bpm = float(bpm)
        if not 20 <= bpm <= 300:
            raise ValueError("速度应在 20–300 BPM 之间。")
    suffix = path.suffix.lower()
    if suffix in _MIDI:
        if offset:
            raise ValueError("MIDI 已有节拍位置，不使用录音偏移。")
        return _midi(path, bpm)
    if suffix in _AUDIO:
        return _audio(path, bpm, offset)
    raise ValueError("请导入支持的音频或 MIDI 文件。")


def _xml_bytes(path: Path) -> bytes:
    limit = 12_000_000
    if path.stat().st_size > limit:
        raise ValueError("参考乐谱过大，请选择较短的片段。")
    if path.suffix.lower() != ".mxl":
        return path.read_bytes()
    # No filesystem extraction. Read only the score, not images or metadata.
    with zipfile.ZipFile(path) as archive:
        for item in archive.infolist():
            name = item.filename.lower()
            if name.startswith("meta-inf/") or not name.endswith((".musicxml", ".xml")):
                continue
            if item.file_size > limit:
                raise ValueError("解压后的乐谱超过 12 MB。")
            with archive.open(item) as src:
                return src.read(limit)
    raise ValueError("MXL 内没有找到乐谱。")


def _read_xml(path: Path) -> list[_Note]:
    data = _xml_bytes(path)
    if b"<!ENTITY" in data.upper() or b"\x00" in data:
        raise ValueError("仅支持不含自定义实体的 UTF-8 MusicXML。")
    notes = []
    steps = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
    divisions = 1
    part = 0
    elapsed = 0.0
    for event, elem in ET.iterparse(io.BytesIO(data), events=("start", "end")):
        tag = elem.tag = elem.tag.split("}")[-1]
        if event == "start":
            if tag == "part":
                part += 1
                divisions = 1
                elapsed = 0.0
            if tag == "score-timewise":
                raise ValueError("请以 score-partwise 格式保存 MusicXML。")
            continue
        if tag != "measure":
            continue
        cursor = last = stop = elapsed
        for item in elem:
            if item.tag == "attributes":
                divisions = max(1, int(item.findtext("divisions", str(divisions))))
                continue
            if item.tag not in ("forward", "backup", "note"):
                continue
            duration = max(0, int(item.findtext("duration", "0"))) / divisions
            if item.tag == "backup":
                cursor = max(elapsed, cursor - duration)
            elif item.tag == "forward":
                cursor += duration
            else:
                if item.find("chord") is None:
                    last = cursor
                    cursor += duration
                pitch = item.find("pitch")
                if duration > 0 and pitch is not None:
                    pc = steps[pitch.findtext("step")]
                    p = (
                        (1 + int(pitch.findtext("octave"))) * 12
                        + pc
                        + round(float(pitch.findtext("alter", "0")))
                    )
                    if 21 <= p <= 108:
                        staff = item.findtext("staff", "1")
                        notes.append(_Note(last, last + duration, p, 80, (part, staff)))
            stop = max(stop, cursor)
        elapsed = stop
        elem.clear()
    if not notes:
        raise ValueError("MusicXML 中没有找到有效音符。")
    return notes


def extract_reference(path: Path) -> dict:
    """Describe notation, with no raw melodic sequence in the returned profile.

    Span is the 75th percentile of per-part one-beat pitch envelopes. Arpeggio
    measures the share of onsets in rapid, spaced-out single-note movement.
    MusicXML velocities default to 80 when deriving these symbolic descriptors.
    """
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix in _MIDI:
        notes = _read_midi(path)[0]
    elif suffix in _XML:
        try:
            notes = _read_xml(path)
        except (
            zipfile.BadZipFile,
            ET.ParseError,
            KeyError,
            TypeError,
            OverflowError,
            RuntimeError,
            NotImplementedError,
            EOFError,
        ) as exc:
            raise ValueError("无法解析参考乐谱，请检查 MusicXML 格式。") from exc
    else:
        raise ValueError("参考谱支持 MIDI、MusicXML 或 MXL 文件。")
    beats = max(1.0, max(n.end for n in notes) - min(n.start for n in notes))
    groups = defaultdict(list)
    envelopes = defaultdict(list)
    for note in notes:
        groups[note.part, round(note.start * 12)].append(note.pitch)
        envelopes[note.part, int(note.start)].append(note.pitch)
    motion = 0
    previous = {}
    for (part, tick), keys in sorted(groups.items()):
        if part in previous:
            last, pitches = previous[part]
            if (
                len(pitches) == len(keys) == 1
                and tick - last <= 9
                and abs(pitches[0] - keys[0]) >= 3
            ):
                motion += 1
        previous[part] = (tick, keys)
    spans = [max(keys) - min(keys) for keys in envelopes.values()]
    return {
        "name": path.stem,
        "density": round(len(notes) / beats, 3),
        "span": round(float(np.percentile(spans, 75)), 2),
        "velocity": round(sum(n.velocity for n in notes) / len(notes)),
        "arpeggio": round(motion / len(groups), 3),
        "motifs": extract_motifs(notes),
    }
