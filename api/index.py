import base64
import hashlib
import hmac
import os
import secrets
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Literal, Optional

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

VOTE_TIERS = {
    "talent": {"label": "Um talento !!", "emoji": "🌟", "points": 5},
    "guitar": {"label": "Com um violão, passa !", "emoji": "🎸", "points": 3},
    "tomato": {"label": "Jogaria um tomate", "emoji": "🍅", "points": 1},
}

BASE_DIR = Path(__file__).resolve().parent.parent
PUBLIC_DIR = BASE_DIR / "public"
SESSION_COOKIE_NAME = "juror_session"
SESSION_TTL_SECONDS = 30 * 24 * 60 * 60
PASSWORD_SCRYPT_N = 2**14


def _secure_cookie() -> bool:
    setting = os.getenv("COOKIE_SECURE")
    if setting is not None:
        return setting.lower() in {"1", "true", "yes"}
    return os.getenv("VERCEL") == "1"


def _get_database_url() -> Optional[str]:
    url = os.getenv("DATABASE_URL") or os.getenv("POSTGRES_URL")
    if url and url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://") :]
    return url


def _is_postgres() -> bool:
    return bool(_get_database_url())


@contextmanager
def get_conn():
    db_url = _get_database_url()
    if db_url:
        import psycopg
        from psycopg.rows import dict_row

        conn = psycopg.connect(db_url, row_factory=dict_row)
        try:
            yield conn, "postgres"
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
    else:
        sqlite_path = os.getenv("SQLITE_PATH", str(BASE_DIR / "karaoke.db"))
        conn = sqlite3.connect(sqlite_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn, "sqlite"
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


_DB_INITIALIZED = False


def _migrate_sqlite_votes_if_needed(conn: sqlite3.Connection) -> None:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='votes'"
    ).fetchone()
    if row and row["sql"] and "UNIQUE" not in row["sql"].upper():
        conn.execute(
            """
            CREATE TABLE votes_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                singer_id INTEGER NOT NULL REFERENCES singers(id) ON DELETE CASCADE,
                voter_token TEXT NOT NULL,
                voter_name TEXT NOT NULL,
                tier TEXT NOT NULL,
                points INTEGER NOT NULL,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                UNIQUE (singer_id, voter_token)
            )
            """
        )
        conn.execute(
            """
            INSERT INTO votes_new (id, singer_id, voter_token, voter_name, tier, points, created_at)
            SELECT id, singer_id, voter_token, voter_name, tier, points, created_at
            FROM votes
            WHERE id IN (
                SELECT MAX(id) FROM votes GROUP BY singer_id, voter_token
            )
            """
        )
        conn.execute("DROP TABLE votes")
        conn.execute("ALTER TABLE votes_new RENAME TO votes")


