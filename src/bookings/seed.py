"""Demo data: a small Zanzibar beach lodge.

Kept in the package rather than a test fixture so `bookings seed` gives a
reviewer something to click through, which is the difference between a repo and
a running product.
"""

from __future__ import annotations

import sqlite3

from . import db

PROPERTY_ID = "prop-zanzibar"
UNITS = {
    "garden": [
        ("unit-g1", "Garden Room 1"),
        ("unit-g2", "Garden Room 2"),
        ("unit-g3", "Garden Room 3"),
    ],
    "ocean": [
        ("unit-o1", "Ocean Suite 1"),
        ("unit-o2", "Ocean Suite 2"),
    ],
}


def seed(conn: sqlite3.Connection) -> dict:
    db.initialise(conn)
    conn.execute(
        "INSERT OR IGNORE INTO properties (id, name, timezone, currency, calendar_token) "
        "VALUES (?, ?, ?, ?, ?)",
        (PROPERTY_ID, "Paje Beach Lodge", "Africa/Nairobi", "USD", "paje-demo-token"),
    )
    conn.execute(
        """INSERT OR IGNORE INTO unit_types
           (id, property_id, name, base_rate_cents, max_occupancy, included_guests,
            extra_guest_cents, min_stay_nights)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        ("ut-garden", PROPERTY_ID, "Garden Room", 9000, 2, 2, 2500, 1),
    )
    conn.execute(
        """INSERT OR IGNORE INTO unit_types
           (id, property_id, name, base_rate_cents, max_occupancy, included_guests,
            extra_guest_cents, min_stay_nights)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        ("ut-ocean", PROPERTY_ID, "Ocean Suite", 24000, 4, 2, 6000, 3),
    )
    for unit_type_id, units in UNITS.items():
        for unit_id, name in units:
            conn.execute(
                "INSERT OR IGNORE INTO units (id, unit_type_id, name, active) VALUES (?, ?, ?, 1)",
                (unit_id, f"ut-{unit_type_id}", name),
            )

    # High season: Christmas and New Year are priced up, and the ocean suites
    # require a 5-night minimum then.
    conn.execute(
        "INSERT OR IGNORE INTO rate_rules "
        "(id, unit_type_id, start_date, end_date, nightly_cents, min_stay_nights, label) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("rr-garden-peak", "ut-garden", "2026-12-20", "2027-01-05", 15000, 4, "Peak season"),
    )
    conn.execute(
        "INSERT OR IGNORE INTO rate_rules "
        "(id, unit_type_id, start_date, end_date, nightly_cents, min_stay_nights, label) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("rr-ocean-peak", "ut-ocean", "2026-12-20", "2027-01-05", 38000, 5, "Peak season"),
    )
    return {
        "property": PROPERTY_ID,
        "unit_types": ["ut-garden", "ut-ocean"],
        "units": sum(len(u) for u in UNITS.values()),
    }
