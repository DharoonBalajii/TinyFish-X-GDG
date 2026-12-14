"""Step-by-step questions with live options. Titles below are synthetic, shaped like the stores' own titles."""

from price_service.parse import Clarification, build_spec
from price_service.variants import extract, question, relevant

PHONE_TITLES = [
    "Acme Phone 9 (128 GB) - Moon Black",
    "Acme Phone 9 (Sky Blue, 256 GB)",
    "Acme Phone 9 (Moon Black, 512 GB)",
    "Acme Phone 9 Pro (Moon Black, 1 TB)",           # other model: ignored
    "Silicone Case for Acme Phone 9 - Black",        # accessory: ignored
    "Acme Phone 9 8 GB RAM 128 GB Storage Mint Green",
]
LAPTOP_TITLES = [
    "Zeta Book 14 Intel Core i5 (16GB RAM / 512GB SSD) Silver",
    "Zeta Book 14 Intel Core i5 8GB RAM 512GB SSD Grey",
    "Zeta Book 14 Intel Core i7 16 GB LPDDR5 1 TB SSD",
]
TV_TITLES = ["Nova 108 cm (43 inch) 4K TV", "Nova 139 cm (55 inch) 4K TV", "Nova 164 cm (65 inch) 4K TV"]


def test_relevant_skips_other_models_and_accessories():
    assert relevant("Acme Phone 9 (Sky Blue, 256 GB)", "Acme", "Phone 9")
    assert not relevant("Acme Phone 9 Pro (Moon Black, 1 TB)", "Acme", "Phone 9")
    assert not relevant("Silicone Case for Acme Phone 9 - Black", "Acme", "Phone 9")


def test_phone_options_from_titles():
    o = extract(PHONE_TITLES, "Acme", "Phone 9")
    assert o["storage"] == ["128 GB", "256 GB", "512 GB"]
    assert "1 TB" not in o["storage"]
    assert {"Moon Black", "Sky Blue"} <= set(o["colour"])


def test_laptop_ram_and_storage_kept_apart():
    o = extract(LAPTOP_TITLES, "Zeta", "Book 14")
    assert o["ram"] == ["8 GB", "16 GB"]
    assert o["storage"] == ["512 GB", "1 TB"]


def test_tv_sizes():
    assert extract(TV_TITLES, "Nova", "4K TV")["size"] == ["43 inch", "55 inch", "65 inch"]


def test_question_is_numbered_and_colour_has_any():
    q, opts = question("colour", "Acme Phone 9", ["Moon Black", "Sky Blue"], "fallback")
    assert opts == ["Moon Black", "Sky Blue", "Any colour"]
    assert "1. Moon Black" in q and "3. Any colour" in q
    q, opts = question("storage", "Acme Phone 9", ["128 GB"], "fallback")   # one option: no list
    assert q == "fallback" and opts == []


def test_order_of_questions():
    # phone: storage first, then colour
    s = build_spec("Apple", "iPhone 16", need_colour=True)
    assert isinstance(s, Clarification) and s.missing == ["storage", "colour"]
    s = build_spec("Apple", "iPhone 16", storage_gb="128", need_colour=True)
    assert isinstance(s, Clarification) and s.missing == ["colour"]
    s = build_spec("Apple", "iPhone 16", storage_gb="128", colour="any", need_colour=True)
    assert not isinstance(s, Clarification) and s.colour is None
    # laptop: RAM first, then storage
    s = build_spec("Apple", "MacBook Air M3")
    assert isinstance(s, Clarification) and s.missing == ["ram", "storage"]
    s = build_spec("Apple", "MacBook Air M3", ram_gb="16")
    assert isinstance(s, Clarification) and s.missing == ["storage"]
