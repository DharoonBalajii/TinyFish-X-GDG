"""Error paths: whatever breaks (TinyFish down, bad input, crashes), the user gets a plain sentence,
never a traceback, an exception name or a stuck page. Synthetic values only."""

import asyncio
import json
import os
import tempfile

import pytest

_TMP = tempfile.mkdtemp()
os.environ["TINYFISH_API_KEYS"] = "sk-test-not-a-real-key"
os.environ["DEALDOST_DB"] = os.path.join(_TMP, "t.db")
os.environ["DEALDOST_MCP_SECRET"] = "test-secret"
os.environ["DEALDOST_WEBHOOK_TOKEN"] = "test-token"
os.environ["DEALDOST_PUBLIC_URL"] = "https://results.test"

from fastapi.testclient import TestClient  # noqa: E402

from price_service import main  # noqa: E402
from price_service.tinyfish import AgentOutcome, TinyFishError  # noqa: E402

BAD_WORDS = ("Traceback", "Exception", "Error(", "KeyError", "TypeError", "ValueError", "NoneType", "pydantic",
             "validation error", "Internal Server Error")


def clean(text: str) -> None:
    import re
    text = re.sub(r"(?s)<script>.*?</script>", "", text)   # the page's own JS is not user-facing text
    for w in BAD_WORDS:
        assert w not in text, f"user-facing text leaks {w!r}: {text[:300]}"


class DownTF:
    """TinyFish completely unavailable."""
    async def search(self, *a, **k):
        raise TinyFishError("search: every TinyFish key is resting", key_problem=True)

    async def fetch(self, *a, **k):
        raise TinyFishError("fetch: HTTP 503", transient=True)

    async def agent(self, *a, **k):
        return AgentOutcome(status="HTTP_ERROR", error="every TinyFish key is resting")

    async def create_monitor(self, *a, **k):
        raise TinyFishError("create monitor: HTTP 500", transient=True)

    async def delete_monitor(self, *a, **k):
        raise TinyFishError("delete monitor: HTTP 500", transient=True)

    async def update_monitor_webhook(self, *a, **k):
        raise TinyFishError("update monitor: HTTP 500", transient=True)


class CrashTF(DownTF):
    """Code inside the client blows up with something unexpected."""
    async def search(self, *a, **k):
        raise KeyError("results")

    async def fetch(self, *a, **k):
        raise TypeError("'NoneType' object is not subscriptable")

    async def agent(self, *a, **k):
        raise RuntimeError("boom")


@pytest.fixture(autouse=True)
def fake_tinyfish():
    tf = DownTF()
    main.dd.tf = tf
    main.dd.pipeline.tf = tf
    main.dd.active.clear()
    yield tf


async def call(tool, **kw) -> str:
    out = await getattr(main, tool)(**kw)
    assert isinstance(out, str)
    json.loads(out)          # always valid JSON for Hermes
    clean(out)
    return out


# ---- MCP tools with hostile or broken input ---------------------------------------------------------------

@pytest.mark.parametrize("kw", [
    {"brand": "", "model": ""},
    {"brand": "Apple", "model": "iPhone"},                       # ambiguous: asks a question
    {"brand": "Apple", "model": "iPhone 16", "storage_gb": "lots"},
    {"brand": "Apple", "model": "iPhone 16", "storage_gb": "128", "pincode": "12"},
    {"brand": "Apple", "model": "iPhone 16", "storage_gb": "128", "budget": "cheap"},
    {"brand": "4111 1111 1111 1111", "model": "x"},
    {"brand": "Apple", "model": "iPhone 16", "storage_gb": "128", "colour": "🙂" * 50},
])
async def test_check_price_bad_input_never_errors(kw):
    out = json.loads(await call("check_price", chat_id="whatsapp:t1", **kw))
    assert out.get("reply") or out.get("message") or out.get("question")


async def test_check_price_with_tinyfish_down_reports_every_store():
    main.dd.pipeline._cache_off = True
    out = json.loads(await call("check_price", chat_id="whatsapp:down", brand="Acme", model="Phone 9", storage_gb="128"))
    s = out.get("reply") or out.get("message")
    assert s
    for name in ("Amazon", "Flipkart", "Croma", "Reliance"):
        assert name in s, s


async def test_check_price_with_crashing_client():
    tf = CrashTF()
    main.dd.tf = tf
    main.dd.pipeline.tf = tf
    out = json.loads(await call("check_price", chat_id="whatsapp:crash", brand="Acme", model="Phone 8", storage_gb="64"))
    assert out.get("reply") or out.get("message")
    await asyncio.sleep(0.2)
    assert "whatsapp:crash" not in main.dd.active      # not stuck "still checking"


@pytest.mark.parametrize("kw", [
    {"pincode": "abc"}, {"pincode": "0000000"}, {"pincode": "600001"},
    {"cards": ["HDFC credit"]}, {"cards": [{"bank": "", "type": "platinum"}]}, {"cards": [{"foo": 1}]},
    {"cards": [{"bank": "4111111111111111", "type": "credit"}]}, {"cards": "HDFC"}, {"cards": []},
    {"cards": [{"bank": "hdfc bank", "type": "Credit Card"}, {"bank": "SBI", "type": "debit"}]},
])
async def test_save_profile_bad_input(kw):
    await call("save_profile", chat_id="whatsapp:p1", **kw)


