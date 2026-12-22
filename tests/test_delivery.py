"""Delivery contracts across local audio import, revisions, notation and exports."""

from __future__ import annotations

import io
import json
import sqlite3
import threading
import subprocess
import sys
import stat
import time
import xml.etree.ElementTree as ET
from zipfile import ZipFile

import imageio_ffmpeg
import mido
import numpy as np
import pymupdf
import pytest
from fastapi.testclient import TestClient

from iori.server import app

SECRET = "integration-only-secret-not-a-real-key"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("IORI_HOME", str(tmp_path))
    monkeypatch.setenv("IORI_MODELS", str(tmp_path / "no-weights"))
    monkeypatch.delenv("IORI_PIANO_SAMPLES", raising=False)
    with TestClient(app, headers={"Host": "localhost", "x-iori": "studio"}) as c:
        yield c


def _mp3(waveform):
    # Use the actual decoder on import, but generate the original test signals
    # independently of Studio's piano synthesizer or any user-provided samples.
    return subprocess.check_output(
        [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-v", "error", "-nostdin", "-f", "f32le", "-ac", "1", "-ar", "24000",
            "-i", "pipe:0", "-codec:a", "libmp3lame", "-b:a", "128k", "-f", "mp3", "pipe:1",
        ],
        input=waveform.astype("<f4").tobytes(),
        timeout=20,
    )


@pytest.fixture(scope="module")
def audio():
    def line(keys):
        seconds = np.arange(12000) / 24000
        envelope = np.minimum(1, seconds * 70) * np.clip((.47 - seconds) * 32, 0, 1)
        pulses = []
        for pitch in keys:
            phase = 2 * np.pi * seconds * 440 * 2 ** ((pitch - 69) / 12)
            pulses.append(envelope * (.48 * np.sin(phase) + .08 * np.sin(phase * 2)))
        return np.concatenate((np.zeros(6000), *pulses))

    voice = line([69, 72, 74, 76, 79, 76, 74, 72])
    bass = line([33, 40, 38, 45, 36, 43, 41, 36])
    return {
        "source": _mp3(voice + .55 * bass),
        "vocals": _mp3(voice),
        "bass": _mp3(bass),
        "short": _mp3(bass[:48000]),
    }


def _ok(response):
    assert response.status_code == 200, response.text[:250]
    assert SECRET.encode() not in response.content
    return response


def _upload(client, audio, options, files):
    return client.post(
        "/api/projects",
        data={"options": json.dumps(options)},
        files=[
            ("source" if k == "source" else "parts", (k + ".mp3", audio[k], "audio/mpeg"))
            for k in files
        ],
    )


@pytest.fixture
def duet(client, audio):
    opts = dict(
        title="雾与雨", composer="乔", arranger="iori",
        settings=dict(mode="duet", bpm=120, pedal_beats=1),
        offset=.25, partNames=["bass", "vocals"], config={"key": SECRET},
    )
    return _ok(_upload(client, audio, opts, ["source", "bass", "vocals"])).json()


def _download(client, path, kind, rev=1):
    return _ok(client.get(f"{path}/export/{kind}?rev={rev}")).content


