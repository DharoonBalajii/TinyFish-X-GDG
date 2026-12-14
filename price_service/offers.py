"""Read bank offers from their exact wording, and compute the effective price (one offer, never stacked).

Rules (build prompt §6):
  eligible   = instant discount, listed >= min order, and (if cards declared) bank + card type match
  discount   = amount, or min(percent × listed, cap)
  effective  = listed − max(discount)          only ONE offer
  cashback / EMI / no-cost EMI: shown, never subtracted. Exchange and coupons: excluded.
  any condition we cannot read → the offer is not applied ("conditions unclear").
"""

from __future__ import annotations

import re

from .models import Card, Offer
from .normalise import inr

# Co-branded cards first: "Flipkart Axis Bank credit card" is not every Axis card.
BANKS: list[tuple[str, str]] = [
    ("Flipkart Axis", r"flipkart\s*axis"),
    ("Amazon Pay ICICI", r"amazon\s*pay\s*icici"),
    ("Swiggy HDFC", r"swiggy\s*hdfc"),
    ("Tata Neu HDFC", r"tata\s*neu\s*(?:plus\s*|infinity\s*)?hdfc"),
    ("Airtel Axis", r"airtel\s*axis"),
    ("HDFC", r"hdfc"),
    ("ICICI", r"icici"),
    ("SBI", r"\bsbi\b|state bank of india"),
    ("Axis", r"\baxis\b"),
    ("Kotak", r"kotak"),
    ("IDFC FIRST", r"idfc"),
    ("Yes Bank", r"\byes\s*bank\b"),
    ("IndusInd", r"indusind"),
    ("Bank of Baroda", r"bank of baroda|\bbob\b|\bbobcard\b"),
    ("AU Bank", r"\bau\s*(?:small finance\s*)?bank\b"),
    ("RBL", r"\brbl\b"),
    ("HSBC", r"\bhsbc\b"),
    ("Standard Chartered", r"standard\s*chartered"),
    ("Federal Bank", r"federal\s*bank"),
    ("PNB", r"punjab national bank|\bpnb\b"),
    ("Canara", r"canara"),
    ("Union Bank", r"union\s*bank"),
    ("Bank of India", r"\bbank of india\b"),
    ("Indian Bank", r"\bindian bank\b"),
    ("IDBI", r"\bidbi\b"),
    ("Citi", r"\bciti(?:bank)?\b"),
    ("American Express", r"american\s*express|\bamex\b"),
    ("OneCard", r"onecard|one\s*card"),
    ("DBS", r"\bdbs\b"),
    ("Paytm", r"\bpaytm\b"),
    ("Amazon Pay", r"amazon\s*pay(?!\s*icici)"),
    ("BHIM", r"\bbhim\b"),
    ("CRED", r"\bcred\b"),
]
CO_BRAND = {"Flipkart Axis", "Amazon Pay ICICI", "Swiggy HDFC", "Tata Neu HDFC", "Airtel Axis"}
_CO_BRAND_PARENT = {"Flipkart Axis": "Axis", "Amazon Pay ICICI": "ICICI", "Swiggy HDFC": "HDFC",
                    "Tata Neu HDFC": "HDFC", "Airtel Axis": "Axis"}

