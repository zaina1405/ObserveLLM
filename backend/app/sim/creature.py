"""A creature's body: needs, health, inventory and death. Its mind lives in
app/brain; this module never calls an LLM."""

from __future__ import annotations

import base64
import random
from dataclasses import asdict, dataclass, field

NEED_NAMES = ("hunger", "thirst", "energy", "warmth", "fun")  # 100 = satisfied
CARRY_LIMIT = 20
CART_BONUS = 30

_SYLLABLES = ["ka", "ru", "mo", "ti", "na", "ob", "ze", "lu", "gra", "ul", "po", "ish", "en", "da", "vo", "rek"]


def make_name(rng: random.Random) -> str:
    return "".join(rng.choice(_SYLLABLES) for _ in range(rng.randint(2, 3))).capitalize()


@dataclass
class Creature:
    id: int
    name: str
    generation: int
    x: int
    y: int
    born_tick: int
    needs: dict[str, float] = field(default_factory=lambda: {n: 80.0 for n in NEED_NAMES})
    fear: float = 10.0  # 0 calm .. 100 terrified
    health: float = 100.0
    heart_rate: float = 80.0  # beats per minute; a body signal viewers can watch
    inventory: dict[str, int] = field(default_factory=dict)
    known_recipes: list[str] = field(default_factory=list)
    known_structures: list[str] = field(default_factory=list)
    alive: bool = True
    died_tick: int | None = None
    cause_of_death: str | None = None
    asleep: bool = False
    sick_minutes: float = 0.0  # in-world minutes of sickness left
    # mind-facing state (written by engine/brain, shown to viewers)
    plan: list[dict] = field(default_factory=list)
    current: dict | None = None  # the action being executed, with progress
    thought: str = "..."
    mood: str = "curious"
    speech: str | None = None
    speech_until: int = 0
    last_think_tick: int = -10_000
    thinking: bool = False
    brain_mode: str = "instinct"  # "llm" or "instinct" (fallback/no budget)
    thoughts_today: int = 0  # model calls so far today
    thought_credit: float = 20.0  # refills while awake; each model call spends one
    last_diary_day: int = 0
    fun_log: dict[str, int] = field(default_factory=dict)  # activity -> tick it was last fun
    searches_today: int = 0
    borrows_today: int = 0
    books: list[str] = field(default_factory=list)  # titles it holds
    is_friend: bool = False
    budget_usd: float | None = None  # prepaid budget for friend creatures
    spent_usd: float = 0.0
    spent_today_usd: float = 0.0
    seen_kinds: list[str] = field(default_factory=list)
    # its own inner life, in its own words (written by the brain, never by us)
    aim: str = ""  # a long-term aim it chose for itself, or ""
    names: dict[str, str] = field(default_factory=dict)  # world word -> what it calls it
    wrote: list[str] = field(default_factory=list)  # titles of books it has written
    found: list[str] = field(default_factory=list)  # mysteries it has found (object kinds)
    explored: str = ""  # base64 bitmap of the tiles it has seen with its own eyes

    # ------------------------------------------------------------ explored
    def _grid(self, size: int) -> bytearray:
        bits = getattr(self, "_bits", None)
        if bits is None or len(bits) * 8 < size:
            raw = base64.b64decode(self.explored) if self.explored else b""
            bits = bytearray(raw.ljust((size + 7) // 8, b"\0"))
            self._bits = bits
        return bits

    def explore(self, idxs, size: int) -> list[int]:
        """Mark tiles as seen. Returns the ones that were new."""
        bits = self._grid(size)
        new = []
        for i in idxs:
            if not bits[i >> 3] & (1 << (i & 7)):
                bits[i >> 3] |= 1 << (i & 7)
                new.append(i)
        return new

    def explored_b64(self, size: int) -> str:
        return base64.b64encode(bytes(self._grid(size))).decode()

    def explored_count(self, size: int) -> int:
        return sum(bin(b).count("1") for b in self._grid(size))

    def call(self, thing: str) -> str:
        """How it would say a thing: its own name for it if it gave one."""
        own = self.names.get(thing)
        return f"{thing.replace('_', ' ')} (you call it \"{own}\")" if own else thing

    # ------------------------------------------------------------- inventory
    def count(self, item: str) -> int:
        return self.inventory.get(item, 0)

    def carried(self) -> int:
        return sum(self.inventory.values())

    def capacity(self) -> int:
        return CARRY_LIMIT + (CART_BONUS if self.count("cart") else 0)

    def give(self, item: str, qty: int = 1) -> int:
        """Add up to qty items, limited by carrying capacity. Returns added."""
        room = max(0, self.capacity() - self.carried())
        n = min(qty, room)
        if n > 0:
            self.inventory[item] = self.inventory.get(item, 0) + n
        return n

    def take(self, item: str, qty: int = 1) -> bool:
        if self.inventory.get(item, 0) < qty:
            return False
        self.inventory[item] -= qty
        if self.inventory[item] <= 0:
            del self.inventory[item]
        return True

    # ---------------------------------------------------------------- body
    def age_days(self, tick: int, ticks_per_day: int) -> float:
        return (tick - self.born_tick) / ticks_per_day

    def lowest_need(self) -> tuple[str, float]:
        name = min(self.needs, key=self.needs.get)  # type: ignore[arg-type]
        return name, self.needs[name]

    def clamp(self) -> None:
        for k, v in self.needs.items():
            self.needs[k] = max(0.0, min(100.0, v))
        self.fear = max(0.0, min(100.0, self.fear))
        self.health = max(0.0, min(100.0, self.health))

    def die(self, tick: int, cause: str) -> None:
        self.alive = False
        self.heart_rate = 0.0
        self.died_tick = tick
        self.cause_of_death = cause
        self.plan = []
        self.current = None
        self.asleep = False
        self.thinking = False

    # --------------------------------------------------------- serialize
    def to_dict(self) -> dict:
        if getattr(self, "_bits", None) is not None:
            self.explored = base64.b64encode(bytes(self._bits)).decode()
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Creature":
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in d.items() if k in known})

    def public(self) -> dict:
        """What viewers see. No internal budget numbers."""
        return {
            "id": self.id,
            "name": self.name,
            "generation": self.generation,
            "x": self.x,
            "y": self.y,
            "needs": {k: round(v, 1) for k, v in self.needs.items()},
            "fear": round(self.fear, 1),
            "health": round(self.health, 1),
            "heart_rate": round(self.heart_rate),
            "inventory": dict(self.inventory),
            "alive": self.alive,
            "asleep": self.asleep,
            "poisoned": self.sick_minutes > 0,
            "thought": self.thought,
            "mood": self.mood,
            "speech": self.speech,
            "action": (self.current or {}).get("action"),
            "plan": [p.get("action") for p in self.plan],
            "thinking": self.thinking,
            "brain_mode": self.brain_mode,
            "known_recipes": list(self.known_recipes),
            "known_structures": list(self.known_structures),
            "aim": self.aim,
            "names": dict(self.names),
            "wrote": list(self.wrote),
            "found": list(self.found),
            "searches_today": self.searches_today,
            "books": list(self.books),
            "is_friend": self.is_friend,
            "cause_of_death": self.cause_of_death,
        }
