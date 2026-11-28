from __future__ import annotations

import json

from bookings import payments


def test_healthz(client):
    assert client.get("/healthz").json() == {"ok": True}


def test_quote_returns_nightly_breakdown(client):
    response = client.post(
        "/quote",
        json={
            "unit_type_id": "ut-garden",
            "check_in": "2026-03-10",
            "check_out": "2026-03-12",
            "guests": 2,
        },
    )

    body = response.json()
    assert response.status_code == 200
    assert body["total_cents"] == 18000
    assert len(body["nights"]) == 2


def test_bad_dates_return_400(client):
    response = client.post(
        "/quote",
        json={
            "unit_type_id": "ut-garden",
            "check_in": "2026-03-12",
            "check_out": "2026-03-10",
            "guests": 2,
        },
    )
    assert response.status_code == 400


def test_create_reservation_and_read_it_back(client):
    created = client.post(
        "/reservations",
        json={
            "unit_type_id": "ut-garden",
            "check_in": "2026-03-10",
            "check_out": "2026-03-12",
            "guests": 2,
            "guest_name": "Amina",
            "guest_email": "a@example.com",
        },
    )

    assert created.status_code == 201
    code = created.json()["code"]
    fetched = client.get(f"/reservations/{code}")

    assert fetched.status_code == 200
    assert fetched.json()["status"] == "held"


def test_availability_drops_after_a_hold(client):
    before = client.get(
        "/availability",
        params={"unit_type_id": "ut-garden", "check_in": "2026-03-10", "check_out": "2026-03-12"},
    ).json()["free_units"]

    client.post(
        "/reservations",
        json={
            "unit_type_id": "ut-garden",
            "check_in": "2026-03-10",
            "check_out": "2026-03-12",
            "guests": 2,
            "guest_name": "A",
            "guest_email": "a@example.com",
        },
    )

    after = client.get(
        "/availability",
        params={"unit_type_id": "ut-garden", "check_in": "2026-03-10", "check_out": "2026-03-12"},
    ).json()["free_units"]

    assert after == before - 1


def test_cancel_frees_availability(client):
    code = client.post(
        "/reservations",
        json={
            "unit_type_id": "ut-ocean",
            "check_in": "2026-06-10",
            "check_out": "2026-06-14",
            "guests": 2,
            "guest_name": "A",
            "guest_email": "a@example.com",
        },
    ).json()["code"]

    client.post(f"/reservations/{code}/cancel")

    free = client.get(
        "/availability",
        params={"unit_type_id": "ut-ocean", "check_in": "2026-06-10", "check_out": "2026-06-14"},
    ).json()["free_units"]
    assert free == 2


def test_unknown_reservation_is_404(client):
    assert client.get("/reservations/NOPE1234").status_code == 404


def test_webhook_confirms_when_balance_is_paid(client, monkeypatch):
    monkeypatch.setenv("BOOKINGS_WEBHOOK_SECRET", "test-secret")

    code = client.post(
        "/reservations",
        json={
            "unit_type_id": "ut-garden",
            "check_in": "2026-09-01",
            "check_out": "2026-09-03",
            "guests": 2,
            "guest_name": "A",
            "guest_email": "a@example.com",
        },
    ).json()["code"]
    total = client.get(f"/reservations/{code}").json()["total_cents"]
    intent = client.post(
        f"/reservations/{code}/payments", json={"kind": "balance", "amount_cents": total}
    ).json()

    payload = json.dumps(
        {
            "event_id": "evt_api_1",
            "type": "payment.succeeded",
            "reservation_code": code,
            "kind": "balance",
            "amount_cents": total,
            "provider_ref": intent["provider_ref"],
        }
    ).encode()

    response = client.post(
        "/webhooks/payments",
        content=payload,
        headers={"X-Signature": payments.sign(payload, "test-secret")},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "confirmed"
    assert client.get(f"/reservations/{code}").json()["status"] == "confirmed"


def test_webhook_with_bad_signature_is_rejected(client, monkeypatch):
    monkeypatch.setenv("BOOKINGS_WEBHOOK_SECRET", "test-secret")

    response = client.post(
        "/webhooks/payments", content=b'{"event_id":"x"}', headers={"X-Signature": "nope"}
    )

    assert response.status_code == 400


def test_calendar_feed_requires_a_valid_token(client):
    assert client.get("/calendar/wrong-token.ics", params={"unit_id": "unit-g1"}).status_code == 404


def test_calendar_feed_exports_ics(client):
    response = client.get("/calendar/paje-demo-token.ics", params={"unit_id": "unit-g1"})

    assert response.status_code == 200
    assert "BEGIN:VCALENDAR" in response.text


def test_import_blocks_endpoint(client):
    feed = (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:x@booking\r\n"
        "DTSTART;VALUE=DATE:20261001\r\nDTEND;VALUE=DATE:20261003\r\n"
        "SUMMARY:Reserved\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
    )
    response = client.post("/units/unit-g3/blocks", json={"ical": feed})

    assert response.status_code == 201
    assert response.json()["nights_imported"] == 2
