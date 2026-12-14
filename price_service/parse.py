"""Validate and normalise the product fields Hermes sends. Never guess a missing variant."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .models import ProductSpec

COLOUR_ALIASES = {
    "blk": "black", "bk": "black", "midnight black": "black", "jet black": "black",
    "wht": "white", "starlight": "white", "silver white": "white",
    "grey": "grey", "gray": "grey", "space grey": "grey", "space gray": "grey",
    "blu": "blue", "navy": "blue",
}

# Families sold in several storage sizes: storage is required before we search.
LAPTOP_WORDS = re.compile(
    r"\b(macbook|laptop|notebook|thinkpad|ideapad|yoga|vivobook|zenbook|rog|tuf|inspiron|vostro|latitude|xps|"
    r"pavilion|victus|omen|envy|spectre|elitebook|probook|aspire|nitro|predator|swift|galaxy book|surface laptop|"
    r"legion|loq|alienware|chromebook|modern 14|modern 15|katana|thin gf63)\b",
    re.I,
)
PHONE_WORDS = re.compile(
    r"\b(iphone|galaxy|pixel|oneplus|nord|redmi|poco|realme|vivo|oppo|iqoo|motorola|moto|nothing phone|cmf phone|"
    r"xiaomi|honor|infinix|tecno|lava|narzo)\b",
    re.I,
)
# "iPhone", "Galaxy", "Pixel" alone: we need the generation.
BARE_FAMILY = re.compile(r"^\s*(iphone|galaxy|pixel|oneplus|redmi|macbook|macbook air|macbook pro|thinkpad|vivobook)\s*$", re.I)


@dataclass
class Clarification:
    question: str
    missing: list[str]


def parse_size_gb(value: str | int | None) -> int | None:
    """'8gb' → 8, '1TB' → 1024, '512' → 512, '1.5tb' → 1536."""
    if value is None or value == "":
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    s = str(value).strip().lower().replace(" ", "")
    m = re.fullmatch(r"(\d+(?:\.\d+)?)(tb|gb|g|t)?", s)
    if not m:
        return None
    n = float(m.group(1))
    unit = m.group(2) or "gb"
    gb = n * 1024 if unit.startswith("t") else n
    return int(round(gb)) if gb > 0 else None


def normalise_colour(colour: str | None) -> str | None:
    if not colour:
        return None
    c = re.sub(r"\s+", " ", colour.strip().lower())
    return COLOUR_ALIASES.get(c, c)


OTHER_WORDS = re.compile(
    r"\b(tv|television|qled|oled tv|monitor|watch|smartwatch|band|buds|earbuds|earphones?|headphones?|headset|"
    r"speaker|soundbar|home theatre|camera|projector|refrigerator|fridge|washing machine|air conditioner|ac|"
    r"microwave|printer|router|console|playstation|xbox|power bank|trimmer|dryer)\b",
    re.I,
)


def category(brand: str, model: str) -> str:
    text = f"{brand} {model}"
    if OTHER_WORDS.search(model or ""):
        return "other"
    if LAPTOP_WORDS.search(text):
        return "laptop"
    if PHONE_WORDS.search(text) or brand.lower() in {"apple", "samsung", "google", "oneplus", "xiaomi"}:
        return "phone"
    return "other"


ANY = re.compile(r"^\s*(any|any colou?r|no preference|doesn'?t matter|don'?t care|whatever|anything)\s*$", re.I)


def build_spec(brand: str, model: str, ram_gb=None, storage_gb=None, colour=None,
               raw_query: str = "", need_colour: bool = False) -> ProductSpec | Clarification:
    """need_colour: ask a phone's colour too (the WhatsApp flow). "any" as colour means no preference."""
    if colour and ANY.match(str(colour)):
        colour, need_colour = None, False
    brand = re.sub(r"\s+", " ", (brand or "").strip())
    model = re.sub(r"\s+", " ", (model or "").strip())
    if not model:
        return Clarification("Which product should I check? Please send the brand and model, e.g. *iPhone 16 128GB*.",
                             ["model"])
    if not brand:
        first = model.split()[0].lower()
        brand = {"iphone": "Apple", "macbook": "Apple", "galaxy": "Samsung", "pixel": "Google"}.get(first, "")
    # Pull a size typed into the model text ("iPhone 16 128GB") into the right field.
    sizes = re.findall(r"(\d+(?:\.\d+)?)\s*(tb|gb)\b", model, re.I)
    ram = parse_size_gb(ram_gb)
    storage = parse_size_gb(storage_gb)
    if sizes and storage is None:
        vals = [parse_size_gb(n + u) for n, u in sizes]
        storage = max(v for v in vals if v)
        if ram is None and len(vals) >= 2:
            ram = min(v for v in vals if v)
        model = re.sub(r"\s*\d+(?:\.\d+)?\s*(?:tb|gb)\b(?:\s*ram)?", "", model, flags=re.I).strip()

    if BARE_FAMILY.match(model):
        return Clarification(f"Which {model} exactly? Please include the model number or generation "
                             f"(for example *{model} 16* or *{model} 15 Pro*).", ["model"])

    cat = category(brand, model)
    missing: list[str] = []
    if cat == "laptop" and ram is None:
        missing.append("ram")            # laptops: RAM first, then storage
    if cat in {"phone", "laptop"} and storage is None:
        missing.append("storage")
    if cat == "phone" and need_colour and not colour:
        missing.append("colour")
    if missing:
        name = f"{brand} {model}".strip()
        if missing[0] == "colour":
            q = f"Which colour for the {name}? (Or say *any colour*.)"
        elif missing == ["storage"] or (missing[0] == "storage"):
            q = f"{name} comes in more than one storage size. Which one do you want (for example 128GB, 256GB, 512GB)?"
        elif missing[0] == "ram" and len(missing) == 1:
            q = f"Which RAM size for the {name} (for example 8GB, 16GB)?"
        else:
            q = f"{name} comes in several configurations. Which RAM and storage (for example 16GB RAM, 512GB SSD)?"
        return Clarification(q, missing)

    if ram is not None and ram > 256:
        return Clarification("That RAM size looks wrong. How much RAM (in GB)?", ["ram"])

    return ProductSpec(brand=brand or model.split()[0], model=model, ram_gb=ram, storage_gb=storage,
                       colour=normalise_colour(colour), raw_query=raw_query or "")


PINCODE = re.compile(r"^[1-9][0-9]{5}$")


def valid_pincode(pin: str | None) -> str | None:
    if pin is None:
        return None
    p = re.sub(r"\s+", "", str(pin))
    return p if PINCODE.match(p) else None
