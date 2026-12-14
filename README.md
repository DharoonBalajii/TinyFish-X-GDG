# DealDost

A WhatsApp assistant that checks live gadget prices in India on **Amazon.in, Flipkart, Croma and Reliance Digital**, built on **TinyFish** for TinyFish × GDG Build Day (Track 2).

Send it a product ("iPhone 16 128GB black"), just a name ("iPhone 16", and it asks for storage and colour with options the stores list right now), or a product link from any store. It reads all four stores live and replies with:
- the listed price, MRP and **effective price** (after one bank offer you are eligible for)
- the best deal and its trade-offs
- buy links and the time each price was read
- a results page with CSV and JSON export

It can also watch a product: TinyMonitor re-reads the page every morning at 10:00 IST (with a 10:20 sweep for any missed webhook), and DealDost messages you as soon as the price is at or below your target. You hear again only if it drops further, or rises above the target and comes back down.

> Built with AI coding assistance during the event. Every figure DealDost shows comes from a live TinyFish run.

## How it works

```
WhatsApp ── Hermes gateway (profile "dealdost", OpenRouter DeepSeek V4 Flash, only DealDost tools)
              │  MCP over HTTP (shared secret), identity plugin stamps the real WhatsApp chat id
              ▼
        price service (Python, FastAPI, SQLite) ── TinyFish: Search · Fetch · Agent · Monitor
              │
              ├─ results page /r/<id>  (Cloudflare tunnel; live updates over SSE, polling fallback)
              └─ alert sender ── hermes -p dealdost send ── WhatsApp
```

A check runs in two phases.

**Phase A (free, about 30–60 s).**
1. TinySearch finds each store's product page.
2. One TinyFetch call reads all the pages.
3. The parser pulls the title, price, MRP, seller and stock from the page text.
4. The bot replies with this preliminary result.

**Phase B (paid, in the background).**
1. TinyFish browser agents open each page in priority order and read the bank offers. They also read the price where the page text has none (Croma renders its price with JavaScript).
2. One short agent run checks delivery to your pincode, only for the recommended store.
3. TinyFetch re-reads the winner's page as a check.
4. The final result arrives on WhatsApp through the alert sender.

### TinyFish usage and cost

| API | Used for | Cost |
| --- | --- | --- |
| TinySearch | finding product pages (cached 7 days) | free up to 12,000/day |
| TinyFetch | reading all four pages in one call, and verifying the winner | free up to 1,000 URLs/day |
| TinyAgent | bank offers, JS-only prices, delivery for the pincode | $0.016 per step |
| TinyMonitor | price tracking (fetch monitor every 2 h, webhook) | $0.005 per run |

Agents run with the stealth browser profile and a deadline. A slow run is cancelled with `POST /v1/runs/{id}/cancel`, so it stops costing money. Full results are cached for 10 minutes, but only when offers were read.

**Key pool.** `TINYFISH_API_KEYS` takes several keys, one per account.
- The first `TINYFISH_ACTIVE_KEYS` (default 2) serve traffic. Each account runs 2 browsers at once, so two keys give four.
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

- DealDost never logs in, adds to cart or buys. There are no retailer credentials anywhere.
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
- The `dealdost_identity` plugin overwrites `chat_id` on every DealDost tool call with the real WhatsApp sender, so the model can't act for another user.
- The model is `deepseek/deepseek-v4-flash-0731` on OpenRouter: it supports tool calling and costs about $0.001 per message.

## Limitations

- **Browsers:** TinyFish runs 2 agent browsers per account. A full check takes about 2–3 minutes. The preliminary answer comes sooner.
- **Pincode:** it can't be set through a URL on any of the four stores (tested), so delivery for your pincode needs an agent run. It is only done for the recommended store; other delivery dates are the site's default location and are labelled as such.
- **Croma:** its price is rendered by JavaScript, and its price API is blocked to Fetch, so Croma always needs an agent run.
- **Bank offers:** they sometimes time out or meet a CAPTCHA (often Flipkart). The price is then still shown, marked "bank offers not read".
- **Proxies:** TinyFish has no Indian proxy, so pages are read from a non-Indian location with an Indian pincode where the site allows one.
- **Results page link:** it uses a Cloudflare quick tunnel, so the hostname changes when the tunnel restarts. A named tunnel on a real domain would fix this.

## Demo script

1. A first message gets onboarding: DealDost asks for a pincode and cards (bank and type only).
2. "iPhone 16 128GB black": the preliminary prices arrive in about a minute, the final result with bank offers after that. Open the results page to watch the board fill in.
3. Send a 16-digit number: it is rejected with the card-number warning.
4. "Alert me below ₹65,000": a TinyMonitor is created.
5. `/forget`: everything about you is deleted.
