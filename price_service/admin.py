"""Operator admin page: every check, price alert and user, with CSV and JSON exports.

Private: listens on 127.0.0.1 only and asks for a password (HTTP Basic). On the VPS, nginx publishes it at
https://api.dhelix.site/dealmate-admin/ with a request limit. It is never linked from WhatsApp or the results page.
All links are relative, so the page works under any path prefix. No scripts.
"""

from __future__ import annotations

import base64
import csv
import hashlib
import hmac
import io
import json
import time
from collections import defaultdict
from html import escape

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response

from .format import SHORT, clock, to_csv
from .models import PriceCheckRun, ProductSpec
from .normalise import inr
from .web import CSS as BASE_CSS

ADMIN_CSS = BASE_CSS + r"""
.stats { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 11rem), 1fr)); gap: 0;
  border: var(--rule-bar) solid var(--color-ink); background: var(--color-paper-3); }
.stat { padding: var(--space-sm) var(--space-md); border-left: var(--rule-hair) solid var(--color-rule); display: grid; gap: var(--space-3xs); }
.stat:first-child { border-left: 0; }
.stat b { font-size: var(--text-2xl); letter-spacing: var(--tracking-display); }
.stat span { color: var(--color-muted); font-size: var(--text-sm); }
section { display: grid; gap: var(--space-sm); }
.sec-head { display: flex; flex-wrap: wrap; align-items: baseline; justify-content: space-between; gap: var(--space-xs); }
.scroll { overflow-x: auto; border: var(--rule-bar) solid var(--color-ink); background: var(--color-paper-3); }
table { border-collapse: collapse; width: 100%; font-size: var(--text-sm); }
th, td { text-align: left; padding: var(--space-xs) var(--space-sm); border-top: var(--rule-hair) solid var(--color-rule); vertical-align: top; }
th { font-weight: 800; border-top: 0; border-bottom: var(--rule-bar) solid var(--color-ink); white-space: nowrap; }
td.num { text-align: right; white-space: nowrap; }
td .cell-links { display: flex; gap: var(--space-xs); flex-wrap: wrap; }
.st { white-space: nowrap; }
.st-ok { color: var(--color-success); } .st-bad { color: var(--color-error); } .st-mid { color: var(--color-muted); }
"""

ST_CLASS = {"ok": "st-ok", "low_confidence": "st-mid", "out_of_stock": "st-mid", "not_found": "st-mid",
            "blocked": "st-bad", "failed": "st-bad", "pending": "st-mid"}
ST_WORD = {"ok": "ok", "low_confidence": "unsure", "out_of_stock": "no stock", "not_found": "not listed",
           "blocked": "bot check", "failed": "failed", "pending": "pending"}


def mask(chat_id: str) -> str:
    """'whatsapp:9198xxxx3509@s.whatsapp.net' -> 'WhatsApp …3509'. Enough to tell people apart, no full number."""
    plat, _, rest = (chat_id or "").partition(":")
    digits = "".join(ch for ch in rest.split("@")[0] if ch.isdigit())
    return f"{plat.capitalize() or 'User'} …{digits[-4:] or '????'}"


def _e(x) -> str:
    return escape("" if x is None else str(x))


def _ist(ts: int | None) -> str:
    if not ts:
        return ""
    return time.strftime("%d %b %H:%M", time.gmtime(ts + 19800))


# ---- data -------------------------------------------------------------------------------------------------

def run_rows(store, limit: int = 300) -> list[dict]:
    out = []
    for row in store._all("SELECT run_id, chat_id, state, json, created_at FROM runs ORDER BY created_at DESC LIMIT ?",
                          (limit,)):
        try:
            run = PriceCheckRun.model_validate_json(row["json"])
        except Exception:
            continue
        by = {r.retailer: r for r in run.results}
        rec = run.recommendation
        w = by.get(rec.lowest_effective) if rec and rec.lowest_effective else None
        out.append({
            "run_id": run.run_id, "user": mask(run.chat_id), "started_at": run.started_at, "finished_at": run.finished_at,
            "state": run.state, "product": run.spec.label(),
            "best_store": w.retailer_label if w else None,
            "best_price": (w.effective_price or w.listed_price) if w else None,
            **{f"{k}_status": by[k].status if k in by else None for k in SHORT},
            **{f"{k}_price": by[k].listed_price if k in by else None for k in SHORT},
        })
    return out


def track_rows(store) -> list[dict]:
    out = []
    for t in store._all("SELECT * FROM tracks ORDER BY id DESC"):
        try:
            label = ProductSpec.model_validate_json(t["spec_json"]).label()
        except Exception:
            label = "?"
        out.append({"id": t["id"], "user": mask(t["chat_id"]), "product": label, "store": t["retailer"],
                    "target": t["target_price"], "last_price": t["last_price"], "last_checked": t["last_checked_at"],
                    "last_alerted_price": t["last_alerted_price"], "active": bool(t["active"]), "url": t["product_url"]})
    return out


