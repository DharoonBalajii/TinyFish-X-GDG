"""Live check of the TinyFish key pool: fallback on a refused key, and 4 agents at once on 2 keys.
Costs a few agent steps (~$0.1-0.3). Run: python scripts/test_keypool_live.py"""
import asyncio, sys, time
sys.path.insert(0, ".")
from price_service.config import settings
from price_service.tinyfish import TinyFish

async def main():
    s = settings()
    real = s.tinyfish_api_keys
    print(f"{len(real)} real keys")
    # 1) a revoked/invalid key first: the pool must fall back without failing the call
    tf = TinyFish(["sk-tinyfish-invalid-for-fallback-test"] + real, active=2)
    t = time.monotonic()
    res = await tf.search("iPhone 16 128GB", include_domains="flipkart.com")
    print(f"search via pool: {len(res)} results in {time.monotonic()-t:.1f}s; roles {[x['role'] for x in tf.status()]}")
    f = await tf.fetch(["https://example.com"])
    print(f"fetch via pool: {len(f.get('results', []))} ok, {len(f.get('errors', []))} errors")
    out = await tf.agent("https://example.com", "Return the page heading as {\"heading\": string}. Do nothing else.", deadline_s=90)
    print(f"agent via pool: {out.status} on key {out.key_id} in {out.seconds}s, result {out.result}")
    await tf.aclose()
    # 2) four agents at once on the two real keys (each account runs 2 browsers)
    tf = TinyFish(real, active=2)
    t0 = time.monotonic(); first_step = {}
    async def one(i):
        def ev(e, i=i):
            if e.get("type") in ("PROGRESS", "STREAMING_URL") and i not in first_step:
                first_step[i] = round(time.monotonic() - t0, 1)
        return await tf.agent("https://example.com", "Return the page heading as {\"heading\": string}. Do nothing else.",
                              deadline_s=120, on_event=ev)
    outs = await asyncio.gather(*[one(i) for i in range(4)])
    for i, o in enumerate(outs):
        print(f"run {i}: {o.status} key {o.key_id} first activity at {first_step.get(i)}s, done {o.seconds}s")
    await tf.aclose()

asyncio.run(main())
