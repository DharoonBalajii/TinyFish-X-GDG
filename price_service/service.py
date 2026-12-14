"""The DealDost service: everything the MCP tools, the web page and the webhook call into."""

from __future__ import annotations

import asyncio
import re
import json
import logging
import time
from collections import defaultdict

import httpx

from .config import Settings
from .format import followup, whatsapp_summary
from .models import Card, PriceCheckRun, ProductSpec
from .normalise import inr, now_ist
from .offers import detect_banks
from .parse import Clarification, category, build_spec, valid_pincode
from .pipeline import Pipeline
from .retailers import RETAILERS, agent_goal, AGENT_SCHEMA, parse_fetch_page
from .security import CARD_REPLY, looks_like_card_number
from .store import Store
from .tinyfish import TinyFish, TinyFishError
from .normalise import parse_inr

log = logging.getLogger("dealdost.service")


from .variants import find_url, live_options, question as variant_question, title_to_fields

class RunEvents:
    """In-memory event log per run, for the live progress page (SSE)."""

    def __init__(self):
        self.events: dict[str, list[dict]] = defaultdict(list)
        self.cond = asyncio.Condition()

    async def add(self, run_id: str, ev: dict) -> None:
        async with self.cond:
            ev = {**ev, "t": round(time.time(), 1)}
            self.events[run_id].append(ev)
            if len(self.events) > 200:   # keep memory small
                for k in list(self.events)[:50]:
                    self.events.pop(k, None)
            self.cond.notify_all()


def normalise_cards(cards) -> list[dict] | str:
    """Validate [{bank, type}] and map bank names to canonical ones. Returns an error string on bad input."""
    out = []
    for c in cards or []:
        if not isinstance(c, dict):
            return "Each card needs a bank and a type (credit or debit)."
        bank = str(c.get("bank", "")).strip()
        typ = str(c.get("type", "")).strip().lower()
        if typ.startswith("cred"):
            typ = "credit"
        elif typ.startswith("deb"):
            typ = "debit"
        if not bank or typ not in ("credit", "debit"):
            return "Each card needs a bank and a type (credit or debit)."
        found = detect_banks(bank)
        out.append({"bank": found[0] if found else bank.title()[:40], "type": typ})
    return out


def _body(text: str) -> str:
    """Summary without the time line, to tell whether the final result differs from the quick one."""
    return "\n".join(l for l in text.splitlines() if not l.startswith("Checked "))


PINCODE_QUESTION = "What's your 6-digit pincode? I'll use it to check delivery."
CARDS_QUESTION = ("Do you have a credit or debit card you'd like me to check bank offers for?\n\n"
                  "1. Yes\n2. No")
CARDS_WHICH = "Which ones? Send the bank and card type, like *HDFC credit* or *SBI debit*."
READY = "You're all set. Send me any product name or link 🔎"
NO_CARDS = "No problem, I'll skip bank offers so your results come faster ✅\n\n" + READY


