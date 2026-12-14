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


async def test_setup_asks_pincode_then_yes_no_cards_one_at_a_time():
    chat = "whatsapp:newbie"
    p = json.loads(await main.get_profile(chat_id=chat))
    assert p["next_setup"] == "pincode" and "pincode" in p["ask"] and "card" not in p["ask"].lower()
    r = json.loads(await main.save_profile(chat_id=chat, pincode="600001"))
    assert r["next_setup"] == "cards" and r["reply"].startswith("Saved ✅") and "1. Yes\n2. No" in r["reply"]
    r = json.loads(await main.save_profile(chat_id=chat, has_cards=False))
    assert r["next_setup"] is None and "skip bank offers" in r["reply"] and "all set" in r["reply"]
    assert json.loads(await main.get_profile(chat_id=chat))["next_setup"] is None


async def test_yes_to_cards_asks_which_then_saves_them():
    chat = "whatsapp:newbie2"
    await main.save_profile(chat_id=chat, pincode="600001")
    r = json.loads(await main.save_profile(chat_id=chat, has_cards=True))
    assert "Which ones?" in r["reply"] and r["next_setup"] == "cards_which" and "ask" not in r
    r = json.loads(await main.save_profile(chat_id=chat, cards=[{"bank": "hdfc", "type": "credit"}]))
    assert "HDFC credit" in r["reply"] and r["next_setup"] is None


async def test_card_number_in_setup_is_refused_and_not_stored():
    chat = "whatsapp:newbie3"
    r = json.loads(await main.save_profile(chat_id=chat, cards=[{"bank": "4111 1111 1111 1111", "type": "credit"}]))
    assert r["message"] == "Please send only the bank name and card type, never card numbers."
    assert "4111" not in json.dumps(json.loads(await main.get_profile(chat_id=chat)))


async def test_bad_pincode_gets_a_plain_answer():
    for bad in ("12", "abcdef", "0000000", "60000a"):
        r = json.loads(await main.save_profile(chat_id="whatsapp:pin", pincode=bad))
        assert r["ok"] is False and "6 digits" in r["message"]


def test_mask_keeps_only_last_four_digits():
    assert mask("whatsapp:919876543210@s.whatsapp.net") == "Whatsapp …3210"


def test_admin_manage_needs_password_and_exports_tables():
    c = TestClient(admin_app(main.dd, "synthetic-pass"))
    assert c.get("/manage/").status_code == 401
    bad = {"Authorization": "Basic " + base64.b64encode(b"admin:wrong").decode()}
    assert c.get("/manage/", headers=bad).status_code == 401
    ok = {"Authorization": "Basic " + base64.b64encode(b"admin:synthetic-pass").decode()}
    main.dd.store.save_run(_run())
    page = c.get("/manage/", headers=ok)
    assert page.status_code == 200 and "Price checks" in page.text and "<script" not in page.text
    assert "919876" not in page.text and "noindex" in page.headers["x-robots-tag"]
    for name in ("checks", "alerts", "users"):
        assert c.get(f"/manage/{name}.csv", headers=ok).status_code == 200
        assert isinstance(c.get(f"/manage/{name}.json", headers=ok).json(), list)
    assert c.get("/manage/run/" + "c" * 32 + ".json", headers=ok).status_code == 200
    assert c.get("/manage/run/../../etc.json", headers=ok).status_code == 404


def test_open_view_for_judges_shows_data_but_nothing_personal():
    c = TestClient(admin_app(main.dd, "synthetic-pass"))
    chat = "whatsapp:judgecheck@lid"
    main.dd.store.set_pincode(chat, "641001")
    main.dd.store.set_label(chat, "Secretname …4321")
    main.dd.store.set_cards(chat, [{"bank": "Kotak", "type": "credit"}])
    run = _run(pincode="641001", cards=[Card(bank="Kotak", type="credit")])
    run.chat_id = chat
    main.dd.store.save_run(run)
    page = c.get("/")                                     # no password
    assert page.status_code == 200 and "Price checks" in page.text and "Person " in page.text
    texts = [page.text] + [c.get(f"/{n}.{ext}").text for n in ("checks", "alerts", "users") for ext in ("csv", "json")]
    texts.append(c.get("/run/" + run.run_id + ".json").text)
    for t in texts:
        for secret in ("641001", "Secretname", "4321", "Kotak", "judgecheck"):
            assert secret not in t, secret
    assert "Reset" not in page.text and "reset/" not in page.text
    assert c.post("/").status_code == 405                  # read only
    assert c.get("/manage/").status_code == 401            # the operator view still needs the password


