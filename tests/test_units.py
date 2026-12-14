"""Unit tests. Every price here is synthetic (round made-up numbers), never real retailer data."""

from price_service.match import score
from price_service.models import Card, ProductSpec
from price_service.normalise import discount_pct, inr, parse_inr, parse_price_range
from price_service.offers import apply_offers, parse_offer
from price_service.parse import Clarification, build_spec, parse_size_gb, valid_pincode
from price_service.security import looks_like_card_number


# ---- price parser ----------------------------------------------------------------------------------
def test_parse_inr_formats():
    assert parse_inr("₹1,23,456") == 123456
    assert parse_inr("Rs. 12345.00") == 12345
    assert parse_inr("₹ 10,000") == 10000
    assert parse_inr("INR 50000") == 50000
    assert parse_inr("₹99.50") == 100
    assert parse_inr("12,000/-") == 12000
    assert parse_inr("no price") is None
    assert parse_inr(None) is None


def test_price_range_and_discount():
    assert parse_price_range("₹10,000 - ₹12,500") == (10000, 12500)
    assert parse_price_range("₹10,000") is None
    assert discount_pct(20000, 15000) == 25.0
    assert discount_pct(None, 15000) is None
    assert discount_pct(10000, 12000) is None   # listed above MRP: not a discount


def test_inr_formatting_lakh_commas():
    assert inr(123456) == "₹1,23,456"
    assert inr(10000000) == "₹1,00,00,000"
    assert inr(999) == "₹999"


# ---- offer engine ------------------------------------------------------------------------------------
LISTED = 50000


def test_percent_with_cap_and_min_order():
    o = parse_offer("10% Instant Discount up to ₹1,500 on HDFC Bank Credit Cards on min. transaction of ₹5,000")
    assert (o.provider, o.instrument, o.benefit_type, o.percent, o.cap, o.min_order_value) == \
        ("HDFC", "credit", "instant", 10.0, 1500, 5000)
    eff, basis, label = apply_offers([o], LISTED, [Card(bank="HDFC", type="credit")])
    assert eff == 48500 and "₹1,500" in basis and label is None


def test_min_order_not_met():
    o = parse_offer("Flat ₹1,000 Instant Discount on ICICI Bank Credit Cards on orders of ₹80,000 and above")
    eff, _, _ = apply_offers([o], LISTED, [Card(bank="ICICI", type="credit")])
    assert eff == LISTED and not o.eligible and "minimum order" in o.note


def test_single_offer_rule_takes_the_largest_only():
    a = parse_offer("Flat ₹1,000 Instant Discount on SBI Credit Card")
    b = parse_offer("Flat ₹2,000 Instant Discount on SBI Credit Card")
    eff, _, _ = apply_offers([a, b], LISTED, [Card(bank="SBI", type="credit")])
    assert eff == LISTED - 2000   # not 47,000: offers never stack


def test_cashback_and_emi_never_subtracted():
    cb = parse_offer("5% cashback up to ₹2,000 with Axis Bank Credit Card")
    emi = parse_offer("No Cost EMI on HDFC Bank Credit Cards")
    eff, _, _ = apply_offers([cb, emi], LISTED, [Card(bank="Axis", type="credit"), Card(bank="HDFC", type="credit")])
    assert eff == LISTED and cb.benefit_type == "cashback" and emi.benefit_type == "no_cost_emi"


def test_emi_only_instant_discount_not_used_for_full_payment():
    o = parse_offer("Flat INR 3000 Instant Discount on SBI Credit Card EMI Txn.")
    assert o.instrument == "emi"
    eff, _, _ = apply_offers([o], LISTED, [Card(bank="SBI", type="credit")])
    assert eff == LISTED


def test_card_filtering_hdfc_vs_sbi_debit():
    o1 = parse_offer("Flat ₹3,000 Instant Discount on HDFC Bank Credit Cards")
    o2 = parse_offer("Flat ₹1,000 Instant Discount on SBI Debit Cards")
    eff_hdfc, _, _ = apply_offers([o1, o2], LISTED, [Card(bank="HDFC", type="credit")])
    eff_sbi, _, _ = apply_offers([o1, o2], LISTED, [Card(bank="SBI", type="debit")])
    assert eff_hdfc == 47000 and eff_sbi == 49000
    eff_wrong, _, _ = apply_offers([o1], LISTED, [Card(bank="HDFC", type="debit")])
    assert eff_wrong == LISTED   # HDFC debit is not an HDFC credit offer


def test_no_cards_uses_best_offer_with_label():
    o = parse_offer("Flat ₹2,500 Instant Discount on ICICI Bank Credit Cards")
    eff, _, label = apply_offers([o], LISTED, [])
    assert eff == 47500 and label == "if you have an ICICI credit card"


def test_excluded_co_brand_is_not_the_provider():
    o = parse_offer("Flat INR 2000 Instant Discount on ICICI Bank Credit Cards (excluding Amazon Pay ICICI Credit Card) "
                    "Credit Card Non-EMI Txn. Mini purchase value INR 40000.00.")
    assert o.providers == ["ICICI"] and o.min_order_value == 40000 and o.amount == 2000