def test_aligned_import_revision_sheet_and_portable_snapshot(client, duet, audio, tmp_path):
    pid = duet["id"]
    url = "/api/projects/" + pid
    original = duet["score"]
    assert original["diagnostics"]["mode"] == "stems"
    assert original["sourceBpm"] == 120 and original["offset"] == .25
    assert original["composer"] == "乔" and original["arranger"] == "iori"
    assert original["settings"]["pedal_beats"] == 1
    assert set(duet["stems"]) == {"bass", "vocals"}
    assert {tr["id"] for tr in original["tracks"] if tr["notes"]} == {"bass", "vocals"}
    assert _ok(client.get(url + "/audio")).content == audio["source"]
    for stem in ("vocals", "bass"):
        assert _ok(client.get(f"{url}/audio?track={stem}")).content == audio[stem]
    assert client.get(url + "/audio?track=piano").status_code == 404

    # Preview a private draft. At this point no permanent revision can change.
    draft = dict(original["notes"][0], id='draft-<&"', t=0, p=76, hand="R")
    payload = dict(base=1, bpm=92, page=1, notes=[draft])
    page = _ok(client.post(url + "/sheet", json=payload))
    assert page.headers["content-type"].startswith("image/svg+xml")
    drawing = ET.fromstring(page.content)
    mapped = [x for x in drawing.iter() if x.get("data-id") == draft["id"]]
    assert mapped and all(n.get("data-p") == "76" for n in mapped)
    assert _ok(client.get(url)).json()["score"] == original
    source = _ok(client.post(url + "/sheet", json=dict(base=1, source=True)))
    drawing = ET.fromstring(source.content)
    assert {g.get("data-hand") for g in drawing.iter() if g.get("data-hand")} == {"vocals", "bass"}

    update = dict(
        base=1, title="修订版", bpm=92, credits=dict(composer="K", arranger="M"),
        message=dict(text="保留主题", hand="R", start=0, end=4),
    )
    edited = _ok(client.post(url + "/save", json=update)).json()
    assert edited["rev"] == 2
    snapshot = _download(client, url, "json", 2)
    stored = json.loads(snapshot)
    assert stored["title"] == "修订版" and stored["bpm"] == 92
    assert stored["composer"] == "K" and stored["arranger"] == "M"
    assert stored["sourceBpm"] == 120 and stored["tracks"] == original["tracks"]
    assert stored["comments"][-1]["rev"] == 2
    assert _ok(client.get(url + "?rev=1")).json()["score"] == original
    assert json.loads(_download(client, url, "json", 1)) == original
    assert "config" not in stored
    # Credentials cannot enter storage, even as foreign fields in a pasted JSON.
    injected = dict(stored, config={"key": SECRET}, key=SECRET)
    restored = _ok(client.post(
        "/api/import", files={"file": ("import.json", json.dumps(injected), "application/json")}
    )).json()
    assert restored["id"] != pid and restored["rev"] == 1
    assert not restored["audio"] and not restored["stems"]
    assert restored["score"]["diagnostics"]["mode"] == "snapshot"
    for key in ("bpm", "sourceBpm", "title", "composer", "arranger", "notes", "tracks", "comments"):
        assert restored["score"][key] == stored[key]
    assert _ok(client.delete(url + "?rev=2")).json()["ok"]
    assert not list(tmp_path.glob("*.mp3"))
    assert _ok(client.get("/api/projects/" + restored["id"])).json()["score"]["notes"] == stored["notes"]


def test_source_duet_parts_and_zip(client, duet):
    url = "/api/projects/" + duet["id"]
    _ok(client.post(url + "/save", json={"base": 1, "bpm": 91}))
    source = ET.fromstring(_download(client, url, "source-musicxml", 2))
    assert [n.text for n in source.iter("part-name")] == ["Voice", "Bass"]
    assert source.find(".//sound").get("tempo") == "120"
    assert source.findtext(".//octave-change") == "-1"
    source_mid = mido.MidiFile(file=io.BytesIO(_download(client, url, "source-mid", 2)), charset="utf-8")
    assert [tr.name for tr in source_mid.tracks[1:]] == [tr["name"] for tr in duet["score"]["tracks"]]
    assert next(m.tempo for m in source_mid.tracks[0] if m.type == "set_tempo") == 500000
    for edition in ("primo", "secondo"):
        xml = ET.fromstring(_download(client, url, edition + "-musicxml", 2))
        assert [n.text for n in xml.iter("part-name")] == [edition.title()]
        assert xml.find(".//sound").get("tempo") == "91"
        assert xml.findtext(".//creator[@type='arranger']") == "iori"
        with pymupdf.open("pdf", _download(client, url, edition + "-pdf", 2)) as doc:
            assert edition.title() in doc[0].get_text()
    with pymupdf.open("pdf", _download(client, url, "source-pdf", 2)) as doc:
        assert "雾与雨" in doc[0].get_text()

    with ZipFile(io.BytesIO(_download(client, url, "zip", 2))) as archive:
        assert archive.testzip() is None
        assert {
            "piano.mp3", "piano.mid", "source.mid",
            *(f"{name}.{suffix}" for name in ("piano", "source", "primo", "secondo")
              for suffix in ("pdf", "musicxml")),
        } <= set(archive.namelist())
        assert len(archive.read("piano.mp3")) > 1000
        assert archive.read("source.mid").startswith(b"MThd")
        assert len(ET.fromstring(archive.read("piano.musicxml")).findall("part")) == 2
        for name in archive.namelist():
            assert SECRET.encode() not in archive.read(name)