def ensure_db() -> None:
    global _DB_INITIALIZED
    if _DB_INITIALIZED:
        return

    with get_conn() as (conn, backend):
        if backend == "postgres":
            with conn.cursor() as cur:
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS jurors (
                        id SERIAL PRIMARY KEY,
                        voter_token TEXT UNIQUE NOT NULL,
                        name TEXT NOT NULL,
                        email TEXT NOT NULL DEFAULT '',
                        username_key TEXT,
                        password_hash TEXT,
                        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                    )
                    """
                )
                cur.execute("ALTER TABLE jurors ADD COLUMN IF NOT EXISTS username_key TEXT")
                cur.execute("ALTER TABLE jurors ADD COLUMN IF NOT EXISTS password_hash TEXT")
                cur.execute(
                    """
                    CREATE UNIQUE INDEX IF NOT EXISTS jurors_username_key_idx
                    ON jurors (username_key)
                    """
                )
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS juror_sessions (
                        token_hash TEXT PRIMARY KEY,
                        voter_token TEXT NOT NULL REFERENCES jurors(voter_token) ON DELETE CASCADE,
                        expires_at BIGINT NOT NULL
                    )
                    """
                )
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS singers (
                        id SERIAL PRIMARY KEY,
                        name TEXT NOT NULL,
                        song TEXT NOT NULL,
                        artist TEXT NOT NULL DEFAULT '',
                        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                    )
                    """
                )
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS votes (
                        id SERIAL PRIMARY KEY,
                        singer_id INTEGER NOT NULL REFERENCES singers(id) ON DELETE CASCADE,
                        voter_token TEXT NOT NULL,
                        voter_name TEXT NOT NULL,
                        tier TEXT NOT NULL,
                        points INTEGER NOT NULL,
                        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                        UNIQUE (singer_id, voter_token)
                    )
                    """
                )
                cur.execute(
                    """
                    CREATE UNIQUE INDEX IF NOT EXISTS votes_singer_id_voter_token_idx
                    ON votes (singer_id, voter_token)
                    """
                )
        else:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS jurors (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    voter_token TEXT UNIQUE NOT NULL,
                    name TEXT NOT NULL,
                    email TEXT NOT NULL DEFAULT '',
                    username_key TEXT,
                    password_hash TEXT,
                    created_at TEXT NOT NULL DEFAULT (datetime('now'))
                )
                """
            )
            juror_columns = {
                row["name"] for row in conn.execute("PRAGMA table_info(jurors)").fetchall()
            }
            if "username_key" not in juror_columns:
                conn.execute("ALTER TABLE jurors ADD COLUMN username_key TEXT")
            if "password_hash" not in juror_columns:
                conn.execute("ALTER TABLE jurors ADD COLUMN password_hash TEXT")
            conn.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS jurors_username_key_idx
                ON jurors (username_key)
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS juror_sessions (
                    token_hash TEXT PRIMARY KEY,
                    voter_token TEXT NOT NULL REFERENCES jurors(voter_token) ON DELETE CASCADE,
                    expires_at INTEGER NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS singers (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    song TEXT NOT NULL,
                    artist TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT (datetime('now'))
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS votes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    singer_id INTEGER NOT NULL REFERENCES singers(id) ON DELETE CASCADE,
                    voter_token TEXT NOT NULL,
                    voter_name TEXT NOT NULL,
                    tier TEXT NOT NULL,
                    points INTEGER NOT NULL,
                    created_at TEXT NOT NULL DEFAULT (datetime('now')),
                    UNIQUE (singer_id, voter_token)
                )
                """
            )
            _migrate_sqlite_votes_if_needed(conn)
    _DB_INITIALIZED = True


class JurorCredentials(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    password: str = Field(..., min_length=8, max_length=128)


class VoteCreate(BaseModel):
    singer_id: int = Field(..., gt=0)
    tier: Literal["talent", "guitar", "tomato"]


class SingerCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    song: str = Field(..., min_length=1, max_length=120)
    artist: str = Field(default="", max_length=80)


app = FastAPI(title="The Voice da Firma API", version="1.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def _hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    password_hash = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=PASSWORD_SCRYPT_N,
        r=8,
        p=1,
        dklen=64,
    )
    salt_value = base64.urlsafe_b64encode(salt).decode("ascii")
    hash_value = base64.urlsafe_b64encode(password_hash).decode("ascii")
    return f"scrypt$16384$8$1${salt_value}${hash_value}"


def _verify_password(password: str, stored_hash: Optional[str]) -> bool:
    if not stored_hash:
        return False
    try:
        algorithm, n_value, r_value, p_value, salt_value, hash_value = stored_hash.split("$")
        if (algorithm, n_value, r_value, p_value) != ("scrypt", "16384", "8", "1"):
            return False
        salt = base64.urlsafe_b64decode(salt_value.encode("ascii"))
        expected_hash = base64.urlsafe_b64decode(hash_value.encode("ascii"))
    except (ValueError, UnicodeEncodeError):
        return False
    if len(salt) != 16 or len(expected_hash) != 64:
        return False

    actual_hash = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=PASSWORD_SCRYPT_N,
        r=8,
        p=1,
        dklen=len(expected_hash),
    )
    return hmac.compare_digest(actual_hash, expected_hash)


