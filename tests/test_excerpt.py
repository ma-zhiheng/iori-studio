"""Bar selection is an export parameter, never an edit to the underlying score."""

import json
import time
from copy import deepcopy

import pytest
from pydantic import ValidationError

from iori import jobs, recital, render, store


def phrase():
    data = (
        ("L", 40, 2, 2),
        ("R", 62, 3, 2),
        ("L", 44, 4, 1),
        ("R", 63, 7, 2),
        ("L", 42, 8, 1),
        ("R", 65, 16, 1),
    )
    return {
        "title": "Four beats",
        "settings": {"mode": "solo", "pedal": False},
        "bpm": 120,
        "comments": [],
        "notes": [
            {"id": str(i), "hand": h, "p": p, "t": t, "d": d, "v": 73}
            for i, (h, p, t, d) in enumerate(data)
        ],
    }


def test_clip_includes_held_keys_without_opening_the_next_bar():
    source = phrase()
    old = deepcopy(source)
    cut = render.excerpt(source, 2, 2)
    assert [(n["id"], n["t"], n["d"]) for n in cut["notes"]] == [
        ("1", 0, 1),
        ("2", 0, 1),
        ("3", 3, 1),
    ]
    assert "comments" not in cut and source == old
    assert render.excerpt(source, 1, 5)["notes"] == source["notes"]


@pytest.mark.parametrize("bars", [(3, 2), (1, 6), (0, 2), (4, 4)])
def test_invalid_or_empty(bars):
    with pytest.raises(ValueError):
        render.excerpt(phrase(), *bars)


@pytest.mark.parametrize("bars", [[True, 1], [1.5, 2], [1], [0, 2], [1, 817]])
def test_reject_invalid_job_bars(bars):
    with pytest.raises(ValidationError):
        jobs.JobRequest(rev=1, kind="mp4", bars=bars)


def test_job_is_shorter_and_does_not_change_project(tmp_path, monkeypatch):
    monkeypatch.setenv("IORI_HOME", str(tmp_path))
    pid = store.save(phrase(), "test")["id"]
    with pytest.raises(ValueError):
        jobs.submit(pid, jobs.JobRequest(rev=1, kind="zip", bars=(2, 2)))
    job = jobs.submit(pid, jobs.JobRequest(rev=1, kind="mp3", bars=(2, 2)))
    jid = job["id"]
    try:
        assert job["name"] == "iori-v1-bars-2-2.mp3"
        deadline = time.monotonic() + 60
        while True:
            status = next(item for item in jobs.listing() if item["id"] == jid)
            if status["state"] == "ready":
                break
            assert (
                status["state"] in {"queued", "running"} and time.monotonic() < deadline
            ), status
            time.sleep(0.1)
        path, mime = jobs.download(jid)
        assert mime == "audio/mpeg"
        # Four beats at 120 bpm plus the renderer's decay, encoded at 256 kbit/s.
        assert 2.7 < path.stat().st_size / 32000 < 3
        assert store.read(pid)["score"] == phrase()
    finally:
        jobs.cancel(jid)


def test_recital_applies_bars_before_render(tmp_path, monkeypatch):
    def capture(score, path, height):
        assert [n["id"] for n in score["notes"]] == ["1", "2", "3"]
        assert max(n["t"] + n["d"] for n in score["notes"]) == 4
        path.write_bytes(b"sample")

    source = tmp_path / "score.json"
    source.write_text(json.dumps(phrase()), encoding="utf8")
    dest = tmp_path / "excerpt.blend"
    monkeypatch.setattr(render, "blend", capture)
    recital.main([str(source), "--output", str(dest), "--bars", "2", "2"])
    assert dest.read_bytes() == b"sample"
