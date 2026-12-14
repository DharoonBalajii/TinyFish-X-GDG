"""Key pool: two active keys share the browsers, a third waits as fallback and takes over when one is refused.
Synthetic keys and responses only; no network."""

import asyncio
import json

import httpx
import pytest

from price_service.tinyfish import TinyFish


def make(handler) -> TinyFish:
    tf = TinyFish(["key-a", "key-b", "key-c"], active=2, slots_per_key=2)
    for k in tf.keys:
        k.client = httpx.AsyncClient(transport=httpx.MockTransport(handler), headers=k.client.headers)
    return tf


def sse(*events) -> bytes:
    return "".join(f"data: {json.dumps(e)}\n\n" for e in events).encode()


async def test_two_active_one_fallback():
    tf = make(lambda r: httpx.Response(200, json={"results": []}))
    roles = [s["role"] for s in tf.status()]
    assert roles == ["active", "active", "fallback"]
    assert tf.capacity == 4


async def test_refused_key_falls_back_for_search():
    seen = []

    def handler(req: httpx.Request):
        key = req.headers["X-API-Key"]
        seen.append(key)
        if key == "key-a":
            return httpx.Response(402, json={"error": {"message": "insufficient credits"}})
        return httpx.Response(200, json={"results": [{"url": "https://x.test/p"}]})

    tf = make(handler)
    res = await tf.search("synthetic phone")
    assert res and seen == ["key-a", "key-b"]
    # key-a rests, so the fallback key-c joins the active set
    assert [s["role"] for s in tf.status()] == ["resting", "active", "active"]
    await tf.search("again")
    assert seen[-1] == "key-b"


async def test_agent_moves_to_next_key_when_refused():
    def handler(req: httpx.Request):
        if req.headers["X-API-Key"] == "key-a":
            return httpx.Response(401, json={"error": {"message": "bad key"}})
        return httpx.Response(200, content=sse({"type": "STARTED", "run_id": "r1"},
                                               {"type": "COMPLETE", "status": "COMPLETED", "result": {"ok": 1}}))

    tf = make(handler)
    out = await tf.agent("https://x.test", "goal", deadline_s=30)
    assert out.status == "COMPLETED" and out.result == {"ok": 1} and out.key_id != tf.keys[0].id


async def test_agents_spread_over_both_active_keys():
    started = {"key-a": 0, "key-b": 0, "key-c": 0}
    peak = {"key-a": 0, "key-b": 0, "key-c": 0}
    live = {"key-a": 0, "key-b": 0, "key-c": 0}

    async def handler(req: httpx.Request):
        k = req.headers["X-API-Key"]
        started[k] += 1
        live[k] += 1
        peak[k] = max(peak[k], live[k])
        await asyncio.sleep(0.05)
        live[k] -= 1
        return httpx.Response(200, content=sse({"type": "COMPLETE", "status": "COMPLETED", "result": {}}))

    tf = make(handler)
    outs = await asyncio.gather(*[tf.agent("https://x.test", "g", deadline_s=10) for _ in range(4)])
    assert all(o.status == "COMPLETED" for o in outs)
    assert started["key-a"] == 2 and started["key-b"] == 2 and started["key-c"] == 0
    assert peak["key-a"] <= 2 and peak["key-b"] <= 2


async def test_all_keys_refused_reports_error():
    tf = make(lambda r: httpx.Response(403, json={"error": {"message": "forbidden"}}))
    with pytest.raises(Exception):
        await tf.search("x")
    out = await tf.agent("https://x.test", "g", deadline_s=10)
    assert out.status == "HTTP_ERROR"