def _store_session(voter_token: str) -> str:
    session_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(session_token.encode("utf-8")).hexdigest()
    expires_at = int(time.time()) + SESSION_TTL_SECONDS
    with get_conn() as (conn, backend):
        if backend == "postgres":
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM juror_sessions WHERE expires_at <= %s",
                    (int(time.time()),),
                )
                cur.execute(
                    """
                    INSERT INTO juror_sessions (token_hash, voter_token, expires_at)
                    VALUES (%s, %s, %s)
                    """,
                    (token_hash, voter_token, expires_at),
                )
        else:
            conn.execute(
                "DELETE FROM juror_sessions WHERE expires_at <= ?",
                (int(time.time()),),
            )
            conn.execute(
                """
                INSERT INTO juror_sessions (token_hash, voter_token, expires_at)
                VALUES (?, ?, ?)
                """,
                (token_hash, voter_token, expires_at),
            )
    return session_token


def _current_juror(request: Request):
    session_token = request.cookies.get(SESSION_COOKIE_NAME)
    if not session_token:
        return None

    ensure_db()
    token_hash = hashlib.sha256(session_token.encode("utf-8")).hexdigest()
    with get_conn() as (conn, backend):
        if backend == "postgres":
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT j.voter_token, j.name
                    FROM juror_sessions js
                    JOIN jurors j ON j.voter_token = js.voter_token
                    WHERE js.token_hash = %s AND js.expires_at > %s
                    """,
                    (token_hash, int(time.time())),
                )
                return cur.fetchone()
        return conn.execute(
            """
            SELECT j.voter_token, j.name
            FROM juror_sessions js
            JOIN jurors j ON j.voter_token = js.voter_token
            WHERE js.token_hash = ? AND js.expires_at > ?
            """,
            (token_hash, int(time.time())),
        ).fetchone()


def _set_session_cookie(response: Response, session_token: str) -> None:
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=session_token,
        httponly=True,
        secure=_secure_cookie(),
        samesite="lax",
        path="/",
    )


def _clear_session_cookie(response: Response) -> None:
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        httponly=True,
        secure=_secure_cookie(),
        samesite="lax",
        path="/",
    )


def _fetch_singers_with_stats(voter_token: Optional[str] = None):
    ensure_db()
    with get_conn() as (conn, backend):
        if backend == "postgres":
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT
                        s.id,
                        s.name,
                        s.song,
                        s.artist,
                        s.created_at,
                        COALESCE(SUM(v.points), 0) AS total_points,
                        COUNT(v.id) AS total_votes,
                        COALESCE(SUM(CASE WHEN v.tier = 'talent' THEN 1 ELSE 0 END), 0) AS talent_count,
                        COALESCE(SUM(CASE WHEN v.tier = 'guitar' THEN 1 ELSE 0 END), 0) AS guitar_count,
                        COALESCE(SUM(CASE WHEN v.tier = 'tomato' THEN 1 ELSE 0 END), 0) AS tomato_count
                    FROM singers s
                    LEFT JOIN votes v ON v.singer_id = s.id
                    GROUP BY s.id
                    ORDER BY total_points DESC, total_votes DESC, s.created_at ASC
                    """
                )
                rows = cur.fetchall()
                my_stats = {}
                if voter_token:
                    cur.execute(
                        """
                        SELECT singer_id, COUNT(*) AS cnt,
                               (ARRAY_AGG(tier ORDER BY id DESC))[1] AS last_tier
                        FROM votes
                        WHERE voter_token = %s
                        GROUP BY singer_id
                        """,
                        (voter_token,),
                    )
                    my_stats = {
                        r["singer_id"]: {"count": int(r["cnt"]), "last_tier": r["last_tier"]}
                        for r in cur.fetchall()
                    }
        else:
            rows = conn.execute(
                """
                SELECT
                    s.id,
                    s.name,
                    s.song,
                    s.artist,
                    s.created_at,
                    COALESCE(SUM(v.points), 0) AS total_points,
                    COUNT(v.id) AS total_votes,
                    COALESCE(SUM(CASE WHEN v.tier = 'talent' THEN 1 ELSE 0 END), 0) AS talent_count,
                    COALESCE(SUM(CASE WHEN v.tier = 'guitar' THEN 1 ELSE 0 END), 0) AS guitar_count,
                    COALESCE(SUM(CASE WHEN v.tier = 'tomato' THEN 1 ELSE 0 END), 0) AS tomato_count
                FROM singers s
                LEFT JOIN votes v ON v.singer_id = s.id
                GROUP BY s.id
                ORDER BY total_points DESC, total_votes DESC, s.created_at ASC
                """
            ).fetchall()
            my_stats = {}
            if voter_token:
                vote_rows = conn.execute(
                    """
                    SELECT singer_id, tier
                    FROM votes
                    WHERE voter_token = ?
                    ORDER BY id ASC
                    """,
                    (voter_token,),
                ).fetchall()
                for vr in vote_rows:
                    sid = vr["singer_id"]
                    entry = my_stats.setdefault(sid, {"count": 0, "last_tier": None})
                    entry["count"] += 1
                    entry["last_tier"] = vr["tier"]

    singers = []
    total_all_votes = 0
    total_all_points = 0
    for idx, r in enumerate(rows, start=1):
        total_points = int(r["total_points"])
        total_votes = int(r["total_votes"])
        total_all_votes += total_votes
        total_all_points += total_points
        mine = my_stats.get(r["id"], {"count": 0, "last_tier": None})
        singers.append(
            {
                "rank": idx,
                "id": r["id"],
                "name": r["name"],
                "song": r["song"],
                "artist": r["artist"],
                "created_at": str(r["created_at"]),
                "total_points": total_points,
                "total_votes": total_votes,
                "avg_points": round(total_points / total_votes, 1) if total_votes else 0.0,
                "breakdown": {
                    "talent": int(r["talent_count"]),
                    "guitar": int(r["guitar_count"]),
                    "tomato": int(r["tomato_count"]),
                },
                "my_votes_count": mine["count"],
                "my_vote": mine["last_tier"],
            }
        )

    return {
        "singers": singers,
        "summary": {
            "total_singers": len(singers),
            "total_votes": total_all_votes,
            "total_points": total_all_points,
        },
    }


