"""Exercise real codecs on a tiny, original four-hand phrase."""

import io
import json
import os
import subprocess
import sys
import wave

import imageio_ffmpeg
import mido
import numpy as np
import pytest

from iori import recital, render
from iori.fingering import Hand, X, depression, restrikes, travel


@pytest.fixture
def score(monkeypatch):
    monkeypatch.delenv("IORI_PIANO_SAMPLES", raising=False)
    monkeypatch.delenv("IORI_SOUNDFONT", raising=False)
    parts = [("L2", 38), ("R2", 45), ("L", 58), ("R", 65)]
    notes = [
        {"hand": hand, "p": p, "t": i / 4, "d": 0.5, "v": 80, "id": str(i)}
        for i, (hand, p) in enumerate(parts)
    ]
    return {
        "title": "Morning",
        "bpm": 120,
        "notes": notes,
        "settings": {"pedal": True, "mode": "duet"},
    }


def test_midi_is_multitrack_with_sustain(score):
    smf = mido.MidiFile(file=io.BytesIO(render.midi(score)))
    assert len(smf.tracks) == 5
    assert smf.length == pytest.approx(0.625)
    for channel, part in enumerate(smf.tracks[1:]):
        assert {m.channel for m in part if not m.is_meta} == {channel}
        assert [m.value for m in part if m.type == "control_change"] == [97, 0]
        assert [m.velocity for m in part if m.type == "note_on"] == [80]


def test_midi_corrects_overlapping_restrikes_and_keeps_input(score):
    score["settings"]["pedal"] = False
    score["notes"].append({**score["notes"][0], "t": 0.25})
    smf = mido.MidiFile(file=io.BytesIO(render.midi(score)))
    assert not any(m.type == "control_change" for m in smf)
    assert [(m.type, m.time) for m in smf.tracks[-1] if m.type.startswith("note_")] == [
        ("note_on", 0),
        ("note_off", 120),
        ("note_on", 0),
        ("note_off", 240),
    ]
    assert score["notes"][0]["d"] == 0.5


def test_real_audio_and_hd_video(tmp_path, score):
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    audio, film = tmp_path / "piano.mp3", tmp_path / "piano.mp4"
    render.mp3(score, audio)
    render.video(score, film)
    for file in (audio, film):
        raw = subprocess.check_output(
            [ff, "-v", "error", "-i", str(file), "-map", "0:a:0", "-f", "f32le", "-"]
        )
        stereo = np.frombuffer(raw, dtype="<f4").reshape(-1, 2)
        assert len(stereo) / render.SR == pytest.approx(0.625 + render.TAIL, abs=0.04)
        assert 0.005 < stereo.std() < 0.6
    frames = imageio_ffmpeg.read_frames(str(film))
    try:
        assert next(frames)["size"] == (1280, 720)
        assert len(next(frames)) == 1280 * 720 * 3
    finally:
        frames.close()


def test_invalid_resolution(score, tmp_path):
    with pytest.raises(ValueError):
        render.video(score, tmp_path / "test.mp4", 800)


def test_missing_soundfont_is_not_silently_ignored(score, tmp_path, monkeypatch):
    monkeypatch.setenv("IORI_SOUNDFONT", str(tmp_path / "missing.sf2"))
    with pytest.raises(ValueError, match="SOUNDFONT"):
        render.mp3(score, tmp_path / "test.mp3")


def test_local_sample_is_tuned_to_nearby_keys(score, tmp_path, monkeypatch):
    # A4 sample supplied by the user. The result for C5 must be three semitones up.
    signal = np.sin(2 * np.pi * 440 * np.arange(44100) / 44100)
    with wave.open(str(tmp_path / "69.wav"), "wb") as f:
        f.setparams((1, 2, 44100, 0, "NONE", "NONE"))
        f.writeframes((signal * 18000).astype("<i2").tobytes())
    monkeypatch.setenv("IORI_PIANO_SAMPLES", str(tmp_path))
    y, attack = render._strike(72, render._samples())
    assert attack is None
    peak = np.argmax(np.abs(np.fft.rfft(y)))
    assert peak * render.SR / len(y) == pytest.approx(523.25, abs=1.5)


def test_key_rebounds_between_adjacent_attacks():
    repeated = [(i / 10, (i + 1) / 10, 63, 88, "R") for i in range(5)]
    moves = restrikes(repeated)
    depth = dict(depression([(t, off, h) for t, off, _, _, h in moves]))
    for on, off, *_ in repeated:
        assert depth[on] == 1
        if off < 0.5:
            assert any(on < t < off and value == 0 for t, value in depth.items())


def test_source_preserves_tempo_instruments_and_drums(score):
    score["sourceBpm"] = 83
    score["tracks"] = [
        {
            "name": "吉他",
            "program": 24,
            "percussion": False,
            "notes": score["notes"][:2],
        },
        {
            "name": "Drums",
            "program": 0,
            "percussion": True,
            "notes": score["notes"][2:],
        },
    ]
    mid = mido.MidiFile(file=io.BytesIO(render.source_midi(score)), charset="utf-8")
    assert mid.tracks[1].name == "吉他"
    assert {m.tempo for m in mid if m.type == "set_tempo"} == {mido.bpm2tempo(83)}
    assert {m.program for m in mid if m.type == "program_change"} == {24, 0}
    assert {m.channel for m in mid.tracks[2] if m.type == "note_on"} == {9}


