# The Clearing: an AI sandbox pet

(The name is a placeholder. It lives in one setting, `SITE_NAME`, and the page picks it up from there.)

A tiny creature with a small AI mind lives alone in a pixel world. It gets hungry, thirsty, tired, cold and bored. It has to figure out the world's hidden rules by trying things, it wanders off to see what is out there, it finds things nobody built, and it can write down what it thinks. It can die for good, and the next generation finds its grave, its carvings and its books. People can watch it live and let gifts fall from its sky. It knows it's being watched. When a lot of people show up at once, a great Eye opens in its sky.

```
backend/   FastAPI app: simulation, brain, API, WebSocket, persistence
frontend/  Static page: isometric pixel renderer, mind panel, live log, gifts
```

## Run it locally

```bash
python3 -m venv .venv
.venv/bin/pip install -r backend/requirements-dev.txt
cp .env.example backend/.env          # edit if you like
cd backend
../.venv/bin/uvicorn app.main:app --reload
# open http://localhost:8000
```

Out of the box `BRAIN_PROVIDER=instinct`: the creature runs on a free, rule-based "instinct" brain, so you can work on everything without spending money. To give it a real mind:

```bash
# in backend/.env
BRAIN_PROVIDER=anthropic
ANTHROPIC_API_KEY=sk-ant-...           # from console.anthropic.com
BRAIN_MODEL=claude-haiku-5-5
```

Tests: `cd backend && ../.venv/bin/python -m pytest -q` (89 tests, no network, no API spend).

Docker: `docker compose up --build`. It reads `backend/.env` and keeps the world in a volume.

Put it online: see [deploy/README.md](deploy/README.md).

## How the creature works

**Body (`app/sim/creature.py`, `engine.py`).** Its needs are hunger, thirst, energy and warmth, all 0 to 100, and they decay on every tick. Fear rises with the number of viewers. Totems and shelters calm it. Health drops when food or water hits 0, when it freezes, or when it eats something bad. At 0 health it dies. A grave stays behind with its name, how long it lived, what it died of, its last piece of wisdom and what it learned to make. An in-world hour later a new generation spawns. Old age comes at `MAX_LIFESPAN_DAYS` (60). It remembers none of this, but it can find the grave and read it.

**World (`world.py`, `data/recipes.json`).** It's a 128×96 tile map with water, sand, grass, forest, dirt and rock. Trees, berry bushes, rocks, reeds, clay and mushrooms regrow over time. One in-world day is one real day, and the clock is locked to `WORLD_TIMEZONE`. If the server is down for more than a minute the creature is frozen, not starved: that time is skipped and logged. Across the river are 12 fenced plots, held back for later, and a blank billboard. The creature can see the billboard but not the plots, and it can't cross. The tech tree lives in `recipes.json` and **the creature never sees it**. It has to try combinations, and the world answers yes, no, or "something is missing... warmth?". The tree currently runs from cord, sharp stone, axe and spear up to torch, pots, planks, the wheel and a cart, plus campfire, shelter, log home, totem and storage. To grow it, add entries to the JSON.

**Boredom, exploring and finding things.** Boredom (stored as `needs["fun"]`, shown as 100 minus that) is a body signal, not a score. It climbs on its own, and 1.6× faster after three in-world hours with nothing new. It falls when the creature sees land it has never seen, a kind of thing it has never seen, makes something for the first time, reads, writes, or hears from the Whisper. Repeating something does little. It never hurts health, so the mind decides what to do about it, if anything. Each creature keeps a map of the tiles it has seen with its own eyes, and the page draws everything else under fog (the ◐ button lifts it). Far from home are five natural mysteries nobody built: a fallen star (its slivers point north when hung from a thread), giant bones, a cave with old scratched marks, a pool that steams with no fire under it, and a stone shell far from any water. They are hidden in the fog until it gets there. Finding one is the biggest relief from boredom in the world, and the descriptions state only what it sees, so any explanation is its own.

**Its own aims, names, questions and books.** Each decision may carry an `aim` (something it means to work toward over days, in its own words, or none) and `names` for things it has met. The perception and the panel use its names from then on ("“biter” (sharp stone)"). Reflections and the nightly diary keep a short list of open questions, and beliefs may be guesses, so it can come up with theories and change them. With something sharp or charcoal plus clay or a plank, it can `write` pages into books of its own. When it dies its books go into the Library Stone, where the next generation can borrow and read them. The History tab shows every book.