def test_admin_locks_out_after_many_wrong_passwords():
    c = TestClient(admin_app(main.dd, "synthetic-pass"))
    bad = {"Authorization": "Basic " + base64.b64encode(b"admin:nope").decode()}
    codes = [c.get("/manage/", headers=bad).status_code for _ in range(12)]
    assert codes[-1] == 429


# ---- no cards: no bank-offer agents -----------------------------------------------------------------------

async def test_no_cards_means_no_offer_agents(tmp_path):
    import asyncio
    from price_service.pipeline import Pipeline
    from price_service.store import Store
    from price_service.tinyfish import AgentOutcome

    goals = []

    class TF:
        async def search(self, q, *, include_domains=None, **_):
            return []

        async def fetch(self, urls, **_):
            return {"results": [], "errors": []}

        async def agent(self, url, goal, **_):
            goals.append(goal)
            await asyncio.sleep(0)
            return AgentOutcome(status="COMPLETED", run_id="r", result={
                "status": "ok", "title": "Acme Phone 9", "selling_price_text": "₹40,000",
                "product_url": None, "offers": []})

    pipe = Pipeline(TF(), Store(tmp_path / "x.db"), agent_slots=4, agent_deadline=30)
    await pipe.run("whatsapp:nocard", ProductSpec(brand="Acme", model="Phone 9"), None, [])
    assert goals and not any("bank offers list" in g for g in goals)
    goals.clear()
    await pipe.run("whatsapp:card", ProductSpec(brand="Acme", model="Phone 10"), None, [Card(bank="HDFC", type="credit")])
    assert not any("bank offers list" in g for g in goals)   # no product page found, so nothing to read offers on


# ---- the plugin's last safety net ----------------------------------------------------------------------------

