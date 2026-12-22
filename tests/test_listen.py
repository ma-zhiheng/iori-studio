"""Fixtures are synthesized here, with no network, samples or model weights."""

import json
import subprocess
import wave
import zipfile

import imageio_ffmpeg
import mido
import numpy as np
import pytest

from iori.listen import extract_reference, transcribe


def _scale(path):
    keys = [60, 62, 64, 65, 67, 69, 71, 72]
    t = np.arange(8000) / 16000
    with wave.open(str(path), "wb") as f:
        f.setparams((1, 2, 16000, 0, "NONE", "none"))
        for key in keys:
            hz = 440 * 2 ** ((key - 69) / 12)
            tone = np.sin(2 * np.pi * hz * t) * (t < 0.46)
            f.writeframes((tone * 16000).astype("<i2").tobytes())
    return keys


def test_audio_automatic_tempo_and_pitches(tmp_path):
    wav = tmp_path / "原始 录音.wav"
    keys = _scale(wav)
    sheet = transcribe(wav)
    assert sheet["bpm"] == 120
    assert sheet["beats"] == 8
    assert sheet["offset"] == 0
    assert [n["p"] for n in sheet["melody"]] == keys
    assert [n["t"] for n in sheet["melody"]] == list(range(8))
    assert [c["t"] for c in sheet["chords"]] == [0, 2, 4, 6]
    json.dumps(sheet, allow_nan=False)
    assert transcribe(wav, bpm=300)["bpm"] == 300


@pytest.mark.parametrize("extension", ["mp3", "flac", "m4a"])
def test_audio_decoders(extension, tmp_path):
    wav = tmp_path / "scale.wav"
    keys = _scale(wav)
    compressed = wav.with_suffix("." + extension)
    subprocess.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-v",
            "error",
            "-i",
            str(wav),
            str(compressed),
        ],
        check=True,
    )
    sheet = transcribe(compressed, bpm=120)
    assert keys == list(dict.fromkeys(n["p"] for n in sheet["melody"]))


def test_audio_rejects_silent_and_empty_files(tmp_path):
    path = tmp_path / "silent.wav"
    with wave.open(str(path), "wb") as file:
        file.setparams((1, 2, 16000, 0, "NONE", "none"))
        file.writeframes(bytes(32000))
    with pytest.raises(ValueError):
        transcribe(path)
    path.write_bytes(b"")
    with pytest.raises(ValueError):
        transcribe(path)
    with pytest.raises(ValueError):
        transcribe(path, float("nan"))


def test_midi_skyline_tempo_and_harmony(tmp_path):
    path = tmp_path / "changes.mid"
    file = mido.MidiFile(ticks_per_beat=480)
    track = file.add_track()
    track.append(mido.MetaMessage("set_tempo", tempo=600000))
    for pitches in ((48, 52, 55, 72), (45, 48, 52, 69)):
        for i, pitch in enumerate((*pitches, 84)):
            track.append(
                mido.Message(
                    "note_on", velocity=88, note=pitch, channel=9 if i == 4 else 0
                )
            )
        for i, pitch in enumerate((*pitches, 84)):
            track.append(
                mido.Message(
                    "note_off",
                    note=pitch,
                    time=0 if i else 960,
                    channel=9 if i == 4 else 0,
                )
            )
    file.save(path)
    sheet = transcribe(path)
    assert sheet["bpm"] == 100
    assert [n["p"] for n in sheet["melody"]] == [72, 69]
    assert sheet["chords"] == [
        {"t": 0, "root": 0, "minor": False},
        {"t": 2, "root": 9, "minor": True},
    ]
    profile = extract_reference(path)
    assert isinstance(profile.pop("motifs"), list)
    assert profile == {
        "name": "changes",
        "density": 2.0,
        "span": 24.0,
        "velocity": 88,
        "arpeggio": 0.0,
    }


@pytest.mark.parametrize("extension", ["musicxml", "mxl"])
def test_musicxml_chord_backup_and_pickup(extension, tmp_path):
    path = tmp_path / ("study." + extension)
    score = """
    <score-partwise xmlns="urn:example"><part id="P1"><measure>
    <attributes><divisions>2</divisions></attributes>
    <note><pitch><step>C</step><octave>4</octave></pitch><duration>1</duration></note>
    <note><pitch><step>G</step><octave>4</octave></pitch><duration>1</duration></note>
    <backup><duration>2</duration></backup>
    <note><pitch><step>C</step><octave>3</octave></pitch><duration>2</duration><staff>2</staff></note>
    <note><chord/><pitch><step>E</step><octave>3</octave></pitch><duration>2</duration><staff>2</staff></note>
    </measure></part></score-partwise>
    """
    if extension == "mxl":
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("META-INF/container.xml", "<container/>")
            archive.writestr("score.musicxml", score)
    else:
        path.write_text(score, encoding="utf8")
    profile = extract_reference(path)
    assert profile["density"] == 4
    assert profile["arpeggio"] == pytest.approx(1 / 3, abs=0.001)
    assert profile["span"] == 6.25
    json.dumps(profile, allow_nan=False)


def test_entity_declaration_rejected(tmp_path):
    path = tmp_path / "unsafe.musicxml"
    path.write_text('<!DOCTYPE a [<!ENTITY n "16">]><a>&n;</a>', encoding="utf8")
    with pytest.raises(ValueError):
        extract_reference(path)
