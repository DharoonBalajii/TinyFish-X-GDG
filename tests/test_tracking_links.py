"""Links, per-user isolation, daily price-drop alerts, operator notes. Synthetic values only."""

import json

import pytest

from price_service.variants import find_url, title_to_fields
from test_errors import main  # noqa: F401  (sets a temp DB and fake keys before import)


@pytest.mark.parametrize("title,expect", [
    ("Apple iPhone 16 (Black, 128 GB)", {"brand": "Apple", "model": "iPhone 16", "storage_gb": "128", "colour": "Black"}),
    ("Apple iPhone 16 (128 GB) - Ultramarine", {"brand": "Apple", "model": "iPhone 16", "storage_gb": "128",
                                                 "colour": "Ultramarine"}),
    ("Acme Phone 9 5G (Sky Blue, 8GB RAM, 256GB Storage)", {"brand": "Acme", "model": "Phone 9", "storage_gb": "256",
                                                            "ram_gb": "8"}),
    ("Zeta Book 14 (16GB RAM, 512GB SSD) Silver", {"brand": "Zeta", "model": "Book 14", "ram_gb": "16",
                                                   "storage_gb": "512"}),
    ("Buy Nova 139 cm (55 inch) 4K Smart TV Online at Best Price", {"brand": "Nova", "size": "55 inch"}),
])
def test_title_to_fields(title, expect):
    got = title_to_fields(title)
    for k, v in expect.items():
        assert got[k] == v, (k, got)


def test_title_accessory_is_rejected():
    assert title_to_fields("Silicone Case for Acme Phone 9") is None


@pytest.mark.parametrize("text,url", [
    ("check this https://www.example-store.in/p/123?x=1 thanks", "https://www.example-store.in/p/123?x=1"),
    ("amazon.in/dp/B000TEST01", "https://amazon.in/dp/B000TEST01"),
    ("no link here", None),
])
def test_find_url(text, url):
    assert find_url(text) == url


class LinkTF:
    async def fetch(self, urls, **k):
        return {"results": [{"url": urls[0], "title": "Acme Phone 9 (Moon Black, 128 GB)", "text": ""}], "errors": []}

    async def search(self, *a, **k):
        return []

    async def agent(self, *a, **k):
        from price_service.tinyfish import AgentOutcome
        return AgentOutcome(status="HTTP_ERROR")


async def test_link_runs_a_check_for_that_product(monkeypatch):
    seen = {}

    async def fake_check(chat_id, brand, model, ram, storage, colour, pincode, budget, size):
        seen.update(brand=brand, model=model, storage=storage, colour=colour)
        return {"ok": True, "summary": "synthetic"}

    main.dd.tf = LinkTF()
    monkeypatch.setattr(main.dd, "check_price", fake_check)
    out = json.loads(await main.check_link(chat_id="whatsapp:l1", url="https://shop.test/p/1"))
    assert out["summary"] == "synthetic"
    assert seen == {"brand": "Acme", "model": "Phone 9", "storage": "128", "colour": "Moon Black"}


async def test_bad_link_is_a_plain_message():
    out = json.loads(await main.check_link(chat_id="whatsapp:l2", url="hello"))
    assert "doesn't look like a product link" in out["message"]


# ---- every WhatsApp user is separate -------------------------------------------------------------------

async def test_users_never_see_each_other():
    await main.save_profile(chat_id="whatsapp:alice", pincode="600001", cards=[{"bank": "HDFC", "type": "credit"}])
    await main.save_profile(chat_id="whatsapp:bob", pincode="110001", cards=[{"bank": "SBI", "type": "debit"}])
    a = json.loads(await main.get_profile(chat_id="whatsapp:alice"))
    b = json.loads(await main.get_profile(chat_id="whatsapp:bob"))
    assert a["pincode"] == "600001" and b["pincode"] == "110001"
    assert "SBI" not in json.dumps(a) and "HDFC" not in json.dumps(b)
    st = main.dd.store
    rid = "a" * 32
    from price_service.models import PriceCheckRun, ProductSpec
    run = PriceCheckRun(run_id=rid, chat_id="whatsapp:alice", spec=ProductSpec(brand="Acme", model="Phone 9"),
                        started_at="2026-01-01T10:00:00+05:30", state="done")
    st.save_run(run)
    out = json.loads(await main.track_price(chat_id="whatsapp:bob", target_price="1000", run_id=rid))
    assert out["ok"] is False                          # Bob can't track Alice's check
    await main.forget_me(chat_id="whatsapp:alice")
    assert json.loads(await main.get_profile(chat_id="whatsapp:bob"))["pincode"] == "110001"


