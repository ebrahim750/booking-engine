from __future__ import annotations

import json
from datetime import date

import pytest

from bookings import booking, payments
from bookings.models import PaymentError, PaymentKind, ReservationStatus

SECRET = "test-secret"


def _held(conn):
    return booking.hold(
        conn, "ut-garden", date(2026, 3, 10), date(2026, 3, 12), 2, "Amina", "a@example.com"
    )


def _event(
    code, event_id="evt_1", kind="deposit", amount=5400, ref="pi_1", typ="payment.succeeded"
):
    return {
        "event_id": event_id,
        "type": typ,
        "reservation_code": code,
        "kind": kind,
        "amount_cents": amount,
        "provider_ref": ref,
    }


def _post(conn, payload: dict, secret: str = SECRET):
    body = json.dumps(payload).encode()
    return payments.apply_webhook(conn, "stubpay", body, payments.sign(body, secret), secret)


def test_deposit_creates_a_pending_intent(conn):
    reservation = _held(conn)
    intent = payments.create_intent(conn, reservation.code, PaymentKind.DEPOSIT, 5400)

    assert intent["provider_ref"].startswith("pi_")
    assert intent["amount_cents"] == 5400


def test_partial_deposit_leaves_the_reservation_held(conn):
    reservation = _held(conn)
    intent = payments.create_intent(conn, reservation.code, PaymentKind.DEPOSIT, 5400)

    result = _post(conn, _event(reservation.code, ref=intent["provider_ref"]))

    assert result["status"] == "recorded"
    assert booking.get(conn, reservation.code).status is ReservationStatus.HELD


def test_full_payment_confirms_the_reservation(conn):
    reservation = _held(conn)
    intent = payments.create_intent(
        conn, reservation.code, PaymentKind.BALANCE, reservation.total_cents
    )

    _post(
        conn,
        _event(
            reservation.code,
            kind="balance",
            amount=reservation.total_cents,
            ref=intent["provider_ref"],
        ),
    )

    assert booking.get(conn, reservation.code).status is ReservationStatus.CONFIRMED


def test_duplicate_webhook_is_not_applied_twice(conn):
    reservation = _held(conn)
    intent = payments.create_intent(
        conn, reservation.code, PaymentKind.BALANCE, reservation.total_cents
    )
    event = _event(
        reservation.code, kind="balance", amount=reservation.total_cents, ref=intent["provider_ref"]
    )

    first = _post(conn, event)
    second = _post(conn, event)

    assert first["status"] == "confirmed"
    assert second["status"] == "duplicate"

    paid = conn.execute("SELECT COUNT(*) AS n FROM payments WHERE status = 'succeeded'").fetchone()[
        "n"
    ]
    assert paid == 1


def test_bad_signature_is_rejected(conn):
    reservation = _held(conn)
    intent = payments.create_intent(conn, reservation.code, PaymentKind.DEPOSIT, 5400)
    body = json.dumps(_event(reservation.code, ref=intent["provider_ref"])).encode()

    with pytest.raises(PaymentError, match="invalid webhook signature"):
        payments.apply_webhook(conn, "stubpay", body, "deadbeef", SECRET)


def test_unknown_payment_intent_is_rejected(conn):
    reservation = _held(conn)

    with pytest.raises(PaymentError, match="unknown payment intent"):
        _post(conn, _event(reservation.code, ref="pi_missing"))


def test_deposit_cannot_exceed_total(conn):
    reservation = _held(conn)

    with pytest.raises(PaymentError, match="exceeds the reservation total"):
        payments.create_intent(
            conn, reservation.code, PaymentKind.DEPOSIT, reservation.total_cents + 1
        )


def test_deposit_rounds_down(conn):
    assert payments.deposit_cents(1000, percent=30) == 300
    assert payments.deposit_cents(333, percent=30) == 99
