from __future__ import annotations

from datetime import date

import pytest

from bookings import pricing
from bookings.models import InvalidStay


def test_base_rate_for_standard_nights(conn):
    quote = pricing.quote(conn, "ut-garden", date(2026, 3, 10), date(2026, 3, 12), 2)

    assert quote.nights_count == 2
    assert quote.subtotal_cents == 18000


def test_seasonal_rule_splits_the_stay(conn):
    # Peak season needs 4 nights, so 19-23 Dec prices one base night and three peak.
    quote = pricing.quote(conn, "ut-garden", date(2026, 12, 19), date(2026, 12, 23), 2)

    labels = [n.label for n in quote.nights]
    assert labels == ["base", "Peak season", "Peak season", "Peak season"]
    assert quote.subtotal_cents == 9000 + 15000 * 3


def test_minimum_stay_from_peak_rule_is_enforced(conn):
    with pytest.raises(InvalidStay, match="minimum stay"):
        pricing.quote(conn, "ut-garden", date(2026, 12, 20), date(2026, 12, 22), 2)


def test_extra_guest_surcharge_is_per_night(conn):
    # Ocean suites carry a 3-night minimum.
    quote = pricing.quote(conn, "ut-ocean", date(2026, 3, 10), date(2026, 3, 13), 4)

    # 24000 base + 2 extra guests * 6000, for each of three nights
    assert quote.subtotal_cents == (24000 + 12000) * 3


def test_guests_within_included_count_have_no_surcharge(conn):
    quote = pricing.quote(conn, "ut-ocean", date(2026, 3, 10), date(2026, 3, 13), 2)

    assert quote.subtotal_cents == 24000 * 3


def test_too_many_guests_is_rejected(conn):
    with pytest.raises(InvalidStay, match="sleeps at most"):
        pricing.quote(conn, "ut-garden", date(2026, 3, 10), date(2026, 3, 12), 3)


def test_inverted_dates_are_rejected(conn):
    with pytest.raises(InvalidStay, match="check-out must be after"):
        pricing.quote(conn, "ut-garden", date(2026, 3, 12), date(2026, 3, 10), 2)


def test_unknown_unit_type_is_rejected(conn):
    with pytest.raises(InvalidStay, match="unknown unit type"):
        pricing.quote(conn, "ut-nope", date(2026, 3, 10), date(2026, 3, 12), 2)
