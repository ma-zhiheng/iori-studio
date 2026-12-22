"""Exercise pair selection through the same multipart endpoints used by the UI."""

import json

from fastapi.testclient import TestClient

from iori import pipeline, render
from iori.schema import Input
from iori.server import app


def test_pair_import_search_selection_and_portable_copy(tmp_path, monkeypatch):
    monkeypatch.setenv("IORI_HOME", str(tmp_path))
    piece = pipeline.build(Input(), pipeline.miniature(), "Study", [])
    with TestClient(app, headers={"Host": "localhost", "x-iori": "studio"}) as client:
        reply = client.post(
            "/api/pairs",
            data={"name": "Study 12"},
            files={
                "source": ("private-original.mid", render.source_midi(piece)),
                "arrangement": ("private-arrangement.mid", render.midi(piece)),
            },
        )
        assert reply.status_code == 200, reply.text
        card = reply.json()
        assert card["pair"]["matched"] >= 8
        assert not list(tmp_path.glob("*.mid"))
        assert "private-" not in (tmp_path / "pairs.json").read_text("utf8")
        result = client.get("/api/references?q=Study").json()
        assert result[0]["id"] == card["id"] and "motifs" not in result[0]
        reply = client.post(
            "/api/projects", data={"options": json.dumps({"indexed": [card["id"]]})}
        )
        assert reply.status_code == 200, reply.text
        score = reply.json()["score"]
        assert score["references"][0]["pair"] == card["pair"]
        response = client.post(
            "/api/import", files={"file": ("snapshot.json", json.dumps(score))}
        )
        assert response.status_code == 200, response.text[:180]
        copy = response.json()["score"]
        for k in ("pair", "role_motifs", "motifs"):
            assert copy["references"][0][k] == score["references"][0][k]
        assert copy["notes"] == score["notes"]
        assert (
            client.post(
                "/api/projects",
                data={"options": json.dumps({"indexed": ["pair-wrong"]})},
            ).status_code
            == 400
        )
