"""HTTP surface.

Note: no `from __future__ import annotations` here. FastAPI resolves parameter
annotations at runtime, and a string annotation referring to the local `Conn`
alias inside `create_app` cannot be resolved — it silently becomes a request
body parameter and every endpoint 422s.
"""

import os
import sqlite3
from datetime import date
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from . import availability, booking, db, ical, payments, pricing
from .models import BookingError, InvalidStay, PaymentKind, SoldOut


class QuoteIn(BaseModel):
    unit_type_id: str
    check_in: date
    check_out: date
    guests: int = Field(default=2, ge=1)


class ReservationIn(QuoteIn):
    guest_name: str = Field(min_length=1)
    guest_email: str = Field(min_length=3)


class PaymentIn(BaseModel):
    kind: PaymentKind = PaymentKind.DEPOSIT
    amount_cents: int | None = None


class BlockIn(BaseModel):
    ical: str = Field(min_length=1)


def create_app(database_path: str | None = None) -> FastAPI:
    path = database_path or os.environ.get("BOOKINGS_DB", "bookings.db")

    # Schema is created when the app is built, not in a startup hook: a hook does
    # not run under TestClient without a context manager, and a request that
    # arrives before it fires would hit a database with no tables.
    bootstrap = db.connect(path)
    db.initialise(bootstrap)
    bootstrap.close()

    app = FastAPI(title="booking-engine", version="0.1.0")

    def get_conn():
        conn = db.connect(path)
        try:
            yield conn
        finally:
            conn.close()

    # Annotated dependencies are the current FastAPI idiom and avoid the
    # "function call in a default argument" pattern ruff flags as B008.
    Conn = Annotated[sqlite3.Connection, Depends(get_conn)]

    @app.get("/healthz")
    def healthz() -> dict:
        return {"ok": True}

    @app.get("/availability")
    def get_availability(unit_type_id: str, check_in: date, check_out: date, conn: Conn) -> dict:
        try:
            units = availability.free_units(conn, unit_type_id, check_in, check_out)
        except BookingError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"unit_type_id": unit_type_id, "free_units": len(units), "unit_ids": units}

    @app.post("/quote")
    def post_quote(payload: QuoteIn, conn: Conn) -> dict:
        try:
            quote = pricing.quote(
                conn, payload.unit_type_id, payload.check_in, payload.check_out, payload.guests
            )
        except BookingError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {
            "unit_type_id": quote.unit_type_id,
            "nights": [
                {"night": n.night.isoformat(), "cents": n.cents, "label": n.label}
                for n in quote.nights
            ],
            "nights_count": quote.nights_count,
            "subtotal_cents": quote.subtotal_cents,
            "total_cents": quote.total_cents,
            "currency": quote.currency,
        }

    @app.post("/reservations", status_code=201)
    def create_reservation(payload: ReservationIn, conn: Conn) -> dict:
        try:
            reservation = booking.hold(
                conn,
                payload.unit_type_id,
                payload.check_in,
                payload.check_out,
                payload.guests,
                payload.guest_name,
                payload.guest_email,
            )
        except SoldOut as exc:
            raise HTTPException(409, str(exc)) from exc
        except BookingError as exc:
            raise HTTPException(400, str(exc)) from exc
        return _reservation_payload(reservation)

    @app.get("/reservations/{code}")
    def read_reservation(code: str, conn: Conn) -> dict:
        try:
            return _reservation_payload(booking.get(conn, code))
        except BookingError as exc:
            raise HTTPException(404, str(exc)) from exc

    @app.post("/reservations/{code}/confirm")
    def confirm_reservation(code: str, conn: Conn) -> dict:
        try:
            return _reservation_payload(booking.confirm(conn, code))
        except InvalidStay as exc:
            raise HTTPException(409, str(exc)) from exc
        except BookingError as exc:
            raise HTTPException(404, str(exc)) from exc

    @app.post("/reservations/{code}/cancel")
    def cancel_reservation(code: str, conn: Conn) -> dict:
        try:
            return _reservation_payload(booking.cancel(conn, code))
        except BookingError as exc:
            raise HTTPException(404, str(exc)) from exc

    @app.post("/reservations/{code}/payments", status_code=201)
    def take_payment(code: str, payload: PaymentIn, conn: Conn) -> dict:
        try:
            reservation = booking.get(conn, code)
            amount = payload.amount_cents or payments.deposit_cents(reservation.total_cents)
            return payments.create_intent(conn, code, payload.kind, amount)
        except BookingError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/webhooks/payments")
    async def payment_webhook(
        request: Request,
        conn: Conn,
        x_signature: str = Header(default=""),
    ) -> dict:
        body = await request.body()
        secret = os.environ.get("BOOKINGS_WEBHOOK_SECRET", "dev-secret")
        try:
            return payments.apply_webhook(conn, "stubpay", body, x_signature, secret)
        except BookingError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/calendar/{token}.ics", response_class=PlainTextResponse)
    def calendar_feed(token: str, unit_id: str, conn: Conn) -> str:
        row = conn.execute("SELECT 1 FROM properties WHERE calendar_token = ?", (token,)).fetchone()
        if row is None:
            raise HTTPException(404, "unknown calendar")
        return ical.export_feed(conn, unit_id)

    @app.post("/units/{unit_id}/blocks", status_code=201)
    def import_blocks(unit_id: str, payload: BlockIn, conn: Conn) -> dict:
        return ical.import_blocks(conn, unit_id, payload.ical)

    return app


def _reservation_payload(reservation) -> dict:
    return {
        "code": reservation.code,
        "status": reservation.status.value,
        "unit_id": reservation.unit_id,
        "check_in": reservation.check_in.isoformat(),
        "check_out": reservation.check_out.isoformat(),
        "guests": reservation.guests,
        "total_cents": reservation.total_cents,
        "currency": reservation.currency,
        "hold_expires_at": reservation.hold_expires_at,
        "nights": [
            {"night": n.night.isoformat(), "cents": n.cents, "label": n.label}
            for n in reservation.nightly_breakdown
        ],
    }
