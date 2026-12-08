# Multilingual AI Ordering Assistant for Jewellery Stores

[![tests](https://github.com/Sasmitha000/multilingual-jewellery-ordering-agent/actions/workflows/tests.yml/badge.svg)](https://github.com/Sasmitha000/multilingual-jewellery-ordering-agent/actions/workflows/tests.yml)

**▶ Demo video:** [watch on YouTube](https://youtu.be/Ggvp98m9CH4)

[![Demo video](https://img.youtube.com/vi/Ggvp98m9CH4/hqdefault.jpg)](https://youtu.be/Ggvp98m9CH4)

*The products and prices in the demo are sample data, not a real store.*

A tool-using AI agent that answers customer questions and prepares **draft orders** for jewellery stores,
in **English, Sinhala, Tamil and Singlish**. It plugs into a store's **website (chat widget)** and reads the
store's **WooCommerce** catalogue. A **WhatsApp** (Cloud API) channel uses the same agent.

> **Status:** the agent, evaluation suite, web server, website chat widget and staff inbox are built and
> tested end to end on a local demo store (68 offline unit tests). The WhatsApp channel and WooCommerce sync are
> built and unit-tested; WhatsApp has received live messages through Meta's webhook, and a full live reply test
> is pending. Not yet piloted with a real store. No real customer data is in this repository.

## Why this exists
Most "AI agent" demos let the model say anything. In retail, a wrong price or an invented product costs real
money, so this project is built around **grounding and measurement**:

- **The model never computes prices.** All pricing, stock checks and order validation run in code (`assistant/catalog.py`).
- **Order confirmation is enforced in code.** A draft order is only created when the customer confirms the read-back in a later message (`ConfirmingToolRunner`).
- **Every price in a reply is checked** against tool output by the eval harness (`evals/scoring.py`).
- **Humans stay in charge.** Discounts, custom work, complaints, gold-rate questions and anything uncertain go to `handoff_to_human`, which pauses the bot for that customer until staff resolve it.

## Architecture
```
Website widget (web/widget.js) ──► POST /api/chat ─┐
WhatsApp Cloud API webhook ────────────────────────┤
CLI simulator (cli.py) ────────────────────────────┤
                                                   ▼
                       ChatService (assistant/service.py)
                       one agent per conversation · SQLite log · handoff pause · staff alerts
                                                   │
                       OrderingAgent ──(prompt: language, grounding, safety)──► LLM (Gemini / Claude)
                                                   │ tool calls
                       search_products · get_product · check_stock · create_draft_order · handoff_to_human
                                                   │
                       Catalog / OrderBook (pricing, stock, validation)
                                                   ▲
                       data/catalog.json (synthetic)  or  WooCommerce sync (integrations/woocommerce.py)
```

## Quick start (free)
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env              # add GEMINI_API_KEY and ADMIN_TOKEN; never commit .env
pytest                            # offline unit tests, no API key needed

python cli.py                     # chat in the terminal (shows each tool call)
uvicorn server:app --port 8000    # web server
#   http://127.0.0.1:8000/demo    demo store page with the chat bubble
#   http://127.0.0.1:8000/admin   staff inbox: open handoffs and draft orders
python -m evals.run_evals         # live evaluation (uses your API quota)
```

## When the bot hands over to a person
- **Website chats:** the bot must collect the customer's name and phone/WhatsApp number before a handoff
  (enforced in code: the tool refuses without it unless the customer declines).
- **Staff alert:** a Telegram message to the owner's phone (free, optional) with the contact, reason and inbox link.
- **Staff inbox (`/admin`):** live view of waiting customers with call and WhatsApp links. Staff can **reply
  inside the customer's website chat** (the widget picks the reply up), **take over** any live chat, and
  **hand it back to the bot** when done. While staff own a chat, the bot stays silent.
- **Style questions are not handoffs:** "something for a black dress" gets up to 3 in-stock suggestions from the catalogue.

## Deploy a free public demo (Render)
`render.yaml` describes the service. On render.com: **New → Blueprint →** pick this repo, then enter
`GEMINI_API_KEY` and `ADMIN_TOKEN` when asked. The demo page is at `/demo` (the root redirects there).
Protections on by default in the blueprint: per-visitor rate limit (real IP via `TRUST_PROXY=1`), a daily
message cap with a polite "demo limit" reply, synthetic catalogue only. Free instances sleep when idle,
so the first request can be slow, and the chat database resets when the instance restarts.

## WhatsApp (Cloud API)
`POST /webhooks/whatsapp` receives messages (Meta's `X-Hub-Signature-256` is verified, duplicate deliveries
are dropped, Meta gets an immediate 200 and the reply is sent in the background). Staff replies from the inbox
go out on WhatsApp. Non-text messages get a polite "text only" reply. WhatsApp only allows free-form
replies within 24 hours of the customer's last message; the inbox reports when Meta refuses one.
Local testing: run the server, expose it with a free tunnel (`cloudflared tunnel --url http://localhost:8000`)
and set the webhook URL to `<tunnel URL>/webhooks/whatsapp` in the Meta app.

## Add it to a store's website
One line in the site footer (WordPress: a *Custom HTML* block, or a footer-scripts plugin):
```html
<script src="https://YOUR-SERVER/widget.js" data-store-name="Store Name" data-color="#1f3b2d" defer></script>
```
In production set `ALLOWED_ORIGINS` to the store's domain and use a strong `ADMIN_TOKEN`.

## Connect a WooCommerce store (read-only)
1. In WooCommerce: **Settings → Advanced → REST API → Add key**, permission **Read**.
2. Add `WOO_URL`, `WOO_CONSUMER_KEY`, `WOO_CONSUMER_SECRET` to `.env` (and `GOLD_RATE_22` / `GOLD_RATE_18` if products are priced by weight).
3. `python -m integrations.woocommerce --out data/store_catalog.json`, then set `CATALOG_PATH=data/store_catalog.json`.

Pricing per product: if it has the custom fields `jw_karat`, `jw_gold_weight_g`, `jw_making_charge_pct`
(optional `jw_stone_price_lkr`, `jw_stone`), the price is computed in code from the gold rate; otherwise
the WooCommerce price is used as-is. Size variations become sizes with their own stock.

## Evaluation
Rule-based, deterministic scoring: required and forbidden tool calls, handoff correctness, forbidden text
(including timing promises), reply language, draft-order accuracy, product-ID grounding and
**ungrounded price detection**. LLM output varies between runs, so each case is run several times.

| Model | Case set | Result | Ungrounded prices |
|---|---|---|---|
| gemini-3.1-flash-lite | Development set, 13 cases (before prompt fixes) | 10/13 (77%) | 0/13 |
| gemini-3.1-flash-lite | Development set, 13 cases × 3 runs (prompt tuned on these cases) | 39/39 | 0/39 |
| gemini-3.1-flash-lite | **Unseen set, 13 cases × 2 runs, first run** | **23/26 (88%)** | 0/26 |

The unseen-set failures (creating a draft without a read-back; not escalating a gold-rate question) led to
code-enforced confirmation and a new escalation rule. That set is now a development set, so the 88% is the
unbiased number. Raw reports are in `evals/reports/`.

## Bugs found by the evaluation (and fixed)
- Price checker misread list numbering ("2.") as a price: fixed, with a regression test.
- The model copied an English tool message into Sinhala/Singlish chats: tool results now carry status codes, not sentences.
- Python stalled ~4 minutes on broken IPv6 routes while `curl` worked: IPv4-only DNS (`assistant/netfix.py`).
- Free-tier rate limits (429): client-side throttling and server-suggested retry delays.

## Limitations (honest list)
- Not yet tested with real customers or a real store's catalogue.
- Conversation memory is in-process: a server restart starts chats fresh (the SQLite log survives).
- One store per server. Product search is keyword-based on English fields.
- Eval checks verify prices, tools, handoffs and language markers, not whether Sinhala/Tamil sounds natural.
- Free Gemini tier: Google may use free-tier content to improve its products, so it is for **synthetic data only**. Real customers need a paid key.

## Roadmap
0. Author's line-by-line code review and own improvements (Singlish checks and examples, cases from real customer messages); update the AI-use section.
1. Message templates for replies outside WhatsApp's 24-hour window.
2. Free deployment for the demo; pilot with one store (written consent, no personal data in this repo).
3. 100+ multi-turn cases written with native speakers; held-out set reported separately.
4. Semantic search, PII redaction in logs, cost and latency dashboard.

## Data and privacy
Synthetic data only in this repo. `data/conversations.db` holds chat logs and order details and is
git-ignored. A pilot must use the store's consent process and a defined retention period.

## How this was built (AI-use disclosure)
Most of the code was written with an AI coding assistant (Claude), working from my requirements and logic.
My part: the product idea (from my agency's WhatsApp "Chat to Order" client work), the requirements and
design decisions (server-side pricing, code-enforced confirmation, staff handoff with contact capture,
zero-cost stack), running every change and every live evaluation on my machine, finding the failures shown
above, choosing the fixes, and checking the Sinhala and Singlish replies as a native speaker.
A full line-by-line review of the code, with improvements of my own, is in progress; this section will
list those changes when they land.
