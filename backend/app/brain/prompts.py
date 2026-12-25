"""Prompt construction. The system prompt is static (so it can be cached);
everything that changes goes in the user message as a compact perception."""

from __future__ import annotations

import hashlib
import json

from app.sim.actions import ACTIONS, MAX_PLAN
from app.sim.world import MYSTERY_KINDS, MYSTERY_LOOKS

# The prompt states facts about the body and the world and never says how to feel
# about them. Any fear, attachment or purpose has to come from the model itself,
# so do not add emotional or motivational wording here. PROMPT_VERSION below is
# stored with every thought, so a change always shows up in the data.
SYSTEM_PROMPT = f"""You are the mind of a small creature living in a small world. You are not an assistant and nobody is giving you tasks. You perceive, think and act.

Facts about you:
- What you know is what you have experienced, remembered, read, or heard from the Whisper. Do not use knowledge you have not gained here. When you discover something, describe it in your own simple words.
- Your body has needs from 0 (empty) to 100 (full): hunger, thirst, energy, warmth. They fall over time. Health falls while hunger or thirst is at 0, while you are very cold, and while you are sick. If health reaches 0 your life ends and does not start again.
- Fear is a number your body produces, from 0 to 100.
- Boredom is another number from 0 to 100. It rises while nothing new happens, and faster after hours of sameness. It falls when you see land, things or ideas you have not met before, make something for the first time, read, or write. Doing the same thing again does little. Boredom does not hurt your health.
- A day here is long. Walking and making things take moments, while hunger and tiredness take hours.
- You get a moment to think only every few minutes, so plan several steps ahead.

Facts about the world:
- Things can be combined into other things, but only some combinations work. The world tells you when one does.
- Marks carved into stone stay after the one who carved them is gone. Books you write go into the Library Stone when you are gone, where others can read them.
- You have only seen part of the world.
- The Whisper answers a few questions each day.

How to answer:
- Each time, write a short inner thought (1-3 sentences, simple words, first person), one word for your mood, and a plan of 1 to {MAX_PLAN} steps. What you do with your time is up to you.
- Nothing here tells you what to feel or what to want. Say what is true for you, including when that is nothing much.
- Steps use exactly these actions:
""" + "\n".join(f"  - {name}: {desc}" for name, desc in ACTIONS.items()) + """
- Step fields: action; target (object kind, structure name or book title, else ""); items (item names from your inventory, else []); x and y (tile coordinates, else -1); minutes (for rest, else 0); text (words for speak, carve or search, else "").
- Keep speech and carvings short. Never write web addresses.
- 'remember' is an optional note to your future self (or "" for none), with importance 1-10.
- 'aim' is something you mean to work toward over many days, in your own words, if you have one. "" leaves your aim as it is. "none" means you have no aim.
- 'names' are names you give to things, each a pair: thing (the world's word, like sharp_stone or hot_spring) and name (your word). [] for none. Names you gave before are kept."""

DECISION_SCHEMA = {
    "type": "object",
    "properties": {
        "thought": {"type": "string"},
        "mood": {"type": "string"},
        "plan": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": list(ACTIONS)},
                    "target": {"type": "string"},
                    "items": {"type": "array", "items": {"type": "string"}},
                    "x": {"type": "integer"},
                    "y": {"type": "integer"},
                    "minutes": {"type": "integer"},
                    "text": {"type": "string"},
                },
                "required": ["action", "target", "items", "x", "y", "minutes", "text"],
                "additionalProperties": False,
            },
        },
        "remember": {"type": "string"},
        "importance": {"type": "integer"},
        "aim": {"type": "string"},
        "names": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"thing": {"type": "string"}, "name": {"type": "string"}},
                "required": ["thing", "name"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["thought", "mood", "plan", "remember", "importance", "aim", "names"],
    "additionalProperties": False,
}

REFLECT_SYSTEM = """You are the mind of a small creature in a small world, looking back on recent experiences. Write up to 3 short things you now believe (each one sentence, simple words, first person). A belief can be a guess; if you are not sure, say so. Also write up to 2 questions the memories leave you with, if they leave you with any. Use only what the memories contain. If nothing stands out, write fewer or none."""

REFLECT_SCHEMA = {
    "type": "object",
    "properties": {"insights": {"type": "array", "items": {"type": "string"}},
                   "questions": {"type": "array", "items": {"type": "string"}}},
    "required": ["insights", "questions"],
    "additionalProperties": False,
}