def test_queued_export_pins_revision_and_cleans_up(client, duet, tmp_path, monkeypatch):
    # ASGI --app-dir imports the app without changing the process directory.
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("PYTHONPATH", raising=False)
    url = "/api/projects/" + duet["id"]
    _ok(client.post(url + "/save", json={"base": 1, "title": "Changed"}))
    submitted = _ok(client.post(url + "/jobs", json={"rev": 1, "kind": "mp3"})).json()
    assert submitted["pid"] == duet["id"] and submitted["title"] == duet["score"]["title"]
    assert not any(k.startswith("_") for k in submitted)
    jid = submitted["id"]
    task_url = "/api/jobs/" + jid
    try:
        deadline = time.monotonic() + 60
        while True:
            items = _ok(client.get("/api/jobs")).json()
            status = next(job for job in items if job["id"] == jid)
            if status["state"] == "ready":
                break
            assert status["state"] in ("queued", "running"), status
            assert time.monotonic() < deadline, status
            time.sleep(.1)
        result = _ok(client.get(task_url + "/download"))
        assert result.headers["content-type"] == "audio/mpeg"
        assert status["name"] in result.headers["content-disposition"]
        assert len(result.content) == status["size"] > 1000
    finally:
        _ok(client.delete(task_url))
    for timer in threading.enumerate():
        if isinstance(timer, threading.Timer) and timer.args == (jid,):
            timer.join(timeout=1)
            assert not timer.is_alive(), "a deleted job must not keep its one-hour timer"
    assert client.get(task_url + "/download").status_code == 404
    assert not any(j["id"] == jid for j in _ok(client.get("/api/jobs")).json())


def test_pre_compression_database_still_reads_and_revises(client, tmp_path):
    # Simulate an old on-disk revision independently of the current writer.
    db = sqlite3.connect(tmp_path / "studio.sqlite")
    legacy = dict(
        title="Legacy", bpm=104, settings=dict(mode="solo", pedal=True),
        comments=[], notes=[
            dict(id="n1", t=0, d=1, p=73, v=90, hand="R"),
            dict(id="n2", t=0, d=2, p=46, v=63, hand="L"),
        ],
    )
    try:
        db.executescript("""
            CREATE TABLE pieces(id TEXT PRIMARY KEY, title TEXT, updated REAL, rev INTEGER, source TEXT);
            CREATE TABLE revisions(id TEXT, rev INTEGER, body TEXT, label TEXT, created REAL, PRIMARY KEY(id,rev));
            INSERT INTO pieces VALUES('old', 'Legacy', 0, 1, NULL);
        """)
        db.execute("INSERT INTO revisions VALUES('old',1,?,'Initial',0)", (json.dumps(legacy),))
        db.commit()
    finally:
        db.close()
    url = "/api/projects/old"
    loaded = _ok(client.get(url)).json()
    assert loaded["score"] == legacy
    assert not loaded["stems"]
    assert client.get(url + "/export/source-mid?rev=1").status_code == 400
    assert _download(client, url, "mid").startswith(b"MThd")
    assert _download(client, url, "pdf").startswith(b"%PDF")
    revision = _ok(client.post(url + "/save", json={"base": 1, "title": "Revision 2"})).json()
    assert revision["rev"] == 2 and revision["score"]["title"] == "Revision 2"
    assert _ok(client.get(url + "?rev=1")).json()["score"] == legacy


