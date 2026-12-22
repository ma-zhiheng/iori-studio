"""Offline piano playback and roll film. The only clock is beats * 60 / bpm."""

import io
import json
import math
import os
import shutil
import subprocess
import tempfile
import wave
from bisect import bisect_right
from functools import lru_cache
from pathlib import Path

import imageio_ffmpeg
import mido
import numpy as np
from PIL import Image, ImageColor, ImageDraw, ImageFont

SR = 44100
FPS = 30
PPQ = 480
TAIL = 0.8
COLORS = {"R": "#70e3cd", "L": "#ffc388", "R2": "#93b5ff", "L2": "#ed95af"}
TRACK = {"R": "Right", "L": "Left", "R2": "Secondo Right", "L2": "Secondo Left"}


def excerpt(score: dict, first: int, last: int) -> dict:
    """Render-only projection. Bar numbers are one-based and inclusive.

    Re-attack keys held across the cut. Pedal resonance from earlier bars is
    intentionally omitted so the excerpt can be played in isolation.
    """
    if not 1 <= first <= last <= 816:
        raise ValueError("请按照先后顺序选择有效小节。")
    left, right = (first - 1) * 4, last * 4
    if not score["notes"] or last > math.ceil(
        max(n["t"] + n["d"] for n in score["notes"]) / 4
    ):
        raise ValueError("选段超出钢琴谱的末小节。")
    notes = []
    for note in score["notes"]:
        start = max(left, note["t"])
        end = min(right, note["t"] + note["d"])
        if start < end:
            notes.append({**note, "t": start - left, "d": end - start})
    if not notes:
        raise ValueError("选段没有钢琴音符，请选择其他小节。")
    return {
        "title": score.get("title", ""),
        "bpm": score["bpm"],
        "settings": score["settings"],
        "notes": notes,
    }


def _events(score):
    """Resolve an overlapping retrigger of the same key inside one part."""
    result = []
    next_on = {}
    for n in sorted(score["notes"], key=lambda n: n["t"], reverse=True):
        key = n["hand"], n["p"]
        t = n["t"]
        off = min(t + n["d"], next_on.get(key, math.inf))
        if off > t:
            result.append((t, off, n["p"], n["v"], n["hand"]))
        next_on[key] = t
    if not result:
        raise ValueError("请先添加音符。")
    return result[::-1]


def _pedal_period(score):
    beats = score["settings"].get("pedal_beats", 2)
    if beats not in (1, 2, 4):
        raise ValueError("踏板周期应为 1、2 或 4 拍。")
    return beats


def _write_part(smf, name, program, channel, notes, period=0, end=0):
    part = smf.add_track(name)
    part.append(mido.Message("program_change", channel=channel, program=program))
    timed = []
    for t, off, p, v in notes:
        tick = round(t * PPQ)
        timed.append((tick, 2, "note_on", {"note": p, "velocity": v}))
        timed.append(
            (max(tick + 1, round(off * PPQ)), 0, "note_off", {"note": p, "velocity": 0})
        )
    if period:
        for a in range(0, end, period * PPQ):
            b = min(a + period * PPQ, end)
            timed.append(
                (min(a + 12, b - 1), 1, "control_change", {"control": 64, "value": 97})
            )
            timed.append((b, 1, "control_change", {"control": 64, "value": 0}))
    prev = 0
    for tick, _, msg, kwargs in sorted(timed, key=lambda e: e[:2]):
        part.append(mido.Message(msg, channel=channel, time=tick - prev, **kwargs))
        prev = tick


def _conductor(score):
    smf = mido.MidiFile(type=1, ticks_per_beat=PPQ, charset="utf-8")
    meta = smf.add_track("Iori Studio")
    meta.append(mido.MetaMessage("time_signature", numerator=4, denominator=4))
    meta.append(mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(score["bpm"])))
    return smf