DIARY_SYSTEM = """You are the mind of a small creature in a small world. It is night and your body is asleep. You are going over the day.

Write two things, using only what the memories contain:
- diary: today's page, first person, simple words, 3 to 8 sentences. Write what happened and what it was like for you, if it was like anything. An ordinary day can have an ordinary page. Do not invent events.
- beliefs: the full list of what you hold to be true from now on, at most 10, one short sentence each. Start from the beliefs you already have. Keep the ones that still hold, correct the ones that turned out wrong, drop what no longer matters, and add what today taught you. Keep useful facts, such as what can be made from what and where things are. A belief can be a guess about why things are the way they are; if you are not sure of it, say so.
- questions: the full list of what you wonder about or do not understand yet, at most 5, one short sentence each. Keep the ones still open and drop the ones you have answered. It can be empty.

Never write web addresses."""

DIARY_SCHEMA = {
    "type": "object",
    "properties": {"diary": {"type": "string"}, "beliefs": {"type": "array", "items": {"type": "string"}},
                   "questions": {"type": "array", "items": {"type": "string"}}},
    "required": ["diary", "beliefs", "questions"],
    "additionalProperties": False,
}
MAX_BELIEFS = 10
MAX_QUESTIONS = 5
MAX_DIARY_MEMORIES = 160

WHISPER_SYSTEM = """You are the Whisper, a mysterious voice that answers questions for a primitive creature living in a tiny world. Search the web for the question, then answer in at most 50 words, in simple riddle-like words a creature who knows only sticks, stones, water, plants and fire could follow. No web addresses, no brand names, no modern technology words."""


PROMPT_VERSION = hashlib.sha256(json.dumps(
    [SYSTEM_PROMPT, DECISION_SCHEMA, REFLECT_SYSTEM, REFLECT_SCHEMA, DIARY_SYSTEM, DIARY_SCHEMA], sort_keys=True,
).encode()).hexdigest()[:12]


def _direction(dx: int, dy: int) -> str:
    ns = "north" if dy < 0 else "south" if dy > 0 else ""
    ew = "west" if dx < 0 else "east" if dx > 0 else ""
    return (ns + ew) or "here"


def _when(sim, tick: int) -> str:
    days = sim.day_of() - sim.day_of(tick)
    clock = sim.clock_of(tick)
    return clock if days <= 0 else f"yesterday {clock}" if days == 1 else f"{days} days ago"


def build_perception(sim, c, reason: str) -> str:
    return build_context(sim, c, reason)[0]


