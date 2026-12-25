"""Memory stream in the style of "Generative Agents" (Park et al., 2023).

Every observation, action result, thought and reflection is a memory with an
importance score. Retrieval ranks memories by recency + importance +
relevance, so the prompt stays small no matter how long the creature lives.
Relevance here is keyword overlap: cheap, deterministic and good enough for a
tiny world. Swap in embeddings later if the vocabulary grows.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

_WORD = re.compile(r"[a-z_]{3,}")
_STOP = {"the", "and", "you", "your", "with", "that", "this", "from", "for", "are", "was", "but", "not", "have", "has", "near"}

MAX_MEMORIES = 2000
RECENCY_HALF_LIFE_HOURS = 72.0  # in-world hours until a memory feels half as fresh


def keywords(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if w not in _STOP}


@dataclass
class Memory:
    tick: int
    kind: str  # observation | action | thought | reflection | discovery | knowledge | social
    text: str
    importance: int  # 1..10
    keys: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


class MemoryStream:
    def __init__(self, memories: list[Memory] | None = None, importance_since_reflection: int = 0,
                 core: list[str] | None = None, questions: list[str] | None = None):
        self.memories: list[Memory] = memories or []
        self.core: list[str] = core or []  # long-term beliefs, rewritten each night
        self.questions: list[str] = questions or []  # what it wonders about, in its own words
        self.importance_since_reflection = importance_since_reflection

    def add(self, tick: int, kind: str, text: str, importance: int) -> Memory:
        importance = max(1, min(10, int(importance)))
        text = text.strip()[:400]
        # Collapse repeats of the exact same note (e.g. "you drink water").
        if self.memories and self.memories[-1].text == text:
            self.memories[-1].tick = tick
            return self.memories[-1]
        m = Memory(tick, kind, text, importance, sorted(keywords(text)))
        self.memories.append(m)
        if kind != "reflection":
            self.importance_since_reflection += importance
        self._prune()
        return m

    def _prune(self) -> None:
        if len(self.memories) <= MAX_MEMORIES:
            return
        # Forget the least important old memories first; keep reflections.
        keep_recent = self.memories[-100:]
        older = sorted(self.memories[:-100], key=lambda m: (m.kind in ("reflection", "diary"), m.importance, m.tick))
        drop = len(self.memories) - MAX_MEMORIES
        dropped = {id(m) for m in older[:drop]}
        self.memories = [m for m in self.memories[:-100] if id(m) not in dropped] + keep_recent

    def recent(self, n: int) -> list[Memory]:
        return self.memories[-n:]

    def retrieve(self, query: str, now: int, k: int = 6, exclude_recent: int = 0,
                 ticks_per_hour: float = 3600.0) -> list[Memory]:
        q = keywords(query)
        pool = self.memories[: len(self.memories) - exclude_recent] if exclude_recent else self.memories
        scored = []
        for m in pool:
            age_hours = max(0, now - m.tick) / ticks_per_hour
            recency = 0.5 ** (age_hours / RECENCY_HALF_LIFE_HOURS)
            relevance = len(q & set(m.keys)) / (len(q) ** 0.5 + 1) if q else 0.0
            bonus = 0.3 if m.kind in ("reflection", "diary", "discovery", "knowledge") else 0.0
            scored.append((recency + m.importance / 10 + relevance * 1.5 + bonus, m))
        scored.sort(key=lambda s: s[0], reverse=True)
        return [m for _, m in scored[:k]]

    def since(self, tick: int) -> list[Memory]:
        return [m for m in self.memories if m.tick >= tick]

    def consolidate(self, before_tick: int) -> int:
        """Sleep tidies up: small routine memories from before `before_tick`
        are forgotten. Anything that mattered (importance 4+) stays."""
        keep = [m for m in self.memories if m.tick >= before_tick or m.importance >= 4]
        forgotten = len(self.memories) - len(keep)
        self.memories = keep
        return forgotten

    def reflections(self, n: int = 5) -> list[Memory]:
        return [m for m in self.memories if m.kind == "reflection"][-n:]

    def should_reflect(self, threshold: int) -> bool:
        return self.importance_since_reflection >= threshold

    def to_dict(self) -> dict:
        return {"memories": [m.to_dict() for m in self.memories], "isr": self.importance_since_reflection, "core": list(self.core), "questions": list(self.questions)}

    @classmethod
    def from_dict(cls, d: dict) -> "MemoryStream":
        return cls([Memory(**m) for m in d.get("memories", [])], d.get("isr", 0), d.get("core", []), d.get("questions", []))
