"""Per-retailer knowledge: domains, product-URL patterns (verified live in M0), page-text parsers and agent goals."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit, urlunsplit

from .normalise import clean_seller, parse_inr, parse_price_range


@dataclass(frozen=True)
class Retailer:
    key: str
    label: str
    domain: str
    home: str
    product_url: re.Pattern
    own_seller: re.Pattern | None          # seller names that mean "sold by the retailer itself"
    sells_itself: bool                     # retailer is always the seller (Croma, Reliance Digital)
    price_skip: re.Pattern                 # lines near the title whose ₹ is NOT the selling price
    fetch_has_price: bool                  # TinyFetch returns the price (False: rendered by JS)
    agent_notes: str = ""
    keep_query: tuple[str, ...] = field(default_factory=tuple)
    search_url: str = ""                   # the site's own search results page, {q} = url-encoded query

    def search_page(self, query: str) -> str:
        from urllib.parse import quote
        return self.search_url.format(q=quote(query)) if self.search_url else self.home


_SKIP_COMMON = r"emi|per month|/m\b|x \d+m|cashback|exchange|protect promise|buy at|pay ₹|coupon|save extra|bank offer|" \
               r"list price|m\.r\.p|mrp|typical price|was:|fee|off on|lowest price for you|with bank"

RETAILERS: dict[str, Retailer] = {
    "amazon": Retailer(
        key="amazon", label="Amazon.in", domain="amazon.in", home="https://www.amazon.in/",
        product_url=re.compile(r"amazon\.in/(?:[^/?#]+/)?(?:dp|gp/product)/([A-Z0-9]{10})", re.I),
        own_seller=re.compile(r"amazon", re.I), sells_itself=False,
        price_skip=re.compile(_SKIP_COMMON, re.I), fetch_has_price=True,
        search_url="https://www.amazon.in/s?k={q}",
        agent_notes="On Amazon the bank offers are in the 'Offers' carousel under the price; click the 'Bank Offer' card "
                    "to open its side panel with every offer.",
    ),
    "flipkart": Retailer(
        key="flipkart", label="Flipkart", domain="flipkart.com", home="https://www.flipkart.com/",
        product_url=re.compile(r"flipkart\.com/[^/?#]+/p/(itm[a-z0-9]+)", re.I),
        own_seller=re.compile(r"flipkart", re.I), sells_itself=False,
        price_skip=re.compile(_SKIP_COMMON, re.I), fetch_has_price=True,
        agent_notes="On Flipkart open 'Bank offers' / 'View all offers' to see each offer with its T&C text.",
        keep_query=("pid",), search_url="https://www.flipkart.com/search?q={q}",
    ),
    "croma": Retailer(
        key="croma", label="Croma", domain="croma.com", home="https://www.croma.com/",
        product_url=re.compile(r"croma\.com/[^/?#]+/p/(\d+)", re.I),
        own_seller=None, sells_itself=True,
        price_skip=re.compile(_SKIP_COMMON, re.I), fetch_has_price=False,
        search_url="https://www.croma.com/searchB?q={q}%3Arelevance&text={q}",
        agent_notes="On Croma the price loads after the page script runs; wait for it. Bank offers are under "
                    "'Bank Offers' / 'View All Offers'.",
    ),
    "reliance": Retailer(
        key="reliance", label="Reliance Digital", domain="reliancedigital.in", home="https://www.reliancedigital.in/",
        product_url=re.compile(r"reliancedigital\.in/product/[^/?#]+-(\d+)", re.I),
        own_seller=None, sells_itself=True,
        price_skip=re.compile(_SKIP_COMMON, re.I), fetch_has_price=True,
        search_url="https://www.reliancedigital.in/products?q={q}",
        agent_notes="On Reliance Digital bank offers are listed under 'Offers' / 'View all offers'.",
    ),
}
ORDER = ["amazon", "flipkart", "croma", "reliance"]


def canonical_url(url: str, r: Retailer) -> str:
    """https, www, no tracking query (keeps a few needed params), no fragment."""
    p = urlsplit(url)
    host = p.netloc.lower()
    if not host.startswith("www."):
        host = "www." + host
    q = "&".join(kv for kv in p.query.split("&") if kv.split("=")[0] in r.keep_query) if p.query else ""
    path = p.path
    if r.key == "amazon":
        m = r.product_url.search(url)
        if m:
            path = f"/dp/{m.group(1).upper()}"
    return urlunsplit(("https", host, path, q, ""))


def product_id(url: str, r: Retailer) -> str | None:
    m = r.product_url.search(url or "")
    return m.group(1) if m else None


# ---- TinyFetch markdown parsing -----------------------------------------------------------------

_HEADING = re.compile(r"^#\s+(.+)$", re.M)
_PRICE_LINE = re.compile(r"(?:₹|rs\.?\s?)\s?([0-9][0-9,]*(?:\.[0-9]{1,2})?)", re.I)
_MRP = re.compile(r"(?:m\.?r\.?p\.?|list price|bundle list price)\s*:?\s*(?:₹|rs\.?)\s?([0-9][0-9,]*(?:\.[0-9]{1,2})?)", re.I)
# Lines that carry a rupee figure but are offers, EMI or exchange values, never the selling price.
_OFFERISH = re.compile(r"\b(?:up\s?to|discount|emi|cashback|savings?|exchange|coupon|bank offer|off on|extra|"
                       r"protect|applecare|warranty|add to your order|per month|/month|instant)\b", re.I)
_OOS = re.compile(r"currently unavailable|out of stock|sold out|notify me|coming soon|temporarily unavailable", re.I)
_IN_STOCK = re.compile(r"\bin stock\b|add to cart|buy now", re.I)


_GENERIC = re.compile(r"add to your order|about this item|technical details|replacement|customer reviews|"
                      r"additional information|compare|what is in the box", re.I)


def _pick_heading(text: str, page_title: str):
    """The product's own '# ' heading: best word overlap with the page title, skipping pop-up headings."""
    want = set(re.findall(r"[a-z0-9]+", page_title.lower()))
    best, best_n = None, -1
    for m in _HEADING.finditer(text):
        h = m.group(1)
        if _GENERIC.search(h):
            continue
        n = len(want & set(re.findall(r"[a-z0-9]+", h.lower())))
        if n > best_n:
            best, best_n = m, n
    return best


