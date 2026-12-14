"""M0 spike: prove TinySearch, TinyFetch and TinyAgent (SSE) work against Indian retailers.

Prints raw responses and saves them under spike_out/ so we can design the real client from
what the API actually returns, not from guesses.

    .venv/bin/python scripts/spike_tinyfish.py                       # search all 4 + fetch + 1 agent run
    .venv/bin/python scripts/spike_tinyfish.py --no-agent            # free calls only (search + fetch)
    .venv/bin/python scripts/spike_tinyfish.py --query "MacBook Air M3 16GB 512GB"

Endpoints, headers and fields come from the TinyFish docs and OpenAPI specs (Dec 2026):
  search  GET  https://api.search.tinyfish.ai          (free up to 12,000/day)
  fetch   POST https://api.fetch.tinyfish.ai           (free up to 1,000 URLs/day)
  agent   POST https://agent.tinyfish.ai/v1/automation/run-sse   ($0.016 per step)
  cancel  POST https://agent.tinyfish.ai/v1/runs/{id}/cancel
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
from pathlib import Path

import httpx
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "spike_out"

SEARCH_URL = "https://api.search.tinyfish.ai"
FETCH_URL = "https://api.fetch.tinyfish.ai"
AGENT_BASE = "https://agent.tinyfish.ai"

# Candidate product-page URL patterns we want to VERIFY against live search results.
RETAILERS = {
    "amazon": ("amazon.in", re.compile(r"amazon\.in/(?:[^/]+/)?(?:dp|gp/product)/[A-Z0-9]{10}")),
    "flipkart": ("flipkart.com", re.compile(r"flipkart\.com/[^/]+/p/itm[a-z0-9]+")),
    "croma": ("croma.com", re.compile(r"croma\.com/[^/]+/p/\d+")),
    "reliance": ("reliancedigital.in", re.compile(r"reliancedigital\.in/(?:product/)?[^/?]+/?(?:p/)?\d+|reliancedigital\.in/product/")),
}

AGENT_SCHEMA = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": ["ok", "blocked", "not_found", "out_of_stock"]},
        "title": {"type": "string", "nullable": True},
        "variant": {"type": "string", "nullable": True},
        "selling_price_text": {"type": "string", "nullable": True},
        "mrp_text": {"type": "string", "nullable": True},
        "seller": {"type": "string", "nullable": True},
        "in_stock": {"type": "boolean", "nullable": True},
        "delivery_text": {"type": "string", "nullable": True},
        "offers": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "conditions_text": {"type": "string"},
                },
                "required": ["title", "conditions_text"],
            },
        },
        "notes": {"type": "string", "nullable": True},
    },
    "required": ["status", "offers"],
}

AGENT_GOAL = (
    "Open this product page. Do not log in, do not add to cart, do not buy anything. "
    "Confirm the product title and the selected variant (RAM, storage, colour). "
    "Read the selling price exactly as shown, the MRP, the seller name, whether it is in stock, "
    "and the delivery estimate for pincode {pincode} if a pincode box exists. "
    "Expand the bank offers / 'View more offers' panel and return every offer with its full "
    "conditions text, copied word for word. "
    "If a CAPTCHA, 'Access Denied' or any bot-check page appears, stop immediately and return "
    "status 'blocked'. Do not try to solve it."
)


def save(name: str, data: object) -> None:
    OUT.mkdir(exist_ok=True)
    (OUT / name).write_text(json.dumps(data, indent=2, ensure_ascii=False))


def show(label: str, data: object, limit: int = 2500) -> None:
    text = json.dumps(data, indent=2, ensure_ascii=False) if not isinstance(data, str) else data
    print(f"\n===== {label} =====")
    print(text[:limit] + ("\n… (truncated, full copy in spike_out/)" if len(text) > limit else ""))


async def search(client: httpx.AsyncClient, query: str, domain: str) -> dict:
    t0 = time.monotonic()
    r = await client.get(
        SEARCH_URL,
        params={"query": query, "include_domains": domain, "location": "IN", "language": "en"},
    )
    print(f"search {domain}: HTTP {r.status_code} in {time.monotonic() - t0:.1f}s")
    r.raise_for_status()
    return r.json()


async def fetch(client: httpx.AsyncClient, urls: list[str]) -> dict:
    t0 = time.monotonic()
    r = await client.post(
        FETCH_URL,
        json={"urls": urls, "format": "markdown", "ttl": 0, "per_url_timeout_ms": 60000,
              "page_metadata": True},
        timeout=150,
    )
    print(f"fetch {len(urls)} url(s): HTTP {r.status_code} in {time.monotonic() - t0:.1f}s")
    r.raise_for_status()
    return r.json()


async def agent_sse(client: httpx.AsyncClient, url: str, pincode: str, deadline_s: float) -> list[dict]:
    """Stream one TinyAgent run; cancel it ourselves if it passes the deadline."""
    body = {
        "url": url,
        "goal": AGENT_GOAL.format(pincode=pincode),
        "browser_profile": "stealth",
        "output_schema": AGENT_SCHEMA,
        "api_integration": "dealdost-spike",
    }
    events: list[dict] = []
    run_id: str | None = None
    t0 = time.monotonic()

    async def consume() -> None:
        nonlocal run_id
        async with client.stream("POST", f"{AGENT_BASE}/v1/automation/run-sse", json=body,
                                 timeout=httpx.Timeout(10, read=deadline_s + 30)) as r:
            print(f"agent run-sse: HTTP {r.status_code}")
            if r.status_code >= 400:
                events.append({"http_error": r.status_code, "body": (await r.aread()).decode(errors="replace")})
                return
            async for line in r.aiter_lines():
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                try:
                    ev = json.loads(payload)
                except json.JSONDecodeError:
                    ev = {"raw": payload}
                ev["_t"] = round(time.monotonic() - t0, 1)
                events.append(ev)
                kind = ev.get("type")
                if kind == "STARTED":
                    run_id = ev.get("run_id") or ev.get("runId")
                if kind != "HEARTBEAT":
                    print(f"  [{ev['_t']:>5}s] {kind}: {ev.get('purpose') or ev.get('status') or ''}")
                if kind == "COMPLETE":
                    return

    try:
        await asyncio.wait_for(consume(), timeout=deadline_s)
    except asyncio.TimeoutError:
        print(f"agent: deadline {deadline_s}s passed, cancelling run {run_id}")
        if run_id:
            c = await client.post(f"{AGENT_BASE}/v1/runs/{run_id}/cancel")
            events.append({"cancel_http": c.status_code, "cancel_body": c.text[:500]})
    return events


def pick_product_urls(results: list[dict], pattern: re.Pattern) -> list[str]:
    return [r["url"] for r in results if pattern.search(r.get("url", ""))]


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--query", default="iPhone 16 128GB Black")
    ap.add_argument("--pincode", default="628001")
    ap.add_argument("--no-agent", action="store_true", help="skip the paid TinyAgent run")
    ap.add_argument("--agent-retailer", default="flipkart", choices=list(RETAILERS))
    ap.add_argument("--deadline", type=float, default=120.0)
    args = ap.parse_args()

    load_dotenv(ROOT / ".env")
    key = os.environ.get("TINYFISH_API_KEY", "")
    if not key or key == "replace-me":
        print("TINYFISH_API_KEY is missing: put it in .env (see .env.example).", file=sys.stderr)
        return 2

    headers = {"X-API-Key": key, "User-Agent": "dealdost-spike/0.1"}
    async with httpx.AsyncClient(headers=headers, timeout=60) as client:
        # 1. TinySearch per retailer, in parallel (free).
        names = list(RETAILERS)
        searches = await asyncio.gather(
            *(search(client, args.query, RETAILERS[n][0]) for n in names), return_exceptions=True
        )
        candidates: dict[str, list[str]] = {}
        for name, res in zip(names, searches):
            if isinstance(res, Exception):
                print(f"search {name} FAILED: {res!r}")
                candidates[name] = []
                continue
            save(f"search_{name}.json", res)
            rows = res.get("results", [])
            print(f"\n--- {name}: {len(rows)} results ---")
            for r in rows[:8]:
                print(f"  {r.get('position')}. {r.get('title', '')[:70]}\n     {r.get('url')}")
            candidates[name] = pick_product_urls(rows, RETAILERS[name][1])
            print(f"  product-page matches: {len(candidates[name])}")

        # 2. TinyFetch the top product URL of every retailer in ONE request (free, up to 10 URLs).
        top = {n: urls[0] for n, urls in candidates.items() if urls}
        if top:
            fetched = await fetch(client, list(top.values()))
            save("fetch.json", fetched)
            for page in fetched.get("results", []):
                text = page.get("text") or ""
                prices = re.findall(r"₹\s?[\d,]+(?:\.\d+)?", text)[:8]
                print(f"\nFETCH OK {page.get('url')}\n  title: {page.get('title')}\n"
                      f"  chars: {len(text)}  latency_ms: {page.get('latency_ms')}\n  ₹ found: {prices}")
            for err in fetched.get("errors", []):
                print(f"\nFETCH ERROR {err}")
        else:
            print("\nNo product URLs matched any pattern; nothing to fetch.")

        # 3. One TinyAgent SSE run (paid) on the chosen retailer's product page.
        if args.no_agent:
            print("\n--no-agent: skipping TinyAgent run.")
            return 0
        target = top.get(args.agent_retailer)
        if not target:
            print(f"\nNo {args.agent_retailer} product URL to run the agent on.")
            return 1
        print(f"\nTinyAgent (stealth) on {target}")
        events = await agent_sse(client, target, args.pincode, args.deadline)
        save("agent_events.json", events)
        complete = next((e for e in events if e.get("type") == "COMPLETE"), None)
        show("agent COMPLETE event", complete or events[-3:])
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
