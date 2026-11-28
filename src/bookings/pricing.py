"""Quoting.

Rates are resolved per night so a stay that spans a seasonal boundary prices
correctly instead of taking one rate for the whole booking — the single most
common source of mispriced bookings in small property systems.
"""

from __future__ import annotations

import sqlite3
from datetime import date

from .dates import nights_between, stay_length
from .models import InvalidStay, NightPrice, Quote


def _rate_rules(conn: sqlite3.Connection, unit_type_id: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM rate_rules WHERE unit_type_id = ? ORDER BY start_date",
        (unit_type_id,),
    ).fetchall()


def quote(
    conn: sqlite3.Connection,
    unit_type_id: str,
    check_in: date,
    check_out: date,
    guests: int,
) -> Quote:
    """Price a stay, validating dates and occupancy. Does not check availability."""
    row = conn.execute(
        "SELECT ut.*, p.currency FROM unit_types ut "
        "JOIN properties p ON p.id = ut.property_id WHERE ut.id = ?",
        (unit_type_id,),
    ).fetchone()
    if row is None:
        raise InvalidStay(f"unknown unit type {unit_type_id}")

    nights = nights_between(check_in, check_out)
    if not nights:
        raise InvalidStay("check-out must be after check-in")
    if guests < 1:
        raise InvalidStay("at least one guest is required")
    if guests > row["max_occupancy"]:
        raise InvalidStay(f"this unit sleeps at most {row['max_occupancy']} guests")

    rules = _rate_rules(conn, unit_type_id)
    minimum_stay = row["min_stay_nights"]
    priced: list[NightPrice] = []

    for night in nights:
        amount = row["base_rate_cents"]
        label = "base"
        for rule in rules:
            if rule["start_date"] <= night.isoformat() < rule["end_date"]:
                amount = rule["nightly_cents"]
                label = rule["label"] or f"rule-{rule['id']}"
                if rule["min_stay_nights"]:
                    minimum_stay = max(minimum_stay, rule["min_stay_nights"])
                break
        priced.append(NightPrice(night=night, cents=amount, label=label))

    if stay_length(check_in, check_out) < minimum_stay:
        raise InvalidStay(f"minimum stay for these dates is {minimum_stay} nights")

    extra_guests = max(guests - row["included_guests"], 0)
    if extra_guests and row["extra_guest_cents"]:
        surcharge = extra_guests * row["extra_guest_cents"]
        priced = [
            NightPrice(night=p.night, cents=p.cents + surcharge, label=f"{p.label}+extra-guest")
            for p in priced
        ]

    return Quote(
        unit_type_id=unit_type_id,
        check_in=check_in,
        check_out=check_out,
        guests=guests,
        nights=priced,
        currency=row["currency"],
    )