_AMT = r"(?:₹|rs\.?|inr)\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)"
RE_PERCENT = re.compile(r"(\d{1,2}(?:\.\d+)?)\s*%")
RE_CAP = re.compile(r"(?:up\s*to|upto|max(?:imum)?(?:\s+(?:discount|cashback|benefit))?(?:\s+of)?|capped\s+at)\s*" + _AMT, re.I)
RE_FLAT = re.compile(r"(?:flat\s*)?" + _AMT + r"\s*(?:/-)?\s*(?:instant\s+)?(?:discount|off|cashback|savings?)", re.I)
RE_FLAT2 = re.compile(r"(?:instant\s+discount|discount|cashback)\s+of\s+" + _AMT, re.I)
RE_MIN = re.compile(
    r"(?:(?:min(?:imum|i)?\.?\s*)?(?:order|purchase|transaction|txn|cart)\s+(?:value|amount)\s*(?:of|:)?\s*"
    r"|min(?:imum|i)?\.?\s*(?:order|purchase|transaction|txn|cart|booking|spend)?\s*(?:value|amount|of)?\s*(?:of)?\s*:?\s*"
    r"|on\s+(?:a\s+)?(?:minimum\s+)?(?:orders?|purchases?|transactions?|txns?|spends?)\s*(?:value\s+)?(?:of|above|worth|over)\s*"
    r"|(?:orders?|purchases?|transactions?)\s+(?:value\s+)?(?:of|above|worth|over)\s*"
    r"|above\s*)" + _AMT,
    re.I,
)
RE_VALID = re.compile(r"(?:valid|offer\s+valid|offer\s+period)\s*(?:till|until|up\s*to|from|on|:)\s*[^.;\n]{3,60}", re.I)
RE_URL = re.compile(r"https?://\S+")


_EXCLUDING = re.compile(r"\((?:excluding|except|not valid on)[^)]*\)|\b(?:excluding|except)\b[^.;,]*", re.I)


def detect_banks(text: str) -> list[str]:
    found: list[str] = []
    low = _EXCLUDING.sub(" ", text.lower())
    taken = low
    for name, pat in BANKS:
        if re.search(pat, taken, re.I):
            found.append(name)
            if name in CO_BRAND:   # don't also count "Axis" inside "Flipkart Axis"
                taken = re.sub(pat, " ", taken, flags=re.I)
    return found


def detect_instrument(text: str) -> str:
    low = text.lower()
    credit = bool(re.search(r"credit\s*cards?|\bcc\b", low))
    debit = bool(re.search(r"debit\s*cards?|\bdc\b", low))
    emi_only = bool(re.search(r"(?:credit|debit)\s*card\s*emi|on\s+emi\s+(?:transactions?|txns?)|emi\s+transactions?", low)) \
        and not re.search(r"non[-\s]?emi|full\s+swipe|and\s+non", low)
    if emi_only:
        return "emi"
    if credit and debit:
        return "credit/debit"
    if credit:
        return "credit"
    if debit:
        return "debit"
    if re.search(r"\bupi\b", low):
        return "upi"
    return "any"


def detect_benefit(text: str) -> str:
    low = text.lower()
    if re.search(r"\bexchange\b", low):
        return "exchange"
    if re.search(r"no[-\s]?cost\s*emi", low):
        return "no_cost_emi"
    if re.search(r"emi\s+interest|interest\s+sav", low):
        return "emi_interest"
    if re.search(r"\bcoupon\b|promo\s*code", low):
        return "coupon"
    if re.search(r"cash\s*back", low):
        return "cashback"
    if re.search(r"instant\s+discount|\bdiscount\b|\boff\b|flat\s+(?:₹|rs)", low):
        return "instant"
    return "other"


def parse_offer(raw_text: str, terms_url: str | None = None) -> Offer:
    text = re.sub(r"\s+", " ", raw_text or "").strip()
    banks = detect_banks(text)
    benefit = detect_benefit(text)
    instrument = detect_instrument(text)
    unclear: list[str] = []

    percent = None
    m = RE_PERCENT.search(text)
    if m:
        percent = float(m.group(1))
    cap = None
    m = RE_CAP.search(text)
    if m:
        cap = int(round(float(m.group(1).replace(",", ""))))
    amount = None
    if percent is None:
        m = RE_FLAT.search(text) or RE_FLAT2.search(text)
        if m:
            amount = int(round(float(m.group(1).replace(",", ""))))
        if amount is not None and cap is not None and amount == cap and re.search(r"up\s*to|upto", text, re.I):
            # "Up to ₹4,000 off": only the maximum is known, not what this order gets.
            unclear.append("only an 'up to' amount is shown")
            amount = None
    min_order = None
    m = RE_MIN.search(text)
    if m:
        min_order = int(round(float(m.group(1).replace(",", ""))))
        if amount is not None and min_order == amount:
            min_order = None
    validity = None
    m = RE_VALID.search(text)
    if m:
        validity = m.group(0).strip()
    url = terms_url or (RE_URL.search(text).group(0) if RE_URL.search(text) else None)

    if benefit == "instant":
        if not banks:
            unclear.append("bank not named")
        if percent is None and amount is None and "only an 'up to' amount is shown" not in unclear:
            unclear.append("discount amount not shown")
        if percent is not None and cap is None:
            unclear.append("percentage with no maximum stated")
        if re.search(r"\bselect(?:ed)?\s+(?:credit|debit)?\s*cards?\b", text, re.I) and len(banks) != 1:
            unclear.append("only 'select cards' (which ones is not stated)")

    return Offer(
        provider=banks[0] if banks else None, providers=banks, instrument=instrument, benefit_type=benefit,
        amount=amount, percent=percent, cap=cap, min_order_value=min_order, validity=validity, terms_url=url,
        raw_text=text[:1200], unclear=unclear,
    )


