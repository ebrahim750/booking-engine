"""Schema and connection handling.

The integrity rule of this system lives in one place: a primary key on
`(unit_id, night)` in the occupancy table. Two guests cannot hold the same unit
for the same night because the database refuses the second insert — not because
the application remembered to check.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS properties (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    timezone TEXT NOT NULL DEFAULT 'Africa/Nairobi',
    currency TEXT NOT NULL DEFAULT 'USD',
    calendar_token TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS unit_types (
    id TEXT PRIMARY KEY,
    property_id TEXT NOT NULL REFERENCES properties(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    base_rate_cents INTEGER NOT NULL CHECK (base_rate_cents >= 0),
    max_occupancy INTEGER NOT NULL DEFAULT 2 CHECK (max_occupancy > 0),
    included_guests INTEGER NOT NULL DEFAULT 2,
    extra_guest_cents INTEGER NOT NULL DEFAULT 0,
    min_stay_nights INTEGER NOT NULL DEFAULT 1 CHECK (min_stay_nights >= 1)
);

CREATE TABLE IF NOT EXISTS units (
    id TEXT PRIMARY KEY,
    unit_type_id TEXT NOT NULL REFERENCES unit_types(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1
);

-- Seasonal overrides. A row applies to nights in [start_date, end_date).
CREATE TABLE IF NOT EXISTS rate_rules (
    id TEXT PRIMARY KEY,
    unit_type_id TEXT NOT NULL REFERENCES unit_types(id) ON DELETE CASCADE,
    start_date TEXT NOT NULL,
    end_date TEXT NOT NULL,
    nightly_cents INTEGER NOT NULL CHECK (nightly_cents >= 0),
    min_stay_nights INTEGER,
    label TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS reservations (
    id TEXT PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    unit_id TEXT NOT NULL REFERENCES units(id),
    property_id TEXT NOT NULL REFERENCES properties(id),
    check_in TEXT NOT NULL,
    check_out TEXT NOT NULL,
    guests INTEGER NOT NULL,
    guest_name TEXT NOT NULL,
    guest_email TEXT NOT NULL,
    status TEXT NOT NULL,
    nightly_breakdown TEXT NOT NULL DEFAULT '[]',
    total_cents INTEGER NOT NULL,
    currency TEXT NOT NULL,
    hold_expires_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- One row per occupied night. The primary key is the double-booking guard and
-- it covers OTA calendar blocks as well as reservations, so an imported block
-- can never overlap a sold night.
CREATE TABLE IF NOT EXISTS occupancy (
    unit_id TEXT NOT NULL REFERENCES units(id),
    night TEXT NOT NULL,
    kind TEXT NOT NULL,
    ref_id TEXT NOT NULL,
    PRIMARY KEY (unit_id, night)
);

CREATE TABLE IF NOT EXISTS payments (
    id TEXT PRIMARY KEY,
    reservation_id TEXT NOT NULL REFERENCES reservations(id),
    provider_ref TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL,
    amount_cents INTEGER NOT NULL,
    currency TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL
);

-- Every provider event id is recorded once. A retried webhook hits this table
-- and returns 200 without touching money, which is the whole point of
-- idempotency in a payment path.
CREATE TABLE IF NOT EXISTS webhook_events (
    provider TEXT NOT NULL,
    event_id TEXT NOT NULL,
    reservation_id TEXT,
    payload TEXT NOT NULL,
    received_at TEXT NOT NULL,
    PRIMARY KEY (provider, event_id)
);

CREATE INDEX IF NOT EXISTS idx_occ_night ON occupancy(night);
CREATE INDEX IF NOT EXISTS idx_res_status ON reservations(status, hold_expires_at);
"""


def connect(path: str | Path) -> sqlite3.Connection:
    """Open a connection with sane defaults for a small booking workload."""
    # check_same_thread=False because FastAPI runs a sync dependency in a worker
    # thread and the handler in the event loop. Each request gets its own
    # connection, so nothing is shared concurrently.
    conn = sqlite3.connect(str(path), timeout=30, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def initialise(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