def source_midi(score: dict) -> bytes:
    """The transcribed instrumental score before piano reduction, in GM order."""
    smf = _conductor(dict(score, bpm=score.get("sourceBpm") or score["bpm"]))
    channels = iter(c for c in range(16) if c != 9)
    for track in score.get("tracks", []):
        if not track["notes"]:
            continue
        channel = 9 if track.get("percussion") else next(channels, None)
        if channel is None:
            raise ValueError("单个 GM 文件最多支持 15 个独立的非打击乐声部。")
        notes = [(n["t"], n["t"] + n["d"], n["p"], n["v"]) for n in track["notes"]]
        _write_part(smf, track["name"], track.get("program", 0), channel, notes)
    if len(smf.tracks) == 1:
        raise ValueError("此项目没有原曲转录声部。")
    buf = io.BytesIO()
    smf.save(file=buf)
    return buf.getvalue()


def midi(score: dict) -> bytes:
    """SMF 1 with a conductor track and separately editable piano parts."""
    events = _events(score)
    smf = _conductor(score)
    end = round(PPQ * max(e[1] for e in events))
    duet = score["settings"]["mode"] == "duet"
    for channel, (hand, label) in enumerate(TRACK.items()):
        if not duet and channel >= 2:
            break
        period = _pedal_period(score) if score["settings"].get("pedal") else 0
        _write_part(
            smf, label, 0, channel, [e[:4] for e in events if e[4] == hand], period, end
        )
    buf = io.BytesIO()
    smf.save(file=buf)
    return buf.getvalue()


def _samples():
    """Local, user-owned piano strikes. No network or sample downloads."""
    folder = os.getenv("IORI_PIANO_SAMPLES")
    if not folder:
        return {}
    if not Path(folder).is_dir():
        raise ValueError("找不到 IORI_PIANO_SAMPLES 目录。")
    bank = {
        int(f.stem): f
        for f in Path(folder).iterdir()
        if f.suffix.lower() in {".wav", ".flac", ".mp3"}
        and f.stem.isdecimal()
        and 0 <= int(f.stem) <= 127
        and f.is_file()
    }
    if not bank:
        raise ValueError("IORI_PIANO_SAMPLES 目录需要以 MIDI 音高命名的单音文件。")
    return bank


