"""Results page /r/{run_id}: rendered on the server (works with scripting off), refreshed live over SSE.

Design: Hallmark app screen, theme Wayfind (see the stamp at the top of CSS).
"""

from __future__ import annotations

from html import escape

from .models import Offer, PriceCheckRun, RetailerResult
from .format import friendly_reason
from .normalise import inr

CSS = r"""/* Hallmark · shape: app screen · genre: modern-minimal · theme: Wayfind (deal 1/3, seed whatsapp-price-checker-results-e605·5db62c00·2026-12-14·r0)
 * nav: top bar, wordmark and two exports · signature: the retailer board, four rows updating in place, and the ink plate with the best price · states: loading, error, empty, running, done · wayfind: platform
 * axes: light/mono/cool · posture: committed · contrast: pass · v2.0.0 */
/* Hallmark · pre-emit critique: P4 H4 E4 S4 R4 V3 · weakest: V, the face is the system mono because the CSP forbids web fonts; borders and weight carry the signage */
/* waive 64: mono is the theme's material (Wayfind sets every glyph in mono) */
:root {
  color-scheme: light;
  --space-3xs: 2px; --space-2xs: 4px; --space-xs: 8px; --space-sm: 12px; --space-md: 16px; --space-lg: 24px; --space-xl: 40px; --space-2xl: 64px;
  --text-xs: 0.75rem; --text-sm: 0.875rem; --text-md: 1rem; --text-lg: 1.2rem; --text-xl: 1.44rem; --text-2xl: 1.728rem; --text-3xl: 2.074rem;
  --dur-micro: 120ms;
  --container: 72rem; --gutter: 40px;
  --color-paper: oklch(95.5% 0.006 250); --color-paper-2: oklch(91% 0.009 250); --color-paper-3: oklch(99.5% 0.005 250);
  --color-ink: oklch(16% 0.014 262); --color-ink-2: oklch(29% 0.014 262); --color-muted: oklch(47% 0.016 260);
  --color-rule: oklch(80% 0.011 250); --color-ink-rule: oklch(34% 0.014 262);
  --color-accent: oklch(51% 0.22 264); --color-accent-2: oklch(81% 0.16 82); --color-accent-ink: oklch(99.5% 0.003 250);
  --color-focus: oklch(51% 0.22 264); --color-error: oklch(52% 0.19 27); --color-success: oklch(50% 0.12 150);
  --font-body: "Chivo Mono", ui-monospace, "SF Mono", Menlo, Consolas, monospace;
  --rule-hair: 1px; --rule-bar: 2px; --tracking-display: -0.03em;
}
*, *::before, *::after { box-sizing: border-box; }
html, body { overflow-x: clip; }
html { scrollbar-color: var(--color-muted) var(--color-paper); }
body { margin: 0; background: var(--color-paper); color: var(--color-ink); font-family: var(--font-body); font-size: var(--text-md);
  line-height: 1.55; font-variant-numeric: tabular-nums; -webkit-font-smoothing: antialiased; }
::selection { background: var(--color-accent-2); color: var(--color-ink); }
:focus-visible { outline: 2px solid var(--color-focus); outline-offset: 2px; }
a { color: inherit; text-decoration-thickness: 1px; text-underline-offset: 0.16em; }
a:hover { color: var(--color-accent); }
h1, h2, h3 { margin: 0; font-weight: 800; letter-spacing: var(--tracking-display); line-height: 1.1; overflow-wrap: break-word; min-width: 0; text-wrap: balance; }
h1 { font-size: var(--text-2xl); max-width: 30ch; } h2 { font-size: var(--text-lg); } h3 { font-size: var(--text-md); }
p { margin: 0; max-width: 70ch; text-wrap: pretty; }
.container { width: 100%; max-width: var(--container); margin-inline: auto; padding-inline: var(--gutter); }
.muted { color: var(--color-muted); }
.visually-hidden { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
.small { font-size: var(--text-sm); }

.bar { border-bottom: var(--rule-bar) solid var(--color-ink); background: var(--color-paper-3); }
.bar .container { display: flex; align-items: center; justify-content: space-between; gap: var(--space-md); min-height: 64px; }
.wordmark { font-weight: 800; font-size: var(--text-lg); letter-spacing: var(--tracking-display); text-decoration: none; }
.exports { display: flex; gap: var(--space-xs); }
.btn { display: inline-flex; align-items: center; justify-content: center; min-height: 40px; padding: 0 var(--space-md);
  border: var(--rule-bar) solid var(--color-ink); background: transparent; color: var(--color-ink); font: inherit; font-weight: 800;
  font-size: var(--text-sm); text-decoration: none; cursor: pointer;
  transition: background-color var(--dur-micro) steps(1), color var(--dur-micro) steps(1); }
.btn:hover { background: var(--color-ink); color: var(--color-paper-3); }
.btn:active { background: var(--color-ink-2); color: var(--color-paper-3); }
.btn-primary { background: var(--color-accent); border-color: var(--color-accent); color: var(--color-accent-ink); min-height: 48px; font-size: var(--text-md); }
.btn-primary:hover { background: var(--color-ink); border-color: var(--color-ink); color: var(--color-accent-ink); }

main { padding-block: var(--space-xl) var(--space-2xl); display: grid; gap: var(--space-xl); }
.head { display: grid; gap: var(--space-xs); }

/* the board: one row per retailer, its state at the right edge */
.board { border: var(--rule-bar) solid var(--color-ink); background: var(--color-paper-3); }
.row { display: grid; grid-template-columns: 12rem minmax(0, 1fr) auto; gap: var(--space-md); align-items: center;
  padding: var(--space-sm) var(--space-md); border-top: var(--rule-hair) solid var(--color-rule); }
.row:first-child { border-top: 0; }
.row .name { font-weight: 800; }
.row .stage { color: var(--color-muted); font-size: var(--text-sm); min-width: 0; overflow-wrap: anywhere; }
.row .state { font-weight: 800; text-align: right; white-space: nowrap; }
.row .price { font-size: var(--text-xl); letter-spacing: var(--tracking-display); }
.row.best { background: var(--color-ink); color: var(--color-paper-3); }
.row.best .stage { color: var(--color-paper-2); }
.row.best .price { color: var(--color-accent-2); }
.tag { display: inline-block; padding: 0 var(--space-xs); border: var(--rule-bar) solid currentColor; font-size: var(--text-sm); font-weight: 500; }
.tag-ok { color: var(--color-success); } .tag-warn { color: var(--color-ink); background: var(--color-accent-2); border-color: var(--color-ink); }
.tag-bad { color: var(--color-error); } .tag-live { color: var(--color-accent); }

/* the plate: best price on ink, figure in amber */
.plate { background: var(--color-ink); color: var(--color-paper-3); border: var(--rule-bar) solid var(--color-ink); padding: var(--space-lg);
  display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: var(--space-lg); align-items: end; }
.plate .figure { font-size: var(--text-3xl); font-weight: 800; color: var(--color-accent-2); letter-spacing: var(--tracking-display); line-height: 1; }
.plate p, .plate li { color: var(--color-paper-2); font-size: var(--text-sm); }
.plate ul { margin: var(--space-sm) 0 0; padding-left: var(--space-md); display: grid; gap: var(--space-2xs); }
.plate .btn-primary:focus-visible { outline-color: var(--color-accent-2); }
.plate .btn-primary:hover { background: var(--color-paper-3); border-color: var(--color-paper-3); color: var(--color-ink); }
.notice { border: var(--rule-bar) solid var(--color-ink); padding: var(--space-md); background: var(--color-paper-2); }

/* the table: horizontal rules only; restacks as labelled blocks on a phone */
.table-wrap { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; font-size: var(--text-sm); }
thead th { text-align: left; font-weight: 500; white-space: nowrap; border-bottom: var(--rule-bar) solid var(--color-ink); padding: var(--space-xs) var(--space-sm) var(--space-xs) 0; }
tbody td { border-bottom: var(--rule-hair) solid var(--color-rule); padding: var(--space-sm) var(--space-sm) var(--space-sm) 0; vertical-align: top; }
td.num, th.num { text-align: right; }
td .basis { color: var(--color-muted); display: block; max-width: 34ch; }
.offers { display: grid; gap: var(--space-xs); }
details { border: var(--rule-bar) solid var(--color-ink); background: var(--color-paper-3); }
summary { cursor: pointer; padding: var(--space-sm) var(--space-md); font-weight: 800; min-height: 44px; display: flex; align-items: center; }
summary:hover { color: var(--color-accent); }
details ol { margin: 0; padding: 0 var(--space-md) var(--space-md) calc(var(--space-md) + 1.5ch); display: grid; gap: var(--space-sm); font-size: var(--text-sm); }
details li p + p { color: var(--color-muted); }
.applied { color: var(--color-success); font-weight: 500; }
footer { border-top: var(--rule-bar) solid var(--color-ink); padding-block: var(--space-lg) var(--space-xl); }
footer .container { display: grid; gap: var(--space-xs); font-size: var(--text-sm); }
.skeleton { height: 1em; background: var(--color-paper-2); }

@media (max-width: 48rem) {
  :root { --gutter: 16px; }
  .row { grid-template-columns: minmax(0, 1fr) auto; }
  .row .stage { grid-column: 1 / -1; grid-row: 2; }
  .plate { grid-template-columns: minmax(0, 1fr); }
  thead { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
  table, tbody, tr, td { display: block; width: 100%; }
  tbody tr { border: var(--rule-bar) solid var(--color-ink); background: var(--color-paper-3); margin-bottom: var(--space-sm); padding: var(--space-xs) var(--space-sm); }
  tbody td { display: grid; grid-template-columns: 9rem minmax(0, 1fr); gap: var(--space-sm); padding: var(--space-2xs) 0; border-bottom: var(--rule-hair) solid var(--color-rule); text-align: left; }
  tbody td:last-child { border-bottom: 0; }
  td.num { text-align: left; }
  tbody td::before { content: attr(data-label); color: var(--color-muted); }
  .bar .container { min-height: 56px; }
  .btn { min-height: 44px; }
  td.wide-only { display: none; }
}
@media (prefers-reduced-motion: reduce) { *, *::before, *::after { transition-duration: 0.01ms !important; animation-duration: 0.01ms !important; } }
"""

