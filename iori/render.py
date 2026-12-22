"""Offline piano playback and roll film. The only clock is beats * 60 / bpm."""
import io
import math
import os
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


def midi(score: dict) -> bytes:
    """SMF 1 with a conductor track and separately editable piano parts."""
    events = _events(score)
    smf = mido.MidiFile(type=1, ticks_per_beat=PPQ)
    meta = smf.add_track("Iori Studio")
    meta.append(mido.MetaMessage("time_signature", numerator=4, denominator=4))
    meta.append(mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(score["bpm"])))
    end = round(PPQ * max(e[1] for e in events))
    duet = score["settings"]["mode"] == "duet"
    for channel, (hand, label) in enumerate(TRACK.items()):
        if not duet and channel >= 2:
            break
        part = smf.add_track(label)
        part.append(mido.Message("program_change", channel=channel, program=0))
        timed = []
        for t, off, p, v, h in events:
            if h == hand:
                timed.append((round(t*PPQ), 2, "note_on", dict(note=p, velocity=v)))
                timed.append((round(off*PPQ), 0, "note_off", dict(note=p, velocity=0)))
        if score["settings"].get("pedal"):
            for a in range(0, end, 2 * PPQ):
                b = min(a + 2 * PPQ, end)
                timed.append((a + 12, 1, "control_change", dict(control=64, value=97)))
                timed.append((b, 1, "control_change", dict(control=64, value=0)))
        prev = 0
        for tick, _, msg, kwargs in sorted(timed, key=lambda e: e[:2]):
            part.append(mido.Message(msg, channel=channel, time=tick - prev, **kwargs))
            prev = tick
    buf = io.BytesIO()
    smf.save(file=buf)
    return buf.getvalue()


def _samples():
    """Local, user-owned piano strikes. No network or sample downloads."""
    folder = os.getenv("IORI_PIANO_SAMPLES")
    if not folder:
        return {}
    bank = {int(f.stem): f for f in Path(folder).iterdir()
            if f.suffix.lower() in {".wav", ".flac", ".mp3"} and f.stem.isdecimal()
            and 0 <= int(f.stem) <= 127 and f.is_file()}
    if not bank:
        raise ValueError("IORI_PIANO_SAMPLES 目录需要以 MIDI 音高命名的单音文件。")
    return bank


def _strike(pitch, bank):
    """Return a sustained tone and a faster-decaying hammer component."""
    root = min(bank, key=lambda p: abs(p - pitch)) if bank else None
    if root is not None and abs(root - pitch) <= 6:
        raw = subprocess.check_output([
            imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-nostdin",
            "-protocol_whitelist", "file,pipe", "-i", str(bank[root]), "-t", "9",
            "-ar", str(SR), "-ac", "1", "-f", "f32le", "-"
        ], timeout=20)
        x = np.frombuffer(raw, dtype="<f4")
        peak = np.max(np.abs(x), initial=0)
        if peak > 1e-5:
            step = 2 ** ((pitch - root) / 12)
            first = max(0, np.argmax(np.abs(x) > 0.02 * peak) - 80)
            y = np.interp(np.arange(first, len(x), step), np.arange(len(x)), x)
            y = (y / peak).astype("f")
            fade = min(len(y), SR//10)
            y[-fade:] *= np.linspace(1, 0, fade)
            return y, None

    # Inharmonic strings, slow beating between unisons, and a short felt attack.
    freq = 440 * 2 ** ((pitch - 69) / 12)
    t = np.arange(int(SR * min(7, 6 * (220 / freq)**0.45)), dtype=np.float32) / SR
    phase = 2 * math.pi * freq * t
    stiffness = 0.00012 * (1 + (freq / 850)**1.7)
    tone = np.zeros_like(t)
    hammer = np.zeros_like(t)
    for i, gain in enumerate((1, .68, .4, .29, .22, .11, .08, .036, .04, .018), 1):
        partial = i * math.sqrt(1 + stiffness * (i*i - 1))
        if partial * freq > SR * .45:
            break
        phi = phase * partial + .4 * i
        decay = .45 + freq / 880 + .29 * i + .12 * i*i
        pair = .64 * np.sin(phi) + .36 * np.sin(phi * 1.0011)
        target = tone if i < 3 else hammer
        target += gain * pair * np.exp(-t * decay)
    attack = 1 - np.exp(-t * 750)
    return .56 * tone * attack, .56 * hammer * attack


def _wav(score, path):
    """Overlap-add one small block at a time, even for a long four-hand piece."""
    events = _events(score)
    beat = 60 / score["bpm"]
    pedal = score["settings"].get("pedal")
    end = max(e[1] for e in events)
    total = round((end * beat + TAIL) * SR)
    bank = _samples()

    @lru_cache(maxsize=64)
    def get(pitch):
        return _strike(pitch, bank)

    block = 5 * SR
    # Include the longest sample, plus space for stereo reflections.
    mix = np.zeros((block + 14*SR, 2), dtype="f")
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
                    off = min(end, math.ceil(off / 2) * 2)
                tone, attack = get(p)
                hold = round((off - t) * beat * SR)
                gain = (v / 95) ** 1.48
                n = min(len(tone), hold + int(.55 * SR))
                y = tone[:n].copy()
                if attack is not None:
                    y += attack[:n] * (v / 100)
                if hold < n:
                    y[hold:] *= np.exp(-np.arange(n - hold) / (.085 * SR))
                pan = (p - 64) / 125
                for ch, weight in enumerate((1 - pan, 1 + pan)):
                    mix[a:a+n, ch] += y * (.28 * gain * weight)
            # Cross-channel early room reflections. Read only dry samples.
            dry = mix[:size].copy()
            for delay, amount in ((.029, .11), (.043, .08), (.079, .055), (.143, .03)):
                shift = round(SR * delay)
                mix[shift:shift+size] += amount * dry[:, ::-1]
            pcm = np.tanh(mix[:size] * 1.15)
            if left + size == total:
                k = min(size, int(.12 * SR))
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
        subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-y",
                        "-nostdin", "-i", str(audio), "-codec:a", "libmp3lame",
                        "-b:a", "256k", "-f", "mp3", str(dest)], check=True)


