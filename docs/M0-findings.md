# M0 findings (2026-12-14)

Read from the live TinyFish docs and OpenAPI specs and from the Hermes v0.23.4 source on the VPS.
Items marked **LIVE** still need a run with real keys or a real WhatsApp message.

## TinyFish: where the docs differ from the build prompt

| Topic | Build prompt said | Docs say | What we do |
| - | - | - | - |
| Agent cost | "wallet credits" | $0.016 per step | One agent run per retailer, only for the offers panel or when Fetch fails |
| Search / Fetch free tier | "daily allowance" | Search 12,000 requests/day, Fetch 1,000 URLs/day (resets 00:00 UTC) | Fetch all 4 retailers in **one** request (max 10 URLs) |
| 90 s agent timeout | `max_duration_seconds` | `max_duration_seconds` is GA but docs advise ≥ 300; `max_steps` and `mode` are beta (403 if not enrolled) | Enforce 90 s ourselves: cancel with `POST /v1/runs/{id}/cancel`. Don't send `max_steps`. |
| Proxies | — | Only US, GB, CA, DE, FR, JP, AU. **No India** | Stealth profile, no proxy. A foreign IP may change prices or delivery, so the spike checks this. |
| `output_schema` | "strict JSON" | Subset of JSON Schema: no `additionalProperties`, `oneOf`, `const`; use `nullable: true` | Schema written to that subset |
| Monitor webhooks | "secret token" | No signature; webhook fires on **every** scheduled run, even unchanged; "Run now" sends no webhook; max 50 monitors per account | Secret token in the webhook path; ignore `unchanged`; cap active tracks at 45 |
| Monitor cost | — | $0.005 per run + one Fetch | Every 2 h = 12 runs/day per track ≈ $0.06/day per track |
| Fetch errors | `errors[]` | Per-URL codes incl. `bot_blocked`, `login_required`, `timeout`, `page_not_found` | Map `bot_blocked` → `blocked`, `page_not_found` → `not_found`, others → `failed` |
| SSE events | — | `STARTED` (run_id), `STREAMING_URL`, `PROGRESS` (purpose), `HEARTBEAT`, `COMPLETE` (status, result) | Spike prints them raw. **LIVE** |

Retailer product-URL patterns (Amazon `/dp/`, Flipkart `/p/itm…`, Croma `/p/<digits>`, Reliance Digital): **LIVE**,
checked by `scripts/spike_tinyfish.py`, which prints every search hit and which ones match.

## Hermes (v0.23.4 on the VPS)

- **MCP:** `mcp_servers.<name>.url` + `headers`. `${VAR}` in headers resolves from the profile's `.env`; if unset,
  the connection fails closed (no literal placeholder sent). Snippet in `hermes/config.snippet.yaml`.
- **How chat_id reaches the tool:** Hermes does **not** forward the sender to MCP servers. The model sees a session
  context and could pass a chat_id, but then any user could ask it to use someone else's id and read their cards or
  tracks. Fix: plugin `hermes/plugins/dealdost_identity` uses the documented `pre_tool_call` hook with
  `{"action": "modify"}` to overwrite `chat_id` with the gateway's own `HERMES_SESSION_PLATFORM:HERMES_SESSION_CHAT_ID`,
  and blocks the call when there is none. **LIVE**: these are context variables and the hook may run on a worker
  thread, so we must confirm with one real WhatsApp message that the hook sees them.
- **Proactive messages:** `hermes send --to whatsapp:<chat_id> "text"` sends through the running bridge, no LLM.
  Hermes's no-LLM cron can deliver to only one fixed target, so alerts use a small systemd timer (user `hermes`)
  that pulls pending alerts from the price service and calls `hermes send` once per alert. **LIVE**