def parse_fetch_page(page: dict, r: Retailer) -> dict:
    """Pull what the free Fetch text reliably shows. Missing fields stay None (the agent fills them)."""
    text = page.get("text") or ""
    out: dict = {"title": None, "listed_price": None, "mrp": None, "price_range": None, "seller": None,
                 "availability": None, "delivery": None, "delivery_default_location": None, "offer_snippets": []}
    m = _pick_heading(text, page.get("title") or "")
    title = m.group(1).strip() if m else (page.get("title") or "").split(" : Amazon.in")[0].strip() or None
    out["title"] = re.sub(r"^(?:buy\s+)", "", title or "", flags=re.I).replace(" Online - Croma", "").strip() or None
    start = m.end() if m else 0
    window = text[start:start + 2500]

    if r.fetch_has_price:
        for line in window.splitlines():
            if not _PRICE_LINE.search(line):
                continue
            if r.price_skip.search(line) or _OFFERISH.search(line):
                continue
            rng = parse_price_range(line)
            if rng:
                out["price_range"] = list(rng)
                out["listed_price"] = rng[0]
            else:
                out["listed_price"] = parse_inr(line)
            break
    mm = _MRP.search(window)
    if mm:
        out["mrp"] = parse_inr(mm.group(1))
    if out["mrp"] and out["listed_price"] and out["mrp"] < out["listed_price"]:
        out["mrp"] = None

    sm = re.search(r"\b(?:sold by|seller)\b[ \t]*(?::|\||\n)[ \t|]*\n*[ \t]*([A-Za-z0-9][^\n|]{1,60})", text, re.I)
    if sm:
        out["seller"] = clean_seller(sm.group(1))
    if _OOS.search(window[:1500]):
        out["availability"] = "out_of_stock"
    elif _IN_STOCK.search(text):
        out["availability"] = "in_stock"
    dm = re.search(r"delivery by\s*\n*\s*([^\n]{3,40})", text, re.I)
    if dm:
        out["delivery"] = dm.group(1).strip()
        out["delivery_default_location"] = bool(re.search(r"location not set|select delivery location", text, re.I))
    for om in re.finditer(r"(?i)(bank offer|instant discount|cashback|no cost emi)[^\n]{0,200}", window):
        out["offer_snippets"].append(om.group(0)[:220])
    return out


