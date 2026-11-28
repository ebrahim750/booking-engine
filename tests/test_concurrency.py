"""The test that matters: many guests, one room, one night.

If this passes, the guarantee is real and the application logic is irrelevant to
it — the database refused the loser.
"""

from __future__ import annotations

import sqlite3
import threading
from datetime import date

from bookings import availability, booking
from bookings import db as db_module
from bookings.models import SoldOut


def _attempt(db_path: str, unit_type: str, results: list, index: int) -> None:
    conn = db_module.connect(db_path)
    try:
        reservation = booking.hold(
            conn,
            unit_type,
            date(2026, 5, 1),
            date(2026, 5, 4),
            2,
            f"Guest {index}",
            "g@example.com",
        )
        results.append(("booked", reservation.code))
    except SoldOut:
        results.append(("sold_out", None))
    except sqlite3.OperationalError as exc:  # lock contention, not a correctness failure
        results.append(("locked", str(exc)))
    finally:
        conn.close()


def test_only_one_of_many_concurrent_holds_wins(conn, db_path, single_unit):
    threads = 12
    results: list = []
    barrier = threading.Barrier(threads)

    def worker(index: int) -> None:
        barrier.wait()  # release all threads at the same instant
        _attempt(db_path, single_unit, results, index)

    pool = [threading.Thread(target=worker, args=(i,)) for i in range(threads)]
    for thread in pool:
        thread.start()
    for thread in pool:
        thread.join(timeout=30)

    booked = [r for r in results if r[0] == "booked"]

    assert len(results) == threads
    assert len(booked) == 1, f"expected exactly one winner, got {len(booked)}: {results}"

    # And the room really is gone afterwards.
    assert availability.free_units(conn, single_unit, date(2026, 5, 1), date(2026, 5, 4)) == []


def test_concurrent_holds_respect_inventory_of_three(conn, db_path):
    threads = 10
    results: list = []
    barrier = threading.Barrier(threads)

    def worker(index: int) -> None:
        barrier.wait()
        _attempt(db_path, "ut-garden", results, index)

    pool = [threading.Thread(target=worker, args=(i,)) for i in range(threads)]
    for thread in pool:
        thread.start()
    for thread in pool:
        thread.join(timeout=30)

    booked = [r for r in results if r[0] == "booked"]

    # Three garden rooms exist; never more than three may sell, never fewer.
    assert len(booked) == 3, f"expected exactly 3 bookings, got {len(booked)}"
    assert availability.free_units(conn, "ut-garden", date(2026, 5, 1), date(2026, 5, 4)) == []
