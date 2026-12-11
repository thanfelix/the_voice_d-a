import importlib
import os
import sqlite3
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_file = tmp_path / "test_karaoke.db"
    monkeypatch.setenv("SQLITE_PATH", str(db_file))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("POSTGRES_URL", raising=False)

    import api.index as index_module

    index_module._DB_INITIALIZED = False
    importlib.reload(index_module)
    index_module._DB_INITIALIZED = False

    with TestClient(index_module.app) as test_client:
        yield test_client


def test_existing_sqlite_database_gets_auth_schema(tmp_path, monkeypatch):
    db_file = tmp_path / "existing_karaoke.db"
    with sqlite3.connect(db_file) as conn:
        conn.execute(
            """
            CREATE TABLE jurors (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                voter_token TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL,
                email TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """
        )
        conn.execute(
            "INSERT INTO jurors (voter_token, name) VALUES ('old-token', 'Jurado antigo')"
        )

    monkeypatch.setenv("SQLITE_PATH", str(db_file))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("POSTGRES_URL", raising=False)
    index_module = importlib.reload(importlib.import_module("api.index"))
    index_module.ensure_db()

    with sqlite3.connect(db_file) as conn:
        juror_columns = {row[1] for row in conn.execute("PRAGMA table_info(jurors)")}
        session_table = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='juror_sessions'"
        ).fetchone()
        existing_juror = conn.execute(
            "SELECT name FROM jurors WHERE voter_token='old-token'"
        ).fetchone()

    assert {"username_key", "password_hash"} <= juror_columns
    assert session_table == ("juror_sessions",)
    assert existing_juror == ("Jurado antigo",)


def test_health_and_config(client):
    home = client.get("/")
    assert home.status_code == 200
    assert "Karaokê" in home.text

    res = client.get("/api/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok", "storage": "sqlite"}

    cfg = client.get("/api/config")
    assert cfg.status_code == 200
    assert cfg.json()["event"] == "The Voice da Firma"
    tiers = cfg.json()["tiers"]
    assert tiers["talent"]["points"] == 5
    assert tiers["guitar"]["points"] == 3
    assert tiers["tomato"]["points"] == 1


def test_juror_login_and_listing(client):
    registration = client.post(
        "/api/jurors/register",
        json={"name": "João Pedro", "password": "senha-segura-123"},
    )
    assert registration.status_code == 201
    assert registration.json() == {"name": "João Pedro"}
    assert client.cookies.get("juror_session")
    cookie_header = registration.headers["set-cookie"]
    assert "HttpOnly" in cookie_header
    assert "SameSite=lax" in cookie_header
    assert "Max-Age" not in cookie_header
    assert client.get("/api/auth/me").json() == {"name": "João Pedro"}
    with sqlite3.connect(os.environ["SQLITE_PATH"]) as conn:
        stored_hash = conn.execute(
            "SELECT password_hash FROM jurors WHERE username_key = ?",
            ("joão pedro",),
        ).fetchone()[0]
    assert stored_hash.startswith("scrypt$")
    assert stored_hash != "senha-segura-123"

    duplicate = client.post(
        "/api/jurors/register",
        json={"name": "joão pedro", "password": "outra-senha-123"},
    )
    assert duplicate.status_code == 409

    client.post("/api/auth/logout")
    assert client.get("/api/auth/me").status_code == 401

    invalid_login = client.post(
        "/api/jurors/login",
        json={"name": "João Pedro", "password": "senha-incorreta"},
    )
    assert invalid_login.status_code == 401

    login = client.post(
        "/api/jurors/login",
        json={"name": "JOÃO PEDRO", "password": "senha-segura-123"},
    )
    assert login.status_code == 200
    assert login.json() == {"name": "João Pedro"}
    assert client.get("/api/auth/me").json() == {"name": "João Pedro"}

    listed = client.get("/api/jurors")
    assert listed.status_code == 200
    assert listed.json()["total_jurors"] == 1
    assert listed.json()["jurors"][0]["name"] == "João Pedro"


def test_register_singer_and_songs_endpoint(client):
    res = client.post(
        "/api/singers",
        json={"name": "Ana", "song": "Evidências", "artist": "Chitãozinho & Xororó"},
    )
    assert res.status_code == 201

    dup = client.post(
        "/api/singers",
        json={"name": "ana", "song": "evidências", "artist": ""},
    )
    assert dup.status_code == 409

    songs = client.get("/api/songs")
    assert songs.status_code == 200
    assert songs.json()["total_songs"] == 1
    assert songs.json()["songs"][0]["song"] == "Evidências"


def test_one_vote_per_singer_per_juror_and_rankings(client):
    assert client.post("/api/vote", json={"singer_id": 1, "tier": "talent"}).status_code == 401
    client.post(
        "/api/jurors/register",
        json={"name": "João", "password": "senha-segura-123"},
    )

    s1 = client.post("/api/singers", json={"name": "Carlos", "song": "Bohemian Rhapsody"}).json()
    s2 = client.post("/api/singers", json={"name": "Mariana", "song": "Tempo Perdido"}).json()

    # Mesmo jurado vota no Carlos (1 pt) e depois muda sua nota no Carlos para 3 pts -> continua 1 voto!
    client.post(
        "/api/vote",
        json={
            "singer_id": s1["id"],
            "tier": "tomato",
            "voter_token": "identidade-falsificada",
            "voter_name": "Outro jurado",
        },
    )
    with TestClient(client.app) as another_browser:
        login = another_browser.post(
            "/api/jurors/login",
            json={"name": "João", "password": "senha-segura-123"},
        )
        assert login.status_code == 200
        another_browser.post(
            "/api/vote",
            json={"singer_id": s1["id"], "tier": "guitar"},
        )
    # Mesmo jurado também pode votar na Mariana (5 pts)
    client.post(
        "/api/vote",
        json={"singer_id": s2["id"], "tier": "talent"},
    )

    rankings = client.get("/api/rankings").json()
    assert rankings["summary"]["total_singers"] == 2
    assert rankings["summary"]["total_votes"] == 2
    assert rankings["summary"]["total_points"] == 8

    first, second = rankings["rankings"]
    assert first["name"] == "Mariana"
    assert first["total_points"] == 5
    assert first["total_votes"] == 1
    assert first["my_vote"] == "talent"

    assert second["name"] == "Carlos"
    assert second["total_points"] == 3
    assert second["total_votes"] == 1
    assert second["my_vote"] == "guitar"
