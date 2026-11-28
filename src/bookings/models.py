"""Domain types. Everything money-related is integer minor units."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum


class ReservationStatus(StrEnum):
    HELD = "held"
    CONFIRMED = "confirmed"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


class OccupancyKind(StrEnum):
    RESERVATION = "reservation"
    BLOCK = "block"


class PaymentKind(StrEnum):
    DEPOSIT = "deposit"
    BALANCE = "balance"


class BookingError(Exception):
    """Base class for domain failures that map to 4xx responses."""


class SoldOut(BookingError):
    """No units of this type are free for the requested nights."""


class InvalidStay(BookingError):
    """The requested dates or guest count do not make a valid stay."""


class PaymentError(BookingError):
    """A payment could not be applied."""


@dataclass(frozen=True)
class NightPrice:
    night: date
    cents: int
    label: str = ""


@dataclass
class Quote:
    unit_type_id: str
    check_in: date
    check_out: date
    guests: int
    nights: list[NightPrice] = field(default_factory=list)
    currency: str = "USD"

    @property
    def nights_count(self) -> int:
        return len(self.nights)

    @property
    def subtotal_cents(self) -> int:
        return sum(n.cents for n in self.nights)

    @property
    def total_cents(self) -> int:
        return self.subtotal_cents


@dataclass
class Reservation:
    id: str
    code: str
    unit_id: str
    property_id: str
    check_in: date
    check_out: date
    guests: int
    guest_name: str
    guest_email: str
    status: ReservationStatus
    total_cents: int
    currency: str
    nightly_breakdown: list[NightPrice] = field(default_factory=list)
    hold_expires_at: str | None = None
