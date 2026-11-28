"""Deposits, balances and provider webhooks.

Two rules make this safe: every webhook body is signature-verified before it is
parsed, and every provider event id is stored once. Providers retry — a payment
applied twice is worse than a payment applied late.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import sqlite3
import uuid
from datetime import UTC, datetime

from . import booking
from .models import PaymentError, PaymentKind, ReservationStatus


def _now() -> str:
    return datetime.now(UTC).isoformat()


def deposit_cents(total_cents: int, percent: int = 30) -> int:
    """Round the deposit down so it can never exceed the total."""
    return min(total_cents, total_cents * percent // 100)


def create_intent(
    conn: sqlite3.Connection, code: str, kind: PaymentKind, amount_cents: int
) -> dict:
    """Create a payment intent with a stub provider.

    The provider is deliberately fake: the interesting engineering here is
    idempotency and state transitions, not the vendor SDK.
    """
    reservation = booking.get(conn, code)
    if reservation.status is ReservationStatus.CANCELLED:
        raise PaymentError("cannot take payment for a cancelled reservation")
    if amount_cents <= 0:
        raise PaymentError("amount must be positive")
    if amount_cents > reservation.total_cents:
        raise PaymentError("amount exceeds the reservation total")

    provider_ref = f"pi_{uuid.uuid4().hex}"
    conn.execute(
        """INSERT INTO payments
           (id, reservation_id, provider_ref, kind, amount_cents, currency, status, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            str(uuid.uuid4()),
            reservation.id,
            provider_ref,
            kind.value,
            amount_cents,
            reservation.currency,
            "requires_payment",
            _now(),
        ),
    )
    return {
        "provider_ref": provider_ref,
        "amount_cents": amount_cents,
        "currency": reservation.currency,
        "kind": kind.value,
    }


def sign(payload: bytes, secret: str) -> str:
    return hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()


def apply_webhook(
    conn: sqlite3.Connection,
    provider: str,
    payload: bytes,
    signature: str,
    secret: str,
) -> dict:
    """Verify, de-duplicate, then apply a provider event."""
    expected = sign(payload, secret)
    if not hmac.compare_digest(expected, signature or ""):
        raise PaymentError("invalid webhook signature")

    try:
        event = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise PaymentError(f"malformed webhook payload: {exc}") from exc

    for field in ("event_id", "type", "reservation_code"):
        if field not in event:
            raise PaymentError(f"webhook missing {field}")

    event_id = str(event["event_id"])

    existing = conn.execute(
        "SELECT 1 FROM webhook_events WHERE provider = ? AND event_id = ?",
        (provider, event_id),
    ).fetchone()
    if existing:
        # A retry of an event we already applied. Return success so the provider
        # stops retrying, without touching money or state.
        return {"status": "duplicate", "event_id": event_id}

    reservation = booking.get(conn, event["reservation_code"])

    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            """INSERT INTO webhook_events (provider, event_id, reservation_id, payload, received_at)
               VALUES (?, ?, ?, ?, ?)""",
            (provider, event_id, reservation.id, payload.decode("utf-8", "replace"), _now()),
        )

        outcome = "ignored"
        if event["type"] == "payment.succeeded":
            outcome = _apply_success(conn, reservation, event)
        elif event["type"] == "payment.failed":
            outcome = _apply_failure(conn, event)

        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise

    return {"status": outcome, "event_id": event_id, "reservation": reservation.code}


def _apply_success(conn: sqlite3.Connection, reservation, event: dict) -> str:
    provider_ref = event.get("provider_ref")
    if not provider_ref:
        raise PaymentError("payment.succeeded missing provider_ref")

    row = conn.execute("SELECT * FROM payments WHERE provider_ref = ?", (provider_ref,)).fetchone()
    if row is None:
        raise PaymentError(f"unknown payment intent {provider_ref}")
    if row["status"] == "succeeded":
        return "already_applied"

    conn.execute(
        "UPDATE payments SET status = ? WHERE provider_ref = ?", ("succeeded", provider_ref)
    )

    # A balance payment, or a deposit that covers the whole stay, confirms the
    # reservation. Anything smaller leaves it held until the remainder is paid.
    paid = conn.execute(
        "SELECT COALESCE(SUM(amount_cents), 0) AS paid FROM payments "
        "WHERE reservation_id = ? AND status = 'succeeded'",
        (reservation.id,),
    ).fetchone()["paid"]

    fully_paid = row["kind"] == PaymentKind.BALANCE.value or paid >= reservation.total_cents
    if fully_paid and reservation.status is ReservationStatus.HELD:
        conn.execute(
            "UPDATE reservations SET status = ?, hold_expires_at = NULL, updated_at = ? "
            "WHERE id = ?",
            (ReservationStatus.CONFIRMED.value, _now(), reservation.id),
        )
        return "confirmed"
    return "recorded"


def _apply_failure(conn: sqlite3.Connection, event: dict) -> str:
    provider_ref = event.get("provider_ref")
    if provider_ref:
        conn.execute(
            "UPDATE payments SET status = ? WHERE provider_ref = ?", ("failed", provider_ref)
        )
    return "marked_failed"