STATE_TEXT = {
    "ok": ("Price read", "tag-ok"), "low_confidence": ("Unsure match", "tag-warn"), "out_of_stock": ("Out of stock", "tag-warn"),
    "not_found": ("Not found", "tag-warn"), "blocked": ("Blocked", "tag-bad"), "failed": ("Failed", "tag-bad"),
    "pending": ("Reading", "tag-live"),
}


def _e(x) -> str:
    return escape("" if x is None else str(x))


def _tag(status: str) -> str:
    text, cls = STATE_TEXT.get(status, (status, ""))
    return f'<span class="tag {cls}">{_e(text)}</span>'


def _link(url: str | None, text: str) -> str:
    if not url or not url.startswith("https://"):
        return '<span class="muted">none</span>'
    return f'<a href="{_e(url)}" rel="noopener noreferrer" target="_blank">{_e(text)}</a>'


def _board(run: PriceCheckRun, stages: dict[str, str], running: bool) -> str:
    rows = []
    for r in run.results:
        if r.status in ("ok", "low_confidence") and r.listed_price:
            right = f'<span class="price">{_e(inr(r.effective_price or r.listed_price))}</span>'
        else:
            right = _tag(r.status)
        stage = stages.get(r.retailer) if running else None
        if not stage:
            if r.status == "ok" and not r.offers_read:
                stage = friendly_reason(r)
            elif r.status == "ok":
                stage = f"{len(r.offers)} offers read" + (" (cached)" if r.cached else "")
            else:
                stage = r.reason or ""
        best = " best" if r.retailer == run.recommendation.lowest_effective and not running else ""
        rows.append(f'<div class="row{best}"><span class="name">{_e(r.retailer_label)}</span>'
                    f'<span class="stage">{_e(stage)}</span><span class="state">{right}</span></div>')
    if not rows:
        rows = [f'<div class="row"><span class="name">{n}</span><span class="stage"><span class="skeleton" style="display:block;width:60%"></span></span>'
                f'<span class="state">{_tag("pending")}</span></div>' for n in ("Amazon.in", "Flipkart", "Croma", "Reliance Digital")]
    return f'<section aria-labelledby="board-h"><h2 id="board-h" class="visually-hidden">Retailers</h2><div class="board" aria-live="polite">{"".join(rows)}</div></section>'


