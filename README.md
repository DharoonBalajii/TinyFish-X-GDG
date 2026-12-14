# DealMate

A WhatsApp assistant that checks live gadget prices in India on **Amazon.in, Flipkart, Croma and Reliance Digital**, built on **TinyFish** for TinyFish × GDG Build Day (Track 2).

Send it a product ("iPhone 16 128GB black"), just a name ("iPhone 16", and it asks for storage and colour with options the stores list right now), or a product link from any store. It reads all four stores live and replies with:
- the listed price, MRP and **effective price** (after one bank offer you are eligible for)
- the best deal and its trade-offs
- buy links and the time each price was read
- a results page with CSV and JSON export

It can also watch a product: TinyMonitor re-reads the page every morning at 10:00 IST (with a 10:20 sweep for any missed webhook), and DealMate messages you as soon as the price is at or below your target. You hear again only if it drops further, or rises above the target and comes back down.

> Built with AI coding assistance during the event. Every figure DealMate shows comes from a live TinyFish run.

## Try it (for judges)

| | Link | Scan |
| --- | --- | --- |
| **Chat with DealMate on WhatsApp**: say "hi", answer two quick questions, then send any gadget name, e.g. *iPhone 16* | [wa.me/916385233509](https://wa.me/916385233509?text=hi) (+91 63852 33509) | <img src="docs/qr/whatsapp.png" width="160" alt="QR code that opens a WhatsApp chat with DealMate"> |
| **Landing page** (the source is in [`landing page/`](landing%20page/README.md)) | [dhelix.site](https://dhelix.site) | <img src="docs/qr/website.png" width="120" alt="QR code for dhelix.site"> |
| **Live dashboard**: every check, alert and store status, with CSV and JSON downloads, open and read-only; people are anonymised | [dhelix.site/admin](https://dhelix.site/admin/) | <img src="docs/qr/dashboard.png" width="120" alt="QR code for the DealMate dashboard"> |
| **Sample results page**: a real check (Apple iPhone 16 128GB black, read live on 14 Dec 2026, 2:50 PM IST). Prices are as of that time | [dhelix.site/r/48b86d03…](https://dhelix.site/r/48b86d0336904ba9926e3cda20628e10) | |

More links:
- [Terms and Conditions](https://dhelix.site/terms.html)
- [Privacy Policy](https://dhelix.site/privacy.html)
- [Source code](https://github.com/DharoonBalajii/TinyFish-X-GDG)

QR images are in [`docs/qr/`](docs/qr). The landing page shows the same WhatsApp chat as a QR code at the bottom of the page.

A check takes about a minute, because TinyFish browser agents open all four stores live. Price alerts arrive at 10 AM IST. Send `/forget` to delete everything DealMate stored about you.

## How it works

```
WhatsApp ── Hermes gateway (profile "dealdost", OpenRouter Claude Haiku 5.5, only DealMate tools)
              │  MCP over HTTP (shared secret), identity plugin stamps the real WhatsApp chat id
              ▼
        price service (Python, FastAPI, SQLite) ── TinyFish: Search · Fetch · Agent · Monitor
              │
              ├─ results page /r/<id>  (Cloudflare tunnel; live updates over SSE, polling fallback)
              └─ alert sender ── hermes -p dealdost send ── WhatsApp
```

A check runs in two stages.

**Stage 1, prices (about 45–75 s).**
1. TinySearch finds each store's product page (free, cached 7 days).
2. At the same time:
   - one TinyFetch call reads the candidate pages (free);
   - one TinyFish browser agent per store reads only the price, with no clicks. It starts on the product page, or on the store's own search results when search found nothing.
3. At 45 s, any agent still running is stopped if the free page read already has that store's price or stock. Otherwise it runs to its 75 s deadline.
4. WhatsApp gets one aligned message: a price table in a monospace block, the best store with its buy link, and the results page link.

**Stage 2, extras (in the background, only when useful).**
1. Bank offers: only if the person saved cards, on the two cheapest stores.
2. Delivery date: only if they saved a pincode, on the best store.
3. TinyFetch re-reads the winner's page as a check.
4. A short follow-up message gives the card saving, the delivery date, or a changed price. If none of these happened, no message is sent.

### TinyFish usage and cost

| API | Used for | Cost |
| --- | --- | --- |
| TinySearch | finding product pages (cached 7 days) | free up to 12,000/day |
| TinyFetch | reading all four pages in one call, and verifying the winner | free up to 1,000 URLs/day |
| TinyAgent | the live price on every store, bank offers, delivery for the pincode | $0.016 per step |
| TinyMonitor | price alerts (fetch monitor every morning at 10:00 IST, webhook) | $0.005 per run |

Agents run with the stealth browser profile and a deadline. A slow run is cancelled with `POST /v1/runs/{id}/cancel`, so it stops costing money. Store results are cached for 10 minutes. Cards and pincodes are never part of the cache.

**Key pool.** `TINYFISH_API_KEYS` takes several keys, one per account.
- All keys serve traffic by default (`TINYFISH_ACTIVE_KEYS` can hold some back as fallbacks). Each account runs 2 browsers at once: two keys give four, three give six.
- The remaining keys are fallbacks. A key that answers 401, 402 or 403, or has used its daily allowance, rests and the next key takes over.
- `scripts/test_keypool_live.py` checks this live: an invalid key falls back without an error, and four agents start within 4 s on two keys.

## Effective price

```
effective = listed − discount of ONE instant bank offer
discount  = percent × listed (capped at the offer's maximum), or the flat amount
```

The offer counts only if:
- the order meets its minimum value;
- it is an instant discount, not cashback, EMI interest or UPI;
- it matches one of your saved cards (bank and credit/debit).

It is not counted, and its wording is shown instead, when:
- the conditions are unclear ("select cards", "up to" with no rate, a percent with no cap);
- no cards are saved. The reply then says "if you have an ICICI credit card".

Listed price, MRP and effective price are always three separate numbers.

## Rules the code keeps

- DealMate never logs in, adds to cart or buys. There are no retailer credentials anywhere.
- No prices, products or offers live in code or config. Test fixtures use obviously synthetic values and stay in `tests/`.
- Every request queries all four stores. A store that can't be read appears with a status (`blocked`, `failed`, `not_found`, `out_of_stock`, `low_confidence`) and a reason.
- CAPTCHAs and bot checks are reported, never bypassed.
- Cards are stored as bank and type only. Input that looks like a card number (12–19 digits) is rejected and never logged.
- Only the chat id, pincode, cards, tracked products and targets are stored. `/forget` (or "forget me") deletes all of them and the user's TinyFish monitors.
- Keys live in `.env` (git-ignored). Logs redact them.
- A price far below the MRP or the other stores is marked as a likely misread and never recommended. This was added after a live run where Amazon's page text put an offer figure where the price usually is.

## Public WhatsApp, private operations

- **Each user is separate.** Every record is keyed by the WhatsApp chat ID, which the identity plugin stamps on each tool call. Hermes memory is off for this profile because it is shared by all chats. The results page and its JSON never show the pincode, the cards or who asked.
- **No system text reaches customers.**
  - The profile's `locales/en.yaml` (generated by `deploy/make_locale_overlay.py`) replaces every Hermes error, busy, restart and admin message with one plain sentence.
  - Restart notices and warnings are switched off for WhatsApp.
  - A second message waits in a queue instead of interrupting a running check.
- **Problems go to the operator's Discord.** Model failures (from a plugin hook), crashed tools or checks, and TinyFish keys that are refused or out of credit are sent with `hermes send --to discord`, at most one note per problem per 30 minutes.

## Website, admin dashboard and demo reset

**dhelix.site** is served from the VPS by nginx (`deploy/nginx/dhelix.conf`) through the Cloudflare named tunnel. It has four parts:
- `/` is the landing page from `landing page/` (Vite + React). `sh deploy/deploy_site.sh` builds it with the bot's WhatsApp number and publishes it.
- `/r/{id}` are the results pages linked from WhatsApp. These links stay the same across restarts, unlike quick-tunnel links.
- `/hooks/` receives the TinyMonitor price-alert webhooks.
- `/admin/` is the open, read-only dashboard for judges (`price_service/admin.py`). `/admin/manage/` is the password-protected operator view.

**The dashboard** has tables for price checks, price alerts, people and TinyFish keys, each downloadable as CSV or JSON. It comes in two views:

- **`/admin/`** needs no login, so judges can open it.
  - It is read-only (anything but GET is refused).
  - People show as "Person 1, 2, 3…".
  - Pincodes and cards show only as "saved", never their values.
  - It has no reset buttons.
- **`/admin/manage/`** needs the password (HTTP Basic).
  - It shows people as first name plus the last four digits of their number.
  - It shows pincodes and card bank/type.
  - **Demo reset:** each person has a "Reset" link with a confirm step. It deletes their data exactly like `/forget`, and their next "hi" starts the welcome again, so a demo can repeat with the same phone.

Security:
- The dashboard listens on 127.0.0.1 only, and only runs when `DEALDOST_ADMIN_PASSWORD` is set.
- Wrong passwords lock an address out for 15 minutes after 10 tries.
- Resets need a form token and a same-origin request.
- nginx adds a request limit.
- The pages have no scripts and are marked noindex.

## Setup questions

One question per message:
1. The pincode.
2. "Do you have a credit or debit card you'd like me to check bank offers for? 1. Yes 2. No".
3. If the answer is yes: which bank and card type.

A person without cards never triggers the bank-offer agents, so their checks finish sooner.

## Keeping errors out of WhatsApp

1. **Tools:** every tool returns a plain sentence when something breaks, never a traceback.
2. **Hermes system text:** the locale overlay replaces it.
3. **The bot's own wording:** the plugin's `transform_llm_output` hook swaps any reply that looks technical (error text, JSON, tool names) for one polite sentence, and sends the original to the operator's Discord.
4. **Live conversation test:** `scripts/chat_eval.py` plays 12 scripted chats (30 turns) with the real model, `SOUL.md` and tools, against synthetic store data. It fails on technical text and on any change to text a tool asked to be sent word for word. The last run passed 29 of 30 turns and found one bug, now fixed. One run costs about $0.03.

## Setup

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env          # TinyFish keys, MCP secret, webhook token
.venv/bin/python -m pytest -q
.venv/bin/python -m price_service.cli "iPhone 16 128GB" --colour black --pincode 600001 --card HDFC:credit
.venv/bin/python -m price_service.main   # MCP on 127.0.0.1:8765, results page on 127.0.0.1:8766
```

**Server** (Debian, no Docker; see `deploy/`):
- `dealdost.service`: the price service, MemoryMax 768M, runs as user `dealdost`, environment in `/etc/dealdost/dealdost.env`.
- `dealdost-tunnel.service`: a Cloudflare quick tunnel for the results page.
- `dealdost-alerts.service`: sends queued results and alerts with `hermes -p dealdost send`.

**Hermes** (see `hermes/`):
- A `dealdost` profile with `SOUL.md` and `config.yaml`.
- WhatsApp sees only the `dealdost` MCP toolset. Tool progress and interim messages are off; admin commands come only from the operator.
- The `dealdost_identity` plugin overwrites `chat_id` on every DealMate tool call with the real WhatsApp sender, so the model can't act for another user.
- The model is `anthropic/claude-haiku-5.5` on OpenRouter ($0.10 in / $0.50 out per million tokens). It is fast, reliable at tool calls and sends tool text unchanged; it costs about $0.002 per message.

## Limitations

- **Speed:** prices arrive in about 45–75 s. Bank offers need several clicks, and TinyFish took 15–20 s per click in testing, so the card follow-up can take 2–3 minutes.
- **Pincode:** it can't be set through a URL on any of the four stores (tested), so delivery for your pincode needs an agent run. It is only done for the recommended store; other delivery dates are the site's default location and are labelled as such.
- **Croma:** its price is rendered by JavaScript, and its price API is blocked to Fetch, so Croma always needs an agent run.
- **Bank offers:** they sometimes time out or meet a CAPTCHA (often Flipkart). The price is then still shown, marked "bank offers not read".
- **Proxies:** TinyFish has no Indian proxy, so pages are read from a non-Indian location with an Indian pincode where the site allows one.
- **Results page link:** it uses a Cloudflare quick tunnel, so the hostname changes when the tunnel restarts. A named tunnel on a real domain would fix this.

## Demo script

1. A first message gets onboarding: DealMate asks for a pincode and cards (bank and type only).
2. "iPhone 16 128GB black": a "Checking…" note comes at once, then the price table in about a minute, then the card-offer follow-up. Open the results page to watch the board fill in.
3. Send a 16-digit number: it is rejected with the card-number warning.
4. "Alert me below ₹65,000": a TinyMonitor is created.
5. `/forget`: everything about you is deleted.
