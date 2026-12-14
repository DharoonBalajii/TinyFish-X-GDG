"""DealMate wording, setup flow, follow-ups and the admin page. Synthetic values only."""

import base64
import json

from fastapi.testclient import TestClient

from price_service.admin import admin_app, mask
from price_service.format import clock, followup, whatsapp_summary
from price_service.models import Card, PriceCheckRun, ProductSpec, Recommendation, RetailerResult
from test_errors import main  # noqa: F401


def _run(**kw) -> PriceCheckRun:
    rs = [
        RetailerResult(retailer="amazon", retailer_label="Amazon.in", status="not_found", retrieved_at="x"),
        RetailerResult(retailer="flipkart", retailer_label="Flipkart", status="ok", listed_price=41000,
                       product_url="https://www.flipkart.com/acme/p/itm1", retrieved_at="x", match_confidence=1),
        RetailerResult(retailer="croma", retailer_label="Croma", status="failed", retrieved_at="x"),
        RetailerResult(retailer="reliance", retailer_label="Reliance Digital", status="ok", listed_price=40000,
                       product_url="https://www.reliancedigital.in/product/acme-1", retrieved_at="x", match_confidence=1),
    ]
    return PriceCheckRun(run_id="c" * 32, chat_id="whatsapp:z", spec=ProductSpec(brand="Acme", model="Phone 9"),
                         results=rs, recommendation=Recommendation(lowest_effective="reliance", lowest_listed="reliance"),
                         started_at="2026-01-01T13:38:00+05:30", **kw)


def test_summary_is_aligned_short_and_has_no_store_list_padding():
    t = whatsapp_summary(_run(), "https://x.test/r/1")
    block = t.split("```")[1].strip().splitlines()
    assert block[0].startswith("Reliance  ₹40,000") and block[1].startswith("Flipkart  ₹41,000")
    assert {len(line.split("₹")[0]) for line in block if "₹" in line} == {10}      # prices start in one column
    assert "Amazon    not listed" in block and "Croma     couldn't open" in block
    assert "🏆 *Best: Reliance Digital, ₹40,000*" in t and "Checked at 1:38 PM" in t
    assert "bank offers" not in t.lower() and len(t) < 700


def test_clock():
    assert clock("2026-01-01T00:05:00+05:30") == "12:05 AM" and clock("2026-01-01T12:30:00+05:30") == "12:30 PM"


def test_followup_reports_cards_and_delivery_briefly():
    prev, run = _run(), _run()
    run.recommendation.card_tips = ["HDFC credit: Flipkart ₹39,000 (save ₹2,000)"]
    run.recommendation.lowest_effective = "flipkart"
    run.results[1].effective_price = 39000
    run.results[1].delivery_estimate, run.results[1].delivery_for_pincode = "Tue, 16 Dec", True
    t = followup(prev, run, had_cards=True, pincode="600001")
    assert "💳 *Card offers*" in t and "save ₹2,000" in t
    assert "best is now *Flipkart, ₹39,000*" in t and "🚚 Delivery to 600001: Tue, 16 Dec (Flipkart)" in t
    assert followup(prev, _run(), had_cards=False, pincode=None) == ""      # nothing new: no message


async def test_setup_asks_pincode_then_cards_one_at_a_time():
    chat = "whatsapp:newbie"
    p = json.loads(await main.get_profile(chat_id=chat))
    assert p["next_setup"] == "pincode" and "pincode" in p["ask"] and "card" not in p["ask"].lower()
    r = json.loads(await main.save_profile(chat_id=chat, pincode="600001"))
    assert r["next_setup"] == "cards" and r["reply"].startswith("Saved ✅") and "bank cards" in r["reply"]
    r = json.loads(await main.save_profile(chat_id=chat, cards=[]))
    assert r["next_setup"] is None and "all set" in r["reply"]
    r = json.loads(await main.save_profile(chat_id="whatsapp:newbie2", pincode="600001"))
    r = json.loads(await main.save_profile(chat_id="whatsapp:newbie2", cards=[{"bank": "hdfc", "type": "credit"}]))
    assert "HDFC credit" in r["reply"] and r["next_setup"] is None


def test_mask_keeps_only_last_four_digits():
    assert mask("whatsapp:919876543210@s.whatsapp.net") == "Whatsapp …3210"


def test_admin_needs_password_and_exports_tables():
    app = admin_app(main.dd, "synthetic-pass")
    c = TestClient(app)
    assert c.get("/").status_code == 401
    bad = {"Authorization": "Basic " + base64.b64encode(b"admin:wrong").decode()}
    assert c.get("/", headers=bad).status_code == 401
    ok = {"Authorization": "Basic " + base64.b64encode(b"admin:synthetic-pass").decode()}
    main.dd.store.save_run(_run())
    page = c.get("/", headers=ok)
    assert page.status_code == 200 and "Price checks" in page.text and "<script" not in page.text
    assert "919876" not in page.text and "noindex" in page.headers["x-robots-tag"]
    for name in ("checks", "alerts", "users"):
        assert c.get(f"/{name}.csv", headers=ok).status_code == 200
        assert isinstance(c.get(f"/{name}.json", headers=ok).json(), list)
    j = c.get("/run/" + "c" * 32 + ".json", headers=ok).json()
    assert j["chat_id"].startswith("Whatsapp …")
    assert c.get("/run/../../etc.json", headers=ok).status_code == 404


def test_admin_locks_out_after_many_wrong_passwords():
    c = TestClient(admin_app(main.dd, "synthetic-pass"))
    bad = {"Authorization": "Basic " + base64.b64encode(b"admin:nope").decode()}
    codes = [c.get("/", headers=bad).status_code for _ in range(12)]
    assert codes[-1] == 429