**Mind (`app/brain/`).** This follows the Generative Agents loop: perceive → recall → think → plan → act → reflect.
- **Memory stream**: every observation, result, thought and discovery is stored with an importance score. Retrieval ranks memories by recency, importance and keyword relevance, so the prompt stays small no matter how long it lives.
- **Thinking only happens when something changes**: its plan finished or failed, a need crossed 35 or 15, it noticed something new, a gift fell, the Eye opened, someone spoke to it, and so on. There's also a cooldown and a cap (`MAX_THOUGHTS_PER_DAY`), rationed across the waking day so it can't run out by noon. That's the main thing keeping costs down.
- **Structured output**: Claude returns a strict JSON decision (thought, mood, a plan of up to 8 steps, a note to self). The engine still validates and clamps every step, because model output is untrusted.
- **Reflection**: once enough important things have happened, it boils recent memories down into beliefs ("berries near the river keep me full"). Those beliefs end up on its grave.
- **Diary**: once per night a stronger model (`DIARY_MODEL`) reads the day's memories and writes a page plus the beliefs worth keeping. Low-value memories are then dropped. The Diary tab shows the pages.
- **Neutral prompt**: the prompt gives facts and never tells the creature what to feel about people, being alone or being watched. If it gets attached to someone, or doesn't, that came from its experience. `PROMPT_VERSION` (a hash) is saved with every thought, so a prompt change can't silently mix into the data.
- **Instinct fallback**: with no key, no budget left or an API error, the creature keeps living on simple rules. Instinct even stumbles into discoveries by combining things at random, just slowly.

**Knowledge limits.**
- `search` spends one of `SEARCHES_PER_DAY` (5 per day). The default `SEARCH_MODE=oracle` is "the Whisper", which only knows *this world's* rules, so the caveman doesn't get to google "how to smelt iron". `SEARCH_MODE=web` uses Claude's web search and rewords the answer in caveman terms (about $0.01 per search plus tokens).
- The Library Stone lends practical books (`BOOK_BORROWS_PER_DAY`). *The Giants Beyond the Glass* can only arrive as a gift. It's campy folklore about the watchers, the Eye and totems, and reading it makes the creature more afraid.

**Heart rate.** Each creature has a pulse, resting around 80 BPM. Walking, working, fear, sickness, starvation and the Eye push it up, and sleep and cold slow it down. As health fails the pulse gets weak, and at death it goes flat. The creature feels it too: "your heart is pounding" shows up in what it perceives. The Mind tab draws it as a live ECG.

**Brain view and logging.** Every time the creature thinks, the app records a trace: the trigger, its body readings, the exact prompt it read, which beliefs and memories it recalled, its thought, the plan it proposed, the plan the engine accepted (and how many steps were rejected), and the latency and tokens. The **Brain** tab shows this as a memory map: every square is a memory, and the ones pulled into the latest thought light up and send signals to the center. Under the map is the step-by-step trace. This isn't the language model's actual neurons, since no API exposes those. It's the part of the mind this app builds around the model, and you can inspect all of it. Traces are also saved in the `thoughts` table (`GET /api/admin/thoughts`) and logged as structured lines (`LOG_JSON=true` for one JSON object per line).

**Home.** The world starts with a log home by water and trees, and each generation wakes up beside it. Inside, the creature stays warmer, sleeps better and feels less afraid. It can also build more log homes (8 logs, 2 cord, 2 stone) once it works out how.

**Being watched.** The viewer count (unique IPs on the live socket) goes into its perception as shapes beyond the edge of the world. A sudden spike opens the Eye: the sky goes red, the pupil follows the creature, and fear jumps. Viewers can **never** send it anything, which keeps prompt injection off the table.

## Money and costs

- **Spend caps are hard limits**: `DAILY_BUDGET_USD_GLOBAL` and `DAILY_BUDGET_USD_PER_CREATURE`. Every call is priced from `response.usage` (cache reads and writes included) and saved in SQLite. Once a cap is hit, the creature runs on instinct until midnight in `WORLD_TIMEZONE`.
- At most 500 everyday thoughts plus one diary page per creature per day. **Measure the real cost for a few days before you trust any estimate.** Admin stats show real spend.
- **Friends** (`POST /api/admin/friend {"budget_usd": 2}`) spawn a second creature with its **own prepaid budget**. It thinks on that budget, talks to the first creature when they're close, and when the money runs out it "fades away" (and the first one grieves).

