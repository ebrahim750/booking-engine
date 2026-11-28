"""OTA calendar sync.

Airbnb, Booking.com and VRBO all expose an iCal feed rather than an API for
availability, so a booking engine that ignores iCal will oversell the moment a
property is listed anywhere else. This module does both halves: import blocks so
another channel's booking closes our nights, and export our own reservations so
the other channel closes theirs.

The one rule that matters: an all-day event is the half-open interval
[DTSTART, DTEND). DTEND is the check-out morning, not the last night. Treating
it as the last night loses a night on import and blocks one extra on export.
"""

from __future__ import annotations

import sqlite3
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime

from .dates import nights_between
from .models import InvalidStay, OccupancyKind


@dataclass(frozen=True)
class IcalEvent:
    uid: str
    start: date
    end: date
    summary: str = ""


def _unfold(text: str) -> list[str]:
    """Join RFC 5545 folded lines (a continuation starts with a space or tab)."""
    lines: list[str] = []
    for raw in text.replace("\r\n", "\n").split("\n"):
        if raw.startswith((" ", "\t")) and lines:
            lines[-1] += raw[1:]
        else:
            lines.append(raw)
    return lines


def _parse_date(value: str) -> date:
    value = value.strip()
    if "T" in value:  # tolerate date-time events by taking the calendar date
        value = value.split("T", 1)[0]
    if len(value) != 8:
        raise InvalidStay(f"unsupported iCal date {value!r}")
    return date(int(value[0:4]), int(value[4:6]), int(value[6:8]))


def parse(text: str) -> list[IcalEvent]:
    """Extract VEVENTs. Unknown properties are ignored, not rejected."""
    events: list[IcalEvent] = []
    current: dict[str, str] = {}
    inside = False

    for line in _unfold(text):
        if line == "BEGIN:VEVENT":
            inside, current = True, {}
            continue
        if line == "END:VEVENT":
            if inside and all(k in current for k in ("UID", "DTSTART", "DTEND")):
                events.append(
                    IcalEvent(
                        uid=current["UID"],
                        start=_parse_date(current["DTSTART"]),
                        end=_parse_date(current["DTEND"]),
                        summary=current.get("SUMMARY", ""),
                    )
                )
            inside = False
            continue
        if inside and ":" in line:
            key, _, value = line.partition(":")
            current[key.split(";", 1)[0].upper()] = value
    return events


def import_blocks(conn: sqlite3.Connection, unit_id: str, text: str) -> dict:
    """Turn external bookings into occupancy rows.

    Existing nights are skipped rather than overwritten: a conflict with one of
    our own reservations is a real double booking and must be reported, not
    silently resolved.
    """
    events = parse(text)
    imported = 0
    skipped = 0

    for event in events:
        nights = nights_between(event.start, event.end)
        if not nights:
            continue
        conn.execute("BEGIN IMMEDIATE")
        try:
            for night in nights:
                try:
                    conn.execute(
                        "INSERT INTO occupancy (unit_id, night, kind, ref_id) VALUES (?, ?, ?, ?)",
                        (unit_id, night.isoformat(), OccupancyKind.BLOCK.value, event.uid),
                    )
                    imported += 1
                except sqlite3.IntegrityError:
                    skipped += 1
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise

    return {"events": len(events), "nights_imported": imported, "nights_skipped": skipped}


def export_feed(conn: sqlite3.Connection, unit_id: str, calendar_name: str = "availability") -> str:
    """Render this unit's occupancy as an iCal feed other channels can consume."""
    rows = conn.execute(
        "SELECT night, kind, ref_id FROM occupancy WHERE unit_id = ? ORDER BY night",
        (unit_id,),
    ).fetchall()

    # Consecutive nights from the same source become one event, which is what
    # the consuming channel expects to see.
    grouped: dict[tuple[str, str], list[date]] = {}
    for row in rows:
        grouped.setdefault((row["kind"], row["ref_id"]), []).append(
            date.fromisoformat(row["night"])
        )

    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//booking-engine//EN",
        f"X-WR-CALNAME:{calendar_name}",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
    ]

    for (kind, ref_id), days in grouped.items():
        start = min(days)
        end = max(days)
        from datetime import timedelta

        # DTEND is the morning after the last night — exclusive.
        lines += [
            "BEGIN:VEVENT",
            f"UID:{ref_id}@booking-engine",
            f"DTSTAMP:{stamp}",
            f"DTSTART;VALUE=DATE:{start.strftime('%Y%m%d')}",
            f"DTEND;VALUE=DATE:{(end + timedelta(days=1)).strftime('%Y%m%d')}",
            f"SUMMARY:{'Reserved' if kind == OccupancyKind.RESERVATION.value else 'Blocked'}",
            "END:VEVENT",
        ]

    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def new_block_uid() -> str:
    return str(uuid.uuid4())
