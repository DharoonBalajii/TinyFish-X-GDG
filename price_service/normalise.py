"""Deterministic text → number helpers. No LLM ever computes a price."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))

# ₹1,29,999 · Rs. 129999.00 · ₹ 64,999 · INR 64999 · 64,999/-
_PRICE = re.compile(r"(?:₹|rs\.?|inr)\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)", re.I)
_NUM = re.compile(r"^[0-9][0-9,]*(?:\.[0-9]{1,2})?$")
_RANGE = re.compile(
    r"(?:₹|rs\.?|inr)\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)\s*(?:-|–|to)\s*(?:₹|rs\.?|inr)?\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)",
    re.I,
)


def now_ist() -> str:
    return datetime.now(IST).isoformat(timespec="seconds")


def _to_int(num: str) -> int | None:
    num = num.replace(",", "").strip()
    if not num:
        return None
    try:
        value = float(num)
    except ValueError:
        return None
    if value <= 0:
        return None
    return int(round(value))


def parse_inr(text: str | int | float | None) -> int | None:
    """First rupee amount in text, as whole rupees. Accepts bare numbers too."""
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return int(round(text)) if text > 0 else None
    s = str(text).strip()
    m = _PRICE.search(s)
    if m:
        return _to_int(m.group(1))
    bare = s.replace("/-", "").strip()
    if _NUM.match(bare):
        return _to_int(bare)
    return None


def parse_price_range(text: str | None) -> tuple[int, int] | None:
    """'₹64,999 - ₹69,999' → (64999, 69999). None when the text is a single price."""
    if not text:
        return None
    m = _RANGE.search(str(text))
    if not m:
        return None
    lo, hi = _to_int(m.group(1)), _to_int(m.group(2))
    if lo is None or hi is None or lo == hi:
        return None
    return (min(lo, hi), max(lo, hi))


def all_inr(text: str) -> list[int]:
    return [v for v in (_to_int(m.group(1)) for m in _PRICE.finditer(text or "")) if v]


def discount_pct(mrp: int | None, listed: int | None) -> float | None:
    if not mrp or not listed or mrp <= 0 or listed > mrp:
        return None
    return round((mrp - listed) / mrp * 100, 1)


def inr(value: int | None) -> str:
    """64999 → '₹64,999' with Indian digit grouping."""
    if value is None:
        return "—"
    s = str(int(value))
    if len(s) <= 3:
        return f"₹{s}"
    head, tail = s[:-3], s[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return "₹" + ",".join(groups + [tail])


def clean_seller(name: str | None) -> str | None:
    if not name:
        return None
    s = re.sub(r"\s+", " ", str(name)).strip(" :-|•")
    s = re.sub(r"^(?:sold by|seller|ships from)\s*:?\s*", "", s, flags=re.I)
    s = re.sub(r"\s*\(.*?\)\s*$", "", s)
    return s or None
