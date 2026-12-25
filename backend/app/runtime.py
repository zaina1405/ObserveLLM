"""The async heart: runs the tick loop, decides when each creature thinks,
calls the brain without blocking the world, enforces the spend caps,
persists state and streams updates to viewers."""

from __future__ import annotations

import asyncio
import json
import logging
import random
import time
import uuid
from collections import deque
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import WebSocket

from app.brain.budget import Budget, Usage
from app.brain.llm import AnthropicBrain, Decision, InstinctBrain
from app.brain.prompts import MAX_QUESTIONS, PROMPT_VERSION, build_context
from app.db import Database
from app.knowledge.library import Library
from app.knowledge.oracle import ask_oracle
from app.payments.provider import CATALOG
from app.sim.actions import clean_text, norm_item, validate_plan
from app.sim.engine import MAX_NAMES, ROUTINE_REASONS, Simulation
from app.sim.rules import Rules

log = logging.getLogger(__name__)
brain_log = logging.getLogger("brain")
WEB_SEARCH_USD = 0.01  # per web search use, on top of tokens


MAX_CATCH_UP_TICKS = 60  # a longer gap counts as downtime and is skipped, not replayed
# Routine thoughts leave this much credit unused, so hunger, a gift or a voice
# can still get a thought straight away.
ROUTINE_RESERVE = 5.0
CONFIG_NOT_LOGGED = {"anthropic_api_key", "admin_token", "payments_webhook_secret"}


def world_now(settings) -> datetime:
    return datetime.now(ZoneInfo(settings.world_timezone))


class Broadcaster:
    """Tracks viewer sockets and fans out one pre-serialized message to all."""

    def __init__(self, max_total: int, max_per_ip: int):
        self.max_total = max_total
        self.max_per_ip = max_per_ip
        self.sockets: dict[WebSocket, str] = {}

    def can_accept(self, ip: str) -> bool:
        if len(self.sockets) >= self.max_total:
            return False
        return sum(1 for v in self.sockets.values() if v == ip) < self.max_per_ip

    def add(self, ws: WebSocket, ip: str) -> None:
        self.sockets[ws] = ip

    def remove(self, ws: WebSocket) -> None:
        self.sockets.pop(ws, None)

    @property
    def unique_viewers(self) -> int:
        return len(set(self.sockets.values()))

    async def broadcast(self, message: dict) -> None:
        if not self.sockets:
            return
        text = json.dumps(message, separators=(",", ":"))

        async def send(ws: WebSocket):
            try:
                await asyncio.wait_for(ws.send_text(text), timeout=2)
            except Exception:
                self.remove(ws)  # slow or gone: drop it, the client reconnects

        await asyncio.gather(*(send(ws) for ws in list(self.sockets)))


