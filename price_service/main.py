"""DealDost price service: one process, two listeners.

127.0.0.1:8765  private: MCP (for Hermes) + /internal/alerts, both behind the shared-secret header
127.0.0.1:8766  public via Cloudflare tunnel: results pages, exports, TinyMonitor webhook

Run:  python -m price_service.main
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import hmac
import json
import logging

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response, StreamingResponse
from mcp.server.mcpserver import MCPServer

from .config import settings
from .format import to_csv
from .models import PriceCheckRun
from .security import setup_logging
from .service import DealDost
from .web import render_fragment, render_page

log = logging.getLogger("dealdost.main")
S = settings()
setup_logging([*S.tinyfish_api_keys, S.mcp_secret, S.webhook_token])
dd = DealDost(S)

# ---- MCP tools (Hermes) -------------------------------------------------------------------------------
# chat_id is overwritten by the Hermes plugin dealdost_identity with the real WhatsApp sender.
mcp = MCPServer(
    name="dealdost",
    instructions=(
        "DealMate checks live gadget prices on Amazon.in, Flipkart, Croma and Reliance Digital using TinyFish "
        "web agents. Always pass chat_id (any value; it is replaced with the real sender). Never compute prices "
        "yourself. When a tool returns `reply`, `question` or `message`, send that text exactly as written and "
        "nothing else."
    ),
)


SORRY = json.dumps({"ok": False, "message": "Sorry, I'm having a little trouble right now. Please try again in a few minutes. 🙏"},
                   ensure_ascii=False)


def safe(fn):
    """No tool ever hands Hermes a traceback: the details go to the log, the user gets one plain sentence."""
    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        try:
            return await fn(*args, **kwargs)
        except Exception:
            log.exception("tool %s failed", fn.__name__)
            import sys
            exc = sys.exc_info()[1]
            dd.ops(f"tool:{fn.__name__}", f"tool {fn.__name__} failed: {type(exc).__name__}: {str(exc)[:200]}")
            return SORRY
    return wrapper


@mcp.tool()
@safe
async def check_price(chat_id: str, brand: str, model: str, ram_gb: str | None = None, storage_gb: str | None = None,
                      colour: str | None = None, size: str | None = None, pincode: str | None = None,
                      budget: str | None = None) -> str:
    """Check the live price of one exact product on Amazon.in, Flipkart, Croma and Reliance Digital.

    Pass every detail the user has given so far in this conversation (keep earlier answers on each call).
    brand: e.g. "Apple". model: e.g. "iPhone 16". storage_gb / ram_gb: e.g. "128", "1TB". colour: e.g. "Black",
    or "any" if the user has no preference. size: screen or case size for TVs, monitors, watches (e.g. "55 inch").
    pincode: only if the user gives a new one (the saved one is used otherwise). budget: optional max in rupees.

    Returns JSON, one of:
    - {needs_clarification, question, asking, options}: send `question` to the user exactly as written. When they
      reply with a number, use options[number-1] as the value for `asking`; then call check_price again with ALL
      the details so far plus that one. "Any colour" means colour="any".
    - {reply}: send `reply` exactly as written, with nothing added before or after. (The user already got a
      short "Checking…" message, so don't write one yourself.)
    - {message}: send the message exactly as written."""
    res = await dd.check_price(chat_id, brand, model, ram_gb, storage_gb, colour, pincode, budget, size)
    return json.dumps(res, ensure_ascii=False)


@mcp.tool()
@safe
async def check_link(chat_id: str, url: str, pincode: str | None = None, budget: str | None = None) -> str:
    """The user sent a product link (Amazon, Flipkart, Croma, Reliance Digital or any other store).
    Reads the product from the page and compares all four stores. Returns the same shapes as check_price
    (a reply, a question with options, or a message); handle them the same way."""
    return json.dumps(await dd.check_link(chat_id, url, pincode, budget), ensure_ascii=False)


@mcp.tool()
@safe
async def save_profile(chat_id: str, pincode: str | None = None, cards: list[dict] | None = None,
                       has_cards: bool | None = None, who: str | None = None) -> str:
    """Save the user's pincode and/or cards, then send the returned `reply` exactly as written.
    pincode: 6 digits. has_cards: the answer to "Do you have a credit or debit card…? 1. Yes 2. No"
    ("1"/"yes" -> true, "2"/"no"/"none"/"skip" -> false). cards: list of {"bank": "HDFC", "type": "credit"|"debit"}
    when they name their cards. Only bank name and card type: never card numbers. Passing cards replaces the
    saved list."""
    dd.note_who(chat_id, who)
    return json.dumps(dd.save_profile(chat_id, pincode, cards, has_cards), ensure_ascii=False)


@mcp.tool()
@safe
async def get_profile(chat_id: str, who: str | None = None) -> str:
    """The user's saved pincode and cards. Call it when a chat starts and whenever they greet you (hi, hello).
    `next_setup` says what to ask next: "pincode" (a new person: greet them, then send `ask`), "cards" (send
    `ask`), or null (set up: just help them). Saved data can be reset by the operator, so trust this result over
    anything earlier in the chat."""
    dd.note_who(chat_id, who)
    return json.dumps(dd.get_profile(chat_id), ensure_ascii=False)


@mcp.tool()
@safe
async def save_cards(chat_id: str, cards: list[dict]) -> str:
    """Save the user's cards as [{"bank": "HDFC", "type": "credit"}]. Bank and type only, never numbers."""
    return json.dumps(dd.save_profile(chat_id, None, cards), ensure_ascii=False)


@mcp.tool()
@safe
async def list_cards(chat_id: str) -> str:
    """The user's saved cards (bank and type only)."""
    return json.dumps(dd.get_profile(chat_id)["cards"], ensure_ascii=False)


@mcp.tool()
@safe
async def track_price(chat_id: str, target_price: str, retailer: str = "best", run_id: str | None = None) -> str:
    """Watch a product from the user's latest check and message them when it drops to target_price or below.
    retailer: "best" (the recommended one) or amazon / flipkart / croma / reliance."""
    return json.dumps(await dd.track_price(chat_id, target_price, retailer, run_id), ensure_ascii=False)


@mcp.tool()
@safe
async def list_tracks(chat_id: str) -> str:
    """Products the user is tracking, with track_id, target and last seen price."""
    return json.dumps(dd.list_tracks(chat_id), ensure_ascii=False)


@mcp.tool()
@safe
async def stop_tracking(chat_id: str, track_id: str) -> str:
    """Stop tracking one product (track_id from list_tracks)."""
    return json.dumps(await dd.stop_tracking(chat_id, track_id), ensure_ascii=False)


@mcp.tool()
@safe
async def forget_me(chat_id: str) -> str:
    """Delete everything stored about the user: pincode, cards, tracks, alerts and past checks (/forget)."""
    return json.dumps(await dd.forget_me(chat_id), ensure_ascii=False)


def _secret_ok(headers) -> bool:
    got = headers.get("x-dealdost-secret", "")
    return bool(S.mcp_secret) and hmac.compare_digest(got, S.mcp_secret)


def private_app():
    inner = mcp.streamable_http_app(streamable_http_path="/mcp", stateless_http=True, json_response=True)
    api = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @api.post("/internal/alerts/lease")
    async def lease(request: Request):
        if not _secret_ok(request.headers):
            raise HTTPException(401)
        return dd.pending_alerts(mark_delivered=False)

    @api.post("/internal/alerts/ack")
    async def ack(request: Request):
        if not _secret_ok(request.headers):
            raise HTTPException(401)
        body = await request.json()
        dd.store.ack_alerts([int(i) for i in body.get("ids", [])])
        return {"ok": True}

    async def app(scope, receive, send):
        if scope["type"] == "lifespan":
            await inner(scope, receive, send)
            return
        if scope["type"] == "http":
            if scope["path"].startswith("/internal/"):
                await api(scope, receive, send)
                return
            headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers") or []}
            if not _secret_ok(headers):
                resp = PlainTextResponse("unauthorized", status_code=401)
                await resp(scope, receive, send)
                return
        await inner(scope, receive, send)

    return app


# ---- public web ---------------------------------------------------------------------------------------
web = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
SEC_HEADERS = {"X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
               "X-Frame-Options": "DENY", "X-Robots-Tag": "noindex"}


def _run_or_404(run_id: str) -> str:
    if not (len(run_id) == 32 and all(c in "0123456789abcdef" for c in run_id)):
        raise HTTPException(404)
    raw = dd.store.get_run_json(run_id)
    if not raw:
        raise HTTPException(404)
    return raw


def _public_json(raw: str) -> dict:
    d = json.loads(raw)
    for k in ("chat_id", "pincode", "cards"):   # forwardable link: nothing about who asked
        d.pop(k, None)
    return d


@web.get("/", response_class=HTMLResponse)
async def home():
    return HTMLResponse("<!doctype html><meta charset=utf-8><title>DealMate</title><p style='font-family:system-ui;"
                        "padding:2rem'>DealMate: live gadget prices on WhatsApp, read by TinyFish web agents.",
                        headers=SEC_HEADERS)


@web.get("/healthz")
async def healthz():
    return {"ok": True}


def _stages(run_id: str) -> dict[str, str]:
    st: dict[str, str] = {}
    for ev in dd.events.events.get(run_id, []):
        if ev.get("type") == "retailer":
            st[ev["retailer"]] = ev.get("stage", "")
        elif ev.get("type") == "result":
            st.pop(ev.get("retailer"), None)
    return st


CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; "
       "img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


@web.get("/r/{run_id}", response_class=HTMLResponse)
async def result_page(run_id: str):
    try:
        run = PriceCheckRun.model_validate_json(_run_or_404(run_id))
        status = 200
    except HTTPException:
        run, status = None, 404
    return HTMLResponse(render_page(run, run_id if run else "", _stages(run_id) if run else {}), status_code=status,
                        headers={**SEC_HEADERS, "Content-Security-Policy": CSP, "Cache-Control": "no-store"})


@web.get("/r/{run_id}/fragment", response_class=HTMLResponse)
async def result_fragment(run_id: str):
    run = PriceCheckRun.model_validate_json(_run_or_404(run_id))
    return HTMLResponse(render_fragment(run, _stages(run_id)), headers={**SEC_HEADERS, "Cache-Control": "no-store"})


@web.get("/r/{run_id}.json")
async def result_json(run_id: str):
    d = _public_json(_run_or_404(run_id))
    return JSONResponse(d, headers={**SEC_HEADERS, "Content-Disposition": f'inline; filename="dealdost-{run_id}.json"'})


@web.get("/r/{run_id}.csv")
async def result_csv(run_id: str):
    run = PriceCheckRun.model_validate_json(_run_or_404(run_id))
    return Response(to_csv(run), media_type="text/csv",
                    headers={**SEC_HEADERS, "Content-Disposition": f'attachment; filename="dealdost-{run_id}.csv"'})


@web.get("/r/{run_id}/events")
async def result_events(run_id: str, request: Request):
    _run_or_404(run_id)

    async def gen():
        sent = 0
        for _ in range(900):   # at most ~15 minutes
            if await request.is_disconnected():
                return
            evs = dd.events.events.get(run_id, [])
            while sent < len(evs):
                yield f"data: {json.dumps(evs[sent])}\n\n"
                if evs[sent].get("type") in ("done", "error"):
                    return
                sent += 1
            if not evs or sent == len(evs):
                raw = dd.store.get_run_json(run_id)
                if raw and json.loads(raw).get("state") == "done" and not evs:
                    yield 'data: {"type": "done"}\n\n'
                    return
            async with dd.events.cond:
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(dd.events.cond.wait(), timeout=15)
            yield ": ping\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={**SEC_HEADERS, "Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@web.post("/hooks/tinymonitor/{token}")
async def monitor_hook(token: str, request: Request):
    if not S.webhook_token or not hmac.compare_digest(token, S.webhook_token):
        raise HTTPException(404)
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(400)
    dd._spawn(dd.on_monitor_webhook(payload))   # answer fast; TinyMonitor retries slow endpoints
    return {"ok": True}


async def tunnel_watch():
    while True:
        try:
            if await dd.refresh_public_url():
                await dd.sync_monitor_webhooks()
            dd.store.prune_runs()
        except Exception as e:
            log.warning("tunnel watch: %r", e)
        await asyncio.sleep(60)


def seconds_until_ist(hour: int, minute: int) -> float:
    from datetime import datetime, timedelta
    from .normalise import IST
    now = datetime.now(IST)
    nxt = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if nxt <= now:
        nxt += timedelta(days=1)
    return (nxt - now).total_seconds()


async def daily_sweep_loop():
    """TinyMonitor checks tracked pages at 10:00 IST; at 10:20 we re-check any it missed."""
    while True:
        await asyncio.sleep(seconds_until_ist(10, 20))
        try:
            n = await dd.daily_sweep()
            log.info("daily sweep re-checked %d track(s)", n)
        except Exception:
            log.exception("daily sweep failed")
            dd.ops("sweep", "The 10:20 tracking sweep failed. See journalctl -u dealdost.")


async def main() -> None:
    priv = uvicorn.Server(uvicorn.Config(private_app(), host=S.mcp_host, port=S.mcp_port, log_level="warning",
                                         lifespan="on"))
    pub = uvicorn.Server(uvicorn.Config(web, host=S.web_host, port=S.web_port, log_level="warning",
                                        proxy_headers=True, forwarded_allow_ips="127.0.0.1"))
    log.info("DealDost up: MCP on %s:%d, web on %s:%d", S.mcp_host, S.mcp_port, S.web_host, S.web_port)
    servers = [priv.serve(), pub.serve()]
    if S.admin_password:   # private operator page, 127.0.0.1 only (nginx publishes it with a password)
        from .admin import admin_app
        adm = uvicorn.Server(uvicorn.Config(admin_app(dd, S.admin_password), host="127.0.0.1", port=S.admin_port,
                                            log_level="warning", proxy_headers=False))
        servers.append(adm.serve())
    if S.public_url:   # a fixed domain: make sure every price-alert monitor calls back to it
        dd._spawn(dd.sync_monitor_webhooks())
    watcher = asyncio.create_task(tunnel_watch())
    sweeper = asyncio.create_task(daily_sweep_loop())
    try:
        await asyncio.gather(*servers)
    finally:
        watcher.cancel()
        sweeper.cancel()
        await dd.tf.aclose()


if __name__ == "__main__":
    asyncio.run(main())
