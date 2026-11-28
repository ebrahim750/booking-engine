"""Command line: seed a demo property, run the API, or print availability."""

from __future__ import annotations

import argparse
import sys
from datetime import date

from . import availability, db
from . import seed as seed_module


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="bookings", description="Booking engine.")
    parser.add_argument("--db", default="bookings.db")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("seed", help="create a demo lodge with units and seasonal rates")

    serve = sub.add_parser("serve", help="run the HTTP API")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8770)

    avail = sub.add_parser("availability", help="print free units for a date range")
    avail.add_argument("--unit-type", required=True)
    avail.add_argument("--from", dest="check_in", required=True)
    avail.add_argument("--to", dest="check_out", required=True)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    conn = db.connect(args.db)
    db.initialise(conn)

    if args.command == "seed":
        import json

        print(json.dumps(seed_module.seed(conn), indent=2))
        return 0

    if args.command == "serve":
        import uvicorn

        from .api import create_app

        uvicorn.run(create_app(args.db), host=args.host, port=args.port)
        return 0

    if args.command == "availability":
        try:
            start, end = date.fromisoformat(args.check_in), date.fromisoformat(args.check_out)
        except ValueError:
            print("dates must be YYYY-MM-DD", file=sys.stderr)
            return 2
        units = availability.free_units(conn, args.unit_type, start, end)
        print(f"{len(units)} free: {', '.join(units) or 'none'}")
        return 0

    return 2