@app.get("/api/health")
def health():
    ensure_db()
    return {
        "status": "ok",
        "storage": "postgres" if _is_postgres() else "sqlite",
    }


@app.get("/api/config")
def get_config():
    return {
        "event": "The Voice da Firma",
        "tiers": VOTE_TIERS,
    }


@app.post("/api/jurors/register", status_code=201)
def juror_register(payload: JurorCredentials, response: Response):
    ensure_db()
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Nome do jurado é obrigatório.")

    username_key = name.casefold()
    voter_token = str(uuid.uuid4())
    password_hash = _hash_password(payload.password)

    with get_conn() as (conn, backend):
        if backend == "postgres":
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO jurors (voter_token, name, username_key, password_hash)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (username_key) DO NOTHING
                    RETURNING voter_token, name
                    """,
                    (voter_token, name, username_key, password_hash),
                )
                juror = cur.fetchone()
        else:
            cur = conn.execute(
                """
                INSERT INTO jurors (voter_token, name, username_key, password_hash)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (username_key) DO NOTHING
                """,
                (voter_token, name, username_key, password_hash),
            )
            juror = (
                {"voter_token": voter_token, "name": name}
                if cur.rowcount
                else None
            )

    if not juror:
        raise HTTPException(status_code=409, detail="Esse nome de jurado já está cadastrado.")
    _set_session_cookie(response, _store_session(juror["voter_token"]))
    return {"name": juror["name"]}


@app.post("/api/jurors/login")
def juror_login(payload: JurorCredentials, response: Response):
    ensure_db()
    username_key = payload.name.strip().casefold()
    with get_conn() as (conn, backend):
        if backend == "postgres":
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT voter_token, name, password_hash
                    FROM jurors
                    WHERE username_key = %s
                    """,
                    (username_key,),
                )
                juror = cur.fetchone()
        else:
            juror = conn.execute(
                """
                SELECT voter_token, name, password_hash
                FROM jurors
                WHERE username_key = ?
                """,
                (username_key,),
            ).fetchone()

    if not juror or not _verify_password(payload.password, juror["password_hash"]):
        raise HTTPException(status_code=401, detail="Nome ou senha inválidos.")

    _set_session_cookie(response, _store_session(juror["voter_token"]))
    return {"name": juror["name"]}


@app.get("/api/auth/me")
def current_juror(request: Request):
    juror = _current_juror(request)
    if not juror:
        raise HTTPException(status_code=401, detail="Você não está conectado.")
    return {"name": juror["name"]}