def _strike(pitch, bank):
    """Return a sustained tone and a faster-decaying hammer component."""
    root = min(bank, key=lambda p: abs(p - pitch)) if bank else None
    if root is not None and abs(root - pitch) <= 6:
        raw = subprocess.check_output(
            [
                imageio_ffmpeg.get_ffmpeg_exe(),
                "-v",
                "error",
                "-nostdin",
                "-protocol_whitelist",
                "file,pipe",
                "-i",
                str(bank[root]),
                "-t",
                "9",
                "-ar",
                str(SR),
                "-ac",
                "1",
                "-f",
                "f32le",
                "-",
            ],
            timeout=20,
        )
        x = np.frombuffer(raw, dtype="<f4")
        peak = np.max(np.abs(x), initial=0)
        if peak > 1e-5:
            step = 2 ** ((pitch - root) / 12)
            first = max(0, np.argmax(np.abs(x) > 0.02 * peak) - 80)
            y = np.interp(np.arange(first, len(x), step), np.arange(len(x)), x)
            y = (y / peak).astype("f")
            fade = min(len(y), SR // 10)
            y[-fade:] *= np.linspace(1, 0, fade)
            return y, None

    # Inharmonic strings, slow beating between unisons, and a short felt attack.
    freq = 440 * 2 ** ((pitch - 69) / 12)
    t = np.arange(int(SR * min(7, 6 * (220 / freq) ** 0.45)), dtype=np.float32) / SR
    phase = 2 * math.pi * freq * t
    stiffness = 0.00012 * (1 + (freq / 850) ** 1.7)
    tone = np.zeros_like(t)
    hammer = np.zeros_like(t)
    for i, gain in enumerate(
        (1, 0.68, 0.4, 0.29, 0.22, 0.11, 0.08, 0.036, 0.04, 0.018, 0.016, 0.009), 1
    ):
        partial = i * math.sqrt(1 + stiffness * (i * i - 1))
        if partial * freq > SR * 0.45:
            break
        decay = 0.45 + freq / 880 + 0.29 * i + 0.12 * i * i
        # Stop building a partial once it has decayed by ~87 dB.
        limit = min(len(t), int(10 * SR / decay))
        phi = phase[:limit] * partial + 0.4 * i
        pair = 0.64 * np.sin(phi) + 0.36 * np.sin(phi * 1.0011)
        target = tone if i < 3 else hammer
        target[:limit] += gain * pair * np.exp(-t[:limit] * decay)
    # A short, pitch-dependent soundboard knock and felt noise.
    n = SR // 24
    noise = np.random.default_rng(pitch).standard_normal(n, dtype=np.float32)
    felt = np.convolve(noise, np.hanning(17) / 8, mode="same")
    hammer[:n] += (0.12 * felt + 0.05 * np.sin(t[:n] * (810 + 0.2 * freq))) * np.exp(
        -150 * t[:n]
    )
    attack = 1 - np.exp(-t * 750)
    return 0.56 * tone * attack, 0.56 * hammer * attack


def _soundfont(score, path, soundfont, total):
    """Call an optional system FluidSynth installation, without an audio device."""
    sf = Path(soundfont).expanduser().resolve()
    if not sf.is_file() or sf.suffix.lower() != ".sf2":
        raise ValueError("IORI_SOUNDFONT 需要指向本地 .sf2 钢琴音色库。")
    exe = shutil.which(os.getenv("IORI_FLUIDSYNTH_EXE", "fluidsynth"))
    if not exe:
        raise ValueError(
            "请安装 FluidSynth 并设置 IORI_FLUIDSYNTH_EXE，或取消 IORI_SOUNDFONT。"
        )
    with tempfile.TemporaryDirectory() as folder:
        raw = Path(folder) / "raw.wav"
        source = Path(folder) / "piano.mid"
        source.write_bytes(midi(score))
        args = [
            exe,
            "-ni",
            "-q",
            "-g",
            "0.5",
            "-r",
            str(SR),
            "-T",
            "wav",
            "-O",
            "s16",
            "-F",
            str(raw),
            str(sf),
            str(source),
        ]
        result = subprocess.run(
            args, check=False, capture_output=True, timeout=max(120, total / SR * 2)
        )
        if result.returncode or not raw.is_file():
            raise ValueError("FluidSynth 导出失败，请检查音色库和程序路径。")
        # FluidSynth appends a variable tail. Trim/pad to match the film, and
        # measure the peak without loading the full stereo track into memory.
        with wave.open(str(raw), "rb") as samples, wave.open(str(path), "wb") as dest:
            dest.setparams((2, 2, SR, 0, "NONE", "NONE"))
            if samples.getparams()[:3] != (2, 2, SR):
                raise ValueError("FluidSynth 应输出 44.1 kHz 双声道 16 位 PCM。")
            peak = 0
            while block := samples.readframes(SR):
                peak = max(
                    peak,
                    float(np.abs(np.frombuffer(block, dtype="<i2").astype("f")).max()),
                )
            if peak == 0:
                raise ValueError("当前 SF2 的默认钢琴音色未产生声音。")
            gain = min(4.0, 30200 / peak)
            samples.rewind()
            for pos in range(0, total, SR):
                n = min(SR, total - pos)
                block = samples.readframes(n).ljust(n * 4, b"\0")
                values = np.frombuffer(block, dtype="<i2").astype("f").reshape(-1, 2)
                fade = np.minimum(1.0, (total - 1 - pos - np.arange(n)) / (0.13 * SR))
                dest.writeframes(
                    (values * gain * fade[:, None]).astype("<i2").tobytes()
                )
    return total / SR


def _wav(score, path):
    """Overlap-add one small block at a time, even for a long four-hand piece."""
    events = _events(score)
    beat = 60 / score["bpm"]
    pedal = _pedal_period(score) if score["settings"].get("pedal") else 0
    end = max(e[1] for e in events)
    total = round((end * beat + TAIL) * SR)
    if soundfont := os.environ.get("IORI_SOUNDFONT"):
        return _soundfont(score, path, soundfont, total)
    bank = _samples()

    @lru_cache(maxsize=64)
    def get(pitch):
        return _strike(pitch, bank)

    block = 5 * SR
    # Include the longest sample, plus space for stereo reflections.
    mix = np.zeros((block + 14 * SR, 2), dtype="f")
    head = 0
    with wave.open(str(path), "wb") as out:
        out.setparams((2, 2, SR, 0, "NONE", "NONE"))
        for left in range(0, total, block):
            size = min(block, total - left)
            while head < len(events):
                t, off, p, v, _ = events[head]
                a = round(t * beat * SR) - left
                if a >= size:
                    break
                head += 1
                if pedal:
                    off = min(end, math.ceil(off / pedal) * pedal)
                tone, attack = get(p)
                hold = round((off - t) * beat * SR)
                gain = (v / 95) ** 1.48
                n = min(len(tone), hold + int(0.55 * SR))
                y = tone[:n].copy()
                if attack is not None:
                    y += attack[:n] * (v / 100)
                if hold < n:
                    y[hold:] *= np.exp(-np.arange(n - hold) / (0.085 * SR))
                pan = (p - 64) / 125
                for ch, weight in enumerate((1 - pan, 1 + pan)):
                    mix[a : a + n, ch] += y * (0.28 * gain * weight)
            # Cross-channel early room reflections. Read only dry samples.
            dry = mix[:size].copy()
            for delay, amount in (
                (0.029, 0.11),
                (0.043, 0.08),
                (0.079, 0.055),
                (0.143, 0.03),
            ):
                shift = round(SR * delay)
                mix[shift : shift + size] += amount * dry[:, ::-1]
            pcm = np.tanh(mix[:size] * 1.15)
            if left + size == total:
                k = min(size, int(0.12 * SR))
                pcm[-k:] *= np.linspace(1, 0, k)[:, None]
            out.writeframes((pcm * 30200).astype("<i2").tobytes())
            mix[:-size] = mix[size:]
            mix[-size:] = 0
    get.cache_clear()
    return total / SR


def mp3(score: dict, dest: Path) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        audio = Path(tmp) / "piano.wav"
        _wav(score, audio)
        subprocess.run(
            [
                imageio_ffmpeg.get_ffmpeg_exe(),
                "-v",
                "error",
                "-y",
                "-nostdin",
                "-i",
                str(audio),
                "-codec:a",
                "libmp3lame",
                "-b:a",
                "256k",
                "-f",
                "mp3",
                str(dest),
            ],
            check=True,
        )


def _type(size, cjk=False):
    fonts = (
        [
            "msyh.ttc",
            "simsun.ttc",
            "Hiragino Sans GB.ttc",
            "NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        ]
        if cjk
        else ["georgia.ttf", "DejaVuSerif.ttf", "Times New Roman.ttf"]
    )
    for name in fonts:
        try:
            return ImageFont.truetype(name, size=size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


class Roll:
    """Rasterize the score at a frame's exact time, independent of render speed."""

    def __init__(self, score, height):
        self.w, self.h = w, h = height * 16 // 9, height
        self.top, self.strike = round(h * 0.134), round(h * 0.802)
        self.beat = 60 / score["bpm"]
        self.events = _events(score)
        self.starts = [e[0] for e in self.events]
        self.longest = max(off - t for t, off, *_ in self.events)
        self.end = max(e[1] for e in self.events)
        self.window = 4.2 / self.beat
        self.unit = (self.strike - self.top) / self.window
        self.pad = round(w * 0.032)
        self.kw = (w - 2 * self.pad) / 52
        self.keys = {}
        self.black = []
        self.label = _type(round(h * 0.018))
        self.flare = {}
        self.inks = {
            hand: [
                tuple(
                    min(255, round(c * (0.65 + v / 250)))
                    for c in ImageColor.getrgb(color)
                )
                for v in range(128)
            ]
            for hand, color in COLORS.items()
        }
        width = int(0.046 * w)
        yy, xx = np.mgrid[-width:1, -width : width + 1]
        light = np.exp(-(xx**2 + 0.56 * yy**2) / (width * 0.47) ** 2)
        for color in COLORS.values():
            glow = Image.new("RGBA", (2 * width + 1, width + 1), color)
            glow.putalpha(Image.fromarray((light * 56).astype("uint8")))
            self.flare[color] = glow
        # Static piano and header are rasterized once, then copied per frame.
        bg = Image.new("RGB", (w, h), "#111c22")
        d = ImageDraw.Draw(bg)
        for y in range(self.top, self.strike):
            weight = (y - self.top) / (self.strike - self.top)
            d.line(
                (0, y, w, y),
                (14 + int(9 * weight), 24 + int(15 * weight), 30 + int(15 * weight)),
            )
        white = 0
        for p in range(21, 109):
            if p % 12 in (1, 3, 6, 8, 10):
                self.black.append(p)
                cx = self.pad + white * self.kw
                self.keys[p] = (round(cx - 0.31 * self.kw), round(cx + 0.31 * self.kw))
            else:
                x = self.pad + white * self.kw
                self.keys[p] = (round(x), round(x + self.kw) - 1)
                d.line(
                    (x, self.top, x, self.strike),
                    fill="#314348" if p % 12 == 0 else "#1f3036",
                )
                white += 1
                self._key(d, p)
        for p in self.black:
            self._key(d, p)
        d.line(
            (self.pad, self.strike - 2, w - self.pad, self.strike - 2),
            "#e2c69f",
            width=2,
        )
        d.line((self.pad, self.top, w - self.pad, self.top), "#37484e")
        title = " ".join(str(score.get("title", "")).split())[:128] or "Piano"
        title_font = _type(round(h * 0.048), not title.isascii())
        while (
            d.textlength(title, font=title_font)
            > (0.51 if score["settings"]["mode"] == "duet" else 0.70) * w
        ):
            title = title[:-2] + "…"

        def header(x, text, color):
            d.text((x, 0.029 * h), text, color, font=self.label, anchor="lt")

        header(self.pad, "I O R I    /    S T U D I O", "#a7bdbf")
        d.text((self.pad, 0.065 * h), title, "#f4f3ea", font=title_font, anchor="lt")
        duet = score["settings"]["mode"] == "duet"
        names = (
            ["PRIMO   R", "PRIMO   L", "SECONDO   R", "SECONDO   L"]
            if duet
            else ["RIGHT", "LEFT"]
        )
        x = w - self.pad
        for name, color in reversed(list(zip(names, COLORS.values()))):
            x -= d.textlength(name, font=self.label)
            d.text((x, 0.082 * h), name, "#d5e3df", font=self.label, anchor="lt")
            d.rounded_rectangle(
                (x - 0.018 * h, 0.081 * h, x - 0.009 * h, 0.098 * h), 2, fill=color
            )
            x -= 0.048 * h
        self.bg = bg

    def _key(self, d, pitch, tint=None):
        x, x2 = self.keys[pitch]
        y = self.strike
        dark = pitch in self.black
        y2 = round(y + self.kw * (3.14 if dark else 5.08))
        d.rounded_rectangle((x, y, x2, y2), 2, fill="#0b1216" if dark else "#90999a")
        shade = tint or ("#243036" if dark else "#ebeae2")
        d.rounded_rectangle((x, y + 1, x2 - 1, y2 - (2 if tint else 5)), 2, fill=shade)
        if dark:
            d.line((x + 2, y + 2, x + 2, y2 - 6), "#596368" if not tint else "#fff4dd")
        elif pitch % 12 == 0:
            d.text(
                ((x + x2) / 2, y2 - 18),
                f"C{pitch // 12 - 1}",
                "#545e61",
                font=self.label,
                anchor="mm",
            )

    def frame(self, seconds):
        t = seconds / self.beat
        canvas = self.bg.copy()
        d = ImageDraw.Draw(canvas)
        h, w, x = self.h, self.w, self.pad
        d.text(
            (w - x, 0.029 * h),
            f"{1 + int(min(t, self.end - 0.001) // 4):03d}   /   "
            f"{math.ceil(self.end / 4):03d}      /      {60 / self.beat:.1f} BPM",
            "#a7bdbf",
            font=self.label,
            anchor="rt",
        )
        d.line(
            (x, self.top, x + (w - 2 * x) * min(1, t / self.end), self.top),
            "#70e3cd",
            2,
        )
        for beat in range(math.ceil(t / 4) * 4, math.ceil(t + self.window), 4):
            y = round(self.strike - (beat - t) * self.unit)
            if y < self.strike - 4:
                d.line((x, y, w - x, y), "#384b4e")
                d.text(
                    (x - 7, y),
                    str(beat // 4 + 1),
                    "#859ea1",
                    font=self.label,
                    anchor="rm",
                )

        down = {}
        first = bisect_right(self.starts, t - self.longest)
        last = bisect_right(self.starts, t + self.window)
        for start, off, p, v, hand in self.events[first:last]:
            if off <= t:
                continue
            a, b = self.keys[p]
            color = COLORS[hand]
            y = max(self.top + 3, round(self.strike - (off - t) * self.unit))
            y2 = min(self.strike - 2, round(self.strike - (start - t) * self.unit) - 2)
            if start <= t:
                down[p] = color
            if y2 <= y:
                continue
            inset = 2 if p in self.black else round(self.kw * 0.18)
            fill = self.inks[hand][v]
            d.rounded_rectangle(
                (a + inset, y, b - inset, y2), min(4, (y2 - y) // 2), fill=fill
            )
            if y2 - y > 8:
                d.line((a + inset + 2, y + 4, a + inset + 2, y2 - 4), "#f1faf1")
        for p, color in down.items():
            a, b = self.keys[p]
            glow = self.flare[color]
            canvas.paste(
                glow, ((a + b - glow.width) // 2, self.strike - glow.height), glow
            )
            d.line((a + 3, self.strike - 3, b - 3, self.strike - 3), "#fff9e4", 4)
            if p not in self.black:
                self._key(d, p, color)
        for p in self.black:
            if p in down or p - 1 in down or p + 1 in down:
                self._key(d, p, down.get(p))
        return canvas


def video(score: dict, dest: Path, height: int = 720) -> None:
    """Stream RGB frames to H.264, avoiding a frame directory and A/V drift."""
    if height not in (720, 1080):
        raise ValueError("请选择 720p 或 1080p。")
    roll = Roll(score, height)
    with tempfile.TemporaryDirectory() as tmp:
        audio = Path(tmp) / "piano.wav"
        length = _wav(score, audio)
        cmd = [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-y",
            "-v",
            "error",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            f"{roll.w}x{height}",
            "-r",
            str(FPS),
            "-i",
            "-",
            "-i",
            str(audio),
            "-c:v",
            "libx264",
            "-threads",
            "4",
            "-preset",
            "veryfast",
            "-crf",
            "17",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
            "-f",
            "mp4",
            str(dest),
        ]
        with subprocess.Popen(cmd, stdin=subprocess.PIPE) as process:
            try:
                for i in range(math.ceil(length * FPS)):
                    process.stdin.write(roll.frame(i / FPS).tobytes())
                process.stdin.close()
                if process.wait():
                    raise RuntimeError("FFmpeg 未能输出视频。")
            except BaseException:
                process.kill()
                raise


def _blender_exe():
    override = os.environ.get("IORI_BLENDER_EXE")
    if override:
        return shutil.which(override)
    standard = (
        Path(os.environ.get("PROGRAMFILES", "C:/Program Files")) / "Blender Foundation"
    )
    candidates = [
        "/Applications/Blender.app/Contents/MacOS/Blender",
        *sorted(standard.glob("Blender */blender.exe"), reverse=True),
    ]
    return shutil.which("blender") or next(
        (str(p) for p in candidates if Path(p).is_file()), None
    )


def has_blender() -> bool:
    return _blender_exe() is not None


def _recital(score, dest, height, save):
    if height not in (720, 1080):
        raise ValueError("请选择 720p 或 1080p。")
    exe = _blender_exe()
    if not exe:
        raise ValueError("未找到 Blender，请在启动前设置 IORI_BLENDER_EXE。")
    engine = os.environ.get("IORI_BLENDER_ENGINE", "BLENDER_EEVEE").upper()
    if engine not in ("BLENDER_EEVEE", "CYCLES"):
        raise ValueError("IORI_BLENDER_ENGINE 支持 BLENDER_EEVEE 或 CYCLES。")
    samples = min(128, max(1, int(os.environ.get("IORI_BLENDER_SAMPLES", "8"))))
    beat = 60 / score["bpm"]
    events = [(t * beat, off * beat, p, v, h) for t, off, p, v, h in _events(score)]
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        wave_file = folder / "performance.wav"
        config = {
            "events": events,
            "length": _wav(score, wave_file),
            "fps": FPS,
            "height": height,
            "samples": samples,
            "engine": engine,
            "save": save,
        }
        (folder / "scene.json").write_text(json.dumps(config), encoding="utf-8")
        script = Path(__file__).with_name("visual_blender.py").resolve()
        cmd = [
            exe,
            "--background",
            "--factory-startup",
            "--disable-autoexec",
            "-noaudio",
            "--python-exit-code",
            "1",
            "--python",
            str(script),
            "--",
            str(folder),
        ]
        with (folder / "recital.log").open("wb") as log:
            result = subprocess.run(
                cmd,
                check=False,
                cwd=tmp,
                stdout=log,
                stderr=subprocess.STDOUT,
                timeout=max(180, config["length"] * FPS * 10),
            )
        output = folder / ("recital.blend" if save else "recital.mp4")
        if result.returncode or not output.exists() or not output.stat().st_size:
            detail = (folder / "recital.log").read_text(
                encoding="utf-8", errors="replace"
            )
            raise ValueError(
                "Blender 导出失败。请使用 Blender 5.3，或尝试 CYCLES。\n"
                + detail[-780:]
            )
        if save:
            shutil.copyfile(output, dest)
        else:
            subprocess.run(
                [
                    imageio_ffmpeg.get_ffmpeg_exe(),
                    "-v",
                    "error",
                    "-nostdin",
                    "-y",
                    "-i",
                    str(output),
                    "-i",
                    str(wave_file),
                    "-map",
                    "0:v:0",
                    "-map",
                    "1:a:0",
                    "-c:v",
                    "copy",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "192k",
                    "-movflags",
                    "+faststart",
                    "-f",
                    "mp4",
                    str(dest),
                ],
                check=True,
            )


def blend(score: dict, dest: Path, height: int = 1080) -> None:
    """Self-contained Blender project with packed audio and editable keyframes."""
    _recital(score, dest, height, save=True)


def blender_video(score: dict, dest: Path, height: int = 720) -> None:
    """Render the three-dimensional mechanical recital on this host."""
    _recital(score, dest, height, save=False)