def _plate(run: PriceCheckRun) -> str:
    rec = run.recommendation
    by = {r.retailer: r for r in run.results}
    if not rec.lowest_effective:
        msg = ("Still reading. The best price appears here when a retailer confirms one."
               if run.state == "running" else "No retailer confirmed a price for this exact product. See each row for the reason.")
        return f'<div class="notice"><p>{_e(msg)}</p></div>'
    w = by[rec.lowest_effective]
    price = w.effective_price or w.listed_price
    items = []
    if w.basis and w.effective_price and w.effective_price < (w.listed_price or 0):
        items.append(w.basis)
    items += rec.tradeoffs + rec.card_tips
    for o in run.results:
        if o.retailer != w.retailer and o.status == "ok" and (o.effective_price or o.listed_price) == price:
            items.append(f"{o.retailer_label} also {inr(price)}, sold by {o.seller or 'a seller not shown'}")
    if rec.lowest_listed and rec.lowest_listed != rec.lowest_effective:
        l = by[rec.lowest_listed]
        items.append(f"Lowest listed price: {l.retailer_label} at {inr(l.listed_price)}")
    if rec.verify_note:
        items.append(rec.verify_note)
    lis = "".join(f"<li>{_e(i)}</li>" for i in items)
    label = f" ({_e(w.effective_label)})" if w.effective_label else ""
    btn = (f'<a class="btn btn-primary" href="{_e(w.product_url)}" rel="noopener noreferrer" target="_blank">Open on {_e(w.retailer_label)}</a>'
           if w.product_url else "")
    return (f'<section class="plate" aria-labelledby="best-h"><div><h2 id="best-h">Best price: {_e(w.retailer_label)}{label}</h2>'
            f'<p class="figure">{_e(inr(price))}</p><ul>{lis}</ul></div><div>{btn}</div></section>')


