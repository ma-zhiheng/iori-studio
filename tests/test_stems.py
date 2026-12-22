"""Run the local signal path by default, optional real-model tests by request."""

import json
import os
import sys
import wave

import mido
import numpy as np
import pytest

from iori import listen, stems


def _write(path, samples):
    with wave.open(str(path), "wb") as file:
        file.setparams((1, 2, listen.SR, 0, "NONE", "none"))
        file.writeframes((np.clip(samples, -1, 1) * 29000).astype("<i2").tobytes())
    return path


def _phrase(keys):
    t = np.arange(8000) / listen.SR
    phrase = []
    for group in keys:
        frequencies = [440 * 2 ** ((pitch - 69) / 12) for pitch in group]
        tone = sum(np.sin(2 * np.pi * t * f) for f in frequencies) / len(group)
        phrase.append(tone * np.exp(-1.5 * t) * (t < 0.46))
    return np.concatenate([np.zeros(4000), *phrase])


@pytest.fixture
def song(tmp_path):
    voices = _phrase([[60], [62], [64], [65], [67], [69], [71], [72]])
    piano = _phrase([[48, 55, 64]] * 4 + [[45, 52, 60]] * 4)
    bass = _phrase([[36]] * 4 + [[33]] * 4)
    drums = np.zeros_like(voices)
    for j in range(8):
        k = 4000 + j * 8000
        t = np.arange(1500) / listen.SR
        drums[k : k + len(t)] = np.sin(2 * np.pi * 75 * t) * np.exp(-35 * t)
    parts = {
        name: _write(tmp_path / f"{name}.wav", signal)
        for name, signal in (
            ("vocals", voices),
            ("piano", piano),
            ("bass", bass),
            ("drums", drums),
            ("guitar", piano),
            ("other", voices),
        )
    }
    mix = _write(
        tmp_path / "mix.wav", 0.30 * voices + 0.45 * piano + 0.15 * bass + 0.10 * drums
    )
    return mix, parts


def _check_grid(analysis):
    json.dumps(analysis, allow_nan=False)
    assert 0 <= analysis["diagnostics"]["bpmConfidence"] <= 1
    assert 0 <= analysis["diagnostics"]["leadConfidence"] <= 1
    for track in analysis["tracks"]:
        assert 0 <= track["confidence"] <= 1
        held = {}
        for n in track["notes"]:
            assert n["t"] * 4 == round(n["t"] * 4)
            assert n["d"] * 4 == round(n["d"] * 4)
            assert 0 <= n["confidence"] <= 1
            assert 0 < n["d"] <= 64
            assert n["t"] >= held.get(n["p"], 0)
            assert n["t"] + n["d"] <= analysis["beats"]
            held[n["p"]] = n["t"] + n["d"]


def test_aligned_six_parts_without_weights(song, monkeypatch):
    monkeypatch.setattr(stems, "pitch_available", lambda: False)
    mix, parts = song
    result = stems.analyze(mix, 120, offset=0.25, parts=parts)
    _check_grid(result)
    assert result["offset"] == 0.25 and result["beats"] == 8
    assert result["diagnostics"]["mode"] == "stems"
    assert result["diagnostics"]["pitchedEngine"] == "spectral"
    assert [n["p"] for n in result["melody"]] == [60, 62, 64, 65, 67, 69, 71, 72]
    tracks = {t["id"]: t for t in result["tracks"]}
    assert set(tracks) == set(parts)
    assert {n["p"] for n in tracks["piano"]["notes"] if n["t"] == 0} == {48, 55, 64}
    assert {n["p"] for n in tracks["bass"]["notes"]} == {33, 36}
    assert tracks["drums"]["percussion"]
    assert sum(n["p"] == 36 for n in tracks["drums"]["notes"]) >= 7


def test_mix_only_is_labeled_as_estimate(song):
    mix, _ = song
    result = stems.analyze(mix, 120, offset=0.25)
    _check_grid(result)
    assert result["diagnostics"]["mode"] == "mix"
    assert result["diagnostics"]["warnings"]
    assert [track["id"] for track in result["tracks"]] == ["melody", "harmony"]
    assert result["melody"] == listen.transcribe(mix, 120, offset=0.25)["melody"]


def test_mismatch_silence_and_missing_models(tmp_path, song, monkeypatch):
    mix, files = song
    monkeypatch.setenv("IORI_MODELS", str(tmp_path / "empty"))
    assert not stems.available() and not stems.pitch_available()
    with pytest.raises(ValueError, match="Demucs"):
        stems.separate(mix, tmp_path / "separated")
    with pytest.raises(ValueError):
        stems.analyze(mix, offset=5.0)
    with pytest.raises(ValueError):
        stems.analyze(mix, parts=files, demucs=True)
    with pytest.raises(ValueError, match="时长"):
        stems.analyze(
            mix, parts={"vocals": _write(tmp_path / "short.wav", np.zeros(32000))}
        )
    silent = _write(tmp_path / "mute.wav", np.zeros(68000))
    result = stems.analyze(mix, parts={"vocals": silent})
    assert result["diagnostics"]["warnings"]
    assert result["tracks"][0]["id"] == "melody"


def test_midi_keeps_program_and_drum_notes(tmp_path):
    file = mido.MidiFile()
    for channel, pitch, patch in [(1, 66, 42), (9, 36, 0)]:
        track = file.add_track()
        track.append(mido.Message("program_change", program=patch, channel=channel))
        track.append(mido.Message("note_on", note=pitch, channel=channel))
        track.append(mido.Message("note_off", note=pitch, channel=channel, time=480))
    path = tmp_path / "drums.mid"
    file.save(path)
    result = stems.analyze(path)
    _check_grid(result)
    assert result["tracks"][0]["program"] == 42
    assert result["tracks"][1]["percussion"]
    assert result["tracks"][1]["notes"][0]["p"] == 36
    assert [n["p"] for n in result["melody"]] == [66]
    drums, _ = listen._read_midi(path, percussion=True)
    assert [n.pitch for n in drums] == [36]