def _card_matches(offer: Offer, card: Card) -> bool:
    want = card.bank.strip().lower()
    hit = False
    for p in offer.providers:
        if p.lower() == want or (p in CO_BRAND and p.lower() == want):
            hit = True
        elif p not in CO_BRAND and want.startswith(p.lower()):
            hit = True
    if not hit:
        return False
    return offer.instrument in ("any", card.type, "credit/debit")


def offer_discount(offer: Offer, listed: int) -> int | None:
    if offer.amount is not None:
        return min(offer.amount, listed)
    if offer.percent is not None and offer.cap is not None:
        return min(int(offer.percent * listed / 100), offer.cap)
    return None


def apply_offers(offers: list[Offer], listed: int | None, cards: list[Card]) -> tuple[int | None, str | None, str | None]:
    """Mark eligible offers; return (effective_price, basis, label_if_no_cards)."""
    if not listed:
        return None, None, None
    best: tuple[int, Offer, Card | None] | None = None
    for o in offers:
        o.eligible = False
        o.discount = None
        if o.benefit_type != "instant":
            o.note = {"cashback": "Cashback: shown only, not subtracted",
                      "no_cost_emi": "No-cost EMI: shown only, not subtracted",
                      "emi_interest": "EMI interest saving: shown only, not subtracted",
                      "exchange": "Exchange offer: excluded",
                      "coupon": "Coupon: excluded"}.get(o.benefit_type, "Not a bank discount: not subtracted")
            continue
        if o.unclear:
            o.note = "Conditions unclear: " + "; ".join(o.unclear)
            continue
        if o.instrument in ("emi", "upi"):
            o.note = "Only on EMI or UPI payments: not used for the full-payment price"
            continue
        if o.min_order_value is not None and listed < o.min_order_value:
            o.note = f"Needs a minimum order of {inr(o.min_order_value)}"
            continue
        card = None
        if cards:
            card = next((c for c in cards if _card_matches(o, c)), None)
            if card is None:
                o.note = "Not for your saved cards"
                continue
        d = offer_discount(o, listed)
        if not d:
            o.note = "Discount could not be worked out"
            continue
        o.eligible = True
        o.discount = d
        if best is None or d > best[0]:
            best = (d, o, card)
    if best is None:
        return listed, f"{inr(listed)} listed, no bank offer applies", None
    d, o, card = best
    how = []
    if o.percent is not None:
        how.append(f"{o.percent:g}% capped at {inr(o.cap)}")
    if o.min_order_value:
        how.append(f"min order {inr(o.min_order_value)}")
    inst = card.type if card else (o.instrument if o.instrument != "any" else "card")
    bank = card.bank if card else o.provider
    basis = (f"{inr(listed)} listed − {inr(d)} {bank} {inst} instant discount"
             + (f" ({', '.join(how)})" if how else "") + f" = {inr(listed - d)}")
    article = "an" if (o.provider or "x")[0].upper() in ("AEFHILMNORSX" if (o.provider or "").isupper() else "AEIOU") else "a"
    label = None if cards else f"if you have {article} {o.provider} {inst} card"
    return listed - d, basis, label
