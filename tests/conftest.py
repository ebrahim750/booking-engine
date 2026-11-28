from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

from bookings import db, seed
from bookings.api import create_app


@pytest.fixture
def db_path(tmp_path):
    return str(tmp_path / "bookings.db")


@pytest.fixture
def conn(db_path) -> sqlite3.Connection:
    connection = db.connect(db_path)
    db.initialise(connection)
    seed.seed(connection)
    yield connection
    connection.close()


@pytest.fixture
def client(db_path) -> TestClient:
    connection = db.connect(db_path)
    db.initialise(connection)
    seed.seed(connection)
    connection.close()
    return TestClient(create_app(db_path))


@pytest.fixture
def single_unit(conn):
    """A unit type with exactly one unit, for concurrency tests."""
    conn.execute(
        "INSERT INTO unit_types (id, property_id, name, base_rate_cents, max_occupancy, "
        "included_guests, extra_guest_cents, min_stay_nights) VALUES (?,?,?,?,?,?,?,?)",
        ("ut-solo", seed.PROPERTY_ID, "Solo Room", 5000, 2, 2, 0, 1),
    )
    conn.execute(
        "INSERT INTO units (id, unit_type_id, name, active) VALUES (?,?,?,1)",
        ("unit-solo", "ut-solo", "Solo Room 1"),
    )
    return "ut-solo"