class Runtime:
    def __init__(self, settings, db: Database):
        self.s = settings
        self.db = db
        self.rules = Rules.load(settings.recipes_path)
        self.library = Library.load(settings.books_dir)
        self.sim = Simulation(settings, self.rules, self.library)
        self.instinct = InstinctBrain(random.Random())
        self.brain: AnthropicBrain | None = None
        if settings.brain_provider == "anthropic":
            self.brain = AnthropicBrain(settings)
        today = self.today()
        self.budget = Budget(settings, db.spend_for_day(today), today)
        self.ws = Broadcaster(settings.max_ws_connections, settings.max_ws_per_ip)
        self._task: asyncio.Task | None = None
        self._jobs: set[asyncio.Task] = set()
        self._sent_objects: dict[int, str] = {}
        self._fog_cid: int | None = None
        self._sent_version: tuple[int, int] | None = None
        self._diary_retry_at: dict[int, int] = {}
        self.traces: dict[int, deque] = {}
        self.started_at = time.time()

    # -------------------------------------------------------------- clock
    @property
    def clock_locked(self) -> bool:
        """True when one in-world day lasts exactly one real day, so the world
        can follow the wall clock. Sped-up worlds run free."""
        return self.s.realtime and round(self.s.day_length_ticks * self.s.tick_seconds) == 86_400

    def today(self) -> str:
        return world_now(self.s).strftime("%Y-%m-%d")

    def _align_clock(self) -> None:
        now = world_now(self.s)
        self.sim.align_clock(now.hour * 60 + now.minute)

    def _ticks_behind(self) -> int:
        started = self.sim.state.started_unix
        if started is None:
            return 0
        return int((time.time() - started) / self.s.tick_seconds) - self.sim.tick

    def _anchor_clock(self) -> None:
        self.sim.state.started_unix = time.time() - self.sim.tick * self.s.tick_seconds
        if self.sim.tick == 0:  # a new world starts on day 1, whatever the hour
            now = world_now(self.s)
            self.sim.state.start_minute = now.hour * 60 + now.minute
        self._align_clock()

    def _recover_time(self) -> None:
        """Bring the tick count back in line with real time after downtime."""
        behind = self._ticks_behind()
        if self.sim.state.started_unix is None or behind < -MAX_CATCH_UP_TICKS:
            self._anchor_clock()  # first start, or the system clock moved back
        elif behind > MAX_CATCH_UP_TICKS:
            log.info("skipping %s ticks of downtime", behind)
            self.sim.skip_time(behind)
        self._align_clock()

    # ---------------------------------------------------------- lifecycle
    def boot(self) -> None:
        snap = self.db.load_snapshot()
        if snap:
            try:
                self.sim.load_dict(snap)
                log.info("resumed world at tick %s", self.sim.tick)
                if self.clock_locked:
                    self._recover_time()
                return
            except Exception as e:  # corrupt or incompatible: keep a copy, start fresh
                log.exception("could not load snapshot; archiving it and generating a new world")
                self.db.archive_snapshot(f"could not load: {e}")
        self.new_world()

    def new_world(self) -> None:
        self.sim.new_world()
        self._diary_retry_at.clear()
        if self.clock_locked:
            self._anchor_clock()
        self.save()

    async def start(self) -> None:
        self.boot()
        self._begin_run()
        self._task = asyncio.create_task(self._loop(), name="sim-loop")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        for job in list(self._jobs):
            job.cancel()
        self.save()

    def save(self) -> None:
        self.db.save_snapshot(self.sim.to_dict())

    async def _loop(self) -> None:
        while True:
            t0 = time.monotonic()
            try:
                if self.clock_locked and not self.sim.paused:
                    behind = self._ticks_behind()
                    if behind <= 0:  # a hair early: wait for the next second
                        await asyncio.sleep(0.05)
                        continue
                    if behind > MAX_CATCH_UP_TICKS:
                        self._recover_time()
                    elif self.sim.tick % self.sim.ticks(60) == 0:
                        self._align_clock()  # follows daylight saving time
                await self.step()
                if self.clock_locked and not self.sim.paused and self._ticks_behind() > 0:
                    await asyncio.sleep(0)  # catch up without a pause
                    continue
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("tick failed")  # never let one bad tick kill the world
            await asyncio.sleep(max(0.05, self.s.tick_seconds - (time.monotonic() - t0)))

    # --------------------------------------------------------------- tick
    async def step(self) -> None:
        today = self.today()
        self.budget.roll(today)
        self.sim.set_viewers(self.ws.unique_viewers)
        self.sim.step(today)
        if not self.sim.paused:
            self._schedule_thoughts()
            self._schedule_searches()
            self._schedule_diaries()
            if self.sim.tick % 10 == 0:
                self._retry_paid_orders()
        events = self.sim.new_events
        self.sim.new_events = []
        if events:
            self.db.add_events([(e.tick, e.kind, e.text, e.name) for e in events])
        self._log_research()
        await self.ws.broadcast(self._tick_message(events))
        if self.sim.tick % self.s.snapshot_every_ticks == 0:
            data = self.sim.to_dict()
            await asyncio.to_thread(self.db.save_snapshot, data)

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._jobs.add(task)
        task.add_done_callback(self._jobs.discard)

    def _schedule_thoughts(self) -> None:
        sim = self.sim
        for c in sim.alive():
            if c.thinking:
                continue
            reason = sim.wake.get(c.id)
            idle = c.current is None and not c.plan
            if not reason and not idle:
                continue
            if c.asleep and c.current is not None:
                continue  # let it sleep; urgent needs wake it inside the engine
            if sim.tick - c.last_think_tick < self.s.think_cooldown_ticks:
                continue
            if self._uses_model(c):
                routine = reason is None or reason in ROUTINE_REASONS
                if c.thought_credit < (ROUTINE_RESERVE if routine else 1.0):
                    continue  # it sits with its thoughts until there is time for another
            sim.wake.pop(c.id, None)
            c.thinking = True
            self._spawn(self._think(c.id, reason or "you have nothing to do"))

    def _uses_model(self, c) -> bool:
        return self.brain is not None and self.budget.can_spend(c) and c.thoughts_today < self.s.max_thoughts_per_day

    def _schedule_diaries(self) -> None:
        """Once a night, late enough that the day is really over."""
        sim = self.sim
        if self.brain is None or not sim.is_night():
            return
        minute = sim.minute_of_day()
        late = minute >= 22 * 60 or minute < 5 * 60
        last_chance = 4 * 60 <= minute < 5 * 60
        night = sim.night_key()
        for c in sim.alive():
            if c.last_diary_day == night or not (last_chance or (late and c.asleep)):
                continue
            if sim.tick < self._diary_retry_at.get(c.id, 0) or not self.budget.can_spend(c):
                continue
            self._diary_retry_at[c.id] = sim.tick + sim.ticks(15)
            self._spawn(self._write_diary(c, night))

    def _schedule_searches(self) -> None:
        while self.sim.pending_searches:
            cid, query = self.sim.pending_searches.pop(0)
            self._spawn(self._search(cid, query))

    # -------------------------------------------------------------- brain
    def _record(self, c, usage: Usage | None, extra_usd: float = 0.0, diary: bool = False) -> None:
        if not usage and not extra_usd:
            return
        usd = (self.budget.record(c, usage, diary) if usage else 0.0) + extra_usd
        if extra_usd:
            self.budget.spent_today += extra_usd
            c.spent_usd += extra_usd
            c.spent_today_usd += extra_usd
        self.db.add_spend(self.budget.day, c.id, usd)

    async def _think(self, cid: int, reason: str) -> None:
        sim = self.sim
        c = sim.creatures.get(cid)
        if not c:
            return
        try:
            decision: Decision | None = None
            use_llm = self._uses_model(c)
            if c.is_friend and c.budget_usd is not None and c.spent_usd >= c.budget_usd:
                sim.kill(c, "fading away when the offerings ran out")
                return
            perception, recalled = build_context(sim, c, reason)
            t0 = time.monotonic()
            llm_decision = None
            if use_llm:
                c.thoughts_today += 1
                c.thought_credit = max(0.0, c.thought_credit - 1)
                llm_decision = await self.brain.decide(sim, c, reason, perception=perception)  # type: ignore[union-attr]
                if llm_decision and llm_decision.usage:
                    self._record(c, llm_decision.usage)
                decision = llm_decision
            latency_ms = round((time.monotonic() - t0) * 1000)
            if not c.alive:
                return
            if decision is None or not decision.plan:
                fallback = self.instinct.decide(sim, c, reason)
                if decision and decision.thought and decision.source == "llm":
                    fallback.thought = decision.thought  # keep the mind's words, use instinct's hands
                decision = fallback
            plan = self._apply(c, decision)
            self._trace(c, reason, perception, recalled, llm_decision, decision, plan, latency_ms, use_llm)
            if use_llm and sim.memories[c.id].should_reflect(self.s.reflect_importance_threshold):
                await self._reflect(c)
        finally:
            c.thinking = False
            c.last_think_tick = sim.tick

    def _apply(self, c, d: Decision) -> list[dict]:
        sim = self.sim
        plan = validate_plan(d.plan, sim.world.width, sim.world.height)
        c.thought = clean_text(d.thought, 300) or "..."
        c.mood = clean_text(d.mood, 24) or c.mood
        c.brain_mode = "llm" if d.source == "llm" else "instinct"
        sim.set_plan(c, plan)
        if d.source == "llm":  # instinct grunts would crowd out real memories
            sim.remember(c, "thought", f"I thought: {c.thought}", 2)
        if d.remember:
            sim.remember(c, "thought", clean_text(d.remember, 300), d.importance)
        sim.emit("thought", c.thought, c)
        self._take_aim(c, d.aim)
        self._take_names(c, d.names)
        return plan

    def _take_aim(self, c, raw: str) -> None:
        aim = clean_text(raw, 160)
        if not aim or aim == c.aim:
            return
        if aim.lower().strip(" .") == "none":
            if c.aim:
                self.sim.remember(c, "thought", f"I let go of my aim: {c.aim}", 6)
                c.aim = ""
            return
        c.aim = aim
        self.sim.remember(c, "thought", f"What I want to work toward: {aim}", 7)
        self.sim.emit("aim", f"{c.name} has an aim now: \u201c{aim}\u201d", c)

    def _take_names(self, c, pairs: list[dict]) -> None:
        """Only things it has actually met can be named, so a model cannot
        fill the name list with whatever it likes."""
        sim = self.sim
        known = set(c.inventory) | set(c.known_recipes) | set(c.known_structures) | set(c.seen_kinds) | set(c.found)
        for p in pairs[:8]:
            thing = norm_item(str(p.get("thing", "")))
            name = clean_text(str(p.get("name", "")), 24)
            if not thing or not name or thing not in known or c.names.get(thing) == name:
                continue
            if thing not in c.names and len(c.names) >= MAX_NAMES:
                continue
            c.names[thing] = name
            sim.remember(c, "thought", f"I call the {thing.replace('_', ' ')} \"{name}\".", 5)
            sim.emit("name", f"{c.name} calls the {thing.replace('_', ' ')} \u201c{name}\u201d.", c)

    def _trace(self, c, reason, perception, ctx, llm_decision, final: Decision, plan, latency_ms, used_llm) -> None:
        """Record one full thinking step: what it sensed, what it recalled,
        what the model said and what the engine actually accepted."""
        sim = self.sim
        usage = llm_decision.usage if llm_decision else None
        mem = lambda m: {"tick": m.tick, "kind": m.kind, "text": m.text, "importance": m.importance}  # noqa: E731
        trace = {
            "tick": sim.tick,
            "day": sim.day_of(),
            "clock": sim.clock_of(),
            "creature_id": c.id,
            "name": c.name,
            "reason": reason,
            "source": final.source if final.source == "llm" else ("instinct (llm failed)" if used_llm else "instinct"),
            "model": self.s.brain_model if used_llm else None,
            "prompt_version": PROMPT_VERSION,
            "latency_ms": latency_ms if used_llm else 0,
            "tokens_in": (usage.input_tokens + usage.cache_read_input_tokens + usage.cache_creation_input_tokens) if usage else 0,
            "tokens_out": usage.output_tokens if usage else 0,
            "body": {"heart_rate": round(c.heart_rate), "fear": round(c.fear), "health": round(c.health),
                     **{k: round(v) for k, v in c.needs.items()}},
            "perception": perception,
            "beliefs": [mem(m) for m in ctx["beliefs"]],
            "recalled": [mem(m) for m in ctx["recalled"]],
            "recent": [mem(m) for m in ctx["recent"][-6:]],
            "thought": c.thought,
            "mood": c.mood,
            "proposed": final.plan,
            "accepted": plan,
            "rejected_steps": max(0, len(final.plan) - len(plan)),
            "remember": clean_text(final.remember, 300),
            "aim": c.aim,
            "boredom": round(sim.boredom(c)),
        }
        self.traces.setdefault(c.id, deque(maxlen=25)).append(trace)
        self.db.add_thought(trace)
        brain_log.info(
            "thought",
            extra={"fields": {k: trace[k] for k in ("tick", "name", "reason", "source", "latency_ms", "tokens_in", "tokens_out", "thought")}
                   | {"plan": [p["action"] for p in plan], "heart_rate": trace["body"]["heart_rate"]}},
        )

    async def _reflect(self, c) -> None:
        r = await self.brain.reflect(self.sim, c)  # type: ignore[union-attr]
        mem = self.sim.memories[c.id]
        mem.importance_since_reflection = 0
        if not r:
            return
        self._record(c, r.usage)
        for insight in r.insights:
            text = clean_text(insight, 240)
            if text:
                self.sim.remember(c, "reflection", text, 8)
                self.sim.emit("reflection", text, c)
        for q in r.questions:
            q = clean_text(q, 200)
            if q and q not in mem.questions:
                mem.questions = (mem.questions + [q])[-MAX_QUESTIONS:]
                self.sim.emit("question", f"{c.name} wonders: \u201c{q}\u201d", c)

    async def _write_diary(self, c, night: int) -> None:
        sim = self.sim
        previous = self.db.diaries(3, c.id)[::-1]
        day = sim.day_of(max(0, sim.tick - sim.ticks(5 * 60)))  # after midnight it still belongs to the day before
        page, used = await self.brain.write_diary(sim, c, previous)  # type: ignore[union-attr]
        for usage, on_diary_model in used:
            self._record(c, usage, diary=on_diary_model)
        if not page or not c.alive or sim.creatures.get(c.id) is not c:
            return
        text = clean_text(page.text, 1500)
        mem = sim.memories[c.id]
        beliefs = [b for b in (clean_text(b, 240) for b in page.beliefs) if b]
        if beliefs:
            mem.core = beliefs
        mem.questions = [q for q in (clean_text(q, 200) for q in page.questions) if q][:MAX_QUESTIONS]
        c.last_diary_day = night
        self.db.add_diary(c.id, c.name, c.generation, day, sim.tick, text, beliefs, page.model)
        forgotten = mem.consolidate(sim.tick - 2 * sim.ticks_per_day)
        mem.importance_since_reflection = 0
        sim.remember(c, "diary", f"The night after day {day}, I thought back on it: {text[:300]}", 6)
        sim.emit("diary", f"{c.name} went over the day in its sleep. A new diary page is ready.", c)
        log.info("diary written for %s, day %s, %s small memories forgotten", c.name, day, forgotten)

    # ------------------------------------------------------- research log
    def _begin_run(self) -> None:
        config = {k: str(v) for k, v in self.s.model_dump().items() if k not in CONFIG_NOT_LOGGED}
        self.db.begin_run(self.s.run_label, PROMPT_VERSION, config)

    def _log_research(self) -> None:
        sim = self.sim
        if sim.new_memories:
            self.db.add_memories([(m.tick, cid, m.kind, m.text, m.importance) for cid, m in sim.new_memories])
            sim.new_memories.clear()
        if sim.paused or sim.tick % self.s.sample_every_ticks:
            return
        for c in sim.alive():
            self.db.add_sample({
                "tick": sim.tick, "day": sim.day_of(), "clock": sim.clock_of(), "creature_id": c.id, "x": c.x, "y": c.y,
                "action": (c.current or {}).get("action"), "asleep": c.asleep, "viewers": sim.viewers,
                "body": {**{k: round(v, 1) for k, v in c.needs.items()}, "fear": round(c.fear, 1),
                         "health": round(c.health, 1), "heart_rate": round(c.heart_rate)},
            })

    async def _search(self, cid: int, query: str) -> None:
        c = self.sim.creatures.get(cid)
        if not c:
            return
        answer = None
        if self.s.search_mode == "web" and self.brain and self.budget.can_spend(c):
            result = await self.brain.web_whisper(query)
            if result:
                answer, usage = result
                self._record(c, usage, WEB_SEARCH_USD)
        if answer is None:
            answer = ask_oracle(query, self.rules, self.sim.rng)
        self.sim.answer_search(cid, query, answer)

    def hello_message(self) -> dict:
        w = self.sim.world
        return {
            "type": "hello",
            "world": {"width": w.width, "height": w.height, "shore_x": w.shore_x, "tiles": ["".join(r) for r in w.tiles]},
            "objects": w.public_objects(),
            "state": self.sim.public_state(),
            "feed": [e.to_dict(self.sim) for e in list(self.sim.feed)[-60:]],
            "fog": self._fog_full(),
            "site": self.s.site_name,
        }

    def _fog_creature(self):
        """The fog shows what the current generation's creature has seen."""
        mains = [c for c in self.sim.alive() if not c.is_friend]
        return mains[-1] if mains else None

    def _fog_full(self) -> dict | None:
        c = self._fog_creature()
        w = self.sim.world
        return {"cid": c.id, "bits": c.explored_b64(w.width * w.height)} if c else None

    def _tick_message(self, events) -> dict:
        msg: dict = {"type": "tick", "state": self.sim.public_state(), "events": [e.to_dict(self.sim) for e in events]}
        reveals, self.sim.new_reveals = self.sim.new_reveals, {}
        fc = self._fog_creature()
        if fc and fc.id != self._fog_cid:
            self._fog_cid = fc.id
            msg["fog"] = self._fog_full()
        elif fc and reveals.get(fc.id):
            msg["reveal"] = {"cid": fc.id, "idx": reveals[fc.id]}
        # object diff since the last broadcast
        version = (id(self.sim.world), self.sim.world.version)
        if version == self._sent_version:
            return msg  # nothing changed, so skip comparing a thousand objects
        self._sent_version = version
        current = {o.id: json.dumps(o.to_dict(), sort_keys=True) for o in self.sim.world.objects.values()}
        upsert = [json.loads(v) for k, v in current.items() if self._sent_objects.get(k) != v]
        removed = [k for k in self._sent_objects if k not in current]
        if upsert or removed:
            msg["objects"] = {"upsert": upsert, "remove": removed}
        self._sent_objects = current
        return msg

    # --------------------------------------------------------------- gifts
    def fulfil(self, order_id: str) -> bool:
        order = self.db.get_order(order_id)
        if not order or order["status"] != "paid":
            return False
        gift = CATALOG.get(order["gift_id"])
        if not gift:
            self.db.set_order_status(order_id, "failed", only_from="paid")
            return False
        title = None
        if gift.book_slug and gift.book_slug in self.library.books:
            title = self.library.books[gift.book_slug].title
        # claim the order first so concurrent calls can't double-deliver
        if not self.db.set_order_status(order_id, "fulfilling", only_from="paid"):
            return False
        if self.sim.deliver_gift(dict(gift.items), book_title=title, label=gift.name.lower()):
            self.db.set_order_status(order_id, "fulfilled", only_from="fulfilling")
            return True
        self.db.set_order_status(order_id, "paid", only_from="fulfilling")  # nobody alive yet: retry later
        return False

    def _retry_paid_orders(self) -> None:
        rows = self.db._exec("SELECT id FROM orders WHERE status = 'paid' ORDER BY created_at LIMIT 5").fetchall()
        for r in rows:
            self.fulfil(r["id"])

    @staticmethod
    def new_order_id() -> str:
        return "ord_" + uuid.uuid4().hex
