"""The action vocabulary the brain may use, and validation of brain output.

The LLM's output is untrusted: every step is normalized, clipped and checked
here before the engine touches it."""

from __future__ import annotations

import re

ACTIONS = {
    "move_to": "walk to tile x,y",
    "go_to": "walk to the nearest <target> (an object kind like tree, rock, campfire, grave, or 'water')",
    "gather": "collect from the nearest <target>: tree, berry_bush, rock, reeds, clay_patch, mushroom_patch, or 'water' to catch fish (needs a spear)",
    "eat": "eat one <items>[0] from your inventory",
    "drink": "drink from adjacent water (walks there) or from a water_pot",
    "fill_pot": "fill a fired_pot with water at the water's edge",
    "sleep": "sleep until rested (warmer in a shelter)",
    "rest": "sit still where you are for <minutes> (1 to 180)",
    "combine": "try to make something from <items> (2-4 item names from inventory). the world decides if it works",
    "build": "build a <target> structure here if you know how and have the materials",
    "add_fuel": "feed <items>[0] to the nearest campfire",
    "pick_up": "pick up everything in the nearest pile of things on the ground",
    "drop": "drop <items> here",
    "inspect": "look closely at the nearest <target> (grave, carving, item_pile, totem...) or at x,y",
    "carve": "carve <text> into stone for whoever comes after you (needs something sharp or charcoal)",
    "speak": "say <text> out loud",
    "search": "spend one whisper to ask the Whisper a question <text> about this world",
    "borrow_book": "borrow the book titled <target> from the Library Stone",
    "read": "read the book titled <target> that you hold",
    "write": "write a page <text> into your own book titled <target> (needs something to make marks with, and clay or a plank to mark on; a new title starts a new book)",
    "use": "use or wear <items>[0] and see what happens",
    "wander": "wander somewhere nearby",
}

ITEM_RE = re.compile(r"[^a-z_]")
MAX_PLAN = 8
MAX_REST_MINUTES = 180
MAX_TEXT = 140
MAX_PAGE = 400  # one written page

# A tiny blocklist: this is shown on a public page. Extend in production or
# replace with a moderation API.
_BLOCKED = re.compile(r"(https?://|www\.|<|>|@|\bkill (all|every) humans?\b)", re.I)


def norm_item(name: str) -> str:
    return ITEM_RE.sub("", name.strip().lower().replace(" ", "_").replace("-", "_"))[:32]


def clean_text(text: str | None, limit: int = MAX_TEXT) -> str:
    if not text:
        return ""
    text = " ".join(str(text).split())[:limit]
    text = "".join(ch for ch in text if ch.isprintable())
    if _BLOCKED.search(text):
        text = _BLOCKED.sub("…", text)
    return text


def validate_plan(raw_plan: object, width: int, height: int) -> list[dict]:
    """Turn the model's plan into a safe list of steps, dropping junk."""
    out: list[dict] = []
    if not isinstance(raw_plan, list):
        return out
    for raw in raw_plan[:MAX_PLAN]:
        if not isinstance(raw, dict):
            continue
        action = str(raw.get("action", "")).strip().lower()
        if action not in ACTIONS:
            continue
        step: dict = {"action": action}
        target = raw.get("target")
        if target:
            step["target"] = clean_text(str(target), 48)
        items = raw.get("items")
        if isinstance(items, list):
            step["items"] = [norm_item(str(i)) for i in items[:4] if str(i).strip()]
        for k, hi in (("x", width - 1), ("y", height - 1)):
            v = raw.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                step[k] = max(0, min(hi, int(v)))
        minutes = raw.get("minutes")
        if isinstance(minutes, (int, float)) and not isinstance(minutes, bool) and minutes > 0:
            step["minutes"] = max(1, min(MAX_REST_MINUTES, int(minutes)))
        text = raw.get("text")
        if text:
            step["text"] = clean_text(str(text), MAX_PAGE if action == "write" else MAX_TEXT)
        out.append(step)
    return out
