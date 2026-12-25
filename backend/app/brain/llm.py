"""Brains. `AnthropicBrain` thinks with Claude; `InstinctBrain` is a cheap
rule-based fallback used when there is no API key, when a spend cap is hit,
or when an API call fails. Both return a `Decision`; the engine validates it."""

from __future__ import annotations

import json
import logging
import random
from dataclasses import dataclass, field

from app.brain.budget import Usage
from app.sim.world import MYSTERY_KINDS
from app.brain.prompts import (
    DECISION_SCHEMA,
    DIARY_SCHEMA,
    DIARY_SYSTEM,
    MAX_BELIEFS,
    MAX_QUESTIONS,
    REFLECT_SCHEMA,
    REFLECT_SYSTEM,
    SYSTEM_PROMPT,
    WHISPER_SYSTEM,
    build_diary_input,
    build_perception,
    build_reflection_input,
)

log = logging.getLogger(__name__)


@dataclass
class Decision:
    thought: str
    mood: str
    plan: list[dict]
    remember: str = ""
    importance: int = 3
    usage: Usage | None = None
    source: str = "instinct"
    aim: str = ""
    names: list[dict] = field(default_factory=list)


@dataclass
class Reflection:
    insights: list[str] = field(default_factory=list)
    usage: Usage | None = None
    questions: list[str] = field(default_factory=list)


@dataclass
class Diary:
    text: str
    beliefs: list[str]
    model: str
    usage: Usage
    on_diary_model: bool  # decides which price applies
    questions: list[str] = field(default_factory=list)


# ====================================================================== instinct
FOODS_BY_VALUE = ["cooked_fish", "roasted_mushroom", "berries", "fish", "mushroom"]
RESOURCES = ["tree", "rock", "reeds", "berry_bush", "clay_patch", "mushroom_patch"]


class InstinctBrain:
    """A dumb-but-alive utility AI. Random combining means even instinct can
    stumble onto discoveries, just slowly."""

    def __init__(self, rng: random.Random | None = None):
        self.rng = rng or random.Random()

    def decide(self, sim, c, reason: str) -> Decision:
        r = self.rng
        n = c.needs
        inv = c.inventory
        food = next((f for f in FOODS_BY_VALUE if inv.get(f) and (f != "mushroom" or n["hunger"] < 20)), None)

        if c.carried() >= c.capacity() - 2:
            junk = max((k for k in inv if k not in FOODS_BY_VALUE), key=inv.get, default=None) or max(inv, key=inv.get)
            return Decision("Too heavy. Put some down.", "annoyed", [{"action": "drop", "items": [junk]}])
        if n["thirst"] < 45:
            return Decision("Throat dry. Water.", "thirsty", [{"action": "drink"}])
        if n["hunger"] < 50:
            if food:
                return Decision(f"Belly empty. Eat {food}.", "hungry", [{"action": "eat", "items": [food]}])
            return Decision("Hungry... berries?", "hungry", [
                {"action": "gather", "target": "berry_bush"},
                {"action": "eat", "items": ["berries"]},
                {"action": "gather", "target": "berry_bush"},
            ])
        if n["energy"] < (65 if sim.is_night() else 20):
            plan = []
            for kind in ("log_home", "shelter"):
                shelter = sim.world.nearest(c.x, c.y, kind)
                if shelter and abs(shelter.x - c.x) + abs(shelter.y - c.y) < 25:
                    plan.append({"action": "go_to", "target": kind})
                    break
            plan.append({"action": "sleep"})
            return Decision("So tired. Sleep.", "sleepy", plan)
        if n["warmth"] < 35:
            fire = sim.world.nearest(c.x, c.y, "campfire", lambda o: o.data.get("fuel", 0) > 0)
            if fire:
                return Decision("Cold. Go to the warm light.", "cold", [{"action": "go_to", "target": "campfire"}, {"action": "rest", "minutes": 30}])
            if inv.get("stick", 0) >= 3 and inv.get("flint"):
                return Decision("Cold... sticks and the sparky stone?", "cold", [{"action": "build", "target": "campfire"}])
            home = sim.world.nearest(c.x, c.y, "log_home")
            if home and abs(home.x - c.x) + abs(home.y - c.y) < 30:
                return Decision("Cold. Home is warm.", "cold", [{"action": "go_to", "target": "log_home"}, {"action": "rest", "minutes": 30}])
        odd = next((o for o in sim.world.objects_near(c.x, c.y, 6) if o.kind in MYSTERY_KINDS and o.kind not in c.found), None)
        if odd:
            return Decision("What is that?", "curious", [{"action": "inspect", "x": odd.x, "y": odd.y}])
        pile = sim.world.nearest(c.x, c.y, "item_pile", lambda o: o.data.get("dropped_by") != c.name)
        if pile and abs(pile.x - c.x) + abs(pile.y - c.y) < 10 and c.carried() < c.capacity() - 3:
            return Decision("Things on the ground. Mine now.", "curious", [{"action": "pick_up"}])

        roll = r.random()
        if n["fun"] < 40 and not sim.is_night() and roll < 0.6:
            spot = sim.frontier(c)
            if spot:
                return Decision("Same, same, same. What is over there?", "restless", [{"action": "move_to", "x": spot[0], "y": spot[1]}])
        held = [k for k, v in inv.items() for _ in range(min(v, 2))]
        if roll < 0.35 and len(held) >= 2:
            items = r.sample(held, k=min(len(held), r.choice([2, 2, 3])))
            return Decision("What if... these together?", "curious", [{"action": "combine", "items": items}])
        if roll < 0.75:
            target = r.choice(RESOURCES)
            return Decision(f"Go get things from {target.replace('_', ' ')}.", "busy", [
                {"action": "gather", "target": target},
                {"action": "gather", "target": target},
            ])
        if roll < 0.82 and c.fear > 50:
            return Decision("Something watches. Be small. Be still.", "scared", [{"action": "rest"}])
        return Decision("Walk. Look.", "restless", [{"action": "wander"}])


