"""Price check orchestration in two stages.

Stage 1, prices (≈30–75 s): TinySearch finds each product page; then, all at once, one TinyFetch for the
          candidate pages (free) and one TinyFish agent per retailer that only reads the price (no clicks),
          starting on the product page or the site's own search results. The user gets the prices here.
Stage 2, extras (background, only when useful): an agent per priced retailer reads the bank offers (only if
          the user saved cards), one reads the delivery date for the user's pincode on the winner, and a
          free re-fetch double-checks the winning price.

All four retailers always end with a status and a reason (hard rule 3); one failing never stops the others.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Awaitable, Callable

from . import match as matcher
from .models import Card, Evidence, Offer, PriceCheckRun, ProductSpec, Recommendation, RetailerResult
from .normalise import IST, clean_seller, discount_pct, inr, now_ist, parse_inr, parse_price_range
from .offers import apply_offers, parse_offer
from .retailers import AGENT_SCHEMA, ORDER, RETAILERS, Retailer, agent_goal, canonical_url, parse_fetch_page
from .tinyfish import AgentOutcome, TinyFish, TinyFishError

log = logging.getLogger("dealdost.pipeline")

CACHE_TTL = 600          # 10 minutes for prices (hard rule 2)
URL_TTL = 7 * 86400      # where a product page lives changes rarely
MIN_CONFIDENCE = 0.7

Emit = Callable[[dict], Awaitable[None]]
_DATEISH = re.compile(r"\b(?:today|tomorrow|mon|tue|wed|thu|fri|sat|sun|\d{1,2}\s*(?:jan|feb|mar|apr|may|jun|jul|aug|"
                      r"sep|oct|nov|dec)|in\s+\d+\s+days?|hours?)", re.I)


async def _noop(_: dict) -> None:
    return None


@dataclass
class Pick:
    url: str | None = None
    info: dict | None = None
    score: float = -1.0
    fetch_error: str | None = None
    search_error: str | None = None
    candidates: list = field(default_factory=list)


class Pipeline:
    def __init__(self, tf: TinyFish, store, *, agent_slots: int = 4, agent_deadline: float = 75.0,
                 use_agent: bool = True, total_budget: float = 180.0, offers_deadline: float = 150.0,
                 soft_wait: float = 45.0):
        self.tf = tf
        self.store = store
        self.agent_sem = asyncio.Semaphore(agent_slots)
        self.agent_deadline = agent_deadline
        self.use_agent = use_agent
        self.total_budget = total_budget
        self.offers_deadline = offers_deadline
        self.soft_wait = soft_wait   # after this, a slow agent is dropped if the free page read already has the price

    # ---- discovery ----------------------------------------------------------------------------------
    async def discover(self, r: Retailer, spec: ProductSpec) -> list[tuple[str, float, str]]:
        """Product-page candidates as (url, score from search title, title), best first."""
        key = f"url:{r.key}:{spec.key()}"
        cached = self.store.cache_get(key)
        if cached:
            return [tuple(x) for x in cached]
        rows = await self.tf.search(spec.label(), include_domains=r.domain)
        seen: dict[str, tuple[str, float, str]] = {}
        for row in rows:
            url = row.get("url", "")
            if not r.product_url.search(url):
                continue
            cu = canonical_url(url, r)
            title = row.get("title") or ""
            sc, _ = matcher.score(title, spec)
            if cu not in seen or seen[cu][1] < sc:
                seen[cu] = (cu, sc, title)
        cands = sorted(seen.values(), key=lambda x: -x[1])[:3]
        if cands:
            self.store.cache_put(key, cands, URL_TTL)
        return cands

    @staticmethod
    def pick(r: Retailer, spec: ProductSpec, fetched: dict, cands) -> Pick:
        p = Pick()
        if isinstance(cands, Exception):
            p.search_error = str(cands)[:200]
            return p
        p.candidates = cands
        for url, _s, s_title in cands:   # URL slugs lie (M0): judge by the fetched page title
            page = fetched.get(url)
            info = parse_fetch_page(page, r) if page else None
            sc, _ = matcher.score((info or {}).get("title") or s_title, spec)
            if sc > p.score:
                p.url, p.info, p.score = url, info, sc
        p.fetch_error = next((fetched.get(f"!{u}") for u, _, _ in cands if fetched.get(f"!{u}")), None)
        return p

    # ---- agents -------------------------------------------------------------------------------------
    async def _agent(self, r: Retailer, url: str, goal: str, emit: Emit, deadline: float) -> AgentOutcome:
        await emit({"type": "retailer", "retailer": r.key, "stage": "waiting for a TinyFish browser"})
        async with self.agent_sem:
            if deadline < 20:
                return AgentOutcome(status="SKIPPED", error="all TinyFish browsers were busy")
            await emit({"type": "retailer", "retailer": r.key, "stage": "TinyFish agent opening the page"})

            async def on_ev(e: dict) -> None:
                if e.get("type") == "PROGRESS":
                    await emit({"type": "retailer", "retailer": r.key, "stage": str(e.get("purpose") or "")[:80]})

            return await self.tf.agent(url, goal, output_schema=AGENT_SCHEMA, stealth=True, deadline_s=deadline,
                                       on_event=on_ev)

    async def price_agent(self, r: Retailer, spec: ProductSpec, cands, emit: Emit,
                          not_after: float) -> tuple[AgentOutcome, str, str]:
        """Stage 1: read only the price. Start on the best search hit, else on the site's search results."""
        best = cands[0] if isinstance(cands, list) and cands else None
        if best and best[1] >= 0.5:
            start, mode = best[0], "price"
        else:
            start, mode = r.search_page(spec.label()), "search"
        left = min(self.agent_deadline, not_after - time.monotonic())
        out = await self._agent(r, start, agent_goal(r, spec.label(), None, mode=mode), emit, left)
        return out, start, mode

    # ---- combine fetch + agent into one result (pure: easy to test) ----------------------------------
    def build(self, r: Retailer, spec: ProductSpec, p: Pick, agent: AgentOutcome | None, *,
              final: bool, offers_done: bool = False) -> RetailerResult:
        ev = Evidence(sources=["search"] + (["fetch"] if p.info else []) + (["agent"] if agent else []))
        if p.search_error:
            ev.raw_snippets.append(f"search error: {p.search_error}")
        if agent:
            ev.tinyfish_run_id = agent.run_id
            ev.streaming_url = agent.streaming_url
            ev.raw_snippets.append(f"TinyFish agent {agent.status.lower()} in {agent.seconds}s, {agent.steps} steps")
            ev.raw_snippets.extend(x for x in agent.progress[-3:] if x)
            if agent.error:
                ev.raw_snippets.append(f"agent: {agent.error[:200]}")
        info = p.info or {}
        res = agent.result if agent and agent.status == "COMPLETED" and isinstance(agent.result, dict) else {}
        a_status = str(res.get("status") or "").lower()
        good = a_status in ("ok", "out_of_stock")   # only trust page fields when the agent says it read them

        product_url = p.url
        if good and res.get("product_url") and r.product_url.search(res["product_url"]):
            product_url = canonical_url(res["product_url"], r)

        title = (res.get("title") if good else None) or info.get("title")
        variant = res.get("variant") if good else None
        listed = parse_inr(res.get("selling_price_text")) if good else None
        rng = parse_price_range(res.get("selling_price_text")) if good else None
        if listed is None:
            listed = info.get("listed_price")
            rng = tuple(info["price_range"]) if info.get("price_range") else None
        elif info.get("listed_price") and info["listed_price"] != listed:
            ev.raw_snippets.append(f"Fetch text showed {inr(info['listed_price'])}; the live page showed {inr(listed)}.")
        mrp = (parse_inr(res.get("mrp_text")) if good else None) or info.get("mrp")
        if mrp and listed and mrp < listed:
            mrp = None
        seller = (clean_seller(res.get("seller")) if good else None) or info.get("seller")
        if seller and re.search(r"not (?:shown|found|available|displayed)|unknown|^n/?a$|unable", seller, re.I):
            seller = None
        if r.sells_itself and not seller:
            seller = r.label
        own = True if r.sells_itself else (bool(r.own_seller.search(seller)) if seller and r.own_seller else None)

        if a_status == "out_of_stock" or (good and res.get("in_stock") is False):
            availability = "out_of_stock"
        elif good and res.get("in_stock") is True:
            availability = "in_stock"
        else:
            availability = info.get("availability") or "unknown"

        delivery, for_pin = None, None
        dtext = str(res.get("delivery_text") or "").strip() if good else ""
        if dtext and _DATEISH.search(dtext) and not re.search(r"\bDOM\b|button", dtext):
            delivery, for_pin = dtext[:80], bool(res.get("pincode_applied"))
        elif info.get("delivery"):
            delivery, for_pin = info["delivery"], False

        offers: list[Offer] = []
        if good and offers_done:
            for o in (res.get("offers") or [])[:25]:
                text = f"{o.get('title', '')}: {o.get('conditions_text', '')}".strip(": ")
                if text:
                    offers.append(parse_offer(text))
        if not offers:
            for snip in info.get("offer_snippets", [])[:6]:
                if re.search(r"₹|%", snip):
                    o = parse_offer(snip)
                    o.unclear = list(dict.fromkeys(o.unclear + ["only the headline was readable"]))
                    offers.append(o)

        conf, why = matcher.score(f"{title} {variant}" if title and variant else title, spec)
        out = RetailerResult(retailer=r.key, retailer_label=r.label, status="ok", retrieved_at=now_ist(),
                             evidence=ev, listed_title=title, matched_variant=variant, listed_price=listed, mrp=mrp,
                             discount_pct=discount_pct(mrp, listed), price_range=list(rng) if rng else None,
                             seller=seller, is_retailer_own_seller=own, availability=availability,
                             delivery_estimate=delivery, delivery_for_pincode=for_pin, offers=offers,
                             offers_read=good and offers_done, match_confidence=conf, product_url=product_url)

        blocked = a_status == "blocked"
        # ---- status, in priority order ----
        if not final and listed is None and product_url:
            out.status, out.reason = "pending", "TinyFish agent is reading the price."
        elif listed is None and (blocked or p.fetch_error == "bot_blocked"):
            out.status, out.reason = "blocked", f"{r.label} showed a bot check or CAPTCHA. Reported, not bypassed."
        elif not product_url and p.search_error:
            out.status, out.reason = "failed", "TinySearch failed for this site, and the agent could not find the page."
        elif not product_url:
            out.status, out.reason = "not_found", "No product page for this exact model was found on the site."
        elif a_status == "not_found" and listed is None:
            out.status, out.reason = "not_found", "The site has no listing for this exact variant."
        elif availability == "out_of_stock":
            out.status, out.reason = "out_of_stock", "Listed but not available to buy right now."
        elif listed is None:
            out.status = "failed"
            if agent and agent.status == "TIMEOUT":
                out.reason = f"The page did not show a price within {int(self.agent_deadline)} s."
            elif agent and agent.status not in ("COMPLETED",):
                out.reason = f"Reading the page failed ({agent.error or agent.status.lower()})."
            elif p.fetch_error:
                out.reason = f"Reading the page failed ({p.fetch_error})."
            else:
                out.reason = "No price was shown on the page."
        elif conf < MIN_CONFIDENCE:
            out.status, out.reason = "low_confidence", f"Might not be the exact product: {why or 'title differs'}."
        if out.status == "ok" and not good:
            if blocked:
                out.reason = "Price read without the browser: the live page showed a bot check (reported, not bypassed)."
            elif agent and agent.status not in ("COMPLETED",):
                out.reason = "Price read from the page text; the live page did not load in time."
        return out

    # ---- whole check --------------------------------------------------------------------------------
    async def run(self, chat_id: str, spec: ProductSpec, pincode: str | None, cards: list[Card],
                  budget: int | None = None, emit: Emit = _noop, run_id: str | None = None) -> PriceCheckRun:
        t0 = time.monotonic()
        run = PriceCheckRun(run_id=run_id or uuid.uuid4().hex, chat_id=chat_id, spec=spec, pincode=pincode,
                            cards=cards, budget=budget, started_at=now_ist())
        self.store.save_run(run)
        await emit({"type": "start", "run_id": run.run_id, "retailers": ORDER})

        cache_keys = {k: f"res:{k}:{spec.key()}" for k in ORDER}
        results: dict[str, RetailerResult] = {}
        for k in ORDER:
            hit = self.store.cache_get(cache_keys[k])
            if hit:
                rr = RetailerResult.model_validate(hit)
                rr.cached = True
                rr.evidence.sources.append("cache")
                if rr.delivery_for_pincode:   # someone else's pincode: never reuse it
                    rr.delivery_estimate, rr.delivery_for_pincode = None, None
                results[k] = rr
                await emit({"type": "result", "retailer": k, "status": rr.status, "cached": True})
        todo = [k for k in ORDER if k not in results]

        if todo:
            await self.stage_prices(spec, todo, results, cache_keys, emit, t0)
        self._finish(run, results, cards)
        run.state = "running"
        self.store.save_run(run)
        await emit({"type": "preliminary", "run_id": run.run_id})

        if self.use_agent:
            await self.stage_extras(run, results, cards, pincode, cache_keys, emit, t0)
        self._finish(run, results, cards)
        await emit({"type": "verifying"})
        await self.verify(run)
        run.finished_at = now_ist()
        run.state = "done"
        self.store.save_run(run)
        log.info("run %s done in %.1fs", run.run_id, time.monotonic() - t0)
        await emit({"type": "done", "run_id": run.run_id})
        return run

    async def stage_prices(self, spec, todo, results, cache_keys, emit, t0) -> None:
        for k in todo:
            await emit({"type": "retailer", "retailer": k, "stage": "TinySearch: finding the product page"})
        cands_list = await asyncio.gather(*(self.discover(RETAILERS[k], spec) for k in todo), return_exceptions=True)
        cands = dict(zip(todo, cands_list))
        urls = [u for k in todo if not isinstance(cands[k], Exception) for u, _, _ in cands[k][:2]]
        fetched: dict = {}

        async def do_fetch() -> None:
            if not urls:
                return
            try:
                f = await self.tf.fetch(urls[:10])
                for page in f.get("results", []):
                    fetched[page.get("url")] = page
                for err in f.get("errors", []):
                    fetched[f"!{err.get('url')}"] = err.get("error")
            except TinyFishError as e:
                log.warning("fetch failed: %s", e)

        tasks = {}
        if self.use_agent:   # every retailer gets its own browser at the same time
            for k in todo:
                tasks[k] = asyncio.create_task(self.price_agent(RETAILERS[k], spec, cands[k], emit,
                                                                t0 + self.agent_deadline + 15))
                await asyncio.sleep(0)
        await do_fetch()
        picks = {k: self.pick(RETAILERS[k], spec, fetched, cands[k]) for k in todo}
        if tasks:
            left = t0 + self.soft_wait - time.monotonic()
            if left > 0:
                await asyncio.wait(list(tasks.values()), timeout=left)
            for k, t in tasks.items():
                p = picks[k]
                settled = p.info and (p.info.get("listed_price") or p.info.get("availability") == "out_of_stock")
                if not t.done() and settled and p.score >= MIN_CONFIDENCE:
                    t.cancel()   # the page text already has the price: don't keep the person waiting
            slow = [t for t in tasks.values() if not t.done()]
            if slow:
                await asyncio.wait(slow)   # each agent stops at its own deadline
        for k in todo:
            r = RETAILERS[k]
            out, start, mode, dropped = None, None, None, False
            if k in tasks:
                t = tasks[k]
                if t.cancelled():
                    dropped = True
                elif t.exception() is not None:   # never lose a retailer silently
                    log.error("price agent for %s crashed", k, exc_info=t.exception())
                else:
                    out, start, mode = t.result()
            p = picks[k]
            res = out.result if out and out.status == "COMPLETED" and isinstance(out.result, dict) else {}
            if mode == "price" and str(res.get("status") or "").lower() in ("ok", "out_of_stock", "not_found"):
                p.url = start        # the agent judged the page it was given
                page = fetched.get(start)
                p.info = parse_fetch_page(page, r) if page else None
            try:
                rr = self.build(r, spec, p, out, final=True)
                if dropped:
                    rr.evidence.raw_snippets.append("agent stopped: the page text already had the price")
            except Exception as e:
                log.exception("retailer %s crashed", k)
                rr = RetailerResult(retailer=k, retailer_label=r.label, status="failed", retrieved_at=now_ist(),
                                    reason=f"Internal error while reading the page ({type(e).__name__}).")
            results[k] = rr
            if rr.status in ("ok", "out_of_stock", "not_found", "low_confidence"):
                self.store.cache_put(cache_keys[k], rr.model_dump(), CACHE_TTL)
            await emit({"type": "result", "retailer": k, "status": rr.status, "phase": "price"})

    async def stage_extras(self, run, results, cards, pincode, cache_keys, emit, t0) -> None:
        """Bank offers (only with saved cards) on the cheapest stores, and the delivery date on the winner."""
        not_after = time.monotonic() + self.offers_deadline + 15
        jobs = []
        if cards:
            priced = sorted((r for r in results.values() if r.status in ("ok", "low_confidence") and r.listed_price
                             and r.product_url and not r.offers_read), key=lambda r: r.listed_price)
            for rr in priced[:2]:   # the two cheapest: an offer rarely beats a bigger gap
                jobs.append(self.offers_for(run.spec, rr, cache_keys[rr.retailer], emit, not_after))
        if pincode:
            jobs.append(self.delivery_for_winner(run, results, cards, pincode, emit, not_after))
        if jobs:
            await asyncio.gather(*jobs, return_exceptions=True)

    async def offers_for(self, spec, rr: RetailerResult, cache_key: str, emit, not_after) -> None:
        r = RETAILERS[rr.retailer]
        out = await self._agent(r, rr.product_url, agent_goal(r, spec.label(), None, mode="offers"), emit,
                                min(self.offers_deadline, not_after - time.monotonic()))
        res = out.result if out.status == "COMPLETED" and isinstance(out.result, dict) else {}
        rr.evidence.raw_snippets.append(f"offers run {out.status.lower()} in {out.seconds}s, {out.steps} steps")
        if out.run_id:
            rr.evidence.sources.append("agent")
        if str(res.get("status") or "").lower() != "ok":
            rr.reason = "Bank offers could not be read this time." if not res else rr.reason
            return
        rr.offers = []
        for o in (res.get("offers") or [])[:25]:
            text = f"{o.get('title', '')}: {o.get('conditions_text', '')}".strip(": ")
            if text:
                rr.offers.append(parse_offer(text))
        rr.offers_read = True
        again = parse_inr(res.get("selling_price_text"))
        if again and again != rr.listed_price:
            rr.evidence.raw_snippets.append(f"The offers run saw {inr(again)} (price run saw {inr(rr.listed_price)}).")
        self.store.cache_put(cache_key, rr.model_dump(), CACHE_TTL)
        await emit({"type": "result", "retailer": rr.retailer, "status": rr.status, "phase": "offers"})

    async def delivery_for_winner(self, run, results, cards, pincode, emit, not_after) -> None:
        """One short TinyFish run: delivery date for the user's pincode, only on the cheapest store."""
        k = run.recommendation.lowest_effective
        if not k or results[k].delivery_for_pincode or not results[k].product_url:
            return
        r = RETAILERS[k]
        o = await self._agent(r, results[k].product_url, agent_goal(r, run.spec.label(), pincode, mode="delivery"),
                              emit, min(60, not_after - time.monotonic()))
        res = o.result if o.status == "COMPLETED" and isinstance(o.result, dict) else {}
        d = str(res.get("delivery_text") or "").strip()
        rr = results[k]
        rr.evidence.raw_snippets.append(f"delivery run {o.status.lower()} in {o.seconds}s")
        if d and res.get("pincode_applied") and _DATEISH.search(d):
            rr.delivery_estimate, rr.delivery_for_pincode = d[:80], True
        await emit({"type": "result", "retailer": k, "status": rr.status, "phase": "delivery"})

    @staticmethod
    def _finish(run: PriceCheckRun, results: dict[str, RetailerResult], cards: list[Card]) -> None:
        run.results = [results[k] for k in ORDER if k in results]
        flag_outliers(run.results)
        for rr in run.results:   # cards differ per user, so offers are applied after the shared cache
            if rr.status in ("ok", "low_confidence") and rr.listed_price:
                rr.effective_price, rr.basis, rr.effective_label = apply_offers(rr.offers, rr.listed_price, cards)
                if not rr.offers_read:
                    rr.basis = f"{inr(rr.listed_price)} listed; bank offers not read"
        run.recommendation = rank(run)

    async def verify(self, run: PriceCheckRun) -> None:
        """Re-read the winning page with Fetch; if the price moved, show both values. Never overwrite silently."""
        rec = run.recommendation
        if not rec.lowest_effective:
            return
        win = next(r for r in run.results if r.retailer == rec.lowest_effective)
        r = RETAILERS[win.retailer]
        if not r.fetch_has_price or not win.product_url:
            rec.verify_note = f"{r.label} shows its price only after the page script runs, so it was read once (by the agent)."
            return
        try:
            f = await asyncio.wait_for(self.tf.fetch([win.product_url]), timeout=40)
        except (asyncio.TimeoutError, TinyFishError) as e:
            rec.verify_note = f"Second check of {r.label} failed ({type(e).__name__})."
            return
        pages = f.get("results") or []
        again = parse_fetch_page(pages[0], r).get("listed_price") if pages else None
        at = now_ist()
        if again is None:
            rec.verify_note = f"Second check of {r.label} could not read a price."
        elif again == win.listed_price:
            rec.verify_note = f"Re-checked {r.label} at {at[11:16]} IST: still {inr(again)}."
        else:
            rec.verify_note = (f"Price moved on {r.label}: {inr(win.listed_price)} at {win.retrieved_at[11:16]} IST, "
                               f"{inr(again)} at {at[11:16]} IST. Confirm on the page before buying.")


