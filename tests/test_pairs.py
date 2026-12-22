import json
import sys

import mido
import numpy as np
import pytest

from iori import pairs


def _write(path, lines):
    midi = mido.MidiFile(ticks_per_beat=96)
    for notes in lines:
        track = midi.add_track()
        for chord in notes:
            for pitch in chord:
                track.append(mido.Message("note_on", note=pitch, velocity=84, time=0))
            for i, pitch in enumerate(chord):
                track.append(
                    mido.Message(
                        "note_off", note=pitch, velocity=0, time=0 if i else 96
                    )
                )
    midi.save(path)
    return path


@pytest.fixture
def clips(tmp_path, monkeypatch):
    monkeypatch.setenv("IORI_HOME", str(tmp_path))
    lead = [64, 66, 69, 71, 73, 72, 68, 67, 67, 74, 62, 72]
    source = _write(tmp_path / "private-original.mid", [[(p,) for p in lead]])
    shifted = [p + 3 for p in lead]
    shifted[4:4] = [84, 67, 72, 64]
    high = [(p, p - 12) for p in shifted]
    low = [(36,), (43,), (48,), (43,)] * 4
    target = _write(tmp_path / "private-arrangement.mid", [high, low])
    return source, target


def test_alignment_ignores_transposition_and_two_gaps():
    a = np.array(
        [[60, 67, 63, 72], [62, 65, 64, 63], [61, 50, 57, 60], [60, 67, 65, 60]]
    )
    b = np.array([a[0], a[2], [60, 55, 52, 51], a[3]]) + 7
    assert pairs._align(a, b) == [(0, 0, 1.0), (2, 1, 1.0), (3, 3, 1.0)]


def test_pair_indices_and_local_privacy(clips, tmp_path):
    assert pairs.search("") == []
    profile = pairs.add(*clips, "夜曲", left=1, right=0)
    assert profile["id"].startswith("pair-")
    assert pairs.add(*clips, "夜曲", left=1, right=0) == profile
    assert pairs.by_ids([profile["id"]]) == [profile] == pairs.search("夜曲")
    assert not pairs.search("不存在")
    with pytest.raises(ValueError):
        pairs.by_ids(["pair-invalid"])
    data = (tmp_path / "pairs.json").read_text(encoding="utf-8")
    assert not any(
        x in data for x in ("private-", "notes", "melody", "path", str(tmp_path))
    )
    row = json.loads(data)[0]
    assert row["role_motifs"]["verse"] and row["motifs"]
    assert row["pair"]["matched"] == 3
    assert row["pair"]["confidence"] == 0.75
    assert row["pair"]["hand_split"] == "explicit"
    assert row["pair"]["overall"] == {
        "bars": 3,
        "octave_doubling": 1,
        "phrase_fill": 0,
        "bass_motion": 5.6667,
        "density_change": 2,
    }


def test_inferred_split_and_invalid_arguments(clips, tmp_path):
    assert pairs.learn(*clips)["pair"]["hand_split"] == "tracks"
    merged = _write(
        tmp_path / "one.mid", [[(36, 73), (43, 76), (40, 77), (48, 79)] * 3]
    )
    with pytest.warns(UserWarning, match="音区"):
        result = pairs.learn(clips[0], merged)
    assert result["pair"]["hand_split"] == "inferred"
    for patch in (
        {"left": 1},
        {"left": 2, "right": 0},
        {"offset": 100},
        {"name": "a/b"},
    ):
        with pytest.raises(ValueError):
            pairs.learn(*clips, **patch)


def test_cli(clips, monkeypatch, capsys):
    monkeypatch.setattr(
        sys, "argv", ["pairs", "add", *map(str, clips), "--name", "Case"]
    )
    pairs.main()
    assert "pair-" in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", ["pairs", "list", "Case"])
    pairs.main()
    assert "Case" in capsys.readouterr().out


def test_audio_to_pair(tmp_path):
    import wave

    from iori.schema import Profile

    samples = np.arange(11025) / 22050
    pitches = [64, 66, 69, 71, 73, 72, 68, 67]
    tones = np.concatenate(
        [
            np.sin(2 * np.pi * 440 * 2 ** ((p - 69) / 12) * samples)
            * np.minimum(1, samples * 100)
            * np.minimum(1, (0.5 - samples) * 30)
            for p in pitches
        ]
    )
    recording = tmp_path / "sound.wav"
    with wave.open(str(recording), "wb") as wav:
        wav.setparams((1, 2, 22050, 0, "NONE", "NONE"))
        wav.writeframes((tones * 25000).astype("<i2").tobytes())
    target = _write(
        tmp_path / "piano.mid", [[(p,) for p in pitches], [(36,), (43,)] * 4]
    )
    profile = Profile.model_validate(pairs.learn(recording, target, bpm=120, offset=0))
    assert profile.pair.matched >= 1 and profile.role_motifs


@pytest.mark.parametrize("phase", [-5, 0, 8])
def test_sixteenth_pickup_and_octave_displacement(phase):
    rng = np.random.default_rng(20)
    original = np.zeros((20, 16), dtype=np.int16)
    original[:, ::2] = rng.integers(58, 75, size=(20, 8))
    target = np.roll(original.ravel(), phase)
    if phase > 0:
        target[:phase] = 0
    if phase < 0:
        target[phase:] = 0
    target[target > 0] += 5
    target[::3] += (target[::3] > 0) * 12
    target[::29] = 0
    _, matched, key, recovered, score = pairs._match(
        original, target.reshape(original.shape)
    )
    assert key == 5 and recovered == phase
    assert score > 0.83 and len(matched) >= 18


@pytest.mark.parametrize("spacing", [2, 4, 8, 16])
def test_mismatched_pieces_with_identical_rhythms(spacing):
    rng = np.random.default_rng(9981)
    original = np.zeros((24, 16), dtype=np.int16)
    other = original.copy()
    for sample in (original, other):
        sample[:, ::spacing] = rng.choice(
            [60, 62, 64, 65, 67, 69, 71], size=sample[:, ::spacing].shape
        )
    assert pairs._match(original, other)[-1] < 0.5


def test_still_bars_have_no_transposition_evidence():
    pulse = np.zeros((20, 16), dtype=np.int16)
    pulse[:, 0] = 72
    assert pairs._match(pulse, pulse)[-1] == 0