- **WhatsApp state today:** the Baileys bridge is already paired (since 2026-12-10, bot mode) under the **default**
  profile, the same one that runs your Discord bot. WhatsApp has no `platform_toolsets` row, so it gets the full
  default toolset (terminal included). Before students can message it, DealDost must run in its own Hermes profile
  (`hermes -p dealdost`) whose WhatsApp toolset is only the DealDost MCP tools.

## Server and stack

- The VPS is an **LXC container: no Docker.** Instead of Docker Compose: systemd services with the same caps
  (`price-service` `MemoryMax=768M`), the pattern n8n and thambi-proxy already use.
- **No Caddy.** The VPS is behind NAT with no inbound 443; `cloudflared` is installed and gives HTTPS for the results
  page and the TinyMonitor webhook.
- RAM now: 460 MB used, 3.6 GB available. Python 3.11 (code targets 3.11+).
- Seen while checking: `n8n`, `thambi-proxy` and `claude-remote` are all **inactive** right now. Not touched.

## Tech stack decision

Kept **Python + asyncio + httpx + FastAPI + SQLite (WAL)**. Every check waits 5 to 90 s on TinyFish's cloud, so
language speed is irrelevant; RAM and parallelism matter. Changes for performance:

1. **One Fetch request for all four retailers** instead of four (fewer round trips, same free quota).
2. **Fetch and the offers agent run in parallel** per retailer, not one after the other.
3. **systemd instead of Docker** (no daemon, no image layers: roughly 100–200 MB RAM saved, faster restarts).
4. **MCP served from the same process** (official `mcp` SDK 2.x `MCPServer`, stateless streamable HTTP), so no second
   service.
5. Deterministic Python does all prices and ranking; the LLM only talks.

## Live spike results (query "iPhone 16 128GB Black", pincode 628001)

**TinySearch** (`location=IN`, `include_domains`): about 3.5 s per site, product pages found on all four.
URL patterns confirmed: Amazon `/dp/<ASIN>`, Flipkart `/<slug>/p/itm…`, Croma `/<slug>/p/<digits>`, Reliance Digital
`/product/<slug>-<digits>`. **URL slugs lie**: Croma `/apple-iphone-16-128gb-black-/p/309747` is an iPhone 16 Pro Max,
and a Flipkart "16 Pro 128 GB" title sits on a `…-256-gb` slug. So matching must use the page title, not the URL.
Amazon also lists bundles ("with Apple Care", ₹87,899), which the matcher must reject.

**TinyFetch** (all 4 URLs in one request, 21.8 s total, bounded by Amazon at 20 s):

| Site | Title | Price in markdown | Offers in markdown |
| - | - | - | - |
| Amazon | yes | yes (₹ listed + MRP) | headlines only ("Upto ₹4,394.95 discount on select Cr…") |
| Flipkart | yes | yes | one headline ("Bank offers ₹3,495 off"), no conditions |
| Croma | yes | **no** (price is JS-rendered) | none |
| Reliance Digital | yes | yes (₹69,900, MRP ₹89,900) | none |

**TinyAgent** (stealth, Flipkart, one goal doing everything): **did not finish in 150 s** and was cancelled
(cancel returned 200, status CANCELLED). Roughly 31 steps, so about $0.50 for nothing. Where the time went:
- 0–30 s: Flipkart showed a "Retry" soft block; the agent then logged "Reconfigure browser to bypass Flipkart soft
  block" and got through. This touches hard rule 4 (needs a decision).
- 60–140 s: the pincode box (modal, suggestions, re-entering the pincode several times).
- Offers panel: opened at about 74 s.

### Consequences for M1

1. Fetch gives listed price, MRP and title for Amazon, Flipkart and Reliance for free. Use it first.
2. The agent is needed for: full offer conditions (all four sites) and Croma's price. Give it **one short job**
   (open the offers panel and copy each offer word for word), not the pincode.
3. Pincode delivery checks cost about 60 s and half the steps. Leave them out of the default run; report delivery as
   "not checked" unless the page shows it.
