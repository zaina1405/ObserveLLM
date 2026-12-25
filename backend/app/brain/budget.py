"""Hard spending caps. Every LLM call is priced from response.usage and
recorded; once a cap is reached the creature thinks with instinct only (no
API calls) until the next day (world_timezone). Friend creatures also draw down their own
prepaid budget and fade when it runs out."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_creation_input_tokens: int = 0
    cache_read_input_tokens: int = 0

    @classmethod
    def from_response(cls, usage) -> "Usage":
        return cls(
            input_tokens=getattr(usage, "input_tokens", 0) or 0,
            output_tokens=getattr(usage, "output_tokens", 0) or 0,
            cache_creation_input_tokens=getattr(usage, "cache_creation_input_tokens", 0) or 0,
            cache_read_input_tokens=getattr(usage, "cache_read_input_tokens", 0) or 0,
        )


class Budget:
    def __init__(self, settings, spent_today_global: float = 0.0, day: str = ""):
        self.s = settings
        self.day = day
        self.spent_today = spent_today_global
        self.calls_today = 0

    def roll(self, utc_date: str) -> None:
        if utc_date != self.day:
            self.day = utc_date
            self.spent_today = 0.0
            self.calls_today = 0

    def cost(self, u: Usage, diary: bool = False) -> float:
        pin = (self.s.price_diary_input_per_mtok if diary else self.s.price_input_per_mtok) / 1_000_000
        pout = (self.s.price_diary_output_per_mtok if diary else self.s.price_output_per_mtok) / 1_000_000
        return (
            u.input_tokens * pin
            + u.cache_creation_input_tokens * pin * 1.25
            + u.cache_read_input_tokens * pin * 0.1
            + u.output_tokens * pout
        )

    def can_spend(self, creature) -> bool:
        if self.spent_today >= self.s.daily_budget_usd_global:
            return False
        if creature.spent_today_usd >= self.s.daily_budget_usd_per_creature:
            return False
        if creature.budget_usd is not None and creature.spent_usd >= creature.budget_usd:
            return False
        return True

    def record(self, creature, u: Usage, diary: bool = False) -> float:
        usd = self.cost(u, diary)
        self.spent_today += usd
        self.calls_today += 1
        if creature is not None:
            creature.spent_usd += usd
            creature.spent_today_usd += usd
        return usd

    def summary(self) -> dict:
        return {
            "day": self.day,
            "spent_today_usd": round(self.spent_today, 4),
            "cap_usd": self.s.daily_budget_usd_global,
            "calls_today": self.calls_today,
        }
