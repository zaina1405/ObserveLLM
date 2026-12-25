"""AnthropicBrain against a fake client: checks request shape and parsing
without spending money."""

import asyncio
import json
from types import SimpleNamespace

from app.brain.llm import AnthropicBrain
from app.brain.prompts import DECISION_SCHEMA


class FakeMessages:
    def __init__(self, payload, stop_reason="end_turn"):
        self.payload = payload
        self.stop_reason = stop_reason
        self.calls = []

    async def create(self, **kw):
        self.calls.append(kw)
        return SimpleNamespace(
            stop_reason=self.stop_reason,
            content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=json.dumps(self.payload))],
            usage=SimpleNamespace(input_tokens=1200, output_tokens=150, cache_creation_input_tokens=0, cache_read_input_tokens=0),
        )


def brain(settings, payload, stop_reason="end_turn"):
    settings.anthropic_api_key = "sk-test"
    b = AnthropicBrain(settings)
    b.client = SimpleNamespace(messages=FakeMessages(payload, stop_reason))
    return b


def test_decide_parses_and_sends_structured_request(settings, sim, creature):
    payload = {
        "thought": "The water shines. I am thirsty.", "mood": "thirsty",
        "plan": [{"action": "drink", "target": "", "items": [], "x": -1, "y": -1, "text": ""},
                 {"action": "gather", "target": "reeds", "items": [], "x": -1, "y": -1, "text": ""}],
        "remember": "", "importance": 3,
    }
    b = brain(settings, payload)
    d = asyncio.run(b.decide(sim, creature, "thirst is low"))
    assert d.source == "llm"
    assert d.plan == [{"action": "drink"}, {"action": "gather", "target": "reeds"}]
    call = b.client.messages.calls[0]
    assert call["model"] == settings.brain_model
    assert call["output_config"]["format"]["schema"] is DECISION_SCHEMA
    assert "thinking" not in call  # Haiku 5.5 thinks adaptively by default; effort controls cost
    assert "thirst is low" in call["messages"][0]["content"]


def test_refusal_returns_empty_plan(settings, sim, creature):
    b = brain(settings, {}, stop_reason="refusal")
    d = asyncio.run(b.decide(sim, creature, "x"))
    assert d.plan == [] and d.usage is not None


def test_schema_is_strict():
    def walk(s):
        if s.get("type") == "object":
            assert s["additionalProperties"] is False
            assert set(s["required"]) == set(s["properties"])
            for v in s["properties"].values():
                walk(v)
        if s.get("type") == "array":
            walk(s["items"])
    walk(DECISION_SCHEMA)


def test_diary_falls_back_to_everyday_model_and_bills_both(settings, sim, creature):
    b = brain(settings, {"diary": "I ate. I slept.", "beliefs": ["Berries are food."] * 20})
    real = b.client.messages.create

    async def refuse_first(**kw):
        resp = await real(**kw)
        if kw["model"] == settings.diary_model:
            resp.stop_reason = "refusal"
        return resp

    b.client.messages.create = refuse_first
    page, used = asyncio.run(b.write_diary(sim, creature, []))
    assert page.model == settings.brain_model and len(page.beliefs) == 10
    assert [on_diary for _, on_diary in used] == [True, False]
