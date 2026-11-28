# booking-engine

Availability, seasonal pricing and reservations for small properties, with one
guarantee that is enforced by the database rather than by hope: **a unit cannot
be sold twice for the same night.**

Built for the shape of business I actually operate — small lodges and tour
operators taking direct bookings while also listed on Airbnb and Booking.com.

## The guarantee, and why it is where it is

The obvious implementation reads availability, decides, then writes. Two guests
clicking at the same second both read "1 room free" and both get it. No amount of
careful application code closes that gap, because the window is between the read
and the write.

So availability is not a column. Every occupied night is a row:

```sql
CREATE TABLE occupancy (
    unit_id TEXT NOT NULL,
    night   TEXT NOT NULL,
    kind    TEXT NOT NULL,   -- 'reservation' or 'block'
    ref_id  TEXT NOT NULL,
    PRIMARY KEY (unit_id, night)   -- ← the guarantee
);
```

The primary key means one unit, one night, one holder — enforced by the storage
engine, under concurrency, with no locks to forget. The booking path does not
trust the availability query it just ran; it attempts the insert and lets the
constraint reject the loser, then moves to the next unit.

`PATCH /units/{id}/blocks` writes into the same table, so an Airbnb booking
imported over iCal cannot overlap a direct booking either.

## What it does

| Area | Detail |
|---|---|
| **Availability** | Derived from occupancy rows, never stored as a flag |
| **Pricing** | Per-night rate resolution, so a stay spanning a seasonal boundary prices each night correctly |
| **Rules** | Seasonal rate overrides, minimum-stay per season, extra-guest surcharge |
| **Holds** | Reserved for 20 minutes without payment, swept when they expire |
| **Lifecycle** | held → confirmed → cancelled / expired, with idempotent confirm |
| **Payments** | Deposit or balance intents, HMAC-signed webhooks, first-event-wins idempotency |
| **OTA sync** | iCal import (blocks) and export (your reservations back to the channel) |
| **API** | REST with OpenAPI at `/docs` |

## Quick start

```bash
git clone https://github.com/ebrahim750/booking-engine
cd booking-engine
uv venv && source .venv/bin/activate
uv pip install -e ".[dev]"

bookings --db bookings.db seed     # a demo Zanzibar lodge: 5 units, 2 room types
bookings --db bookings.db serve    # http://127.0.0.1:8770/docs
```

```bash
# What does three nights in March cost?
curl -s localhost:8770/quote -H 'content-type: application/json' -d '{
  "unit_type_id":"ut-garden","check_in":"2026-03-10","check_out":"2026-03-13","guests":2}'

# Hold it
curl -s localhost:8770/reservations -H 'content-type: application/json' -d '{
  "unit_type_id":"ut-garden","check_in":"2026-03-10","check_out":"2026-03-13",
  "guests":2,"guest_name":"Amina","guest_email":"amina@example.com"}'
```

## Verified run

Exercised against the running API, not just the test suite:

```
1. quote 3 nights (garden, March)
   nights: 3  total_cents: 27000
2. availability before
   {"free_units": 3, "unit_ids": ["unit-g1","unit-g2","unit-g3"]}
3. create reservation
   code=EHNBLZZ5
4. availability after hold
   {"free_units": 2, "unit_ids": ["unit-g2","unit-g3"]}
5. confirm
   status: confirmed
6. ical export
   BEGIN:VCALENDAR ... X-WR-CALNAME:availability
7. cancel and re-check
   {"free_units": 3, "unit_ids": ["unit-g1","unit-g2","unit-g3"]}
```

Inventory goes 3 → 2 on hold and back to 3 on cancellation, through the same
table that blocks OTA imports.

## Nights, not days

A stay is a half-open interval of nights: check-in is occupied, check-out is not.
That is the same convention iCal uses for all-day events, so the booking engine
and an OTA feed agree without conversion.

Getting this wrong is the classic booking bug in both directions: treat `DTEND`
as the last night and you lose a night on import; treat it as included on export
and you block a night you could have sold. There are tests for both.

## API

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/availability?unit_type_id&check_in&check_out` | free units for a range |
| `POST` | `/quote` | nightly breakdown and total |
| `POST` | `/reservations` | create a hold (409 when sold out) |
| `GET` | `/reservations/{code}` | read a booking |
| `POST` | `/reservations/{code}/confirm` | confirm a hold |
| `POST` | `/reservations/{code}/cancel` | cancel and free the nights |
| `POST` | `/reservations/{code}/payments` | create a deposit or balance intent |
| `POST` | `/webhooks/payments` | signed provider callback |
| `GET` | `/calendar/{token}.ics?unit_id=` | public iCal feed for a channel |
| `POST` | `/units/{id}/blocks` | import an OTA iCal feed |

## Design notes

**Occupancy rows, not a calendar column.** A `booked_dates` blob or an
`available` boolean has to be kept in sync with every hold, confirmation,
cancellation and OTA import. Rows cannot drift, and they make "which nights are
free" a single indexed query.

**Two attempts, then move on.** `hold()` reads free units, then inserts. If the
insert loses the race the unit is gone, so it re-reads candidates once and tries
again. Two passes cover the realistic contention without a retry storm.

**Money is integer minor units.** Cents, never floats. Currency is carried on the
property and copied onto the reservation, so a later rate change cannot rewrite
history.

**Holds expire.** An unscoped hold is a denial-of-service on your own inventory.
Twenty minutes, swept by `sweep_expired_holds()`, and expiry is enforced at
confirm time too — a sweep that has not run yet cannot authorise a stale hold.

**Webhooks are verified before they are parsed.** The HMAC is checked over the
raw body, so a malformed payload from an attacker never reaches the JSON parser.

**First event wins.** `(provider, event_id)` is a primary key. A retried webhook
returns `duplicate` and touches nothing. Providers retry; double-applying a
payment is worse than applying it late.

**Cancellations delete occupancy rows.** Freeing inventory is the point of a
cancellation; keeping the rows and filtering by status would make availability
depend on a join that is easy to forget.

**Payment provider is stubbed on purpose.** The interesting engineering is
idempotency and state transitions, not a vendor SDK. Swapping in a real provider
means replacing `create_intent` and the event shape.

## What is deliberately not here

- **No auth.** This is a domain and API layer; it sits behind your existing
  staff authentication rather than inventing one.
- **No refunds.** Cancellation frees inventory; money movement is provider-side
  and would need a policy model that differs per property.
- **No multi-property tenancy.** One deployment per property group; the schema
  already carries `property_id` for when that changes.
- **No channel push.** The iCal feed is pull-based, which is what Airbnb and
  Booking.com support without an app review.

## Validation

```bash
pytest -q
ruff check src tests
```

The suite covers night arithmetic (including a DST boundary), seasonal pricing,
minimum stay, guest surcharges, the full reservation lifecycle, hold expiry,
webhook signature and idempotency, iCal parse/import/export round-trips, and the
API contract.

The one that matters is `tests/test_concurrency.py`: twelve threads released
simultaneously against a single room, asserting exactly one winner, and a second
case with ten threads against three rooms asserting exactly three. Both then
check the inventory is genuinely empty afterwards.

## Licence

MIT