def user_rows(store) -> list[dict]:
    cards = defaultdict(list)
    for c in store._all("SELECT chat_id, bank, type FROM cards"):
        cards[c["chat_id"]].append(f"{c['bank']} {c['type']}")
    checks = {r["chat_id"]: r["n"] for r in store._all("SELECT chat_id, COUNT(*) n FROM checks GROUP BY chat_id")}
    tracks = {r["chat_id"]: r["n"] for r in store._all(
        "SELECT chat_id, COUNT(*) n FROM tracks WHERE active=1 GROUP BY chat_id")}
    return [{"user": mask(u["chat_id"]), "joined": _ist(u["created_at"]), "pincode": u["pincode"],
             "cards": ", ".join(cards.get(u["chat_id"], [])), "checks": checks.get(u["chat_id"], 0),
             "alerts": tracks.get(u["chat_id"], 0)}
            for u in store._all("SELECT chat_id, created_at, pincode FROM users ORDER BY created_at DESC")
            if u["chat_id"] != "discord"]


def _csv(rows: list[dict]) -> str:
    buf = io.StringIO()
    if rows:
        w = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    return buf.getvalue()


# ---- page -------------------------------------------------------------------------------------------------

def _table(head: list[str], body: list[str], empty: str) -> str:
    if not body:
        return f'<p class="muted">{_e(empty)}</p>'
    ths = "".join(f"<th scope=col>{_e(h)}</th>" for h in head)
    return f'<div class="scroll"><table><thead><tr>{ths}</tr></thead><tbody>{"".join(body)}</tbody></table></div>'


def render(dd) -> str:
    st = dd.store
    runs, tracks, users = run_rows(st, 100), track_rows(st), user_rows(st)
    day = time.time() - 86400
    checks_today = st._all("SELECT COUNT(*) n FROM checks WHERE ts>=?", (int(day),))[0]["n"]
    queued = st._all("SELECT COUNT(*) n FROM alerts WHERE delivered_at IS NULL")[0]["n"]
    keys = dd.tf.status() if hasattr(dd.tf, "status") else []
    healthy = sum(1 for k in keys if k.get("role") != "resting")

    stats = [(len(users), "people"), (checks_today, "checks in 24 h"), (len(runs), "recent checks"),
             (sum(1 for t in tracks if t["active"]), "active price alerts"), (queued, "messages waiting"),
             (f"{healthy}/{len(keys)}", "TinyFish keys working")]
    stat_html = "".join(f'<div class="stat"><b>{_e(v)}</b><span>{_e(k)}</span></div>' for v, k in stats)

    run_body = []
    for r in runs:
        cells = "".join(
            f'<td class="st {ST_CLASS.get(r[k + "_status"] or "", "")}">'
            f'{_e(inr(r[k + "_price"]) if r[k + "_price"] and r[k + "_status"] in ("ok", "low_confidence") else ST_WORD.get(r[k + "_status"] or "", "n/a"))}</td>'
            for k in SHORT)
        best = f'{_e(r["best_store"])} {_e(inr(r["best_price"]))}' if r["best_store"] else '<span class="muted">none</span>'
        rid = _e(r["run_id"])
        run_body.append(
            f'<tr><td class="num">{_e((r["started_at"] or "")[5:10])} {_e(clock(r["started_at"]))}</td>'
            f'<td>{_e(r["product"])}</td><td>{_e(r["user"])}</td>{cells}<td>{best}</td>'
            f'<td><span class="cell-links"><a href="run/{rid}.csv">.csv</a><a href="run/{rid}.json">.json</a></span></td></tr>')
    track_body = [
        f'<tr><td class="num">#{t["id"]}</td><td>{_e(t["product"])}</td><td>{_e(t["user"])}</td>'
        f'<td>{_e(SHORT.get(t["store"], t["store"]))}</td><td class="num">{_e(inr(t["target"]))}</td>'
        f'<td class="num">{_e(inr(t["last_price"]) if t["last_price"] else "n/a")}</td>'
        f'<td>{_e((t["last_checked"] or "")[5:16].replace("T", " "))}</td><td>{"on" if t["active"] else "stopped"}</td></tr>'
        for t in tracks[:200]]
    user_body = [
        f'<tr><td>{_e(u["user"])}</td><td>{_e(u["joined"])}</td><td>{_e(u["pincode"] or "n/a")}</td>'
        f'<td>{_e(u["cards"] or "none")}</td><td class="num">{u["checks"]}</td><td class="num">{u["alerts"]}</td></tr>'
        for u in users[:500]]
    key_body = [
        f'<tr><td>key {_e(k.get("key"))}</td><td>{_e(k.get("role"))}</td><td class="num">{_e(k.get("busy"))}</td>'
        f'<td>{_e(k.get("last_error") or "")}</td></tr>' for k in keys]

    def sec(title, base, table):
        return (f'<section aria-labelledby="h-{base}"><div class="sec-head"><h2 id="h-{base}">{title}</h2>'
                f'<span class="exports"><a class="btn" href="{base}.csv" aria-label="Download {base} as csv">.csv</a><a class="btn" href="{base}.json" aria-label="Download {base} as json">.json</a>'
                f'</span></div>{table}</section>')

    store_heads = [SHORT[k] for k in SHORT]
    body = (
        f'<div class="head"><h1>DealMate admin</h1><p class="muted">Private operator view. Phone numbers are shortened '
        f'to their last four digits. Updated {_e(time.strftime("%d %b %H:%M", time.gmtime(time.time() + 19800)))} IST; '
        f'reload for the latest.</p></div>'
        f'<div class="stats">{stat_html}</div>'
        + sec("Price checks", "checks", _table(["When", "Product", "User", *store_heads, "Best", "Export"], run_body,
                                               "No checks yet."))
        + sec("Price alerts", "alerts", _table(["Id", "Product", "User", "Store", "Target", "Last price", "Last checked",
                                                "State"], track_body, "No price alerts yet."))
        + sec("People", "users", _table(["User", "Joined", "Pincode", "Cards", "Checks", "Alerts"], user_body,
                                        "Nobody has used DealMate yet."))
        + f'<section aria-labelledby="h-keys"><div class="sec-head"><h2 id="h-keys">TinyFish keys</h2></div>'
        + _table(["Key", "State", "Browsers busy", "Last problem"], key_body, "No keys loaded.") + "</section>"
    )
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" '
            f'content="width=device-width, initial-scale=1"><meta name="robots" content="noindex, nofollow">'
            f'<title>DealMate admin</title><meta name="description" content="Private DealMate operator view: price checks, alerts and people."><style>{ADMIN_CSS}</style></head><body>'
            f'<header class="bar"><div class="container"><span class="wordmark">DealMate</span>'
            f'<span class="muted small">admin</span></div></header>'
            f'<main class="container">{body}</main></body></html>')