def test_one_to_one_score():
    truth = [{"t": 0, "p": 60}, {"t": 0.25, "p": 60}, {"t": 0.5, "p": 65}]
    estimated = [{"t": 0.125, "p": 60}, {"t": 0.5, "p": 66}]
    score = stems.compare_notes(estimated, truth, 120, tolerance_ms=100)
    assert score["matches"] == 1 and score["precision"] == 0.5
    assert score["recall"] == 0.3333 and score["f1"] == 0.4
    assert score["meanOnsetErrorMs"] == 62.5
    assert stems.compare_notes(estimated, truth, 120, tolerance_ms=50)["matches"] == 0
    with pytest.raises(ValueError):
        stems.compare_notes(estimated, truth, 120, tolerance_ms=-1)


def test_inclusive_onset_boundary_after_grid_conversion():
    at = 215.75
    hits = [{"t": at, "p": 72}]
    for delta, matches in ((-0.1, 1), (0.1, 1), (0.100001, 0)):
        reference = [{"t": (at * 60 / 99 + delta) * 99 / 60, "p": 72}]
        assert stems.compare_notes(hits, reference, 99, 100)["matches"] == matches


def test_stem_sum_is_consistent_without_bleeding_into_a_silent_part():
    t = np.arange(5000, dtype="f") / 8000
    source = np.stack([np.sin(440 * 2 * np.pi * t), 0.5 * np.sin(220 * 2 * np.pi * t)])
    parts = np.stack([source * 0.5, source * 0.35, source * 0])
    stems._project_mix(parts, source, 8000, 1)
    np.testing.assert_allclose(parts.sum(axis=0), source, atol=2e-7)
    assert not parts[2].any()


def test_evaluate_vocal_cli(tmp_path, monkeypatch, capsys, song):
    mix, parts = song
    file = mido.MidiFile()
    track = file.add_track()
    for pitch in [60, 62, 64, 65, 67, 69, 71, 72]:
        track.append(mido.Message("note_on", note=pitch))
        track.append(mido.Message("note_off", note=pitch, time=480))
    target = tmp_path / "scale.mid"
    file.save(target)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "stems",
            "evaluate",
            str(mix),
            str(target),
            "--part",
            "vocals",
            "--stem",
            str(parts["vocals"]),
            "--bpm",
            "120",
            "--offset",
            ".25",
        ],
    )
    stems._main()
    result = json.loads(capsys.readouterr().out)
    assert result["f1"] == 1 and result["matches"] == 8


def test_source_seconds_json_fixed_window(tmp_path):
    reference = tmp_path / "calibration.json"
    reference.write_text(
        json.dumps(
            {
                "notes": {
                    "vocals": [
                        [0.5, 0.3, 58, 70],
                        [1.74, 0.1, 60, 75],
                        [2.24, 0.2, 62, 60],
                    ]
                },
                "offset": 1.74,
                "performanceDuration": 7.4,
            }
        ),
        encoding="utf-8",
    )
    results = []
    for origin, ticks in [(0.49, [0, 2.5, 3.5]), (1.74, [0, 1])]:
        pitches = [58, 60, 62][-len(ticks) :]
        notes = [{"t": t, "p": p} for t, p in zip(ticks, pitches)]
        analysis = {
            "bpm": 120,
            "offset": origin,
            "melody": notes,
            "tracks": [{"id": "vocals", "notes": notes}],
            "diagnostics": {"duration": 3},
        }
        for source in (None, "vocals"):
            full = stems._score_window(analysis, reference, source, 0, 100)
            assert full["reference"] == 3
            assert full["matches"] == len(notes)
            window = stems._score_window(analysis, reference, source, 1.74, 100)
            assert window["matches"] == window["reference"] == window["predicted"] == 2
            results.append(window["f1"])
    assert results == [1.0, 1.0, 1.0, 1.0]
    with pytest.raises(ValueError):
        stems._score_window(analysis, reference, "guitar", 0, 100)
    with pytest.raises(ValueError):
        stems._score_window(analysis, reference, None, 3, 100)


def test_bad_weights_rejected_before_loading(tmp_path, monkeypatch):
    monkeypatch.setenv("IORI_MODELS", str(tmp_path))
    with pytest.raises(ValueError, match="校验"):
        stems._check(b"not the published model", "demucs")
    with pytest.raises(ValueError, match="校验"):
        stems._check(b"corrupt model", "pitch")
    stems._weight_path("pitch").write_bytes(b"corrupt model")
    assert not stems.pitch_available()


@pytest.mark.skipif(
    os.getenv("IORI_TEST_MODELS") != "1", reason="Local model smoke test is opt-in"
)
def test_real_local_engines(tmp_path, song):
    assert stems.available() and stems.pitch_available()
    mix, _ = song
    folder = tmp_path / "stems"
    result = stems.analyze(mix, 120, offset=0.25, demucs=True, workdir=folder)
    _check_grid(result)
    assert result["diagnostics"]["mode"] == "demucs"
    assert result["diagnostics"]["pitchedEngine"] == "basic-pitch"
    for part in stems.PARTS:
        with wave.open(str(folder / f"{part}.wav"), "rb") as source:
            assert source.getnchannels() == 2
            assert source.getnframes() == round(source.getframerate() * 4.25)