@pytest.mark.parametrize("period", [1, 2, 4])
def test_configurable_damper(score, period):
    score["settings"]["pedal_beats"] = period
    score["notes"][0]["d"] = 8
    mid = mido.MidiFile(file=io.BytesIO(render.midi(score)))
    strokes = [m for m in mid.tracks[1] if m.type == "control_change" and m.value >= 64]
    assert len(strokes) == 8 // period


@pytest.mark.parametrize("right", [True, False])
def test_chord_motion_targets_the_physical_keys(right):
    assert len(X) == 88 and all(X[i] < X[i + 1] for i in range(21, 108))
    assert [travel(0.5, 1, t) for t in (0, 0.5, 0.9, 1.2)] == [0, 1, 1, 0]
    hand = Hand(
        [(0.5, 1, p, 90) for p in (60, 63, 67, 72)] + [(1.1, 1.4, 77, 80)], right
    )
    fingers = [i for i, s in enumerate(hand.tips) if s and s[0][0] == 0.5]
    positions = [hand.fingertip(i, 0.6, hand.center(0.6))[0] for i in fingers]
    assert positions == sorted((X[p] for p in (60, 63, 67, 72)), reverse=not right)
    for t in np.arange(0, 2, 0.01):
        assert np.isfinite(
            [hand.fingertip(i, t, hand.center(t)) for i in range(5)]
        ).all()


def test_no_blender_without_valid_command(monkeypatch, tmp_path, score):
    monkeypatch.setenv("IORI_BLENDER_EXE", str(tmp_path / "missing"))
    assert not render.has_blender()
    with pytest.raises(ValueError, match="Blender"):
        render.blend(score, tmp_path / "out.blend")


def test_recital_roll_cli(tmp_path, score):
    source = tmp_path / "演奏.json"
    source.write_text(json.dumps(score), encoding="utf-8")
    film = tmp_path / "output" / "roll.mp4"
    subprocess.run(
        [
            sys.executable,
            "-m",
            "iori.recital",
            str(source),
            "--output",
            str(film),
            "--roll",
            "--height",
            "720",
        ],
        check=True,
        timeout=60,
    )
    frames = imageio_ffmpeg.read_frames(str(film))
    try:
        assert next(frames)["size"] == (1280, 720)
    finally:
        frames.close()


def test_recital_rejects_invalid_snapshots_and_never_truncates(tmp_path, score):
    source = tmp_path / "score.json"
    file = tmp_path / "previous.blend"
    file.write_bytes(b"keep me")
    score["notes"][0]["p"] = 120
    source.write_text(json.dumps(score), encoding="utf-8")
    args = [str(source), "--output", str(file)]
    with pytest.raises(SystemExit) as exc:
        recital.main(args)
    assert exc.value.code == 2
    with pytest.raises(SystemExit) as exc:
        recital.main(args + ["--force"])
    assert exc.value.code == 1
    assert file.read_bytes() == b"keep me"


def test_recital_stages_before_replacing(tmp_path, monkeypatch, score):
    source = tmp_path / "score.json"
    source.write_text(json.dumps(score), encoding="utf-8")
    file = tmp_path / "previous.blend"
    file.write_bytes(b"keep me")

    def broken_render(score, output, height):
        output.write_bytes(b"partial render")
        raise ValueError("test failure")

    monkeypatch.setattr(render, "blend", broken_render)
    with pytest.raises(SystemExit) as exc:
        recital.main([str(source), "--output", str(file), "--force"])
    assert exc.value.code == 1
    assert file.read_bytes() == b"keep me"


@pytest.mark.skipif(
    os.getenv("IORI_TEST_BLENDER") != "1",
    reason="requires Blender 5.3 and GPU or Cycles",
)
def test_blender_exports_real_project_and_av(tmp_path, score, monkeypatch):
    # Verify the scene, AV sync and codecs independently of production quality.
    monkeypatch.setenv("IORI_BLENDER_SAMPLES", "1")
    target = tmp_path / "duet.blend"
    source = tmp_path / "score.json"
    source.write_text(json.dumps(score), encoding="utf-8")
    cmd = [sys.executable, "-m", "iori.recital", str(source), "--output"]
    subprocess.run([*cmd, str(target)], check=True, timeout=90)
    assert target.stat().st_size > 10000
    verify = """
import bpy
scene = bpy.context.scene
assert scene.sequence_editor.strips[0].sound.packed_file.size > 10000
keys = [o for o in scene.objects if o.name.startswith(("Black ", "White "))]
assert len(keys) == 88
assert len([o for o in scene.objects if o.name.endswith(" palm")]) == 4
scene.frame_set(1)
assert scene.objects["White 38"].rotation_euler.x > 0.05
scene.frame_set(scene.frame_end)
assert scene.objects["White 38"].rotation_euler.x < 0.001
"""
    subprocess.run(
        [
            render._blender_exe(),
            "--background",
            "--factory-startup",
            "--disable-autoexec",
            str(target),
            "--python-exit-code",
            "1",
            "--python-expr",
            verify,
        ],
        check=True,
        timeout=90,
    )
    film = tmp_path / "duet.mp4"
    subprocess.run([*cmd, str(film), "--height", "720"], check=True, timeout=600)
    src = imageio_ffmpeg.read_frames(str(film))
    try:
        metadata = next(src)
        assert metadata["size"] == (1280, 720)
        assert metadata["audio_codec"] == "aac"
        assert metadata["duration"] == pytest.approx(0.625 + render.TAIL, abs=0.06)
    finally:
        src.close()