# ---- app --------------------------------------------------------------------------------------------------

HEADERS = {"Cache-Control": "no-store", "X-Robots-Tag": "noindex, nofollow", "X-Frame-Options": "DENY",
           "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff",
           "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"}


def admin_app(dd, password: str) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    want = hashlib.sha256(f"admin:{password}".encode()).digest()
    fails: dict[str, list[float]] = defaultdict(list)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        ip = request.headers.get("x-real-ip") or (request.client.host if request.client else "?")
        now = time.time()
        fails[ip] = [t for t in fails[ip] if now - t < 900]
        if len(fails[ip]) >= 10:
            return PlainTextResponse("Too many wrong passwords. Try again in 15 minutes.", status_code=429,
                                     headers=HEADERS)
        ok = False
        auth = request.headers.get("authorization", "")
        if password and auth.lower().startswith("basic "):
            try:
                got = base64.b64decode(auth[6:], validate=True).decode()
                ok = hmac.compare_digest(hashlib.sha256(got.encode()).digest(), want)
            except Exception:
                ok = False
        if not ok:
            if auth:
                fails[ip].append(now)
            return Response("Password needed.", status_code=401,
                            headers={**HEADERS, "WWW-Authenticate": 'Basic realm="DealMate admin", charset="UTF-8"'})
        resp = await call_next(request)
        for k, v in HEADERS.items():
            resp.headers.setdefault(k, v)
        return resp

    @app.get("/", response_class=HTMLResponse)
    async def home():
        return HTMLResponse(render(dd))

    def export(name: str, rows_fn):
        @app.get(f"/{name}.json")
        async def as_json():
            return JSONResponse(rows_fn(), headers={"Content-Disposition": f'attachment; filename="dealmate-{name}.json"'})

        @app.get(f"/{name}.csv")
        async def as_csv():
            return PlainTextResponse(_csv(rows_fn()), media_type="text/csv",
                                     headers={"Content-Disposition": f'attachment; filename="dealmate-{name}.csv"'})

    export("checks", lambda: run_rows(dd.store, 5000))
    export("alerts", lambda: track_rows(dd.store))
    export("users", lambda: user_rows(dd.store))

    def _run(run_id: str) -> PriceCheckRun | None:
        if not run_id.isalnum() or len(run_id) > 64:
            return None
        raw = dd.store.get_run_json(run_id)
        return PriceCheckRun.model_validate_json(raw) if raw else None

    @app.get("/run/{run_id}.json")
    async def run_json(run_id: str):
        run = _run(run_id)
        if not run:
            return PlainTextResponse("Not found.", status_code=404)
        d = json.loads(run.model_dump_json())
        d["chat_id"] = mask(run.chat_id)
        return JSONResponse(d, headers={"Content-Disposition": f'attachment; filename="dealmate-{run_id}.json"'})

    @app.get("/run/{run_id}.csv")
    async def run_csv(run_id: str):
        run = _run(run_id)
        if not run:
            return PlainTextResponse("Not found.", status_code=404)
        return PlainTextResponse(to_csv(run), media_type="text/csv",
                                 headers={"Content-Disposition": f'attachment; filename="dealmate-{run_id}.csv"'})

    return app
