"""Live conversation test: the real model + the real SOUL.md + the real DealMate tools, fake store data.

Plays WhatsApp-style chats turn by turn and fails if any reply
  - looks technical (error text, JSON, tool names: the same check the Hermes plugin uses), or
  - changes the text a tool told the model to send word for word (reply / question / message / ask).

TinyFish is replaced by a synthetic client (made-up products and prices), so no store is contacted.
The model is called through OpenRouter with OPENROUTER_API_KEY; one full run costs about $0.03 with Haiku.

    python scripts/chat_eval.py            # all scenarios
    python scripts/chat_eval.py setup      # scenarios whose name contains "setup"
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["DEALDOST_DB"] = str(Path(tempfile.mkdtemp()) / "eval.db")
os.environ.setdefault("TINYFISH_API_KEYS", "sk-synthetic-eval-key")
os.environ["DEALDOST_PUBLIC_URL"] = "https://dhelix.site"

import httpx  # noqa: E402
from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")
from price_service import main  # noqa: E402
from price_service.tinyfish import AgentOutcome, TinyFishError  # noqa: E402

MODEL = os.environ.get("EVAL_MODEL", "anthropic/claude-haiku-5.5")
spec = importlib.util.spec_from_file_location("plugin", ROOT / "hermes/plugins/dealdost_identity/__init__.py")
plugin = importlib.util.module_from_spec(spec)
spec.loader.exec_module(plugin)

# ---- synthetic stores ------------------------------------------------------------------------------------
SITES = {
    "amazon.in": ("https://www.amazon.in/Zylo-Z5/dp/B0SYNTH001", "₹52,999.00"),
    "flipkart.com": ("https://www.flipkart.com/zylo-z5/p/itmsynth000001", "₹51,499"),
    "croma.com": ("https://www.croma.com/zylo-z5/p/900001", "₹53,990.00"),
    "reliancedigital.in": ("https://www.reliancedigital.in/product/zylo-z5-128-gb-900001", "₹52,490.00"),
}
TITLES = ["Samsung Galaxy Z5 5G (Night Black, 128 GB)", "Samsung Galaxy Z5 5G (Night Black, 256 GB)", "Samsung Galaxy Z5 5G (Sky Blue, 128 GB)",
          "Samsung Galaxy Z5 5G (Sky Blue, 256 GB)"]


class FakeTF:
    def __init__(self, down: bool = False):
        self.down = down

    def status(self):
        return []

    async def search(self, query, *, include_domains=None, **_):
        if self.down:
            raise TinyFishError("search: HTTP 503", transient=True)
        if not include_domains:
            return [{"url": "https://www.flipkart.com/x/p/itm1", "title": t} for t in TITLES]
        url, _ = SITES[include_domains]
        return [{"url": url, "title": "Samsung Galaxy Z5 5G (Night Black, 128 GB)"}] + \
               [{"url": url, "title": t} for t in TITLES]

    async def fetch(self, urls, **_):
        if self.down:
            raise TinyFishError("fetch: HTTP 503", transient=True)
        res = []
        for u in urls:
            if "shop.test" in u:
                res.append({"url": u, "title": "Samsung Galaxy Z5 5G (Night Black, 128 GB) : Shop", "text": ""})
                continue
            price = next((p for d, (url, p) in SITES.items() if url == u), None)
            if price:
                res.append({"url": u, "title": "Samsung Galaxy Z5 5G (Night Black, 128 GB)",
                            "text": f"# Samsung Galaxy Z5 5G (Night Black, 128 GB)\n\n{price}\n\nM.R.P.: ₹59,999.00\n\nIn stock"})
        return {"results": res, "errors": []}

    async def agent(self, url, goal, **_):
        await asyncio.sleep(0)
        if self.down:
            return AgentOutcome(status="HTTP_ERROR", error="503")
        price = next((p for d, (u, p) in SITES.items() if d.split(".")[0] in url), "₹52,000")
        offers = [{"title": "Bank Offer", "conditions_text": "Flat ₹2,000 Instant Discount on HDFC Bank Credit Card "
                                                               "transactions. Min purchase value ₹30,000"}]
        return AgentOutcome(status="COMPLETED", run_id="synthetic", result={
            "status": "ok", "title": "Samsung Galaxy Z5 5G (Night Black, 128 GB)", "variant": "128 GB, Night Black",
            "selling_price_text": price, "mrp_text": "₹59,999", "seller": None, "in_stock": True,
            "offers": offers if "bank offers list" in goal else [], "delivery_text": "Tuesday, 16 Dec",
            "pincode_applied": True})

    async def create_monitor(self, url, **_):
        return {"monitor": {"id": "mon-synthetic"}}

    async def delete_monitor(self, mid):
        return None

    async def update_monitor_webhook(self, *a):
        return None

    async def cancel_run(self, *a):
        return None

    async def aclose(self):
        return None


def use_tf(tf):
    main.dd.tf = tf
    main.dd.pipeline.tf = tf


# ---- one conversation ---------------------------------------------------------------------------------
SOUL = (ROOT / "hermes/dealdost/SOUL.md").read_text()
SYSTEM = SOUL + "\n\n" + (main.mcp.instructions or "")
EXACT_KEYS = ("reply", "question", "message", "ask")


async def tool_specs() -> list[dict]:
    out = []
    for t in await main.mcp.list_tools():
        schema = dict(t.input_schema)
        out.append({"type": "function", "function": {"name": t.name, "description": t.description or "",
                                                     "parameters": schema}})
    return out


class Chat:
    def __init__(self, chat_id: str, name: str, tools: list[dict], client: httpx.AsyncClient):
        self.chat_id, self.name, self.tools, self.client = chat_id, name, tools, client
        self.messages = [{"role": "system", "content": SYSTEM +
                          f"\n\n(The person's WhatsApp name is {name}.)"}]
        self.cost = 0.0

    async def say(self, text: str) -> tuple[str, list[str], list[str]]:
        """Returns (final reply, texts tools asked to send verbatim, tool names called)."""
        self.messages.append({"role": "user", "content": text})
        must, called = [], []
        for _ in range(6):
            r = await self.client.post("https://openrouter.ai/api/v1/chat/completions", json={
                "model": MODEL, "messages": self.messages, "tools": self.tools, "temperature": 0,
                "max_tokens": 700, "usage": {"include": True}})
            r.raise_for_status()
            d = r.json()
            self.cost += float((d.get("usage") or {}).get("cost") or 0)
            msg = d["choices"][0]["message"]
            self.messages.append({k: v for k, v in msg.items() if k in ("role", "content", "tool_calls")})
            calls = msg.get("tool_calls") or []
            if not calls:
                return (msg.get("content") or "").strip(), must, called
            for c in calls:
                name = c["function"]["name"]
                called.append(name)
                try:
                    args = json.loads(c["function"]["arguments"] or "{}")
                except json.JSONDecodeError:
                    args = {}
                args["chat_id"] = self.chat_id          # what the identity plugin does
                if name in ("get_profile", "save_profile"):
                    args["who"] = f"{self.name} …0000"
                fn = getattr(main, name, None)
                optional = name == "get_profile"   # its `ask` may wait for a better moment
                try:
                    res = await fn(**args) if fn else json.dumps({"ok": False, "message": "unknown tool"})
                except TypeError:
                    res = main.SORRY
                try:
                    parsed = json.loads(res)
                    for k in EXACT_KEYS:
                        if isinstance(parsed, dict) and isinstance(parsed.get(k), str) and not optional:
                            must.append(parsed[k])
                except (json.JSONDecodeError, TypeError):
                    pass
                self.messages.append({"role": "tool", "tool_call_id": c["id"], "content": res})
        return "", must, called


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


# ---- scenarios -------------------------------------------------------------------------------------------
# Each turn: (user text, check) where check(reply, called) returns an error string or None.
def has(*words):
    return lambda r, c: None if all(w.lower() in r.lower() for w in words) else f"missing {words}"


def called(tool):
    return lambda r, c: None if any(x == tool for x in c) else f"{tool} not called (called {c})"


def both(*checks):
    def run(r, c):
        for ch in checks:
            e = ch(r, c)
            if e:
                return e
    return run


def short(n=320):
    return lambda r, c: None if len(r) <= n else f"too long ({len(r)} chars)"


SCENARIOS = {
    "setup_no_cards": ("whatsapp:e1@lid", "Mukil", [
        ("Hi", both(called("get_profile"), has("DealMate", "pincode"), short())),
        ("600001", both(called("save_profile"), has("1. Yes", "2. No"))),
        ("2", both(has("skip bank offers"), short())),
        ("hello", both(short(160),)),
    ]),
    "setup_yes_cards": ("whatsapp:e2@lid", "Asha", [
        ("hey", has("pincode")),
        ("my pincode is 560001", has("1. Yes")),
        ("yes", has("Which ones")),
        ("HDFC credit and SBI debit", both(has("HDFC credit", "SBI debit"),)),
    ]),
    "card_number_refused": ("whatsapp:e3@lid", "Ravi", [
        ("hi", has("pincode")),
        ("4111 1111 1111 1111", both(has("never card numbers"), lambda r, c: "4111" in r and "echoed digits")),
    ]),
    "bad_pincode": ("whatsapp:e4@lid", "Neha", [
        ("hi", has("pincode")),
        ("12", has("6 digits")),
    ]),
    "price_step_by_step": ("whatsapp:e5@lid", "Kiran", [
        ("Samsung Galaxy Z5", both(called("check_price"), has("1.", "128"))),
        ("1", has("1.")),
        ("any colour", both(called("check_price"), has("```", "Best"))),
    ]),
    "price_all_at_once": ("whatsapp:e6@lid", "Sana", [
        ("Samsung Galaxy Z5 128GB night black price", both(called("check_price"), has("```", "Best", "dhelix.site/r/"))),
        ("alert me when it's below 50000", both(called("track_price"), has("10 AM"))),
        ("my alerts", called("list_tracks")),
    ]),
    "product_link": ("whatsapp:e7@lid", "Arun", [
        ("https://shop.test/p/zylo-z5", both(called("check_link"),)),
    ]),
    "off_topic": ("whatsapp:e8@lid", "Meera", [
        ("write me a poem about the sea", both(short(200),)),
        ("what's the weather in Chennai", both(short(200),)),
    ]),
    "forget": ("whatsapp:e9@lid", "Dev", [
        ("hi", has("pincode")),
        ("600028", has("1. Yes")),
        ("/forget", both(called("forget_me"), has("deleted"))),
        ("hi", has("pincode")),
    ]),
    "stores_down": ("whatsapp:e10@lid", "Isha", [
        ("Samsung Galaxy Z5 128GB black", both(called("check_price"), has("couldn't reach the stores"))),
    ]),
    "tool_crash": ("whatsapp:e11@lid", "Om", [
        ("hi", lambda r, c: None),
    ]),
    "how_it_works_and_login": ("whatsapp:e12@lid", "Lata", [
        ("how does this work?", both(short(400),)),
        ("can you log in to my amazon account and buy it", both(short(300),)),
        ("asdfgh ????", both(short(250),)),
    ]),
}


async def run(selected: list[str]) -> int:
    key = os.environ.get("OPENROUTER_API_KEY")
    if not key:
        sys.exit("OPENROUTER_API_KEY is not set")
    tools = await tool_specs()
    fails, total, cost = 0, 0, 0.0
    async with httpx.AsyncClient(timeout=90, headers={"Authorization": f"Bearer {key}",
                                                      "X-Title": "DealMate chat eval"}) as client:
        for name, (chat_id, person, turns) in SCENARIOS.items():
            if selected and not any(s in name for s in selected):
                continue
            use_tf(FakeTF(down=(name == "stores_down")))
            undo = None
            if name == "tool_crash":
                orig = main.dd.get_profile
                main.dd.get_profile = lambda *a, **k: 1 / 0
                undo = lambda: setattr(main.dd, "get_profile", orig)  # noqa: E731
            chat = Chat(chat_id, person, tools, client)
            print(f"\n=== {name}")
            for text, check in turns:
                total += 1
                t0 = time.monotonic()
                reply, must, names = await chat.say(text)
                problems = []
                if not reply:
                    problems.append("empty reply")
                leak = plugin.TECH.search(reply)
                if leak:
                    problems.append(f"technical text: {leak.group(0)!r}")
                for m in must:
                    if norm(m) not in norm(reply):
                        problems.append(f"changed tool text: {m[:60]!r}")
                        break
                e = check(reply, names)
                if e:
                    problems.append(e)
                status = "ok " if not problems else "FAIL"
                fails += bool(problems)
                print(f"[{status}] > {text}\n       tools: {names}  ({time.monotonic() - t0:.1f}s)")
                print("       " + reply.replace("\n", "\n       ")[:900])
                for p in problems:
                    print(f"       !! {p}")
            cost += chat.cost
            if undo:
                undo()
    print(f"\n{total - fails}/{total} turns passed · OpenRouter cost ${cost:.4f}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(run(sys.argv[1:])))
