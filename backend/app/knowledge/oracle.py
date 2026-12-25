"""The Whisper: the default "search engine". It only knows this world's own
rules, and answers like a riddle, so a search speeds up discovery without
handing the creature real-world knowledge it hasn't earned."""

from __future__ import annotations

import random

from app.brain.memory import keywords
from app.sim.rules import Rules

_PROVERBS = [
    "The Whisper is quiet. Perhaps ask about a thing you hold or a thing you want.",
    "What is sharp can shape what is soft.",
    "Fire changes what it touches.",
    "Two of a thing are sometimes more than two things.",
]


def ask_oracle(query: str, rules: Rules, rng: random.Random) -> str:
    q = keywords(query.replace("_", " ")) | keywords(query)
    best = None
    best_score = 0
    for r in rules.recipes:
        names = set(r.inputs) | set(r.output)
        words = set()
        for n in names:
            words |= {n} | set(n.split("_"))
        score = len(q & words) + (2 if q & set(r.output) else 0)
        if score > best_score:
            best, best_score = r, score
    for name, spec in rules.structures.items():
        words = {name} | set(spec["cost"])
        score = len(q & words) + (2 if name in q else 0)
        if score > best_score:
            best, best_score = (name, spec), score
    if best is None:
        return rng.choice(_PROVERBS)
    if isinstance(best, tuple):
        name, spec = best
        parts = " and ".join(f"{v} {k}" for k, v in spec["cost"].items())
        return f"The Whisper says: a {name} is raised from {parts}."
    parts = " with ".join(f"{v} {k}" for k, v in best.inputs.items())
    extra = ""
    if best.near:
        extra += f", close to a {best.near}"
    if best.tools:
        extra += f", while holding something {' and '.join(best.tools)}"
    out = " and ".join(best.output)
    return f"The Whisper says: {parts}{extra}... becomes {out}."