def test_unclear_conditions_not_applied():
    up_to = parse_offer("Upto ₹4,000 discount on select Credit Cards")
    no_cap = parse_offer("10% Instant Discount on Kotak Credit Cards")
    eff, _, _ = apply_offers([up_to, no_cap], LISTED, [])
    assert eff == LISTED and up_to.unclear and no_cap.unclear


# ---- match scorer ------------------------------------------------------------------------------------
SPEC = ProductSpec(brand="Apple", model="iPhone 16", storage_gb=128, colour="black")


def test_match_exact():
    assert score("Apple iPhone 16 (Black, 128 GB)", SPEC)[0] >= 0.9


def test_match_rejects_accessories_and_renewed():
    assert score("Silicone case for iPhone 16 black", SPEC)[0] == 0
    assert score("Apple iPhone 16 128GB Black (Renewed)", SPEC)[0] == 0
    assert score("Tempered glass screen guard iPhone 16", SPEC)[0] == 0


def test_match_wrong_storage_and_model():
    assert score("Apple iPhone 16 (Black, 256 GB)", SPEC)[0] < 0.7
    assert score("Apple iPhone 16 Pro (Black Titanium, 128 GB)", SPEC)[0] < 0.7
    assert score("Apple iPhone 16 Plus (Black, 128 GB)", SPEC)[0] < 0.7


def test_match_bundle_is_low_confidence():
    assert score("Apple iPhone 16 128 GB Black with AppleCare+", SPEC)[0] < 0.7


def test_match_laptop_ram_storage():
    spec = ProductSpec(brand="Apple", model="MacBook Air M3", ram_gb=16, storage_gb=512)
    assert score("Apple MacBook Air M3 (16GB RAM, 512GB SSD) Midnight", spec)[0] >= 0.8
    assert score("Apple MacBook Air M3 (8GB RAM, 256GB SSD)", spec)[0] < 0.7


# ---- card-number detector ----------------------------------------------------------------------------
def test_card_number_detector():
    assert looks_like_card_number("4111 1111 1111 1111")
    assert looks_like_card_number("my card is 4111-1111-1111-1111 thanks")
    assert looks_like_card_number([{"bank": "HDFC", "type": "5555555555554444"}])
    assert not looks_like_card_number("HDFC credit", "628001", "iPhone 16 128GB", "₹1,29,999")


# ---- parsing and ambiguity -----------------------------------------------------------------------------
def test_size_parsing():
    assert parse_size_gb("8gb") == 8 and parse_size_gb("1TB") == 1024 and parse_size_gb("512") == 512


def test_ambiguous_queries_ask():
    assert isinstance(build_spec("Apple", "iPhone 16"), Clarification)
    assert isinstance(build_spec("", "iPhone"), Clarification)
    q = build_spec("Apple", "MacBook Air M3", storage_gb="512")
    assert isinstance(q, Clarification) and q.missing == ["ram"]


def test_storage_inside_model_text():
    s = build_spec("", "iPhone 16 128GB", colour="Black")
    assert isinstance(s, ProductSpec) and s.storage_gb == 128 and s.model == "iPhone 16" and s.brand == "Apple"


def test_pincode():
    assert valid_pincode(" 628 001 ") == "628001" and valid_pincode("012345") is None


# ---- misread guards (synthetic) ----------------------------------------------------------------------

def test_offer_lines_are_not_taken_as_price():
    from price_service.retailers import RETAILERS, parse_fetch_page
    text = ("# Synthetic Phone 128 GB Black\n\n##### Offers\n* Bank Offer\n  Upto ₹3,000.00 discount on select Credit Cards\n"
            "* No Cost EMI\n  Upto ₹1,111.00 EMI interest savings\n\n₹50,000.00\nM.R.P.: ₹60,000.00\n")
    p = parse_fetch_page({"text": text, "title": "Synthetic Phone 128 GB Black"}, RETAILERS["amazon"])
    assert p["listed_price"] == 50000 and p["mrp"] == 60000


def test_outlier_price_is_flagged_not_recommended():
    from price_service.models import RetailerResult
    from price_service.pipeline import flag_outliers
    rs = [RetailerResult(retailer="amazon", retailer_label="Amazon.in", status="ok", listed_price=3000, match_confidence=0.95, retrieved_at="2026-01-01T00:00:00+05:30"),
          RetailerResult(retailer="flipkart", retailer_label="Flipkart", status="ok", listed_price=50000, match_confidence=0.95, retrieved_at="2026-01-01T00:00:00+05:30"),
          RetailerResult(retailer="reliance", retailer_label="Reliance Digital", status="ok", listed_price=51000, mrp=60000,
                         match_confidence=0.95, retrieved_at="2026-01-01T00:00:00+05:30")]
    flag_outliers(rs)
    assert rs[0].status == "low_confidence" and "misread" in rs[0].reason
    assert rs[1].status == "ok" and rs[2].status == "ok"


def test_without_applecare_is_not_a_bundle():
    from price_service.match import score
    spec = build_spec("Apple", "iPhone 16", None, 128, "black", "iPhone 16 128GB black")
    conf, why = score("Apple iPhone 16 128 GB Black Colour: Black, Size: 128 GB, Configuration: Without Apple Care", spec)
    assert conf >= 0.85, why
    conf2, why2 = score("Apple iPhone 16 128 GB Black with AppleCare+ bundle", spec)
    assert conf2 <= 0.6 and "bundle" in why2
