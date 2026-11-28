"""Reservation lifecycle: hold → confirm → cancel/expire.

The hold path is the concurrency-critical one. It does not trust the availability
query it just ran: it writes occupancy rows inside an immediate transaction and
lets the primary key reject the loser. A check-then-insert 200ms apart is exactly
how double bookings happen.
"""

from __future__ import annotations

import json
import secrets
import sqlite3
import uuid
from datetime import UTC, date, datetime, timedelta

from . import availability, pricing
from .models import (
    InvalidStay,
    OccupancyKind,
    Reservation,
    ReservationStatus,
    SoldOut,
)

HOLD_MINUTES = 20


def _now() -> datetime:
    return datetime.now(UTC)


def _code() -> str:
    # Short, unambiguous, and safe to read over the phone.
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(8))


def _serialise_nights(quote: pricing.Quote) -> str:
    return json.dumps(
        [{"night": n.night.isoformat(), "cents": n.cents, "label": n.label} for n in quote.nights]
    )


def hold(
    conn: sqlite3.Connection,
    unit_type_id: str,
    check_in: date,
    check_out: date,
    guests: int,
    guest_name: str,
    guest_email: str,
    *,
    hold_minutes: int = HOLD_MINUTES,
    now: datetime | None = None,
) -> Reservation:
    """Reserve nights for a short window without taking payment."""
    moment = now or _now()
    quote = pricing.quote(conn, unit_type_id, check_in, check_out, guests)

    # Two attempts is enough: the first pass covers the common case, the second
    # re-reads candidates if a concurrent hold took the unit between our query
    # and our insert.
    for _attempt in range(2):
        candidates = availability.free_units(conn, unit_type_id, check_in, check_out)
        if not candidates:
            raise SoldOut("no units available for those nights")

        for unit_id in candidates:
            try:
                return _insert_hold(
                    conn, unit_id, quote, guest_name, guest_email, hold_minutes, moment
                )
            except sqlite3.IntegrityError:
                # The primary key on (unit_id, night) rejected this unit: another
                # transaction took it first. Move to the next candidate.
                continue

    raise SoldOut("no units available for those nights")


def _insert_hold(
    conn: sqlite3.Connection,
    unit_id: str,
    quote: pricing.Quote,
    guest_name: str,
    guest_email: str,
    hold_minutes: int,
    moment: datetime,
) -> Reservation:
    reservation_id = str(uuid.uuid4())
    code = _code()
    expires = moment + timedelta(minutes=hold_minutes)
    property_id = conn.execute(
        "SELECT property_id FROM unit_types WHERE id = ?", (quote.unit_type_id,)
    ).fetchone()["property_id"]

    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            """INSERT INTO reservations
               (id, code, unit_id, property_id, check_in, check_out, guests, guest_name,
                guest_email, status, nightly_breakdown, total_cents, currency,
                hold_expires_at, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                reservation_id,
                code,
                unit_id,
                property_id,
                quote.check_in.isoformat(),
                quote.check_out.isoformat(),
                quote.guests,
                guest_name,
                guest_email,
                ReservationStatus.HELD.value,
                _serialise_nights(quote),
                quote.total_cents,
                quote.currency,
                expires.isoformat(),
                moment.isoformat(),
                moment.isoformat(),
            ),
        )
        for night in quote.nights:
            conn.execute(
                "INSERT INTO occupancy (unit_id, night, kind, ref_id) VALUES (?, ?, ?, ?)",
                (unit_id, night.night.isoformat(), OccupancyKind.RESERVATION.value, reservation_id),
            )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise

    return get(conn, code)


def get(conn: sqlite3.Connection, code: str) -> Reservation:
    row = conn.execute("SELECT * FROM reservations WHERE code = ?", (code.upper(),)).fetchone()
    if row is None:
        raise InvalidStay(f"unknown reservation {code}")
    breakdown = json.loads(row["nightly_breakdown"] or "[]")
    return Reservation(
        id=row["id"],
        code=row["code"],
        unit_id=row["unit_id"],
        property_id=row["property_id"],
        check_in=date.fromisoformat(row["check_in"]),
        check_out=date.fromisoformat(row["check_out"]),
        guests=row["guests"],
        guest_name=row["guest_name"],
        guest_email=row["guest_email"],
        status=ReservationStatus(row["status"]),
        total_cents=row["total_cents"],
        currency=row["currency"],
        nightly_breakdown=[
            pricing.NightPrice(
                night=date.fromisoformat(n["night"]), cents=n["cents"], label=n["label"]
            )
            for n in breakdown
        ],
        hold_expires_at=row["hold_expires_at"],
    )


def confirm(conn: sqlite3.Connection, code: str, now: datetime | None = None) -> Reservation:
    moment = now or _now()
    reservation = get(conn, code)

    if reservation.status is ReservationStatus.CONFIRMED:
        return reservation  # idempotent: a retried confirm is not an error
    if reservation.status is not ReservationStatus.HELD:
        raise InvalidStay(f"cannot confirm a {reservation.status.value} reservation")
    if reservation.hold_expires_at and datetime.fromisoformat(reservation.hold_expires_at) < moment:
        expire(conn, code, moment)
        raise InvalidStay("hold expired before confirmation")

    conn.execute(
        "UPDATE reservations SET status = ?, hold_expires_at = NULL, updated_at = ? WHERE code = ?",
        (ReservationStatus.CONFIRMED.value, moment.isoformat(), reservation.code),
    )
    return get(conn, code)


def cancel(conn: sqlite3.Connection, code: str, now: datetime | None = None) -> Reservation:
    moment = now or _now()
    reservation = get(conn, code)
    if reservation.status is ReservationStatus.CANCELLED:
        return reservation

    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "UPDATE reservations SET status = ?, updated_at = ? WHERE code = ?",
            (ReservationStatus.CANCELLED.value, moment.isoformat(), reservation.code),
        )
        # Free the nights so they can be resold immediately.
        conn.execute(
            "DELETE FROM occupancy WHERE kind = ? AND ref_id = ?",
            (OccupancyKind.RESERVATION.value, reservation.id),
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return get(conn, code)


def expire(conn: sqlite3.Connection, code: str, now: datetime | None = None) -> Reservation:
    moment = now or _now()
    reservation = get(conn, code)
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "UPDATE reservations SET status = ?, updated_at = ? WHERE code = ?",
            (ReservationStatus.EXPIRED.value, moment.isoformat(), reservation.code),
        )
        conn.execute(
            "DELETE FROM occupancy WHERE kind = ? AND ref_id = ?",
            (OccupancyKind.RESERVATION.value, reservation.id),
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return get(conn, code)


def sweep_expired_holds(conn: sqlite3.Connection, now: datetime | None = None) -> int:
    """Release holds whose window passed. Run on a timer, or before quoting."""
    moment = now or _now()
    rows = conn.execute(
        "SELECT code FROM reservations WHERE status = ? AND hold_expires_at IS NOT NULL "
        "AND hold_expires_at < ?",
        (ReservationStatus.HELD.value, moment.isoformat()),
    ).fetchall()
    for row in rows:
        expire(conn, row["code"], moment)
    return len(rows)
