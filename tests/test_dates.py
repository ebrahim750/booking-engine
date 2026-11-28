from __future__ import annotations

from datetime import date

from bookings.dates import covers, nights_between, stay_length


def test_nights_are_half_open():
    nights = nights_between(date(2026, 3, 10), date(2026, 3, 13))

    assert [n.isoformat() for n in nights] == ["2026-03-10", "2026-03-11", "2026-03-12"]
    assert date(2026, 3, 13) not in nights  # check-out morning is not a night


def test_single_night_stay():
    assert stay_length(date(2026, 3, 10), date(2026, 3, 11)) == 1


def test_inverted_range_is_empty():
    assert nights_between(date(2026, 3, 13), date(2026, 3, 10)) == []


def test_same_day_is_empty():
    assert nights_between(date(2026, 3, 10), date(2026, 3, 10)) == []


def test_covers_is_half_open():
    assert covers(date(2026, 3, 10), date(2026, 3, 10), date(2026, 3, 13))
    assert not covers(date(2026, 3, 13), date(2026, 3, 10), date(2026, 3, 13))


def test_stay_across_a_dst_change_keeps_the_right_night_count():
    # Europe/London springs forward on 2026-03-29; date arithmetic must not care.
    assert stay_length(date(2026, 3, 28), date(2026, 3, 30)) == 2
