"""Exercise real codecs on a tiny, original four-hand phrase."""
import io
import subprocess

import imageio_ffmpeg
import mido
import numpy as np
import pytest

from iori import render


@pytest.fixture
def score(monkeypatch):
    monkeypatch.delenv("IORI_PIANO_SAMPLES", raising=False)
    parts = [("L2", 38), ("R2", 45), ("L", 58), ("R", 65)]
    notes = [dict(hand=hand, p=p, t=i / 4, d=.5, v=80, id=str(i))
             for i, (hand, p) in enumerate(parts)]
    return dict(title="Morning", bpm=120, notes=notes, settings=dict(pedal=True, mode="duet"))


def test_midi_is_multitrack_with_sustain(score):
    smf = mido.MidiFile(file=io.BytesIO(render.midi(score)))
    assert len(smf.tracks) == 5
    assert smf.length == pytest.approx(.625)
    for channel, part in enumerate(smf.tracks[1:]):
        assert {m.channel for m in part if not m.is_meta} == {channel}
        assert [m.value for m in part if m.type == "control_change"] == [97, 0]
        assert [m.velocity for m in part if m.type == "note_on"] == [80]


def test_midi_corrects_overlapping_restrikes_and_keeps_input(score):
    score["settings"]["pedal"] = False
    score["notes"].append({**score["notes"][0], "t": .25})
    smf = mido.MidiFile(file=io.BytesIO(render.midi(score)))
    assert not any(m.type == "control_change" for m in smf)
    assert [(m.type, m.time) for m in smf.tracks[-1] if m.type.startswith("note_")] == [
        ("note_on", 0), ("note_off", 120), ("note_on", 0), ("note_off", 240)]
    assert score["notes"][0]["d"] == .5


def test_real_audio_and_hd_video(tmp_path, score):
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    audio, film = tmp_path / "piano.mp3", tmp_path / "piano.mp4"
    render.mp3(score, audio)
    render.video(score, film)
    for file in (audio, film):
        raw = subprocess.check_output([ff, "-v", "error", "-i", str(file), "-map",
                                       "0:a:0", "-f", "f32le", "-"])
        stereo = np.frombuffer(raw, dtype="<f4").reshape(-1, 2)
        assert len(stereo) / render.SR == pytest.approx(.625 + render.TAIL, abs=.04)
        assert .005 < stereo.std() < .6
    frames = imageio_ffmpeg.read_frames(str(film))
    try:
        assert next(frames)["size"] == (1280, 720)
        assert len(next(frames)) == 1280 * 720 * 3
    finally:
        frames.close()


def test_invalid_resolution(score, tmp_path):
    with pytest.raises(ValueError):
        render.video(score, tmp_path / "test.mp4", 800)