async def test_profile_and_cards_for_new_user():
    await call("get_profile", chat_id="whatsapp:new")
    await call("list_cards", chat_id="whatsapp:new")
    await call("list_tracks", chat_id="whatsapp:new")


@pytest.mark.parametrize("kw", [
    {"target_price": "abc"}, {"target_price": "₹65,000"}, {"target_price": "-5"},
    {"target_price": "65000", "retailer": "nowhere"}, {"target_price": "65000", "run_id": "not-a-run"},
])
async def test_track_price_bad_input(kw):
    await call("track_price", chat_id="whatsapp:t2", **kw)


@pytest.mark.parametrize("tid", [999, -1, "7", "abc"])
async def test_stop_tracking_bad_id(tid):
    await call("stop_tracking", chat_id="whatsapp:t3", track_id=tid)


async def test_forget_unknown_user_and_twice():
    await call("forget_me", chat_id="whatsapp:ghost")
    await call("forget_me", chat_id="whatsapp:ghost")


# ---- public web ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("path", [
    "/", "/healthz", "/r/nothex", "/r/" + "0" * 32, "/r/" + "0" * 32 + ".json", "/r/" + "0" * 32 + ".csv",
    "/r/" + "0" * 32 + "/fragment", "/r/../../etc/passwd", "/r/" + "z" * 5000, "/nope",
])
def test_web_never_shows_a_stack_trace(path):
    c = TestClient(main.web, raise_server_exceptions=False)
    r = c.get(path)
    assert r.status_code < 500, (path, r.status_code)
    clean(r.text)


@pytest.mark.parametrize("body", [b"", b"not json", b"[]", b'{"outcome": "changed"}',
                                  b'{"fetch_monitor_id": "m1", "outcome": "changed", "results": "x"}'])
def test_webhook_garbage(body):
    c = TestClient(main.web, raise_server_exceptions=False)
    assert c.post("/hooks/tinymonitor/wrong", content=body).status_code in (401, 403, 404)
    r = c.post("/hooks/tinymonitor/test-token", content=body, headers={"Content-Type": "application/json"})
    assert r.status_code < 500, r.text
    clean(r.text)


TECH_WORDS = ("TinySearch", "TinyFetch", "HTTP", "timeout", "agent could not", "key", "resting", "exception")


async def test_all_stores_down_gives_one_plain_sentence():
    out = json.loads(await call("check_price", chat_id="whatsapp:plain", brand="Acme", model="Phone 7", storage_gb="32"))
    s = out["reply"]
    assert "couldn't reach the stores" in s
    for name in ("Amazon", "Flipkart", "Croma", "Reliance"):
        assert name in s
    for w in TECH_WORDS:
        assert w not in s.split("⏳")[0], (w, s)


async def test_unchanged_final_result_is_not_sent_twice():
    main.dd.store.lease_alerts(lease_s=0)   # clear anything earlier tests queued
    await call("check_price", chat_id="whatsapp:dup", brand="Acme", model="Phone 6", storage_gb="16")
    await asyncio.sleep(0.3)
    msgs = [a["message"] for a in main.dd.store.lease_alerts() if a["chat_id"] == "whatsapp:dup"]
    assert all("Checking" in m for m in msgs) and len(msgs) <= 1, msgs   # only the "Checking…" note


async def test_crash_after_quick_answer_closes_page_and_tells_user(monkeypatch):
    from price_service.models import PriceCheckRun

    orig = main.dd.pipeline.run

    async def run_then_crash(chat_id, spec, pin, cards, *, emit, run_id, **kw):
        async def emit_prelim_only(ev):
            if ev.get("type") != "done":
                await emit(ev)
        await orig(chat_id, spec, pin, cards, emit=emit_prelim_only, run_id=run_id, **kw)
        run = PriceCheckRun.model_validate_json(main.dd.store.get_run_json(run_id))
        run.state = "running"
        main.dd.store.save_run(run)
        await emit({"type": "preliminary", "run_id": run_id})
        await asyncio.sleep(0.05)
        raise RuntimeError("synthetic crash in phase B")

    monkeypatch.setattr(main.dd.pipeline, "run", run_then_crash)
    await call("save_profile", chat_id="whatsapp:boom", cards=[{"bank": "HDFC", "type": "credit"}])
    out = json.loads(await call("check_price", chat_id="whatsapp:boom", brand="Acme", model="Phone 5", storage_gb="8"))
    assert out["ok"] and not out["final"]
    await asyncio.sleep(0.3)
    run = json.loads(main.dd.store.get_run_json(out["run_id"]))
    assert run["state"] != "running"
    msgs = [a["message"] for a in main.dd.store.lease_alerts() if a["chat_id"] == "whatsapp:boom"]
    assert any("still stand" in m for m in msgs), msgs
    for m in msgs:
        clean(m)


async def test_tool_crash_returns_polite_sentence(monkeypatch):
    def broken(*a, **k):
        raise ZeroDivisionError("synthetic")
    monkeypatch.setattr(main.dd, "get_profile", broken)
    out = json.loads(await call("get_profile", chat_id="whatsapp:x"))
    assert out == {"ok": False, "message": "Sorry, I'm having a little trouble right now. Please try again in a few minutes. 🙏"}
