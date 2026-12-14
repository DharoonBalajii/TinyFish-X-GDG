"""Live variant options for the step-by-step questions ("Which storage? 1. 128 GB 2. 256 GB ...").

The options are read from TinySearch result titles on the four stores right now (free), never from a list in
the code. If nothing usable comes back, the caller asks the question without options.
"""

from __future__ import annotations

import asyncio
import re
from collections import Counter

from .retailers import ORDER, RETAILERS

OPTIONS_TTL = 6 * 3600

QUALIFIERS = {"pro", "plus", "max", "ultra", "mini", "lite", "fe", "neo", "prime", "edge", "fold", "flip", "air", "e"}
ACCESSORY = re.compile(r"\b(case|cover|tempered|screen guard|protector|charger|cable|adapter|skin|strap|band|"
                       r"refurbished|renewed|pre-owned|stand|sleeve|bag|holder|mount|for (?:apple|samsung|iphone))\b", re.I)

# Colour words, used only to recognise a colour inside a store's own title (the options themselves come from titles).
COLOUR_WORDS = re.compile(
    r"\b((?:(?:natural|desert|white|black|blue|space|jet|deep|sky|light|dark|mint|sage|icy|cobalt|titanium|"
    r"phantom|cosmic|midnight|lunar|marble|onyx|ocean|forest|sunset|coral|porcelain|obsidian|hazel|"
    r"graphite|silver|gold|rose|starry|aurora|glacier|emerald|ruby|sapphire)\s)?"
    r"(?:black|white|blue|green|pink|red|yellow|purple|violet|lavender|teal|ultramarine|titanium|gold|silver|grey|"
    r"gray|graphite|midnight|starlight|cream|mint|navy|orange|bronze|beige|coral|obsidian|porcelain|hazel|"
    r"peach|lilac|charcoal|aqua|cyan|copper|olive|sand|ivory|jade|onyx|sky blue|space grey|space gray))\b",
    re.I,
)
SIZE_GB = re.compile(r"(\d+(?:\.\d+)?)\s*(tb|gb)\b(\s*(?:ram|unified memory|memory|lpddr\w*|ddr\w*))?", re.I)
SCREEN = re.compile(r"(\d{2,3}(?:\.\d)?)\s*(?:inch(?:es)?|in\b|\"|”|-inch)", re.I)
CASE_MM = re.compile(r"\b(\d{2})\s?mm\b", re.I)

ANY_COLOUR = re.compile(r"^\s*(any|any colou?r|no preference|doesn'?t matter|don'?t care|whatever|anything)\s*$", re.I)


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def relevant(title: str, brand: str, model: str) -> bool:
    """Same product family: every model token present, no extra qualifier (Pro/Plus/Max...), not an accessory."""
    if not title or ACCESSORY.search(title):
        return False
    t = set(_tokens(title))
    want = [w for w in _tokens(model) if w not in {"gb", "tb"}]
    if not want or not all(w in t for w in want):
        return False
    extra = (t & QUALIFIERS) - set(want)
    return not extra


def _storage_and_ram(title: str) -> tuple[set[int], set[int]]:
    storage, ram = set(), set()
    for n, unit, ramword in SIZE_GB.findall(title):
        gb = int(round(float(n) * (1024 if unit.lower() == "tb" else 1)))
        if (ramword and gb <= 64) or gb <= 24:
            ram.add(gb)
        elif gb >= 32:
            storage.add(gb)
    return storage, ram


def _colours(title: str) -> set[str]:
    out = set()
    m = re.search(r"\(([A-Za-z][A-Za-z ]{2,28}),\s*\d+\s*(?:GB|TB)", title)      # Flipkart: (Black, 128 GB)
    if m:
        out.add(m.group(1).strip().title())
    m = re.search(r"\)\s*[-–]\s*([A-Za-z][A-Za-z ]{2,28})\s*$", title)          # Amazon: (128 GB) - Black
    if m and COLOUR_WORDS.search(m.group(1)):
        out.add(m.group(1).strip().title())
    if not out:
        out |= {c.strip().title() for c in COLOUR_WORDS.findall(title)[:1]}
    return {c.replace("Gray", "Grey") for c in out}


