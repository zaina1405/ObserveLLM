"""Loads the hidden world rules (items, recipes, structures) and answers
"what happens if I combine these?". The creature only ever learns rules by
trying them, by reading carvings/books, or by spending a search."""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Recipe:
    id: str
    inputs: dict[str, int]
    output: dict[str, int]
    tools: tuple[str, ...] = ()
    near: str | None = None


@dataclass
class Rules:
    items: dict[str, dict]
    recipes: list[Recipe]
    structures: dict[str, dict]
    _by_inputs: dict[tuple, list[Recipe]] = field(default_factory=dict, repr=False)

    @classmethod
    def load(cls, path: Path) -> "Rules":
        raw = json.loads(path.read_text(encoding="utf-8"))
        recipes = [
            Recipe(
                id=r["id"],
                inputs=dict(r["inputs"]),
                output=dict(r["output"]),
                tools=tuple(r.get("tools", [])),
                near=r.get("near"),
            )
            for r in raw["recipes"]
        ]
        rules = cls(items=raw["items"], recipes=recipes, structures=raw["structures"])
        for r in recipes:
            rules._by_inputs.setdefault(_key(r.inputs), []).append(r)
        rules._check()
        return rules

    def _check(self) -> None:
        for r in self.recipes:
            for name in list(r.inputs) + list(r.output):
                if name not in self.items:
                    raise ValueError(f"recipe {r.id} references unknown item {name!r}")
        for s, spec in self.structures.items():
            for name in spec["cost"]:
                if name not in self.items:
                    raise ValueError(f"structure {s} costs unknown item {name!r}")

    def is_item(self, name: str) -> bool:
        return name in self.items

    def tags(self, item: str) -> list[str]:
        return self.items.get(item, {}).get("tags", [])

    def has_tag(self, inventory: dict[str, int], tag: str) -> bool:
        return any(qty > 0 and tag in self.tags(name) for name, qty in inventory.items())

    def match(
        self, items: list[str], inventory: dict[str, int], near: set[str]
    ) -> tuple[Recipe | None, str]:
        """Return (recipe, reason). reason explains a failure in-world terms."""
        wanted = Counter(items)
        for name, qty in wanted.items():
            if inventory.get(name, 0) < qty:
                return None, f"you do not have {qty} {name}"
        candidates = self._by_inputs.get(_key(wanted), [])
        if not candidates:
            return None, "nothing happens"
        for r in candidates:
            if r.near and r.near not in near:
                continue
            if any(not self.has_tag(inventory, t) for t in r.tools):
                continue
            return r, "ok"
        # Something *almost* works: give a vague nudge, which is fun to watch.
        r = candidates[0]
        if r.near and r.near not in near:
            return None, "the pieces fit together but something is missing... warmth? fire?"
        return None, "the pieces fit together but you need something sharp or strong to work them"


def _key(c: dict[str, int] | Counter) -> tuple:
    return tuple(sorted((k, v) for k, v in c.items() if v > 0))
