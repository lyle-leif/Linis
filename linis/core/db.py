"""SQLite storage. Plain ``sqlite3`` — no ORM, so every query is visible."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from .config import DEFAULT_SETTINGS, Context

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL              -- JSON
);

CREATE TABLE IF NOT EXISTS scans (
    id           INTEGER PRIMARY KEY,
    started_at   REAL NOT NULL,
    finished_at  REAL,
    roots        TEXT NOT NULL,      -- JSON list
    files_seen   INTEGER DEFAULT 0,
    files_read   INTEGER DEFAULT 0,  -- files actually opened for hashing
    status       TEXT NOT NULL       -- running | done | failed
);

CREATE TABLE IF NOT EXISTS files (
    id            INTEGER PRIMARY KEY,
    path          TEXT NOT NULL UNIQUE COLLATE NOCASE,
    root          TEXT NOT NULL,
    name          TEXT NOT NULL,
    ext           TEXT NOT NULL,
    size          INTEGER NOT NULL,
    mtime_ns      INTEGER NOT NULL,
    ctime_ns      INTEGER NOT NULL,  -- creation time on Windows
    atime_ns      INTEGER NOT NULL,
    attrs         INTEGER NOT NULL,
    cloud_only    INTEGER NOT NULL DEFAULT 0,
    onedrive      INTEGER NOT NULL DEFAULT 0,
    partial_hash  TEXT,
    full_hash     TEXT,
    label         TEXT,
    last_scan_id  INTEGER
);
CREATE INDEX IF NOT EXISTS files_size ON files(size);
CREATE INDEX IF NOT EXISTS files_full_hash ON files(full_hash);

CREATE TABLE IF NOT EXISTS repos (
    id                INTEGER PRIMARY KEY,
    path              TEXT NOT NULL UNIQUE COLLATE NOCASE,
    kind              TEXT NOT NULL,     -- git | code
    name              TEXT NOT NULL,
    remote_url        TEXT,
    github_url        TEXT,
    branch            TEXT,
    last_commit       TEXT,              -- JSON {hash, date, subject}
    dirty             INTEGER,
    unpushed          INTEGER,
    has_upstream      INTEGER,
    error             TEXT,
    bloat             TEXT,              -- JSON {dirname: bytes}
    last_scan_id      INTEGER
);

CREATE TABLE IF NOT EXISTS suggestions (
    file_id     INTEGER PRIMARY KEY REFERENCES files(id) ON DELETE CASCADE,
    confidence  TEXT NOT NULL,           -- high | medium | low
    kind        TEXT NOT NULL,           -- duplicate | partial | installer | archive | junk | large_old
    reasons     TEXT NOT NULL,           -- JSON list of strings
    keeper_id   INTEGER,                 -- for duplicates: the copy that stays
    summary     TEXT
);

CREATE TABLE IF NOT EXISTS marks (
    file_id     INTEGER PRIMARY KEY REFERENCES files(id) ON DELETE CASCADE,
    source      TEXT NOT NULL,           -- quick | manual
    checked     INTEGER NOT NULL DEFAULT 1,
    confidence  TEXT,
    reasons     TEXT,                    -- JSON
    created_at  REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS keeps (
    id            INTEGER PRIMARY KEY,
    path          TEXT COLLATE NOCASE,
    size          INTEGER,
    partial_hash  TEXT,
    pattern       TEXT,
    created_at    REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS batches (
    id           INTEGER PRIMARY KEY,
    started_at   REAL NOT NULL,
    finished_at  REAL,
    status       TEXT NOT NULL,          -- running | done | undone | partial
    file_count   INTEGER DEFAULT 0,
    total_bytes  INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS batch_items (
    id          INTEGER PRIMARY KEY,
    batch_id    INTEGER NOT NULL REFERENCES batches(id),
    path        TEXT NOT NULL,
    size        INTEGER NOT NULL,
    deleted_at  REAL,
    status      TEXT NOT NULL,           -- recycled | skipped | restored | restore_failed
    note        TEXT
);

CREATE TABLE IF NOT EXISTS ai_cache (
    hash        TEXT PRIMARY KEY,
    model       TEXT NOT NULL,
    summary     TEXT NOT NULL,
    verdict     TEXT NOT NULL,
    reason      TEXT,
    created_at  REAL NOT NULL
);
"""


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(SCHEMA)
    conn.execute(
        "INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', ?)",
        (str(SCHEMA_VERSION),),
    )
    conn.commit()
    return conn


def open_db(ctx: Context) -> sqlite3.Connection:
    return connect(ctx.db_path)


def get_setting(conn: sqlite3.Connection, key: str) -> Any:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    if row is None:
        return DEFAULT_SETTINGS.get(key)
    return json.loads(row["value"])


def set_setting(conn: sqlite3.Connection, key: str, value: Any) -> None:
    if key not in DEFAULT_SETTINGS:
        raise KeyError(f"Unknown setting: {key}")
    conn.execute(
        "INSERT INTO settings(key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, json.dumps(value)),
    )
    conn.commit()


def all_settings(conn: sqlite3.Connection) -> dict[str, Any]:
    return {k: get_setting(conn, k) for k in DEFAULT_SETTINGS}