@app.post("/api/auth/logout")
def juror_logout(request: Request, response: Response):
    ensure_db()
    session_token = request.cookies.get(SESSION_COOKIE_NAME)
    if session_token:
        token_hash = hashlib.sha256(session_token.encode("utf-8")).hexdigest()
        with get_conn() as (conn, backend):
            if backend == "postgres":
                with conn.cursor() as cur:
                    cur.execute(
                        "DELETE FROM juror_sessions WHERE token_hash = %s",
                        (token_hash,),
                    )
            else:
                conn.execute(
                    "DELETE FROM juror_sessions WHERE token_hash = ?",
                    (token_hash,),
                )
    _clear_session_cookie(response)
    return {"ok": True}


@app.get("/api/jurors")
def list_jurors():
    ensure_db()
    with get_conn() as (conn, backend):
        if backend == "postgres":
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT j.id, j.name, j.email, j.created_at,
                           COUNT(v.id) AS votes_cast
                    FROM jurors j
                    LEFT JOIN votes v ON v.voter_token = j.voter_token
                    GROUP BY j.id
                    ORDER BY votes_cast DESC, j.created_at DESC
                    """
                )
                rows = [dict(r) for r in cur.fetchall()]
        else:
            rows = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT j.id, j.name, j.email, j.created_at,
                           COUNT(v.id) AS votes_cast
                    FROM jurors j
                    LEFT JOIN votes v ON v.voter_token = j.voter_token
                    GROUP BY j.id
                    ORDER BY votes_cast DESC, j.created_at DESC
                    """
                ).fetchall()
            ]
    for r in rows:
        r["created_at"] = str(r["created_at"])
        r["votes_cast"] = int(r["votes_cast"])
    return {"jurors": rows, "total_jurors": len(rows)}


@app.get("/api/singers")
def list_singers(request: Request):
    juror = _current_juror(request)
    return _fetch_singers_with_stats(juror["voter_token"] if juror else None)


@app.get("/api/rankings")
def get_rankings(request: Request):
    juror = _current_juror(request)
    data = _fetch_singers_with_stats(juror["voter_token"] if juror else None)

    by_singer: dict[str, dict] = {}
    for item in data["singers"]:
        key = item["name"].strip().lower()
        if key not in by_singer:
            by_singer[key] = {
                "name": item["name"].strip(),
                "songs": [],
                "songs_count": 0,
                "total_points": 0,
                "total_votes": 0,
                "breakdown": {"talent": 0, "guitar": 0, "tomato": 0},
            }
        entry = by_singer[key]
        entry["songs"].append(item["song"])
        entry["songs_count"] += 1
        entry["total_points"] += item["total_points"]
        entry["total_votes"] += item["total_votes"]
        entry["breakdown"]["talent"] += item["breakdown"]["talent"]
        entry["breakdown"]["guitar"] += item["breakdown"]["guitar"]
        entry["breakdown"]["tomato"] += item["breakdown"]["tomato"]

    singer_rankings = sorted(
        by_singer.values(),
        key=lambda x: (-x["total_points"], -x["total_votes"], x["name"].lower()),
    )
    for idx, entry in enumerate(singer_rankings, start=1):
        entry["rank"] = idx
        entry["avg_points"] = (
            round(entry["total_points"] / entry["total_votes"], 1)
            if entry["total_votes"]
            else 0.0
        )

    return {
        "podium": data["singers"][:3],
        "rankings": data["singers"],
        "singer_rankings": singer_rankings,
        "summary": data["summary"],
    }


@app.get("/api/songs")
def list_songs():
    ensure_db()
    with get_conn() as (conn, backend):
        if backend == "postgres":
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT s.id, s.name AS singer_name, s.song, s.artist, s.created_at,
                           COALESCE(SUM(v.points), 0) AS total_points,
                           COUNT(v.id) AS total_votes
                    FROM singers s
                    LEFT JOIN votes v ON v.singer_id = s.id
                    GROUP BY s.id
                    ORDER BY s.created_at DESC
                    """
                )
                rows = [dict(r) for r in cur.fetchall()]
        else:
            rows = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT s.id, s.name AS singer_name, s.song, s.artist, s.created_at,
                           COALESCE(SUM(v.points), 0) AS total_points,
                           COUNT(v.id) AS total_votes
                    FROM singers s
                    LEFT JOIN votes v ON v.singer_id = s.id
                    GROUP BY s.id
                    ORDER BY s.created_at DESC
                    """
                ).fetchall()
            ]
    for r in rows:
        r["created_at"] = str(r["created_at"])
        r["total_points"] = int(r["total_points"])
        r["total_votes"] = int(r["total_votes"])
    return {"songs": rows, "total_songs": len(rows)}


