"""Command line: python -m price_service.cli "iPhone 16 128GB black" [--pincode 628001] [--card HDFC:credit]."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys

from .config import settings
from .format import whatsapp_summary
from .models import Card
from .parse import Clarification, build_spec
from .pipeline import Pipeline
from .store import Store
from .tinyfish import TinyFish


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("query")
    ap.add_argument("--brand", default="")
    ap.add_argument("--colour")
    ap.add_argument("--ram")
    ap.add_argument("--pincode")
    ap.add_argument("--card", action="append", default=[], help="BANK:credit|debit, repeatable")
    ap.add_argument("--no-agent", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--db", default=None)
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")

    spec = build_spec(args.brand, args.query, ram_gb=args.ram, colour=args.colour, raw_query=args.query)
    if isinstance(spec, Clarification):
        print("needs_clarification:", spec.question)
        return 3
    cards = [Card(bank=c.split(":")[0], type=c.split(":")[1]) for c in args.card]
    s = settings()
    tf = TinyFish(s.tinyfish_api_keys, active=s.tinyfish_active)
    store = Store(args.db or s.db_path)
    pipe = Pipeline(tf, store, agent_slots=s.agent_slots, agent_deadline=s.agent_deadline, use_agent=not args.no_agent)

    async def emit(ev: dict) -> None:
        if ev.get("type") in ("result", "start", "done", "preliminary"):
            print("  ·", json.dumps(ev), file=sys.stderr)

    try:
        run = await pipe.run("cli:local", spec, args.pincode, cards, emit=emit)
    finally:
        await tf.aclose()
    if args.json:
        print(run.model_dump_json(indent=2))
    else:
        print(whatsapp_summary(run, f"{s.public_url}/r/{run.run_id}"))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
