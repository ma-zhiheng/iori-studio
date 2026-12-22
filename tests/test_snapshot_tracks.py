import io
import json

import mido
import pytest
from pydantic import ValidationError

from iori import engrave, render
from iori.schema import Snapshot, SourceNote, Track

NOTE = {"t": 0, "d": 1, "p": 60, "v": 88}
BASE = {
    "title": "Study",
    "bpm": 110,
    "settings": {},
    "notes": [dict(NOTE, hand="R", id="n")],
}


def track(key, **fields):
    return {"id": str(key), "name": f"Part {key}", "notes": [NOTE], **fields}


def restore(tracks):
    data = Snapshot.model_validate_json(json.dumps(dict(BASE, tracks=tracks)))
    return data.model_dump(exclude_none=True)


def test_empty_sources_do_not_trigger_source_exports():
    assert Snapshot.model_validate(BASE).tracks == []
    assert restore([track("empty", notes=[])])["tracks"] == []


def test_duplicate_ids_and_too_many_channels_are_rejected():
    with pytest.raises(ValidationError, match="重复"):
        restore([track("lead"), track("lead")])
    with pytest.raises(ValidationError, match="15"):
        restore([track(i) for i in range(16)])


def test_full_midi_channel_set_shared_drums_and_empty_placeholder():
    tracks = [track(i) for i in range(15)]
    tracks += [track("drums"), track("kit", percussion=True), track("empty", notes=[])]
    score = restore(tracks)
    midi = mido.MidiFile(file=io.BytesIO(render.source_midi(score)))
    channels = [m.channel for m in midi if m.type == "note_on"]
    assert sorted(channels) == sorted([*range(16), 9])
    assert engrave.source_musicxml(score).count(b"<score-part ") == 17


def test_snapshot_track_limit_is_independent_of_channel_count():
    tracks = [track(i, percussion=True) for i in range(65)]
    assert len(restore(tracks[:64])["tracks"]) == 64
    with pytest.raises(ValidationError):
        restore(tracks)


def test_total_events_allow_six_full_stems():
    notes = [SourceNote(**NOTE)] * 50_000
    tracks = [Track(**track(i, notes=notes)) for i in range(6)]
    assert len(Snapshot(**BASE, tracks=tracks).tracks) == 6
    with pytest.raises(ValidationError, match="30 万"):
        Snapshot(**BASE, tracks=[*tracks, track("extra")])