@app.post("/api/singers", status_code=201)
def create_singer(payload: SingerCreate):
    ensure_db()
    name = payload.name.strip()
    song = payload.song.strip()
    artist = payload.artist.strip()

    if not name or not song:
        raise HTTPException(status_code=400, detail="Nome do cantor e música são obrigatórios.")

    with get_conn() as (conn, backend):
        if backend == "postgres":
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id FROM singers
                    WHERE LOWER(name) = LOWER(%s) AND LOWER(song) = LOWER(%s)
                    """,
                    (name, song),
                )
                if cur.fetchone():
                    raise HTTPException(
                        status_code=409,
                        detail="Esse cantor com essa mesma música já está cadastrado!",
                    )
                cur.execute(
                    """
                    INSERT INTO singers (name, song, artist)
                    VALUES (%s, %s, %s)
                    RETURNING id, name, song, artist, created_at
                    """,
                    (name, song, artist),
                )
                row = dict(cur.fetchone())
        else:
            existing = conn.execute(
                """
                SELECT id FROM singers
                WHERE LOWER(name) = LOWER(?) AND LOWER(song) = LOWER(?)
                """,
                (name, song),
            ).fetchone()
            if existing:
                raise HTTPException(
                    status_code=409,
                    detail="Esse cantor com essa mesma música já está cadastrado!",
                )
            cur = conn.execute(
                "INSERT INTO singers (name, song, artist) VALUES (?, ?, ?)",
                (name, song, artist),
            )
            row = dict(
                conn.execute(
                    "SELECT id, name, song, artist, created_at FROM singers WHERE id = ?",
                    (cur.lastrowid,),
                ).fetchone()
            )

    row["created_at"] = str(row["created_at"])
    return row


@app.post("/api/vote")
def cast_vote(payload: VoteCreate, request: Request):
    ensure_db()
    juror = _current_juror(request)
    if not juror:
        raise HTTPException(status_code=401, detail="Faça login para registrar seu voto.")
    voter_name = juror["name"]
    voter_token = juror["voter_token"]

    tier_info = VOTE_TIERS[payload.tier]
    points = tier_info["points"]

    with get_conn() as (conn, backend):
        if backend == "postgres":
            with conn.cursor() as cur:
                cur.execute("SELECT id FROM singers WHERE id = %s", (payload.singer_id,))
                if not cur.fetchone():
                    raise HTTPException(status_code=404, detail="Cantor não encontrado.")
                cur.execute(
                    """
                    INSERT INTO votes (singer_id, voter_token, voter_name, tier, points)
                    VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (singer_id, voter_token)
                    DO UPDATE SET
                        voter_name = EXCLUDED.voter_name,
                        tier = EXCLUDED.tier,
                        points = EXCLUDED.points,
                        created_at = NOW()
                    """,
                    (payload.singer_id, voter_token, voter_name, payload.tier, points),
                )
        else:
            singer = conn.execute(
                "SELECT id FROM singers WHERE id = ?", (payload.singer_id,)
            ).fetchone()
            if not singer:
                raise HTTPException(status_code=404, detail="Cantor não encontrado.")
            conn.execute(
                """
                INSERT INTO votes (singer_id, voter_token, voter_name, tier, points)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT (singer_id, voter_token)
                DO UPDATE SET
                    voter_name = excluded.voter_name,
                    tier = excluded.tier,
                    points = excluded.points,
                    created_at = datetime('now')
                """,
                (payload.singer_id, voter_token, voter_name, payload.tier, points),
            )

    return {
        "ok": True,
        "singer_id": payload.singer_id,
        "tier": payload.tier,
        "points": points,
        "label": tier_info["label"],
    }


if PUBLIC_DIR.exists() and os.getenv("VERCEL") != "1":
    app.mount("/", StaticFiles(directory=str(PUBLIC_DIR), html=True), name="public")
