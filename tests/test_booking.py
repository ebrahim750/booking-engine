from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from bookings import availability, booking
from bookings.models import InvalidStay, ReservationStatus, SoldOut


def _hold(conn, unit_type="ut-garden", ci=(2026, 3, 10), co=(2026, 3, 12), **kw):
    return booking.hold(
        conn,
        unit_type,
        date(*ci),
        date(*co),
        kw.pop("guests", 2),
        kw.pop("name", "Amina"),
        kw.pop("email", "amina@example.com"),
        **kw,
    )


def test_hold_creates_nights_and_returns_a_code(conn):
    reservation = _hold(conn)

    assert len(reservation.code) == 8
    assert reservation.status is ReservationStatus.HELD
    assert reservation.total_cents == 18000
    assert len(reservation.nightly_breakdown) == 2


def test_hold_reduces_availability(conn):
    assert (
        len(availability.free_units(conn, "ut-garden", date(2026, 3, 10), date(2026, 3, 12))) == 3
    )
    _hold(conn)
    assert (
        len(availability.free_units(conn, "ut-garden", date(2026, 3, 10), date(2026, 3, 12))) == 2
    )


def test_checkout_day_is_not_occupied(conn):
    _hold(conn, ci=(2026, 3, 10), co=(2026, 3, 12))

    # Another guest can check in on the 12th: the first stay ends that morning.
    second = _hold(conn, ci=(2026, 3, 12), co=(2026, 3, 14))
    assert second.status is ReservationStatus.HELD


def test_adjacent_stays_can_share_the_same_unit(conn):
    first = _hold(conn, ci=(2026, 3, 10), co=(2026, 3, 12))
    second = _hold(conn, ci=(2026, 3, 12), co=(2026, 3, 14))

    assert first.unit_id == second.unit_id


def test_confirm_moves_to_confirmed(conn):
    reservation = _hold(conn)
    confirmed = booking.confirm(conn, reservation.code)

    assert confirmed.status is ReservationStatus.CONFIRMED
    assert confirmed.hold_expires_at is None


def test_confirm_is_idempotent(conn):
    reservation = _hold(conn)
    booking.confirm(conn, reservation.code)

    assert booking.confirm(conn, reservation.code).status is ReservationStatus.CONFIRMED


def test_cancel_frees_the_nights(conn):
    reservation = _hold(conn)
    booking.cancel(conn, reservation.code)

    assert booking.get(conn, reservation.code).status is ReservationStatus.CANCELLED
    assert (
        len(availability.free_units(conn, "ut-garden", date(2026, 3, 10), date(2026, 3, 12))) == 3
    )


def test_expired_hold_cannot_be_confirmed(conn):
    start = datetime(2026, 3, 1, tzinfo=UTC)
    reservation = _hold(conn, now=start)

    with pytest.raises(InvalidStay, match="hold expired"):
        booking.confirm(conn, reservation.code, now=start + timedelta(minutes=30))


def test_sweep_releases_expired_holds(conn):
    start = datetime(2026, 3, 1, tzinfo=UTC)
    _hold(conn, now=start)

    released = booking.sweep_expired_holds(conn, now=start + timedelta(minutes=25))

    assert released == 1
    assert (
        len(availability.free_units(conn, "ut-garden", date(2026, 3, 10), date(2026, 3, 12))) == 3
    )


def test_sold_out_when_every_unit_is_taken(conn, single_unit):
    _hold(conn, unit_type=single_unit)

    with pytest.raises(SoldOut):
        _hold(conn, unit_type=single_unit)


def test_unknown_code_is_rejected(conn):
    with pytest.raises(InvalidStay, match="unknown reservation"):
        booking.get(conn, "NOPE1234")
