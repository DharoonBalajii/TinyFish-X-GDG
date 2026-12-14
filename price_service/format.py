"""WhatsApp text (≤ 1,200 characters) and CSV for a finished price check."""

from __future__ import annotations

import csv
import io

from .models import PriceCheckRun, RetailerResult
from .normalise import inr

ICON = {"pending": "⏳", "ok": "✅", "low_confidence": "⚠️", "out_of_stock": "🚫", "not_found": "❔", "blocked": "⛔", "failed": "❌"}
STATUS_WORD = {"pending": "still reading", "out_of_stock": "out of stock", "not_found": "not listed", "blocked": "bot check",
               "failed": "not reachable", "low_confidence": "unsure match"}


def friendly_reason(r: RetailerResult) -> str:
    """A plain sentence for people. The technical reason stays in the JSON/CSV export and the logs."""
    why = (r.reason or "").lower()
    if r.status == "failed":
        return "Couldn't load this store just now."
    if r.status == "blocked":
        return "The store's bot check stopped us. Open the store to see the price yourself."
    if r.status == "not_found":
        return "This store doesn't list this exact model."
    if r.status == "out_of_stock":
        return "Out of stock right now."
    if r.status == "pending":
        return "Still reading..."
    if r.status == "low_confidence":
        if "misread" in why:
            return "The price looked wrong, so it isn't counted. Check it on the store."
        if "bundle" in why:
            return "This listing may include extras. Check it on the store."
        return "This may be a different variant. Check it on the store."
    if r.status == "ok" and not r.offers_read:
        if "still reading" in why:
            return "Reading bank offers..."
        return "Bank offers couldn't be read this time."
    return ""


def all_unreachable(run: PriceCheckRun) -> bool:
    return bool(run.results) and all(r.status in ("failed", "blocked") and not r.listed_price for r in run.results)


SHORT = {"amazon": "Amazon", "flipkart": "Flipkart", "croma": "Croma", "reliance": "Reliance"}
WORD = {"out_of_stock": "out of stock", "not_found": "not listed", "blocked": "bot check", "failed": "couldn't open",
        "pending": "checking…"}


def _cell(r: RetailerResult) -> str:
    if r.status in ("ok", "low_confidence") and r.listed_price:
        return inr(r.listed_price) + (" (check)" if r.status == "low_confidence" else "")
    return WORD.get(r.status, "n/a")


def _order(r: RetailerResult) -> tuple:
    priced = r.status in ("ok", "low_confidence") and r.listed_price
    rank = {"ok": 0, "low_confidence": 1, "out_of_stock": 2, "not_found": 3, "blocked": 4, "failed": 5}
    return (0 if priced else 1, r.listed_price or 0, rank.get(r.status, 6))


def clock(iso: str | None) -> str:
    """'2026-12-14T13:38:05+05:30' -> '1:38 PM'."""
    try:
        h, m = int(iso[11:13]), iso[14:16]
    except (TypeError, ValueError):
        return ""
    return f"{(h % 12) or 12}:{m} {'AM' if h < 12 else 'PM'}"


def price_table(run: PriceCheckRun) -> str:
    """Aligned in WhatsApp's monospace block."""
    rows = [f"{SHORT.get(r.retailer, r.retailer_label):<9} {_cell(r)}" for r in sorted(run.results, key=_order)]
    return "```\n" + "\n".join(rows) + "\n```"


def whatsapp_summary(run: PriceCheckRun, results_url: str, next_step: str = "") -> str:
    label = run.spec.label()
    if all_unreachable(run):
        return f"*{label}*\n\n{price_table(run)}\n\nI couldn't reach the stores just now. Please try again in a few minutes."
    rec = run.recommendation
    by = {r.retailer: r for r in run.results}
    lines = [f"*{label}*", "", price_table(run), ""]
    if rec.lowest_effective:
        w = by[rec.lowest_effective]
        price = w.effective_price or w.listed_price
        lines.append(f"🏆 *Best: {w.retailer_label}, {inr(price)}*")
        if w.effective_label and w.effective_price and w.effective_price < (w.listed_price or 0):
            lines.append(f"💳 {w.effective_label}")
        if w.is_retailer_own_seller is False and w.seller:
            lines.append(f"Sold by {w.seller[:30]}, not {w.retailer_label}")
        if w.product_url:
            lines.append(w.product_url)
    else:
        lines.append("None of the stores has this exact product in stock right now.")
    lines.append("")
    if next_step:
        lines.append(next_step)
    lines.append(f"All prices and links: {results_url}")
    lines.append(f"Checked at {clock(run.finished_at or run.started_at)}")
    return "\n".join(lines)[:1500]


def followup(prev: PriceCheckRun, run: PriceCheckRun, *, had_cards: bool, pincode: str | None) -> str:
    """The short second message after offers/delivery were read. Empty when there is nothing new to say."""
    by = {r.retailer: r for r in run.results}
    rec, lines = run.recommendation, []
    if had_cards:
        if rec.card_tips:
            lines.append("💳 *Card offers*")
            lines += [t for t in rec.card_tips[:3]]
        elif any(r.offers_read for r in run.results):
            lines.append("💳 No bank offers for your cards on this one.")
        else:
            lines.append("💳 I couldn't read the card offers this time.")
    if rec.lowest_effective and rec.lowest_effective != prev.recommendation.lowest_effective:
        w = by[rec.lowest_effective]
        lines.append(f"🏆 With offers, the best is now *{w.retailer_label}, {inr(w.effective_price or w.listed_price)}*")
        if w.product_url:
            lines.append(w.product_url)
    if pincode and rec.lowest_effective:
        w = by[rec.lowest_effective]
        if w.delivery_for_pincode and w.delivery_estimate:
            lines.append(f"🚚 Delivery to {pincode}: {w.delivery_estimate[:40]} ({w.retailer_label})")
        else:
            lines.append(f"🚚 {w.retailer_label} didn't show a delivery date for {pincode}.")
    note = rec.verify_note or ""
    if note.startswith("Price moved"):
        lines.append("⚠️ " + note)
    return "\n".join(lines)


CSV_FIELDS = ["retailer", "status", "reason", "listed_title", "listed_price", "mrp", "discount_pct", "effective_price",
              "basis", "seller", "is_retailer_own_seller", "availability", "delivery_estimate", "delivery_for_pincode",
              "match_confidence", "offers_read", "product_url", "retrieved_at"]


def to_csv(run: PriceCheckRun) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=CSV_FIELDS + ["offers"])
    w.writeheader()
    for r in run.results:
        row = {k: getattr(r, k) for k in CSV_FIELDS}
        row["retailer"] = r.retailer_label
        row["offers"] = " || ".join(o.raw_text for o in r.offers)
        w.writerow(row)
    return buf.getvalue()