# ---- TinyAgent goals --------------------------------------------------------------------------------

AGENT_SCHEMA = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": ["ok", "blocked", "not_found", "out_of_stock"]},
        "product_url": {"type": "string", "nullable": True},
        "title": {"type": "string", "nullable": True},
        "variant": {"type": "string", "nullable": True},
        "selling_price_text": {"type": "string", "nullable": True},
        "mrp_text": {"type": "string", "nullable": True},
        "seller": {"type": "string", "nullable": True},
        "in_stock": {"type": "boolean", "nullable": True},
        "delivery_text": {"type": "string", "nullable": True},
        "pincode_applied": {"type": "boolean", "nullable": True},
        "offers": {
            "type": "array",
            "maxItems": 25,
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

_RULES = (
    "Rules: do not log in, do not add to cart, do not buy, do not change the variant, do not open other pages. "
    "If a CAPTCHA or puzzle appears, stop at once and return status 'blocked' — never try to solve it. "
    "Copy prices and offer text exactly as shown; never estimate or calculate."
)

_READ = ("Read the product title, the selected variant (RAM, storage, colour, size), the selling price exactly as shown "
         "(wait for it to load), the MRP (struck-through price), the seller name, and whether it can be bought now. "
         "If it is sold out or unavailable, return status 'out_of_stock'.")


def agent_goal(r: Retailer, spec_label: str, pincode: str | None, *, mode: str) -> str:
    """mode: 'price' (on the product page: price only, fast), 'search' (find the page, then price),
    'offers' (on the product page: the bank offers list), 'delivery' (pincode only)."""
    if mode == "delivery":
        return (f"Type pincode {pincode} into this page's delivery/pincode box once and apply it, then copy the "
                "delivery date shown into delivery_text and set pincode_applied true. If there is no pincode box or it "
                "does not work the first time, return with delivery_text empty. Set status 'ok' and offers []. "
                + _RULES)
    if mode == "offers":
        return ("1. Copy the product title and the selling price shown at the top of the page. "
                "2. Open the bank offers list with one click ('Bank Offer', 'View all offers', 'more offers') and copy "
                "every bank/card offer: its title and its full conditions text word for word (card type, discount, "
                "maximum discount, minimum order value). Skip EMI-plan rows. Do not open separate T&C pages. "
                "If the list does not open, copy the offers visible on the page. Finish within 5 actions. "
                f"{r.agent_notes} {_RULES}")
    if mode == "search":
        return (f"1. This should be {r.label}'s search results for \"{spec_label}\"; if it is not, use the site's "
                "search box. Open the product page that exactly matches that model and variant (not an accessory, "
                "not renewed/refurbished, not a different model). If no exact match exists, return status "
                f"'not_found'. Put the product page URL in product_url. 2. {_READ} "
                "Do not open bank offers. Set offers []. Return as soon as you have the price. " + _RULES)
    return (f"Close any popup. {_READ} Do not click anything else and do not open bank offers; set offers []. "
            "Return as soon as you have the price (2 or 3 actions). " + _RULES)
