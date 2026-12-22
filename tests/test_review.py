import io
import json

import mido
import pytest
from fastapi.testclient import TestClient

from iori import proposals
from iori.server import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("IORI_HOME", str(tmp_path))
    with TestClient(app, headers={"host": "localhost", "x-iori": "studio"}) as c:
        yield c


def create(client):
    song = client.post("/api/projects").json()
    url = "/api/projects/" + song["id"]
    data = {
        "base": 1,
        "message": {"text": "左手轻一点", "start": 0, "end": 8, "hand": "L"},
    }
    draft = client.post(url + "/preview", json=data).json()
    return url, draft, url + "/proposals/" + draft["proposal"]


def test_exact_approval_and_restore(client):
    url, draft, candidate = create(client)
    assert client.get(url).json()["latest"] == 1
    assert (
        client.post(candidate + "/accept", json={"base": 1, "notes": []}).status_code
        == 422
    )
    assert client.post(candidate + "/accept", json={"base": 3}).status_code == 409
    saved = client.post(candidate + "/accept", json={"base": 1}).json()
    assert saved["rev"] == 2 and saved["score"]["notes"] == draft["notes"]
    receipt = saved["score"]["receipts"][-1]
    assert receipt["diff"] == draft["diff"] and receipt["tools"] == ["local"]
    assert receipt["diff"]["hands"] == ["L"] and receipt["diff"]["velocity"] > 0
    assert client.post(candidate + "/accept", json={"base": 1}).status_code == 410
    copy = client.post(
        "/api/import", files={"file": ("v2.json", json.dumps(saved["score"]))}
    )
    assert copy.json()["score"]["receipts"][-1] == receipt
    old = client.post(url + "/save", json={"base": 2, "restore": 1}).json()
    assert old["rev"] == 3 and not old["score"].get("receipts")


def test_reject_expiry_wrong_piece_and_stale_save(client, monkeypatch):
    first, _, candidate = create(client)
    second, _, other = create(client)
    assert (
        client.post(
            candidate.replace(first, second) + "/accept", json={"base": 1}
        ).status_code
        == 410
    )
    assert client.delete(candidate).status_code == 200
    assert client.post(candidate + "/accept", json={"base": 1}).status_code == 410
    assert (
        client.post(second + "/save", json={"base": 1, "title": "Updated"}).status_code
        == 200
    )
    assert client.post(other + "/accept", json={"base": 1}).status_code == 409
    _, _, fresh = create(client)
    now = proposals.monotonic()
    monkeypatch.setattr(proposals, "monotonic", lambda: now + 2000)
    assert client.post(fresh + "/accept", json={"base": 1}).status_code == 410


@pytest.mark.parametrize("mode", ["solo", "duet"])
def test_midi_editor_preserves_existing_notes(client, mode):
    midi = mido.MidiFile()
    pitches = [75, 48] if mode == "solo" else [85, 45, 57, 69]
    for p in pitches:
        tr = midi.add_track()
        for i in range(6):
            tr.append(mido.Message("note_on", note=p + i, velocity=80 + i, time=0))
            tr.append(mido.Message("note_off", note=p + i, time=480))
    f = io.BytesIO()
    midi.save(file=f)
    response = client.post(
        "/api/open-midi",
        data={"mode": mode},
        files={"file": ("piano.mid", f.getvalue())},
    )
    assert response.status_code == 200, response.text[:250]
    score = response.json()["score"]
    assert len(score["notes"]) == len(pitches) * 6
    assert len({n["hand"] for n in score["notes"]}) == len(pitches)
    assert all(n["v"] == 80 + n["t"] and n["d"] == 1 for n in score["notes"])
    assert not score["settings"]["pedal"] and score["title"] == "piano"
    assert (
        client.post("/api/open-midi", files={"file": ("wrong.wav", b"")}).status_code
        == 400
    )
