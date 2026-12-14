"""How sure are we that a listing is the exact product and variant the user asked for? Score 0–1."""

from __future__ import annotations

import re

from .models import ProductSpec

REJECT = re.compile(
    r"\b(case|cover|tempered|screen guard|screen protector|protector|charger|cable|adapter|skin|pouch|"
    r"renewed|refurbished|refurb|pre-?owned|used|unboxed|stand|sleeve|keyboard cover|back cover|lens guard)\b"
    r"|\bfor (?:iphone|samsung|galaxy|pixel|oneplus|macbook|apple)\b",
    re.I,
)
BUNDLE = re.compile(r"\b(apple ?care|with .*?(?:protection|warranty) plan|combo|bundle)\b", re.I)
# Words that turn one model into another ("16" vs "16 Pro").
QUALIFIERS = {"pro", "max", "plus", "ultra", "mini", "e", "fe", "lite", "neo", "air", "fold", "flip", "edge", "+"}
COLOURS = ["black", "white", "blue", "green", "pink", "red", "yellow", "purple", "grey", "gray", "silver", "gold",
           "teal", "ultramarine", "titanium", "midnight", "starlight", "orange", "violet", "cream", "graphite",
           "lavender", "mint", "navy", "beige", "brown"]


def _norm(s: str) -> str:
    s = s.lower().replace("+", " + ")
    s = re.sub(r"(\d)\s*(gb|tb)\b", r"\1\2", s)
    return re.sub(r"[^a-z0-9+ ]+", " ", s)


def _tokens(s: str) -> list[str]:
    return _norm(s).split()


def _sizes(title: str) -> list[int]:
    out = []
    for n, u in re.findall(r"(\d+(?:\.\d+)?)\s*(tb|gb)\b", title, re.I):
        v = float(n) * (1024 if u.lower() == "tb" else 1)
        out.append(int(round(v)))
    return out


def score(title: str | None, spec: ProductSpec) -> tuple[float, str | None]:
    """Return (confidence, reason-if-rejected-or-reduced)."""
    if not title:
        return 0.0, "no title"
    if REJECT.search(title):
        return 0.0, "accessory, renewed or refurbished listing"
    t = _tokens(title)
    tset = set(t)

    brand_ok = not spec.brand or spec.brand.lower() in tset or spec.brand.lower() in _norm(title)
    if spec.brand.lower() == "apple" and ({"iphone", "macbook", "ipad"} & tset):
        brand_ok = True
    model_toks = _tokens(spec.model)
    if not all(m in tset for m in model_toks):
        return 0.0 if not brand_ok else 0.2, "model name does not match"
    if not brand_ok:
        return 0.3, "brand not in title"

    # A qualifier right after the model tokens that the user did not ask for ("16" vs "16 Pro").
    last = model_toks[-1]
    for i, tok in enumerate(t):
        if tok == last and i + 1 < len(t):
            nxt = t[i + 1]
            if nxt in QUALIFIERS and nxt not in model_toks:
                return 0.1, f"different model ({spec.model} {nxt.title()})"

    s = 0.5
    reason = None
    sizes = _sizes(title)
    if spec.storage_gb:
        if spec.storage_gb in sizes:
            s += 0.25
        elif sizes and not (spec.ram_gb and set(sizes) <= {spec.ram_gb}):
            return 0.3, "different storage size"
        else:
            s += 0.1
    else:
        s += 0.15
    if spec.ram_gb:
        if spec.ram_gb in sizes:
            s += 0.1
        elif any(x < 128 for x in sizes if x != spec.storage_gb):
            return 0.4, "different RAM size"
        else:
            s += 0.05
    else:
        s += 0.05
    title_colours = {c for c in COLOURS if c in tset}
    if spec.colour:
        wanted = set(_tokens(spec.colour))
        if wanted & tset:
            s += 0.15
        elif title_colours:
            s -= 0.1
            reason = "different colour"
        else:
            s += 0.05
    else:
        s += 0.1
    if BUNDLE.search(re.sub(r"\b(?:without|no|excluding)\s+apple ?care\+?", "", title, flags=re.I)):
        s = min(s, 0.6)
        reason = "bundle listing (price includes extras)"
    return round(max(0.0, min(1.0, s)), 2), reason
