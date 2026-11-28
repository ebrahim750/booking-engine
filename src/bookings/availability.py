"""Availability queries.

Availability is derived, never stored. A stored `available` flag has to be kept
in sync with every reservation, block and cancellation; deriving it from the
occupancy table means it cannot drift.
"""

from __future__ import annotations

import sqlite3
from datetime import date

from .dates import nights_between


def free_units(
    conn: sqlite3.Connection, unit_type_id: str, check_in: date, check_out: date
) -> list[str]:
    """Units of this type with every requested night unoccupied."""
    nights = nights_between(check_in, check_out)
    if not nights:
        return []

    candidates = conn.execute(
        "SELECT id FROM units WHERE unit_type_id = ? AND active = 1 ORDER BY name",
        (unit_type_id,),
    ).fetchall()
    if not candidates:
        return []

    placeholders = ",".join("?" for _ in nights)
    busy = conn.execute(
        f"SELECT DISTINCT unit_id FROM occupancy WHERE night IN ({placeholders})",
        [n.isoformat() for n in nights],
    ).fetchall()
    busy_ids = {row["unit_id"] for row in busy}

    return [row["id"] for row in candidates if row["id"] not in busy_ids]


def is_free(conn: sqlite3.Connection, unit_id: str, check_in: date, check_out: date) -> bool:
    nights = nights_between(check_in, check_out)
    if not nights:
        return False
    placeholders = ",".join("?" for _ in nights)
    taken = conn.execute(
        f"SELECT 1 FROM occupancy WHERE unit_id = ? AND night IN ({placeholders}) LIMIT 1",
        [unit_id, *[n.isoformat() for n in nights]],
    ).fetchone()
    return taken is None


def occupied_nights(conn: sqlite3.Connection, unit_id: str, start: date, end: date):
    return conn.execute(
        "SELECT night, kind, ref_id FROM occupancy "
        "WHERE unit_id = ? AND night >= ? AND night < ? ORDER BY night",
        (unit_id, start.isoformat(), end.isoformat()),
    ).fetchall()