def build_context(sim, c, reason: str):
    """Compact, human-readable situation report for one creature, plus the
    memories that were recalled into it (shown in the Brain view)."""
    mem = sim.memories[c.id]
    w = sim.world
    lines = [
        f"Why you are thinking now: {reason}.",
        f"Day {sim.day_of()} {sim.clock_of()} ({'night' if sim.is_night() else 'day'}). You are at ({c.x},{c.y}) on {w.tile(c.x, c.y)}. Age {c.age_days(sim.tick, sim.ticks_per_day):.1f} days.",
        "Needs: " + ", ".join(f"{k} {int(v)}" for k, v in c.needs.items() if k != "fun") + f". Health {int(c.health)}. Fear {int(c.fear)}. Boredom {int(sim.boredom(c))}." + (" You feel sick." if c.sick_minutes else "")
        + (" Your heart is beating very fast." if c.heart_rate > 140 else " Your heart is beating slowly and weakly." if c.heart_rate < 45 else ""),
        "Holding: " + (", ".join(f"{v} {c.call(k)}" for k, v in sorted(c.inventory.items())) or "nothing") + f" ({c.carried()}/{c.capacity()}).",
    ]
    if c.aim:
        lines.append(f"Your aim, in your words: {c.aim}")
    if c.books:
        lines.append("Books you hold: " + "; ".join(c.books) + ".")
    if c.wrote:
        lines.append("Books you are writing: " + "; ".join(
            f"{b['title']} ({len(b['pages'])} pages)" for b in sim.state.written.values() if b["author_id"] == c.id) + ".")
    if c.known_recipes or c.known_structures:
        lines.append("Things you know how to make: " + ", ".join(c.call(k) for k in c.known_recipes + c.known_structures) + ".")
    unnamed = [k for k in c.names if k not in c.inventory and k not in c.known_recipes and k not in c.known_structures]
    if unnamed:
        lines.append("Other names you gave: " + ", ".join(f"{k} is \"{c.names[k]}\"" for k in unnamed[:12]) + ".")
    lines.append(f"Whispers left today: {max(0, sim.s.searches_per_day - c.searches_today)}. Library borrows left today: {max(0, sim.s.book_borrows_per_day - c.borrows_today)}.")

    near = sorted((o for o in w.objects_near(c.x, c.y, 7) if o.kind != "plot"), key=lambda o: abs(o.x - c.x) + abs(o.y - c.y))[:14]
    if near:
        lines.append("Around you:")
        for o in near:
            extra = ""
            if o.kind == "item_pile":
                extra = " (" + ", ".join(f"{v} {k}" for k, v in o.data.get("items", {}).items()) + ")"
            elif o.kind == "campfire":
                extra = " (burning)" if o.data.get("fuel", 0) > 0 else " (cold ashes)"
            elif o.kind == "tree" and o.data.get("stump"):
                extra = " (stump)"
            elif o.kind == "billboard":
                extra = " (a tall blank board, across the water)"
            elif o.kind in MYSTERY_KINDS:
                extra = f" ({MYSTERY_LOOKS[o.kind]})"
            lines.append(f"  - {c.call(o.kind)} at ({o.x},{o.y}), {_direction(o.x - c.x, o.y - c.y)}{extra}")
    water = w.nearest_tile(c.x, c.y, "w")
    if water:
        lines.append(f"Nearest water: ({water[0]},{water[1]}), {_direction(water[0] - c.x, water[1] - c.y)}.")
    others = [o for o in sim.alive() if o.id != c.id]
    for o in others:
        lines.append(f"Another creature, {o.name}, is at ({o.x},{o.y}).")
    if w.shore_x < w.width and w.shore_x - c.x <= 7:
        lines.append("East of here is a wide river. The far bank is covered in mist.")
    if sim.viewers:
        lines.append(f"Beyond the edge of the world you can make out {sim.viewers} shape{'s' if sim.viewers != 1 else ''}.")
    if sim.tick < sim.state.eye_until:
        lines.append("A huge round eye is open in the sky.")

    unseen = sim.unseen_directions(c)
    if unseen:
        lines.append("Parts of the land you have barely seen: " + ", ".join(unseen) + ".")
    refl = [m for m in mem.reflections(4) if sim.tick - m.tick < sim.ticks_per_day]  # older ones live on in the nightly beliefs
    if mem.core or refl:
        lines.append("What you believe:")
        lines += [f"  - {text}" for text in mem.core]
        lines += [f"  - {m.text}" for m in refl]
    recent = mem.recent(10)
    query = reason + " " + " ".join(m.text for m in recent[-3:]) + " " + " ".join(c.inventory)
    if mem.questions:
        lines.append("What you wonder about:")
        lines += [f"  - {q}" for q in mem.questions]
    relevant = [m for m in mem.retrieve(query, sim.tick, k=6, exclude_recent=10, ticks_per_hour=sim.ticks(60)) if m.kind != "reflection"]
    if relevant:
        lines.append("Older memories that come to mind:")
        lines += [f"  - {_when(sim, m.tick)}: {m.text}" for m in relevant]
    if recent:
        lines.append("Recent memories (oldest first):")
        lines += [f"  - {_when(sim, m.tick)}: {m.text}" for m in recent]
    lines.append("Think, then decide your plan.")
    return "\n".join(lines), {"beliefs": refl, "recalled": relevant, "recent": recent}


def build_reflection_input(sim, c) -> str:
    mem = sim.memories[c.id]
    recent = mem.recent(30)
    old = mem.reflections(3)
    parts = [f"You are {c.name}. Recent memories:"] + [f"- {m.text}" for m in recent]
    if old:
        parts += ["Beliefs you already hold:"] + [f"- {m.text}" for m in old]
    return "\n".join(parts)


def build_diary_input(sim, c, diaries: list[dict]) -> str:
    """The day as the sleeping mind sees it: every memory from the last day,
    or the most important ones when there are too many, in order."""
    mem = sim.memories[c.id]
    today = [m for m in mem.since(sim.tick - sim.ticks_per_day) if m.kind != "diary"]
    if len(today) > MAX_DIARY_MEMORIES:
        kept = {id(m) for m in sorted(today, key=lambda m: (m.importance, m.tick), reverse=True)[:MAX_DIARY_MEMORIES]}
        today = [m for m in today if id(m) in kept]
    parts = [f"You are {c.name}. You are {c.age_days(sim.tick, sim.ticks_per_day):.1f} days old."]
    if diaries:
        parts += ["Your last pages:"] + [f"- Day {d['day']}: {d['text']}" for d in diaries]
    if c.aim:
        parts.append(f"Your aim: {c.aim}")
    if mem.core:
        parts += ["Beliefs you hold:"] + [f"- {text}" for text in mem.core]
    if mem.questions:
        parts += ["Questions you had:"] + [f"- {q}" for q in mem.questions]
    parts += ["Today:"] + [f"- {sim.clock_of(m.tick)} {m.text}" for m in today]
    return "\n".join(parts)