NA = '<span class="muted">n/a</span>'


def _match(c: float) -> str:
    return "Exact model" if c >= 0.85 else f"Close match ({c:.2f})"


def _cell(label: str, value: str, cls: str = "") -> str:
    c = f' class="{cls}"' if cls else ""
    return f'<td data-label="{_e(label)}"{c}>{value}</td>'


def _table(run: PriceCheckRun) -> str:
    body = []
    for r in run.results:
        eff = ""
        if r.effective_price:
            eff = f"{_e(inr(r.effective_price))}<span class='basis'>{_e(r.basis or '')}</span>"
        delivery = _e(r.delivery_estimate) if r.delivery_estimate else '<span class="muted">not shown</span>'
        if r.delivery_estimate and not r.delivery_for_pincode:
            delivery += '<span class="basis">site default location</span>'
        stock = {"in_stock": "In stock", "out_of_stock": "Out of stock"}.get(r.availability or "", "Unknown")
        body.append("<tr>" + "".join([
            _cell("Retailer", f"<strong>{_link(r.product_url, r.retailer_label) if r.product_url else _e(r.retailer_label)}</strong><br>{_tag(r.status)}"),
            _cell("Listed", _e(inr(r.listed_price)) if r.listed_price else NA, "num"),
            _cell("MRP", _e(inr(r.mrp)) if r.mrp else NA, "num"),
            _cell("Discount", f"{r.discount_pct:g}%" if r.discount_pct is not None else NA, "num"),
            _cell("Effective", eff or NA),
            _cell("Seller", _e(r.seller or "not shown")),
            _cell("Stock", _e(stock)),
            _cell("Delivery", delivery),
            _cell("Match", _e(_match(r.match_confidence)), "wide-only"),
            _cell("Page", _link(r.product_url, "Open"), "wide-only"),
            _cell("Read at", _e((r.retrieved_at or "")[11:16] + " IST") + (" (cached)" if r.cached else "")),
        ]) + "</tr>")
    heads = ["Retailer", "Listed", "MRP", "Discount", "Effective price", "Seller", "Stock", "Delivery", "Match", "Page", "Read at"]
    num = {"Listed", "MRP", "Discount"}
    th = "".join(f'<th scope="col"{" class=num" if h in num else ""}>{h}</th>' for h in heads)
    return (f'<section aria-labelledby="cmp-h"><h2 id="cmp-h">Comparison</h2><div class="table-wrap">'
            f'<table><thead><tr>{th}</tr></thead><tbody>{"".join(body)}</tbody></table></div></section>')


def _offer_li(o: Offer) -> str:
    if o.eligible and o.discount:
        status = f'<span class="applied">Applies: {inr(o.discount)} off</span>'
    else:
        status = _e(o.note or "Not applied")
    return f"<li><p>{_e(o.raw_text)}</p><p>{status}</p></li>"