def _type(size, cjk=False):
    fonts = (["msyh.ttc", "simsun.ttc", "Hiragino Sans GB.ttc", "NotoSansCJK-Regular.ttc",
              "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"] if cjk else
             ["georgia.ttf", "DejaVuSerif.ttf", "Times New Roman.ttf"])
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
        self.top, self.strike = round(h * .134), round(h * .802)
        self.beat = 60 / score["bpm"]
        self.events = _events(score)
        self.starts = [e[0] for e in self.events]
        self.longest = max(off-t for t, off, *_ in self.events)
        self.end = max(e[1] for e in self.events)
        self.window = 4.2 / self.beat
        self.unit = (self.strike - self.top) / self.window
        self.pad = round(w * .032)
        self.kw = (w - 2*self.pad) / 52
        self.keys = {}
        self.black = []
        self.label = _type(round(h * .018))
        self.flare = {}
        width = int(.046*w)
        yy, xx = np.mgrid[-width:1, -width:width+1]
        light = np.exp(-(xx**2 + .56*yy**2)/(width*.47)**2)
        for color in COLORS.values():
            glow = Image.new("RGBA", (2*width+1, width+1), color)
            glow.putalpha(Image.fromarray((light * 56).astype("uint8")))
            self.flare[color] = glow
        # Static piano and header are rasterized once, then copied per frame.
        bg = Image.new("RGB", (w, h), "#111c22")
        d = ImageDraw.Draw(bg)
        for y in range(self.top, self.strike):
            weight = (y - self.top) / (self.strike - self.top)
            d.line((0, y, w, y), (14+int(9*weight), 24+int(15*weight), 30+int(15*weight)))
        white = 0
        for p in range(21, 109):
            if p % 12 in (1, 3, 6, 8, 10):
                self.black.append(p)
                cx = self.pad + white * self.kw
                self.keys[p] = (round(cx - .31*self.kw), round(cx + .31*self.kw))
            else:
                x = self.pad + white * self.kw
                self.keys[p] = (round(x), round(x+self.kw) - 1)
                d.line((x, self.top, x, self.strike), fill="#314348" if p % 12 == 0 else "#1f3036")
                white += 1
                self._key(d, p)
        for p in self.black:
            self._key(d, p)
        d.line((self.pad, self.strike-2, w-self.pad, self.strike-2), "#e2c69f", width=2)
        d.line((self.pad, self.top, w-self.pad, self.top), "#37484e")
        title = " ".join(str(score.get("title", "")).split())[:128] or "Piano"
        title_font = _type(round(h * .048), not title.isascii())
        while d.textlength(title, font=title_font) > (.51 if score["settings"]["mode"] == "duet" else .70)*w:
            title = title[:-2] + "…"
        def header(x, text, color):
            d.text((x, .029*h), text, color, font=self.label, anchor="lt")
        header(self.pad, "I O R I    /    S T U D I O", "#a7bdbf")
        d.text((self.pad, .065*h), title, "#f4f3ea", font=title_font, anchor="lt")
        duet = score["settings"]["mode"] == "duet"
        names = ["PRIMO   R", "PRIMO   L", "SECONDO   R", "SECONDO   L"] if duet else ["RIGHT", "LEFT"]
        x = w-self.pad
        for name, color in reversed(list(zip(names, COLORS.values()))):
            x -= d.textlength(name, font=self.label)
            d.text((x, .082*h), name, "#d5e3df", font=self.label, anchor="lt")
            d.rounded_rectangle((x-.018*h, .081*h, x-.009*h, .098*h), 2, fill=color)
            x -= .048*h
        self.bg = bg

    def _key(self, d, pitch, tint=None):
        x, x2 = self.keys[pitch]
        y = self.strike
        dark = pitch in self.black
        y2 = round(y + self.kw * (3.14 if dark else 5.08))
        d.rounded_rectangle((x, y, x2, y2), 2, fill="#0b1216" if dark else "#90999a")
        shade = tint or ("#243036" if dark else "#ebeae2")
        d.rounded_rectangle((x, y+1, x2-1, y2-(2 if tint else 5)), 2, fill=shade)
        if dark:
            d.line((x+2, y+2, x+2, y2-6), "#596368" if not tint else "#fff4dd")
        elif pitch % 12 == 0:
            d.text(((x+x2)/2, y2-18), f"C{pitch//12-1}", "#545e61", font=self.label, anchor="mm")

    def frame(self, seconds):
        t = seconds / self.beat
        canvas = self.bg.copy()
        d = ImageDraw.Draw(canvas)
        h, w, x = self.h, self.w, self.pad
        d.text((w-x, .029*h), f"{1 + int(min(t, self.end - .001) // 4):03d}   /   "
               f"{math.ceil(self.end / 4):03d}      /      {60/self.beat:.1f} BPM",
               "#a7bdbf", font=self.label, anchor="rt")
        d.line((x, self.top, x+(w-2*x)*min(1, t/self.end), self.top), "#70e3cd", 2)
        for beat in range(math.ceil(t / 4) * 4, math.ceil(t + self.window), 4):
            y = round(self.strike - (beat - t) * self.unit)
            if y < self.strike-4:
                d.line((x, y, w-x, y), "#384b4e")
                d.text((x-7, y), str(beat//4 + 1), "#859ea1", font=self.label, anchor="rm")

        down = {}
        first = bisect_right(self.starts, t - self.longest)
        last = bisect_right(self.starts, t + self.window)
        for start, off, p, v, hand in self.events[first:last]:
            if off <= t:
                continue
            a, b = self.keys[p]
            color = COLORS[hand]
            y = max(self.top+3, round(self.strike - (off - t)*self.unit))
            y2 = min(self.strike-2, round(self.strike - (start - t)*self.unit) - 2)
            if start <= t:
                down[p] = color
            if y2 <= y:
                continue
            inset = 2 if p in self.black else round(self.kw * .18)
            fill = tuple(min(255, round(c * (.65 + v/250))) for c in ImageColor.getrgb(color))
            d.rounded_rectangle((a+inset, y, b-inset, y2), min(4, (y2-y)//2), fill=fill)
            if y2-y > 8:
                d.line((a+inset+2, y+4, a+inset+2, y2-4), "#f1faf1")
        for p, color in down.items():
            a, b = self.keys[p]
            glow = self.flare[color]
            canvas.paste(glow, ((a+b-glow.width)//2, self.strike-glow.height), glow)
            d.line((a+3, self.strike-3, b-3, self.strike-3), "#fff9e4", 4)
            if p not in self.black:
                self._key(d, p, color)
        for p in self.black:
            if p in down or p-1 in down or p+1 in down:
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
        cmd = [imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-v", "error",
               "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{roll.w}x{height}",
               "-r", str(FPS), "-i", "-", "-i", str(audio), "-c:v", "libx264",
               "-threads", "4", "-preset", "veryfast", "-crf", "17", "-pix_fmt",
               "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
               "-f", "mp4", str(dest)]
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