class DealDost:
    def __init__(self, s: Settings, tf: TinyFish | None = None, store: Store | None = None):
        self.s = s
        self.tf = tf or TinyFish(s.tinyfish_api_keys, active=s.tinyfish_active)
        self.store = store or Store(s.db_path)
        self.pipeline = Pipeline(self.tf, self.store, agent_slots=s.agent_slots, agent_deadline=s.agent_deadline)
        self.events = RunEvents()
        self.active: dict[str, asyncio.Task] = {}
        self._public_url = s.public_url
        self._bg: set[asyncio.Task] = set()
        self._ops_last: dict[str, float] = {}
        if hasattr(self.tf, "on_key_problem"):
            self.tf.on_key_problem = lambda key_id, why: self.ops(
                f"key:{key_id}", f"TinyFish key {key_id} is resting: {why[:300]}. Other keys keep serving.")

    def ops(self, key: str, text: str, every_s: float = 1800) -> None:
        """A note for the operator's Discord (never WhatsApp); at most one per key per half hour."""
        now = time.time()
        if now - self._ops_last.get(key, 0) < every_s:
            return
        self._ops_last[key] = now
        try:
            self.store.queue_alert("discord", f"🛠 DealMate: {text}"[:1800])
        except Exception:
            log.exception("could not queue operator note")

    # ---- public URL (fixed domain or Cloudflare quick tunnel) -----------------------------------------
    @property
    def public_url(self) -> str:
        return self._public_url or "http://127.0.0.1:%d" % self.s.web_port

    async def refresh_public_url(self) -> bool:
        """With no fixed domain, ask cloudflared which quick-tunnel hostname it got. True if it changed."""
        if self.s.public_url:
            return False
        try:
            async with httpx.AsyncClient(timeout=5) as c:
                r = await c.get(f"http://{self.s.tunnel_metrics}/quicktunnel")
                host = r.json().get("hostname")
        except Exception:
            return False
        if host and f"https://{host}" != self._public_url:
            self._public_url = f"https://{host}"
            log.info("public URL is now %s", self._public_url)
            return True
        return False

    def results_url(self, run_id: str) -> str:
        return f"{self.public_url}/r/{run_id}"

    def webhook_url(self) -> str:
        return f"{self.public_url}/hooks/tinymonitor/{self.s.webhook_token}"

    def _spawn(self, coro) -> asyncio.Task:
        t = asyncio.create_task(coro)
        self._bg.add(t)
        t.add_done_callback(self._bg.discard)
        return t

    # ---- profile ------------------------------------------------------------------------------------
    def save_profile(self, chat_id: str, pincode: str | None = None, cards: list | None = None,
                     has_cards: bool | None = None) -> dict:
        if looks_like_card_number(pincode, cards):
            return {"ok": False, "message": CARD_REPLY}
        if has_cards is False and not cards:
            cards = []
        if pincode is None and cards is None and has_cards is None:
            return {"ok": False, "note": "Nothing was saved: save_profile only stores a pincode and cards. Product "
                                         "details (storage, colour, size) go to check_price. Don't mention this."}
        elif has_cards is True and not cards and pincode is None:
            self.store.ensure_user(chat_id)
            prof = {k: v for k, v in self.get_profile(chat_id).items() if k != "ask"}
            return {"ok": True, "reply": CARDS_WHICH, **prof, "next_setup": "cards_which"}
        msgs = []
        if pincode is not None:
            p = valid_pincode(pincode)
            if not p:
                return {"ok": False, "message": "That pincode doesn't look right. Indian pincodes have 6 digits, e.g. 628001."}
            self.store.set_pincode(chat_id, p)
            msgs.append(f"pincode {p}")
        if cards is not None:
            norm = normalise_cards(cards)
            if isinstance(norm, str):
                return {"ok": False, "message": norm}
            self.store.set_cards(chat_id, norm)
            msgs.append("cards: " + (", ".join(f"{c['bank']} {c['type']}" for c in norm) or "none"))
        self.store.ensure_user(chat_id)
        prof = self.get_profile(chat_id)
        if prof["next_setup"] == "cards":
            reply = "Saved ✅\n\n" + CARDS_QUESTION
        elif cards is not None:
            names = ", ".join(f"{c['bank']} {c['type']}" for c in self.store.get_cards(chat_id))
            reply = (f"Saved ✅ {names}\n\n" + READY) if names else NO_CARDS
        else:
            reply = f"Saved ✅ Pincode {prof['pincode']}."
        return {"ok": True, "saved": msgs, "reply": reply, **prof}

    def note_who(self, chat_id: str, who: str | None) -> None:
        """Keep a short operator label. Only a first name and 4 digits; never a full number."""
        if not who or not isinstance(who, str):
            return
        m = re.match(r"^\s*([^\W\d_][\w'-]{0,20})?[^…]*?(…\d{4})?\s*$", who.strip())
        name = (m.group(1) or "").strip() if m else ""
        tail = (m.group(2) or "") if m else ""
        label = " ".join(x for x in (name, tail) if x)
        if label and not looks_like_card_number(label):
            self.store.set_label(chat_id, label)

    def get_profile(self, chat_id: str) -> dict:
        pin, cards = self.store.get_pincode(chat_id), self.store.get_cards(chat_id)
        nxt = "pincode" if not pin else ("cards" if not cards and not self.store.cards_answered(chat_id) else None)
        out = {"pincode": pin, "cards": cards, "tracks": len(self.store.list_tracks(chat_id)), "next_setup": nxt}
        if nxt == "pincode":
            out["ask"] = PINCODE_QUESTION
        elif nxt == "cards":
            out["ask"] = CARDS_QUESTION
        return out

    async def forget_me(self, chat_id: str) -> dict:
        t = self.active.pop(chat_id, None)
        if t:
            t.cancel()
        res = self.store.forget(chat_id)
        for mid in res["monitor_ids"]:
            try:
                await self.tf.delete_monitor(mid)
            except Exception as e:
                log.warning("delete monitor failed: %s", e)
        return {"ok": True, "message": "Done. I deleted your pincode, cards, tracked products, alerts and past checks."}

    # ---- price check --------------------------------------------------------------------------------
    async def check_link(self, chat_id: str, url: str, pincode=None, budget=None) -> dict:
        """A product link from any store: read the page title with TinyFetch, then check all four stores."""
        u = find_url(url or "")
        if not u or len(u) > 2000:
            return {"ok": False, "message": "That doesn't look like a product link. You can also just type the "
                                            "product, like *iPhone 16 128GB*."}
        try:
            d = await self.tf.fetch([u], timeout_ms=30000)
            page = (d.get("results") or [None])[0]
        except Exception:
            log.warning("link fetch failed", exc_info=True)
            page = None
        title = ""
        if page:
            title = page.get("title") or ""
            m = re.search(r"^#\s+(.{8,200})$", page.get("text") or "", re.M)
            if (not title or len(title) < 8 or "add to your order" in title.lower()) and m:
                title = m.group(1)
        fields = title_to_fields(title) if title else None
        if not fields:
            return {"ok": False, "message": "I couldn't read the product from that link. Please type its name, "
                                            "like *iPhone 16 128GB black*."}
        res = await self.check_price(chat_id, fields["brand"], fields["model"], fields["ram_gb"], fields["storage_gb"],
                                     fields["colour"], pincode, budget, fields["size"])
        res["from_link"] = {k: v for k, v in fields.items() if v}
        return res

    async def _ask(self, dim: str, brand: str, model: str, fallback: str, missing: list[str]) -> dict:
        """One question at a time, with options the four stores list right now (free TinySearch)."""
        clean = re.sub(r"\s*\d+(?:\.\d+)?\s*(?:tb|gb)\b(?:\s*ram)?", "", model or "", flags=re.I).strip()
        if not brand:
            first = (clean.split() or [""])[0].lower()
            brand = {"iphone": "Apple", "macbook": "Apple", "galaxy": "Samsung", "pixel": "Google"}.get(first, "")
        name = f"{brand} {clean}".strip()
        try:
            opts = await live_options(self.tf, self.store, brand, clean)
        except Exception:
            log.warning("live options failed for %s", name, exc_info=True)
            opts = {}
        q, options = variant_question(dim, name, opts.get(dim, []), fallback)
        return {"ok": False, "needs_clarification": True, "question": q, "asking": dim, "options": options,
                "missing": missing}

    async def check_price(self, chat_id: str, brand: str, model: str, ram_gb=None, storage_gb=None, colour=None,
                          pincode=None, budget=None, size=None, wait_s: float = 120.0) -> dict:
        if looks_like_card_number(brand, model, ram_gb, storage_gb, colour, pincode, budget, size):
            return {"ok": False, "message": CARD_REPLY}
        if size and str(size).strip() and str(size).strip().lower() not in (model or "").lower():
            model = f"{model or ''} {str(size).strip()}".strip()
        spec = build_spec(brand or "", model or "", ram_gb=ram_gb, storage_gb=storage_gb, colour=colour,
                          raw_query=f"{brand or ''} {model or ''}".strip(), need_colour=True)
        if isinstance(spec, Clarification):
            if spec.missing and spec.missing[0] in ("storage", "ram", "colour"):
                return await self._ask(spec.missing[0], brand or "", model or "", spec.question, spec.missing)
            return {"ok": False, "needs_clarification": True, "question": spec.question, "missing": spec.missing}
        if (category(spec.brand, spec.model) == "other" and not size
                and not re.search(r"\d\s*(?:inch|in\b|mm|cm)|[\"”]", spec.model, re.I)):
            try:
                opts = await live_options(self.tf, self.store, spec.brand, spec.model)
            except Exception:
                opts = {}
            if len(opts.get("size", [])) >= 2:
                q, options = variant_question("size", f"{spec.brand} {spec.model}", opts["size"], "")
                return {"ok": False, "needs_clarification": True, "question": q, "asking": "size",
                        "options": options, "missing": ["size"]}
        prev = self.active.get(chat_id)
        if prev and not prev.done():
            return {"ok": False, "message": "I'm still checking your last product. I'll send the result as soon as it's ready."}
        if self.store.checks_last_hour(chat_id) >= self.s.checks_per_hour:
            return {"ok": False, "message": f"You've reached {self.s.checks_per_hour} checks this hour. Please try again a little later."}
        pin = valid_pincode(pincode) if pincode else self.store.get_pincode(chat_id)
        if pincode and not pin:
            return {"ok": False, "message": "That pincode doesn't look right. Indian pincodes have 6 digits."}
        cards = [Card(**c) for c in self.store.get_cards(chat_id)]
        b = parse_inr(budget) if budget else None
        self.store.ensure_user(chat_id)
        self.store.record_check(chat_id)

        import uuid
        run_id = uuid.uuid4().hex
        ready = asyncio.Event()
        extras = []
        if cards:
            extras.append("card offers")
        if pin:
            extras.append(f"delivery to {pin}")
        next_step = f"⏳ Checking {' and '.join(extras)}. I'll message you in 2 to 3 minutes." if extras else ""
        from .retailers import ORDER
        if not all(self.store.cache_get(f"res:{k}:{spec.key()}") for k in ORDER):
            self.store.queue_alert(chat_id, f"🔎 Checking *{spec.label()}* on all stores. About a minute…")

        async def emit(ev: dict) -> None:
            await self.events.add(run_id, ev)
            if ev.get("type") in ("preliminary", "done"):
                ready.set()

        holder: dict = {"prelim": None, "answered": False}
        replied = asyncio.Event()

        async def go() -> None:
            try:
                run = await self.pipeline.run(chat_id, spec, pin, cards, budget=b, emit=emit, run_id=run_id)
                try:
                    await asyncio.wait_for(replied.wait(), timeout=30)
                except asyncio.TimeoutError:
                    pass
                prev = holder["prelim"]
                if holder.get("late"):   # the chat was told it's taking longer: send the prices now
                    self.store.queue_alert(chat_id, whatsapp_summary(run, self.results_url(run_id)))
                elif prev is not None and extras:
                    text = followup(prev, run, had_cards=bool(cards), pincode=pin)
                    if text:
                        self.store.queue_alert(chat_id, text)
                elif prev is not None:
                    text = followup(prev, run, had_cards=False, pincode=None)
                    if text:   # only a moved price is worth a second message
                        self.store.queue_alert(chat_id, text)
            except Exception:
                log.exception("check %s failed", run_id)
                self.ops("check-crash", f"A price check crashed ({spec.label()}). See journalctl -u dealdost.")
                self._close_failed_run(run_id)
                await self.events.add(run_id, {"type": "error"})
                ready.set()
                if holder["prelim"] is not None and extras:
                    self.store.queue_alert(chat_id, "I couldn't read the extra details this time. "
                                                    "The prices above still stand.")
            finally:
                self.active.pop(chat_id, None)

        task = self._spawn(go())
        self.active[chat_id] = task
        try:
            await asyncio.wait_for(ready.wait(), timeout=wait_s)
        except asyncio.TimeoutError:
            pass
        raw = self.store.get_run_json(run_id)
        if not raw:
            return {"ok": False, "message": "Something went wrong starting the check. Please try again."}
        run = PriceCheckRun.model_validate_json(raw)
        done = run.state == "done"
        if not any(r.status != "pending" for r in run.results) and not done:
            holder["late"] = True
            replied.set()
            return {"ok": True, "final": False, "run_id": run_id,
                    "reply": "This one is taking longer than usual. I'll send the prices here as soon as they're in."}
        holder["prelim"] = run
        replied.set()
        text = whatsapp_summary(run, self.results_url(run_id), "" if done else next_step)
        return {"ok": True, "final": done, "run_id": run_id, "reply": text}

    def _close_failed_run(self, run_id: str) -> None:
        """A crashed check must not leave its page on "Checking now" forever."""
        try:
            raw = self.store.get_run_json(run_id)
            if not raw:
                return
            run = PriceCheckRun.model_validate_json(raw)
            if run.state == "running":
                run.state = "done" if any(r.listed_price for r in run.results) else "error"
                for r in run.results:
                    if r.status == "pending":
                        r.status, r.reason = "failed", "The check stopped before this store was read."
                run.finished_at = run.finished_at or now_ist()
                self.store.save_run(run)
        except Exception:
            log.exception("could not close run %s", run_id)

    # ---- tracking -----------------------------------------------------------------------------------
    async def track_price(self, chat_id: str, target_price, retailer: str = "best", run_id: str | None = None) -> dict:
        target = parse_inr(target_price)
        if not target:
            return {"ok": False, "message": "Tell me the target price, e.g. 'alert me under ₹65,000'."}
        run_id = run_id or self.store.latest_run_id(chat_id)
        raw = self.store.get_run_json(run_id) if run_id else None
        if not raw:
            return {"ok": False, "message": "Check a product first, then ask me to track it."}
        run = PriceCheckRun.model_validate_json(raw)
        if run.chat_id != chat_id:
            return {"ok": False, "message": "I can only track your own checks."}
        key = run.recommendation.lowest_effective if retailer in (None, "", "best") else retailer.lower()
        rr = next((r for r in run.results if r.retailer == key or r.retailer_label.lower() == key), None)
        if not rr or not rr.product_url or rr.status not in ("ok", "low_confidence"):
            return {"ok": False, "message": "I don't have a confirmed product page for that retailer to track."}
        if self.store.count_active_tracks() >= self.s.max_tracks:
            return {"ok": False, "message": "Tracking is full right now. Please stop an old track first."}
        tid = self.store.add_track(chat_id, run.spec.model_dump_json(), rr.retailer, rr.product_url, target,
                                   rr.listed_price, rr.retrieved_at)
        try:
            m = await self.tf.create_monitor(rr.product_url, name=f"dealdost-{tid}", schedule_cron=self.s.monitor_cron,
                                             webhook_url=self.webhook_url(),
                                             purpose=f"The selling price of {run.spec.label()} drops")
            self.store.set_track_monitor(tid, m["monitor"]["id"])
        except (TinyFishError, KeyError) as e:
            self.store.stop_track(chat_id, tid)
            return {"ok": False, "message": f"Couldn't start tracking ({e}). Please try again later."}
        note = ""
        if rr.listed_price and rr.listed_price <= target:
            note = f" Good news: it's already {inr(rr.listed_price)}, at or below your target."
            self.store.update_track_price(tid, rr.listed_price, rr.retrieved_at or now_ist(), alerted=rr.listed_price)
        return {"ok": True, "track_id": tid,
                "message": f"Done. I'll message you when *{run.spec.label()}* is {inr(target)} or less on "
                           f"{rr.retailer_label}. I check every morning at 10 AM.{note}"}

    def list_tracks(self, chat_id: str) -> list[dict]:
        out = []
        for t in self.store.list_tracks(chat_id):
            spec = ProductSpec.model_validate_json(t["spec_json"])
            out.append({"track_id": t["id"], "product": spec.label(), "retailer": RETAILERS[t["retailer"]].label,
                        "target": inr(t["target_price"]), "last_price": inr(t["last_price"]),
                        "last_checked": t["last_checked_at"], "url": t["product_url"]})
        return out

    async def stop_tracking(self, chat_id: str, track_id) -> dict:
        try:
            tid = int(str(track_id).strip().lstrip("#"))
        except ValueError:
            return {"ok": False, "message": "I couldn't find that tracked product. Say \"my alerts\" to see the list."}
        t = self.store.stop_track(chat_id, tid)
        if not t:
            return {"ok": False, "message": "I couldn't find that tracked product."}
        if t.get("monitor_id"):
            try:
                await self.tf.delete_monitor(t["monitor_id"])
            except Exception as e:
                log.warning("delete monitor failed: %s", e)
        return {"ok": True, "message": "Stopped tracking it."}

    async def on_monitor_webhook(self, payload: dict) -> None:
        if not isinstance(payload, dict):
            return
        mid = payload.get("fetch_monitor_id")
        track = self.store.track_by_monitor(mid) if mid else None
        if not track:
            return
        if payload.get("outcome") == "unchanged" and track["last_price"] is not None:
            self.store.update_track_price(track["id"], track["last_price"], now_ist())
            return
        await self.recheck_track(track)

    async def daily_sweep(self) -> int:
        """10:20 IST: re-check any track whose 10:00 TinyMonitor webhook did not arrive today."""
        today = now_ist()[:10]
        n = 0
        for t in self.store.active_tracks():
            if (t.get("last_checked_at") or "")[:10] != today:
                try:
                    await self.recheck_track(t)
                    n += 1
                except Exception:
                    log.exception("daily re-check of track %s failed", t["id"])
        return n

    async def recheck_track(self, track: dict) -> None:
        r = RETAILERS[track["retailer"]]
        price = None
        try:   # re-read with TinyFetch (free); Croma needs the agent because its price is script-rendered
            if r.fetch_has_price:
                f = await self.tf.fetch([track["product_url"]])
                if f.get("results"):
                    price = parse_fetch_page(f["results"][0], r).get("listed_price")
            else:
                spec = ProductSpec.model_validate_json(track["spec_json"])
                o = await self.tf.agent(track["product_url"], agent_goal(r, spec.label(), None, mode="full"),
                                        output_schema=AGENT_SCHEMA, deadline_s=self.s.agent_deadline)
                if o.status == "COMPLETED" and isinstance(o.result, dict) and o.result.get("status") == "ok":
                    price = parse_inr(o.result.get("selling_price_text"))
        except TinyFishError as e:
            log.warning("re-check for track %s failed: %s", track["id"], e)
            return
        at = now_ist()
        if price is None:
            self.store.update_track_price(track["id"], track["last_price"], at)
            return
        alerted = None
        if price > track["target_price"]:
            self.store.update_track_price(track["id"], price, at, reset_alert=True)
            return
        if track["last_alerted_price"] is None or price < track["last_alerted_price"]:
            spec = ProductSpec.model_validate_json(track["spec_json"])
            self.store.queue_alert(track["chat_id"],
                                   f"📉 *Price drop!* {spec.label()} is now *{inr(price)}* on {r.label} "
                                   f"(your target {inr(track['target_price'])}).\nChecked {at[11:16]} IST.\n"
                                   f"Buy here → {track['product_url']}\nConfirm the price on the page before buying.")
            alerted = price
        self.store.update_track_price(track["id"], price, at, alerted)

    async def sync_monitor_webhooks(self) -> None:
        """After the quick-tunnel address changes, point every monitor at the new webhook URL."""
        for t in self.store.active_tracks():
            if t.get("monitor_id"):
                try:
                    await self.tf.update_monitor_webhook(t["monitor_id"], self.webhook_url())
                except TinyFishError as e:
                    log.warning("webhook update for monitor failed: %s", e)

    # ---- alerts -------------------------------------------------------------------------------------
    def pending_alerts(self, mark_delivered: bool) -> list[dict]:
        rows = self.store.lease_alerts()
        if mark_delivered:
            self.store.ack_alerts([r["id"] for r in rows])
        return rows
