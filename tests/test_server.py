"""HTTP integration: original miniatures, real audio codecs, no network or API key."""
import io
import json
from xml.etree import ElementTree

from fastapi.testclient import TestClient
import mido
import pytest

from iori import render
from iori.server import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("IORI_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("IORI_PIANO_SAMPLES", raising=False)
    with TestClient(app, headers={"Host": "localhost", "x-iori": "studio"}) as c:
        yield c


def _ok(response):
    assert response.status_code == 200, response.text[:300]
    return response.json()


def _miniature():
    return {
        "title": "Morning study", "bpm": 120, "settings": {"mode": "solo", "pedal": False},
        "notes": [
            dict(id=str(i), t=i, d=.75, p=p, v=88, hand="R")
            for i, p in enumerate((67, 71, 74, 79, 76, 74, 71, 67))
        ],
    }


def test_mp3_reference_duet_revision_export_and_cleanup(client, tmp_path):
    path = tmp_path / "source.mp3"
    render.mp3(_miniature(), path)
    uploaded = path.read_bytes()
    secret = "test-only-secret-that-must-stay-out-of-projects"
    opts = dict(settings=dict(bpm=120, mode="duet"), config={"key": secret},
                title="夏日 & 风", prompt="古典、柔和")
    doc = _ok(client.post("/api/projects", data={"options": json.dumps(opts)}, files={
        "source": ("song.mp3", uploaded, "audio/mpeg"),
        "refs": ("local-ref.mid", render.midi(_miniature()), "audio/midi"),
    }))
    assert secret not in json.dumps(doc)
    assert doc["audio"] and doc["rev"] == 1
    score = doc["score"]
    assert score["settings"]["style"] == "classical"
    assert score["references"][0]["name"] == "local-ref"
    assert {n["hand"] for n in score["notes"]} == {"R", "L", "R2", "L2"}
    url = "/api/projects/" + doc["id"]
    assert client.get(url + "/audio").content == uploaded

    message = dict(text="第二左手轻一点", start=0, end=4, hand="L2")
    draft = _ok(client.post(url + "/preview", json=dict(base=1, message=message)))
    assert _ok(client.get(url))["score"] == score
    before = {n["id"]: n for n in score["notes"]}
    changed = [n for n in draft["notes"] if n != before[n["id"]]]
    assert changed and all(n["hand"] == "L2" and n["t"] < 4 for n in changed)
    assert all(n["v"] < before[n["id"]]["v"] for n in changed)
    payload = dict(base=1, notes=draft["notes"], message=message)
    saved = _ok(client.post(url + "/save", json=payload))
    assert saved["rev"] == 2 and saved["score"]["comments"][0]["text"] == message["text"]
    assert client.post(url + "/save", json=payload).status_code == 409
    assert _ok(client.get(url + "?rev=1"))["score"] == score

    def export(kind):
        response = client.get(f"{url}/export/{kind}?rev=2")
        assert response.status_code == 200, response.text[:250]
        assert secret.encode() not in response.content
        return response.content

    midi = mido.MidiFile(file=io.BytesIO(export("mid")))
    assert len(midi.tracks) == 5
    assert all(any(m.type == "note_on" and m.velocity for m in tr) for tr in midi.tracks[1:])
    xml = ElementTree.fromstring(export("musicxml"))
    assert len(xml.findall("part")) == 2
    assert export("pdf").startswith(b"%PDF")
    assert len(export("mp3")) > 1000
    assert json.loads(export("json")) == saved["score"]
    restored = _ok(client.post(url + "/save", json={"base": 2, "restore": 1}))
    assert restored["score"] == score and restored["rev"] == 3
    assert client.delete(url + "?rev=2").status_code == 409
    assert _ok(client.delete(url + "?rev=3"))["ok"]
    assert client.get(url + "/audio").status_code == 404
    assert _ok(client.get("/api/projects")) == []
    for f in (tmp_path / "home").iterdir():
        assert f.suffix != ".mp3"
        if f.is_file():
            assert secret.encode() not in f.read_bytes()


def test_reject_cross_origin_and_untrusted_host(client):
    assert client.get("/api/projects", headers={"Host": "example.invalid"}).status_code == 400
    assert client.get("/api/projects", headers={"Origin": "https://localhost"}).status_code == 403
    assert client.post("/api/projects", headers={"Origin": "https://example.invalid"}).status_code == 403
    assert client.post("/api/projects", headers={"x-iori": ""}).status_code == 403
    assert _ok(client.get("/api/projects")) == []


def test_validation_does_not_echo_provider_credentials(client):
    secret = "never-echo-a-provider-key"
    bad = dict(config=dict(key=secret), settings={"span": -1})
    reply = client.post("/api/projects", data={"options": json.dumps(bad)})
    assert reply.status_code == 422
    assert secret not in reply.text
    reply = client.post("/api/projects", files={"source": ("bad.mp3", b"garbage", "audio/mpeg")})
    assert reply.status_code == 400
    assert _ok(client.get("/api/projects")) == []


def test_demo_refuses_malformed_revisions(client):
    doc = _ok(client.post("/api/projects"))
    assert not doc["audio"]
    url = "/api/projects/" + doc["id"]
    note = doc["score"]["notes"][0]
    for variant in ([note, note], [dict(note, hand="L2")], [dict(note, p=20)], [dict(note, d=.11)]):
        reply = client.post(url + "/save", json={"base": 1, "notes": variant})
        assert reply.status_code in (400, 422)
    assert _ok(client.get(url))["rev"] == 1