def _plugin():
    import importlib.util
    from pathlib import Path
    p = Path(__file__).parent.parent / "hermes" / "plugins" / "dealdost_identity" / "__init__.py"
    spec = importlib.util.spec_from_file_location("dealmate_plugin", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


import pytest  # noqa: E402


@pytest.mark.parametrize("bad", [
    "Sorry, there was an error checking that.", "Error: timeout", "The tool failed to run.",
    '{"ok": false, "message": "x"}', "HTTP 500 from the server", "KeyError: 'summary'", "I got an exception",
    "Let me call check_price again", "Traceback (most recent call last):", "rate limit reached",
    "The API returned null", "OpenRouter is down", "connection to 127.0.0.1 refused", "ValueError",
])
def test_plugin_replaces_technical_text(bad):
    m = _plugin()
    m.to_discord = lambda *a, **k: True
    assert m._on_llm_output(response_text=bad, platform="whatsapp") == m.SORRY


def test_plugin_leaves_every_real_reply_alone():
    from price_service import service as sv
    m = _plugin()
    texts = [sv.PINCODE_QUESTION, sv.CARDS_QUESTION, sv.CARDS_WHICH, sv.READY, sv.NO_CARDS,
             "Hi Mukillesh 👋 I'm *DealMate*. Send me any gadget name or link, and I'll find the lowest price and "
             "tell you when it drops.", whatsapp_summary(_run(), "https://dhelix.site/r/abc"),
             "Please send only the bank name and card type, never card numbers.",
             "Done. I deleted your pincode, cards, tracked products, alerts and past checks.",
             "Done. I'll message you when *Acme Phone 9* is ₹39,000 or less on Flipkart. I check every morning at 10 AM.",
             "I can only help with gadget prices and price alerts.", "Starting fresh ✅ Say hi to begin.",
             "Which storage do you want for Acme Phone 9?\n1. 128 GB\n2. 256 GB",
             "That pincode doesn't look right. Indian pincodes have 6 digits, e.g. 628001."]
    for t in texts:
        assert m.clean_reply(t) is None, t
    assert m._on_llm_output(response_text="Error!", platform="discord") is None   # only WhatsApp is filtered


def test_plugin_stamps_identity_and_short_label(monkeypatch):
    m = _plugin()
    env = {"HERMES_SESSION_PLATFORM": "whatsapp", "HERMES_SESSION_CHAT_ID": "123@lid",
           "HERMES_SESSION_USER_NAME": "Mukil Kumar", "HERMES_SESSION_USER_ID": "919876543210@s.whatsapp.net"}
    monkeypatch.setattr(m, "_session", lambda n: env.get(n, ""))
    out = m._on_pre_tool_call(tool_name="mcp_dealdost_get_profile", args={"chat_id": "someone-else"})
    assert out["args"] == {"chat_id": "whatsapp:123@lid", "who": "Mukil …3210"}
    out = m._on_pre_tool_call(tool_name="mcp_dealdost_check_price", args={"chat_id": "x"})
    assert out["args"] == {"chat_id": "whatsapp:123@lid"}
    monkeypatch.setattr(m, "_session", lambda n: "")
    assert m._on_pre_tool_call(tool_name="mcp_dealdost_get_profile", args={})["action"] == "block"


async def test_label_is_short_and_safe():
    await main.get_profile(chat_id="whatsapp:lab1", who="Mukil …3210")
    await main.get_profile(chat_id="whatsapp:lab2", who="4111 1111 1111 1111")
    who = {r["chat_id"]: r["label"] for r in main.dd.store._all("SELECT chat_id, label FROM users")}
    assert who["whatsapp:lab1"] == "Mukil …3210" and not who.get("whatsapp:lab2")


# ---- admin reset ---------------------------------------------------------------------------------------

def test_admin_reset_flow():
    import re as _re
    from price_service.admin import uid
    c = TestClient(admin_app(main.dd, "synthetic-pass"))
    ok = {"Authorization": "Basic " + base64.b64encode(b"admin:synthetic-pass").decode()}
    chat = "whatsapp:resetme"
    main.dd.store.set_pincode(chat, "600001")
    main.dd.store.set_label(chat, "Demo …0001")
    page = c.get("/manage/", headers=ok).text
    assert "Demo …0001" in page and f'href="reset/{uid(chat)}"' in page
    confirm = c.get(f"/manage/reset/{uid(chat)}", headers=ok)
    assert confirm.status_code == 200 and "Reset Demo …0001?" in confirm.text
    token = _re.search(r'name="csrf" value="([0-9a-f]+)"', confirm.text).group(1)
    assert c.post(f"/manage/reset/{uid(chat)}", headers=ok, data={"csrf": "wrong"}).status_code == 403
    evil = {**ok, "Origin": "https://evil.test"}
    assert c.post(f"/manage/reset/{uid(chat)}", headers=evil, data={"csrf": token}).status_code == 403
    assert c.post(f"/manage/reset/{uid(chat)}", data={"csrf": token}).status_code == 401          # password still needed
    r = c.post(f"/manage/reset/{uid(chat)}", headers=ok, data={"csrf": token}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "../?done=reset"
    assert main.dd.store.get_pincode(chat) is None
    assert "Reset done" in c.get("/manage/?done=reset", headers=ok).text
    assert c.get("/manage/reset/zzzzzzzzzzzz", headers=ok).status_code == 404
    assert c.get("/manage/reset/../../x", headers=ok).status_code == 404


async def test_after_reset_the_person_is_new_again():
    chat = "whatsapp:again"
    await main.save_profile(chat_id=chat, pincode="600001")
    await main.save_profile(chat_id=chat, has_cards=False)
    assert json.loads(await main.get_profile(chat_id=chat))["next_setup"] is None
    await main.dd.forget_me(chat)
    assert json.loads(await main.get_profile(chat_id=chat))["next_setup"] == "pincode"


async def test_save_profile_with_nothing_never_says_none():
    r = json.loads(await main.save_profile(chat_id="whatsapp:empty"))
    assert r["ok"] is False and "reply" not in r and "message" not in r and "None" not in json.dumps(r)
