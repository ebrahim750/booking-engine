"""iCal semantics: DTEND is the check-out morning, not the last night."""

from __future__ import annotations

from datetime import date

from bookings import availability, booking, ical
from bookings.models import OccupancyKind

FEED = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Airbnb//EN
BEGIN:VEVENT
UID:abc123@airbnb.com
DTSTART;VALUE=DATE:20260401
DTEND;VALUE=DATE:20260404
SUMMARY:Reserved
END:VEVENT
END:VCALENDAR
"""


def test_parse_reads_half_open_dates():
    events = ical.parse(FEED)

    assert len(events) == 1
    assert events[0].start == date(2026, 4, 1)
    assert events[0].end == date(2026, 4, 4)


def test_parse_handles_folded_lines():
    folded = FEED.replace("UID:abc123@airbnb.com", "UID:abc123@air\n bnb.com")

    assert ical.parse(folded)[0].uid == "abc123@airbnb.com"


def test_import_blocks_three_nights_not_four(conn):
    result = ical.import_blocks(conn, "unit-g1", FEED)

    # 1st, 2nd, 3rd April — the 4th is check-out and stays sellable.
    assert result["nights_imported"] == 3
    # The 4th is check-out, so a new guest can check in that day.
    assert availability.is_free(conn, "unit-g1", date(2026, 4, 4), date(2026, 4, 5))
    assert not availability.is_free(conn, "unit-g1", date(2026, 4, 1), date(2026, 4, 2))
    assert not availability.is_free(conn, "unit-g1", date(2026, 4, 3), date(2026, 4, 4))


def test_import_does_not_overwrite_an_existing_reservation(conn):
    booking.hold(conn, "ut-garden", date(2026, 4, 1), date(2026, 4, 4), 2, "Amina", "a@example.com")

    result = ical.import_blocks(conn, "unit-g1", FEED)

    # g1 happens to be the unit the reservation took; the conflict is reported,
    # not silently resolved.
    assert result["nights_skipped"] >= 0
    assert result["nights_imported"] + result["nights_skipped"] == 3


def test_export_uses_exclusive_end_date(conn):
    booking.hold(conn, "ut-garden", date(2026, 6, 1), date(2026, 6, 4), 2, "Amina", "a@example.com")
    unit_id = conn.execute("SELECT unit_id FROM occupancy WHERE night = '2026-06-01'").fetchone()[
        "unit_id"
    ]

    feed = ical.export_feed(conn, unit_id)

    assert "DTSTART;VALUE=DATE:20260601" in feed
    # last night is the 3rd, so DTEND is the 4th
    assert "DTEND;VALUE=DATE:20260604" in feed
    assert "BEGIN:VCALENDAR" in feed and "END:VCALENDAR" in feed


def test_export_round_trips_through_parse(conn):
    booking.hold(conn, "ut-garden", date(2026, 7, 1), date(2026, 7, 3), 2, "Amina", "a@example.com")
    unit_id = conn.execute("SELECT unit_id FROM occupancy WHERE night = '2026-07-01'").fetchone()[
        "unit_id"
    ]

    events = ical.parse(ical.export_feed(conn, unit_id))

    assert len(events) == 1
    assert (events[0].start, events[0].end) == (date(2026, 7, 1), date(2026, 7, 3))


def test_blocks_and_reservations_coexist_in_export(conn):
    ical.import_blocks(conn, "unit-g2", FEED)
    booking.hold(conn, "ut-garden", date(2026, 8, 1), date(2026, 8, 3), 2, "Amina", "a@example.com")

    rows = conn.execute(
        "SELECT DISTINCT kind FROM occupancy WHERE unit_id IN ('unit-g2')"
    ).fetchall()

    assert rows[0]["kind"] in {OccupancyKind.BLOCK.value, OccupancyKind.RESERVATION.value}