def test_invalid_parts_do_not_leave_files_or_projects(client, audio, tmp_path):
    for names, keys in [
        (["bass"], ["bass"]),
        (["bass"], ["source", "bass", "vocals"]),
        (["bass", "bass"], ["source", "bass", "bass"]),
        (["bass"], ["source", "short"]),
        (["unknown"], ["source", "bass"]),
    ]:
        bad = _upload(
            client, audio, {"partNames": names, "settings": {"bpm": 120}, "config": {"key": SECRET}}, keys
        )
        assert bad.status_code in (400, 422)
        assert SECRET not in bad.text
    assert not list(tmp_path.rglob("*.mp3"))
    assert _ok(client.get("/api/projects")).json() == []


def test_reject_invalid_sheet_snapshot_and_export_inputs(client):
    project = _ok(client.post("/api/projects")).json()
    url = "/api/projects/" + project["id"]
    for kind in ("primo-pdf", "secondo-musicxml", "unknown"):
        assert client.get(f"{url}/export/{kind}?rev=1").status_code in (400, 422)
    for number in (0, -1, 2, 2**63 + 1):
        assert client.get(f"{url}?rev={number}").status_code in (404, 422)
        assert client.get(f"{url}/export/json?rev={number}").status_code in (404, 422)
    for params in (dict(page=0), dict(part="primo"), dict(notes=[]), dict(bpm=-1)):
        assert client.post(url + "/sheet", json={"base": 1, **params}).status_code in (400, 422)
    assert client.post(url + "/jobs", json={"rev": 999, "kind": "mp3"}).status_code == 404
    assert client.post(url + "/jobs", json={"rev": 1, "kind": "exe"}).status_code == 422
    assert client.get("/api/jobs/missing/download").status_code == 404
    bad = dict(project["score"], config={"key": SECRET}, bpm=-1)
    rejected = client.post("/api/import", files={"file": ("bad.json", json.dumps(bad))})
    assert rejected.status_code == 422 and SECRET not in rejected.text
    assert len(_ok(client.get("/api/projects")).json()) == 1


def test_recording_removed_outside_studio(client, duet, tmp_path):
    url = "/api/projects/" + duet["id"]
    clips = list(tmp_path.glob("*.mp3"))
    assert len(clips) == 3
    for clip in clips:
        clip.unlink()
    current = _ok(client.get(url)).json()
    assert not current["audio"] and not current["stems"]
    assert client.get(url + "/audio").status_code == 404
    assert client.get(url + "/audio?track=bass").status_code == 404
    assert _download(client, url, "mid").startswith(b"MThd")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows denies renaming open recordings")
def test_delete_while_audio_open_rolls_back_whole_project(client, duet, audio, tmp_path):
    url = "/api/projects/" + duet["id"]
    original = next(f for f in tmp_path.glob("*.mp3") if f.read_bytes() == audio["source"])
    with original.open("rb"):
        assert client.delete(url + "?rev=1").status_code == 409
    original.chmod(stat.S_IREAD)
    try:
        assert client.delete(url + "?rev=1").status_code == 409
    finally:
        original.chmod(stat.S_IWRITE)
    current = _ok(client.get(url)).json()
    assert current["score"] == duet["score"]
    assert _ok(client.get(url + "/audio")).content == audio["source"]
    for track in ("vocals", "bass"):
        assert _ok(client.get(url + "/audio?track=" + track)).content == audio[track]
    _ok(client.delete(url + "?rev=1"))
    assert not list(tmp_path.glob("*.mp3")) and not list(tmp_path.glob(".remove-*"))

@pytest.mark.skipif(sys.platform != "win32", reason="Windows renderer tree cancellation")
def test_cancel_terminates_running_worker_before_cleanup(client):
    from iori import jobs

    doc = _ok(client.post("/api/projects")).json()
    job = _ok(client.post(f"/api/projects/{doc['id']}/jobs", json={"rev": 1, "kind": "mp4"})).json()
    jid = job["id"]
    deadline = time.monotonic() + 10
    while jobs._jobs[jid]["state"] == "queued":
        assert time.monotonic() < deadline
        time.sleep(.05)
    process = jobs._jobs[jid]["_proc"]
    assert process.poll() is None
    _ok(client.delete("/api/jobs/" + jid))
    assert process.poll() is not None
    assert client.get("/api/jobs/" + jid + "/download").status_code == 404