def flag_outliers(results: list[RetailerResult]) -> None:
    """A price far below the MRP or the other stores is almost always a misread (an offer or accessory
    figure). Mark it doubtful with the reason, so it is shown but never recommended."""
    priced = [r for r in results if r.status == "ok" and r.listed_price]
    for r in priced:
        others = sorted(o.listed_price for o in priced if o is not r)
        why = None
        if r.mrp and r.listed_price < 0.5 * r.mrp:
            why = f"{inr(r.listed_price)} is less than half the MRP of {inr(r.mrp)}"
        elif others:
            med = others[len(others) // 2]
            if r.listed_price < 0.45 * med:
                why = f"{inr(r.listed_price)} is far below the {inr(med)} seen on other stores"
        if why:
            r.status = "low_confidence"
            r.reason = f"Price looks misread ({why}). Check it on the page."


def rank(run: PriceCheckRun) -> Recommendation:
    old = run.recommendation
    rec = Recommendation(verify_note=old.verify_note if old else None)
    good = [r for r in run.results if r.status == "ok" and r.match_confidence >= MIN_CONFIDENCE and r.listed_price]
    if not good:
        return rec
    by_eff = min(good, key=lambda r: (r.effective_price or r.listed_price, r.listed_price))
    by_list = min(good, key=lambda r: r.listed_price)
    rec.lowest_effective, rec.lowest_listed = by_eff.retailer, by_list.retailer
    w = by_eff
    if w.is_retailer_own_seller is False:
        rec.tradeoffs.append(f"{w.retailer_label} listing is sold by a third-party seller ({w.seller}).")
    if w.delivery_estimate and days_away(w.delivery_estimate) > 5:
        rec.tradeoffs.append(f"Delivery from {w.retailer_label} is more than 5 days away ({w.delivery_estimate}).")
    if w.price_range:
        rec.tradeoffs.append(f"{w.retailer_label} shows a price range ({inr(w.price_range[0])}–{inr(w.price_range[1])}).")
    if w.effective_label:
        rec.tradeoffs.append(f"The {w.retailer_label} price applies only {w.effective_label}.")
    if run.budget:
        rec.over_budget = [r.retailer for r in good if (r.effective_price or r.listed_price) > run.budget]
    for c in run.cards:   # card optimiser: best price per saved card
        best = None
        for r in good:
            eff, _b, _l = apply_offers([o.model_copy() for o in r.offers], r.listed_price, [c])
            if eff is not None and (best is None or eff < best[0]):
                best = (eff, r)
        if best and best[0] < best[1].listed_price:
            rec.card_tips.append(f"{c.bank} {c.type}: {best[1].retailer_label} {inr(best[0])} "
                                 f"(save {inr(best[1].listed_price - best[0])})")
    return rec


def days_away(text: str) -> int:
    """Rough days until a delivery text like 'Thursday, 17 Dec' or 'in 6 days'. 0 if unknown."""
    from datetime import datetime
    m = re.search(r"in\s+(\d+)\s+days?", text, re.I)
    if m:
        return int(m.group(1))
    m = re.search(r"(\d{1,2})(?:st|nd|rd|th)?\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)", text, re.I)
    if not m:
        return 0
    now = datetime.now(IST)
    try:
        d = datetime.strptime(f"{m.group(1)} {m.group(2).title()} {now.year}", "%d %b %Y").replace(tzinfo=IST)
    except ValueError:
        return 0
    if d < now.replace(hour=0, minute=0, second=0, microsecond=0):
        d = d.replace(year=now.year + 1)
    return (d - now).days + 1