def test_public_json_has_nothing_about_the_asker():
    from price_service.models import PriceCheckRun, ProductSpec, Card
    run = PriceCheckRun(run_id="b" * 32, chat_id="whatsapp:carol", spec=ProductSpec(brand="Acme", model="Phone 9"),
                        pincode="560001", cards=[Card(bank="ICICI", type="credit")], started_at="2026-01-01T10:00:00+05:30",
                        state="done")
    d = main._public_json(run.model_dump_json())
    assert "chat_id" not in d and "pincode" not in d and "cards" not in d
    from price_service.web import render_page
    html = render_page(run, run.run_id, {})
    assert "560001" not in html and "ICICI" not in html


# ---- price drop at 10 AM --------------------------------------------------------------------------------

class PriceTF:
    def __init__(self, price):
        self.price = price

    async def fetch(self, urls, **k):
        return {"results": [{"url": urls[0], "title": "Acme Phone 9",
                             "text": f"# Acme Phone 9 128 GB Black\n\n₹{self.price:,}.00\nM.R.P.: ₹60,000.00\n"}]}


def _track(chat, target, last):
    st = main.dd.store
    tid = st.add_track(chat, json.dumps({"brand": "Acme", "model": "Phone 9", "storage_gb": 128}), "amazon",
                       "https://www.amazon.in/dp/B000TEST01", target, last, "2026-01-01T10:00:00+05:30")
    return next(t for t in st.active_tracks() if t["id"] == tid)


def _alerts(chat):
    return [a["message"] for a in main.dd.store.lease_alerts(lease_s=0, limit=100) if a["chat_id"] == chat]


async def test_drop_to_target_sends_one_message_then_again_after_rising():
    chat = "whatsapp:dave"
    t = _track(chat, 50000, 55000)
    main.dd.tf = PriceTF(52000)
    await main.dd.recheck_track(t)
    assert _alerts(chat) == []                                       # above target: quiet
    main.dd.tf = PriceTF(49000)
    await main.dd.recheck_track(next(x for x in main.dd.store.active_tracks() if x["id"] == t["id"]))
    msgs = _alerts(chat)
    assert len(msgs) == 1 and "₹49,000" in msgs[0] and "your target ₹50,000" in msgs[0]
    await main.dd.recheck_track(next(x for x in main.dd.store.active_tracks() if x["id"] == t["id"]))
    assert _alerts(chat) == []                                       # same price next morning: no repeat
    main.dd.tf = PriceTF(53000)
    await main.dd.recheck_track(next(x for x in main.dd.store.active_tracks() if x["id"] == t["id"]))
    main.dd.tf = PriceTF(48000)
    await main.dd.recheck_track(next(x for x in main.dd.store.active_tracks() if x["id"] == t["id"]))
    assert len(_alerts(chat)) == 1                                   # dropped below again: new message


async def test_daily_sweep_rechecks_tracks_not_checked_today():
    chat = "whatsapp:erin"
    _track(chat, 70000, 75000)
    main.dd.tf = PriceTF(69000)
    n = await main.dd.daily_sweep()
    assert n >= 1
    assert any("₹69,000" in m for m in _alerts(chat))


def test_monitor_runs_at_10am_ist():
    assert main.S.monitor_cron == "CRON_TZ=Asia/Kolkata 0 10 * * *"


def test_operator_notes_go_to_discord_only():
    main.dd._ops_last.clear()
    main.dd.store.lease_alerts(lease_s=0, limit=500)
    main.dd.ops("test", "synthetic problem")
    main.dd.ops("test", "synthetic problem")                        # throttled
    rows = main.dd.store.lease_alerts(lease_s=0, limit=500)
    ops = [r for r in rows if "synthetic problem" in r["message"]]
    assert len(ops) == 1 and ops[0]["chat_id"] == "discord"