## Research log

Everything a paper would need is written to SQLite as it happens: `runs` (settings, model, prompt version, each start and each skipped gap), `thoughts` (exact prompt and reply), `memory_log` (every memory ever, even after the creature forgets it), `samples` (body and position every minute), `diary`, `events` and `spend`. API keys and tokens are left out of the logged settings.

```bash
python -m app.export OUT_FOLDER     # one .jsonl file per table
```

## Gifts and payments (placeholder)

`app/payments/provider.py` holds the catalog (berries, logs, a ring, an iron knife, the Giants book, and "friend: coming soon") plus a provider interface:

- `PAYMENT_PROVIDER=dev`: every checkout succeeds instantly and for free. For local use only; production refuses to start with it.
- `PAYMENT_PROVIDER=disabled`: gift buttons show as closed.
- A real provider is one class: `create_checkout()` returns a hosted checkout URL, and `verify_webhook()` checks the signature. The webhook endpoint already verifies an HMAC signature with replay protection, ignores duplicate events, and fulfils each order exactly once (`pending → paid → fulfilling → fulfilled`). **Gifts are only ever delivered from a verified webhook, never because the browser says it paid.**

Stripe Checkout fits this cleanly, because each gift is a product with metadata. Buy Me a Coffee and Ko-fi are easier to set up but only send "someone donated $X" webhooks, so you'd map amounts to gifts.

## Security already in place

- Strict CSP (`script-src 'self'`, no inline JS), `X-Frame-Options: DENY`, nosniff, a referrer policy, COOP/CORP, and HSTS in production.
- `TrustedHostMiddleware`, a CORS allowlist (off by default), request bodies capped at 16 KB (chunked uploads included).
- Per-IP token-bucket rate limits on reads, checkout, webhooks and admin login attempts.
- Admin API behind a bearer token compared in constant time. In production it refuses to boot with default secrets, the dev payment provider, `*` hosts or a missing API key.
- The WebSocket checks Origin and caps connections in total and per IP. Messages from clients are tiny and ignored apart from resync.
- All text from the model or donors is sanitized on the server (length, printable characters, no URLs or HTML) and rendered with `textContent` on the client. Donor names follow an allowlist and never reach the model.
- SQL is parameterized only. The container runs as non-root with a read-only filesystem and `no-new-privileges`. Stack traces are never returned to clients.

## Admin API

All endpoints need `Authorization: Bearer $ADMIN_TOKEN`.

| Endpoint | What it does |
|---|---|
| `GET /api/admin/stats` | tick, viewers, spend today and history, per-creature spend |
| `POST /api/admin/pause` / `resume` | freeze or unfreeze the world |
| `POST /api/admin/gift {"gift_id": "shiny_ring"}` | drop a free gift |
| `POST /api/admin/friend {"budget_usd": 2}` | spawn a friend with a prepaid budget |
| `POST /api/admin/reset {"confirm": "RESET THE WORLD"}` | new world, generation 1 (the old one is archived first) |

## Not done yet (the road to genuinely production-ready)

1. **Run it with a real API key and tune it.** The Claude path is covered by tests against a fake client, but it hasn't made a live call yet. Next steps are to watch a few hours, tune the prompt and the thinking triggers, and check real cost per day.
2. **A real payment provider** plus a moderation pass on donor names (or drop names entirely).
3. **Scaling**: the world lives in one process on purpose (one uvicorn worker). Rate limits are in memory and SQLite is single-node. For multiple instances you'd need Redis for rate limits and viewer counts, Postgres, and one "sim" worker with stateless web nodes.
4. **Moderation of the creature's public speech**: right now it's a small blocklist. For a public site, run speech and carvings through a moderation check before showing them.
5. **Prompt caching**: the system prompt is marked cacheable, but it's shorter than Haiku's minimum cacheable prefix, so it probably isn't being cached. Measure `cache_read_input_tokens` and decide whether it's worth padding.
6. Content: more recipes (pottery → kiln → metal?), animals, weather, seasons, sounds, a proper pixel font, and sprites for crafted items.
7. Ops: structured logging, metrics and an uptime check on `/api/health`.