# ===================================================================== anthropic
class AnthropicBrain:
    def __init__(self, settings):
        import anthropic

        self._anthropic = anthropic
        self.s = settings
        self.client = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key, timeout=60.0, max_retries=2)

    async def _structured(self, system: str, user: str, schema: dict, max_tokens: int,
                          model: str | None = None, effort: str | None = None):
        return await self.client.messages.create(
            model=model or self.s.brain_model,
            max_tokens=max_tokens,
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": user}],
            output_config={"effort": effort or self.s.brain_effort, "format": {"type": "json_schema", "schema": schema}},
        )

    @staticmethod
    def _json_from(response) -> dict | None:
        if response.stop_reason != "end_turn":  # refusal, max_tokens, schema_enforcement_failed
            log.warning("brain call ended with stop_reason=%s", response.stop_reason)
            return None
        text = next((b.text for b in response.content if b.type == "text"), None)
        if not text:
            return None
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return None
        return data if isinstance(data, dict) else None

    async def decide(self, sim, c, reason: str, perception: str | None = None) -> Decision | None:
        perception = perception or build_perception(sim, c, reason)
        try:
            resp = await self._structured(SYSTEM_PROMPT, perception, DECISION_SCHEMA, self.s.brain_max_tokens)
        except self._anthropic.APIError as e:  # covers status, connection and timeout errors
            log.warning("brain call failed: %s", e)
            return None
        usage = Usage.from_response(resp.usage)
        data = self._json_from(resp)
        if not data:
            return Decision("...", "confused", [], usage=usage, source="llm-failed")
        plan = []
        for step in data.get("plan", []):
            if not isinstance(step, dict):
                continue
            # schema uses "" / -1 / [] for "none"; drop those before validation
            plan.append({k: v for k, v in step.items() if v not in ("", -1, [], None) and (k, v) != ("minutes", 0)})
        return Decision(
            thought=str(data.get("thought", ""))[:300],
            mood=str(data.get("mood", ""))[:24],
            plan=plan,
            remember=str(data.get("remember", ""))[:300],
            importance=int(data.get("importance", 3)) if str(data.get("importance", "3")).lstrip("-").isdigit() else 3,
            usage=usage,
            source="llm",
            aim=str(data.get("aim", ""))[:200],
            names=[n for n in data.get("names", []) if isinstance(n, dict)][:8],
        )

    async def reflect(self, sim, c) -> Reflection | None:
        try:
            resp = await self._structured(REFLECT_SYSTEM, build_reflection_input(sim, c), REFLECT_SCHEMA, 1500)
        except self._anthropic.APIError as e:
            log.warning("reflection failed: %s", e)
            return None
        data = self._json_from(resp) or {}
        insights = [str(i)[:240] for i in data.get("insights", []) if str(i).strip()][:3]
        questions = [str(q)[:200] for q in data.get("questions", []) if str(q).strip()][:2]
        return Reflection(insights, Usage.from_response(resp.usage), questions)

    async def write_diary(self, sim, c, diaries: list[dict]) -> tuple[Diary | None, list[tuple[Usage, bool]]]:
        """The nightly page and the rewritten beliefs. Tries the diary model
        first, then the everyday model. Returns every call's usage, because a
        failed answer is still billed."""
        user = build_diary_input(sim, c, diaries)
        used: list[tuple[Usage, bool]] = []
        for model, effort in ((self.s.diary_model, self.s.diary_effort), (self.s.brain_model, self.s.brain_effort)):
            try:
                resp = await self._structured(DIARY_SYSTEM, user, DIARY_SCHEMA, self.s.diary_max_tokens, model, effort)
            except self._anthropic.APIError as e:
                log.warning("diary call to %s failed: %s", model, e)
                continue
            usage = Usage.from_response(resp.usage)
            on_diary_model = model == self.s.diary_model
            used.append((usage, on_diary_model))
            data = self._json_from(resp) or {}
            text = str(data.get("diary", "")).strip()
            if text:
                beliefs = [str(b).strip() for b in data.get("beliefs", []) if str(b).strip()][:MAX_BELIEFS]
                questions = [str(q).strip() for q in data.get("questions", []) if str(q).strip()][:MAX_QUESTIONS]
                return Diary(text, beliefs, model, usage, on_diary_model, questions), used
        return None, used

    async def web_whisper(self, query: str) -> tuple[str, Usage] | None:
        """Real web search, answered in-world. Only used when SEARCH_MODE=web."""
        try:
            resp = await self.client.messages.create(
                model=self.s.brain_model,
                max_tokens=2000,
                system=WHISPER_SYSTEM,
                messages=[{"role": "user", "content": query}],
                tools=[{"type": "web_search_20260318", "name": "web_search", "max_uses": 1}],
                output_config={"effort": "low"},
            )
        except self._anthropic.APIError as e:
            log.warning("web whisper failed: %s", e)
            return None
        if resp.stop_reason == "refusal":
            return "The Whisper will not speak of that.", Usage.from_response(resp.usage)
        text = " ".join(b.text for b in resp.content if b.type == "text").strip()
        return (text or "The Whisper hums but says nothing."), Usage.from_response(resp.usage)
