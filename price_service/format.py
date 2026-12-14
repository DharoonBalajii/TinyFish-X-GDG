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


def _line(r: RetailerResult) -> str:
    head = f"{ICON.get(r.status, '•')} *{r.retailer_label}*"
    if r.status in ("ok", "low_confidence") and r.listed_price:
        parts = [inr(r.listed_price)]
        if r.effective_price and r.effective_price < r.listed_price:
            parts.append(f"→ *{inr(r.effective_price)}* with card")
        bits = []
        if r.seller and not r.is_retailer_own_seller:
            bits.append(f"seller {r.seller[:22]}")
        if r.delivery_estimate:
            bits.append(f"delivery {r.delivery_estimate[:24]}" + ("" if r.delivery_for_pincode else "*"))
        if r.status == "low_confidence":
            bits.append("unsure match")
        if not r.offers_read:
            bits.append("offers not read")
        return f"{head}: {' '.join(parts)}" + (f" ({'; '.join(bits)})" if bits else "")
    if r.status == "out_of_stock":
        return f"{head}: out of stock"
    return f"{head}: {friendly_reason(r)}"


def whatsapp_summary(run: PriceCheckRun, results_url: str) -> str:
    if all_unreachable(run):
        return (f"*{run.spec.label()}*\n😕 I couldn't reach Amazon.in, Flipkart, Croma or Reliance Digital just now. "
                "Please try again in a few minutes.")
    rec = run.recommendation
    by = {r.retailer: r for r in run.results}
    lines = [f"*{run.spec.label()}*" + (f" · pincode {run.pincode}" if run.pincode else "")]
    lines += [_line(r) for r in run.results]
    if rec.lowest_effective:
        w = by[rec.lowest_effective]
        price = w.effective_price or w.listed_price
        lines.append("")
        lines.append(f"🏆 *Best: {w.retailer_label} at {inr(price)}*" + (f" ({w.effective_label})" if w.effective_label else ""))
        if w.basis and w.effective_price and w.effective_price < (w.listed_price or 0):
            lines.append(w.basis[:160])
        for t in rec.tradeoffs[:2]:
            lines.append(f"• {t[:120]}")
        if rec.lowest_listed and rec.lowest_listed != rec.lowest_effective:
            l = by[rec.lowest_listed]
            lines.append(f"Lowest listed: {l.retailer_label} {inr(l.listed_price)}")
        for tip in rec.card_tips[:2]:
            lines.append(f"💳 {tip}")
        if w.product_url:
            lines.append(f"Buy here → {w.product_url}")
    else:
        lines.append("")
        lines.append("None of the four stores showed a price for this exact product right now.")
    if any(r.delivery_estimate and not r.delivery_for_pincode for r in run.results):
        lines.append("*delivery for the site's default location, not your pincode")
    when = (run.finished_at or run.started_at)[11:16]
    lines.append(f"Checked {when} IST · full table & all links: {results_url}")
    text = "\n".join(lines)
    if len(text) > 1200:   # keep the essentials if it ever runs long
        keep = lines[: 1 + len(run.results)] + ["", lines[-1]]
        text = "\n".join(keep)[:1200]
    return text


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