def _offers(run: PriceCheckRun) -> str:
    blocks = []
    for r in run.results:
        if not r.offers:
            continue
        lis = "".join(_offer_li(o) for o in r.offers)
        blocks.append(f"<details><summary>{_e(r.retailer_label)}: {len(r.offers)} offers, word for word</summary><ol>{lis}</ol></details>")
    if not blocks:
        return ""
    return f'<section aria-labelledby="off-h" class="offers"><h2 id="off-h">Bank offers as shown</h2>{"".join(blocks)}</section>'


def render_live(run: PriceCheckRun, stages: dict[str, str]) -> str:
    running = run.state == "running"
    when = (run.finished_at or run.started_at or "")
    status = "Checking now" if running else f"Checked {when[:10]} at {when[11:16]} IST"
    sub = []   # this page can be forwarded: never show the pincode or which cards someone holds
    if run.pincode:
        sub.append("Delivery checked for the asker's pincode.")
    sub.append("Bank offers matched to their saved cards." if run.cards else "No cards saved.")
    head = (f'<div class="head"><h1>{_e(run.spec.label())}</h1>'
            f'<p class="muted">{_e(status)}. {_e(" ".join(sub))}</p></div>')
    return head + _board(run, stages, running) + _plate(run) + _table(run) + _offers(run)


SCRIPT = r"""
(function () {
  var id = document.body.getAttribute('data-run');
  var live = document.getElementById('live');
  if (!live || live.getAttribute('data-state') === 'done') return;
  var pending = null, poll = null, lastEvent = Date.now();
  function refresh() {
    fetch('/r/' + id + '/fragment', {cache: 'no-store'}).then(function (r) {
      if (!r.ok) throw new Error(r.status);
      return r.text();
    }).then(function (html) {
      var tmp = document.createElement('div'); tmp.innerHTML = html;
      var next = tmp.firstElementChild;
      if (next) { live.replaceWith(next); live = next; }
      if (live.getAttribute('data-state') === 'done') stop();
    }).catch(function () {});
  }
  function soon() { lastEvent = Date.now(); if (!pending) pending = setTimeout(function () { pending = null; refresh(); }, 400); }
  function stop() { if (es) es.close(); if (poll) clearInterval(poll); }
  var es = null;
  if (window.EventSource) {
    es = new EventSource('/r/' + id + '/events');
    es.onmessage = soon;
    es.onerror = function () {};
  }
  // Some tunnels hold an event stream back; poll as well when it stays quiet.
  poll = setInterval(function () { if (Date.now() - lastEvent > 5000) refresh(); }, 3000);
})();
"""


def render_page(run: PriceCheckRun | None, run_id: str, stages: dict[str, str]) -> str:
    if run is None:
        live = ('<div id="live" data-state="error"><div class="notice"><h1>This check was not found</h1>'
                '<p>The link may be old: checks are kept for 30 days. Send the product again on WhatsApp.</p></div></div>')
        title = "DealDost: check not found"
    else:
        live = f'<div id="live" data-state="{_e(run.state)}">{render_live(run, stages)}</div>'
        title = f"DealDost: {run.spec.label()} prices"
    rid = _e(run_id)
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="description" content="Live prices on Amazon.in, Flipkart, Croma and Reliance Digital, read by TinyFish web agents.">
<meta name="robots" content="noindex">
<title>{_e(title)}</title>
<style>{CSS}</style>
</head>
<body data-run="{rid}">
<header class="bar"><div class="container">
<a class="wordmark" href="/" aria-label="DealDost home">DealDost</a>
<nav class="exports" aria-label="Download"><a class="btn" href="/r/{rid}.csv">CSV</a><a class="btn" href="/r/{rid}.json">JSON</a></nav>
</div></header>
<main class="container">{live}</main>
<footer><div class="container">
<p>Prices are informational and time-stamped: confirm on the retailer’s page before buying.</p>
<p class="muted">Every price was read live from the retailer’s page by TinyFish web agents (TinySearch, TinyFetch and TinyAgent). DealDost never logs in, adds to cart or buys for you.</p>
</div></footer>
<script>{SCRIPT}</script>
</body>
</html>"""


def render_fragment(run: PriceCheckRun, stages: dict[str, str]) -> str:
    return f'<div id="live" data-state="{_e(run.state)}">{render_live(run, stages)}</div>'