def extract(titles: list[str], brand: str, model: str) -> dict[str, list[str]]:
    """Counts each value over the relevant titles; returns sorted, de-duplicated option lists."""
    st, rm, co, sz = Counter(), Counter(), Counter(), Counter()
    for title in titles:
        if not relevant(title, brand, model):
            continue
        s, r = _storage_and_ram(title)
        st.update(s)
        rm.update(r)
        co.update(_colours(title))
        sz.update({f'{m} inch' for m in SCREEN.findall(title)})
        sz.update({f"{m} mm" for m in CASE_MM.findall(title)})

    def fmt_gb(v: int) -> str:
        return f"{v // 1024} TB" if v >= 1024 and v % 1024 == 0 else f"{v} GB"

    return {
        "storage": [fmt_gb(v) for v in sorted(st)][:6],
        "ram": [fmt_gb(v) for v in sorted(rm)][:5],
        "colour": [c for c, _n in co.most_common(6)],
        "size": sorted(sz, key=lambda x: float(x.split()[0]))[:6],
    }


async def live_options(tf, store, brand: str, model: str) -> dict[str, list[str]]:
    """TinySearch on all four stores at once (free), cached 6 hours per product name."""
    name = f"{brand} {model}".strip()
    key = f"opt:{name.lower()}"
    cached = store.cache_get(key) if store else None
    if cached:
        return cached

    async def one(k: str) -> list[str]:
        try:
            rows = await tf.search(name, include_domains=RETAILERS[k].domain)
        except Exception:
            return []
        return [row.get("title") or "" for row in rows]     # titles only: snippets mention other products

    try:
        groups = await asyncio.wait_for(asyncio.gather(*(one(k) for k in ORDER)), timeout=15)
    except asyncio.TimeoutError:
        return {"storage": [], "ram": [], "colour": [], "size": []}
    titles = [t for g in groups for t in g]
    opts = extract(titles, brand, model)
    if store and any(opts.values()):
        store.cache_put(key, opts, OPTIONS_TTL)
    return opts


LABEL = {"storage": "storage", "ram": "RAM", "colour": "colour", "size": "size"}


def question(dim: str, name: str, options: list[str], fallback: str) -> tuple[str, list[str]]:
    """WhatsApp text with a numbered list. Colour always offers "Any colour"."""
    opts = list(options)
    if dim == "colour":
        opts.append("Any colour")
    if len(opts) < 2:
        return fallback, []
    lines = [f"Which {LABEL[dim]} for the *{name}*?"]
    lines += [f"{i}. {o}" for i, o in enumerate(opts, 1)]
    lines.append("Reply with the number (or type it).")
    return "\n".join(lines), opts


# ---- product links ------------------------------------------------------------------------------------

_TAIL_WORDS = re.compile(r"\b(5g|4g|smartphone|mobile phone|mobile|phone with.*|laptop|notebook|thin and light.*|"
                         r"with .*|featuring .*|unlocked|dual sim|renewed)\b.*$", re.I)


def title_to_fields(title: str) -> dict | None:
    """Brand, model and variant from a store's product title, e.g.
    "Apple iPhone 16 (Black, 128 GB)" or "Apple iPhone 16 (128 GB) - Ultramarine" or
    "Apple MacBook Air M3 (16GB RAM, 512GB SSD) Midnight". None when it doesn't look like a product."""
    t = re.sub(r"\s+", " ", (title or "")).strip()
    t = re.sub(r"^buy\s+", "", t, flags=re.I)
    t = re.split(r"\s+(?:online at|at best price|price in india|: amazon|\| flipkart|- croma|\| reliance)", t, flags=re.I)[0]
    if len(t) < 4 or ACCESSORY.search(t):
        return None
    storage, ram = _storage_and_ram(t)
    colours = _colours(t)
    head = re.split(r"[(\[:|,]|\s[-–]\s", t)[0]                       # text before the variant details
    head = SIZE_GB.sub("", head)
    head = _TAIL_WORDS.sub("", head)
    words = head.split()
    if len(words) < 2:
        return None
    brand, model = words[0], " ".join(words[1:7])
    size = None
    m = SCREEN.search(t) or CASE_MM.search(t)
    if m:
        size = f"{m.group(1)} mm" if m.re is CASE_MM else f"{m.group(1)} inch"
        model = re.sub(re.escape(m.group(0)), "", model).strip()
    return {
        "brand": brand, "model": model,
        "storage_gb": str(max(storage)) if storage else None,
        "ram_gb": str(max(ram)) if ram else None,
        "colour": sorted(colours)[0] if len(colours) == 1 else None,
        "size": size,
    }


URL_RE = re.compile(r"(https?://[^\s<>\"']+|(?:www\.)?(?:amazon\.in|amzn\.in|amzn\.to|flipkart\.com|dl\.flipkart\.com|"
                    r"croma\.com|reliancedigital\.in)/[^\s<>\"']*)", re.I)


def find_url(text: str) -> str | None:
    m = URL_RE.search(text or "")
    if not m:
        return None
    u = m.group(1).rstrip(".,)")
    return u if u.lower().startswith("http") else "https://" + u
