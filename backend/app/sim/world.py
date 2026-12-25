"""The sandbox: a small tile grid with resources that regrow, structures,
graves and carvings that outlive the creatures who made them."""

from __future__ import annotations

import math
import random
from collections import deque
from dataclasses import asdict, dataclass, field

# Tile codes kept as single chars so the map serializes compactly.
WATER, SAND, GRASS, FOREST, DIRT, STONE = "w", "s", "g", "f", "d", "r"
TILE_NAMES = {WATER: "water", SAND: "sand", GRASS: "grass", FOREST: "forest", DIRT: "dirt", STONE: "rocky ground"}
WALKABLE = {SAND, GRASS, FOREST, DIRT, STONE}

RESOURCE_KINDS = {"tree", "berry_bush", "rock", "reeds", "clay_patch", "mushroom_patch"}
STRUCTURE_KINDS = {"campfire", "shelter", "totem", "storage", "log_home"}
HOME_KINDS = {"shelter", "log_home"}

# Natural things nobody built, placed far from home. Nothing marks them on
# the map: the creature has to walk there, see them and look closely.
MYSTERY_LOOKS = {
    "fallen_star": "a scorched hollow with a black stone in it",
    "old_bones": "huge pale bones half buried in the ground",
    "marked_cave": "a dark opening in the rock",
    "hot_spring": "a pool of water that steams",
    "fossil_rock": "a rock with a strange pattern on it",
}
MYSTERY_KINDS = set(MYSTERY_LOOKS)
MYSTERY_MIN_DISTANCE = 22

# Land held for a future village. It is drawn once, before the first creature
# is born, because changing the map mid-life would break the study's data.
PLOT_SIZE = 8
PLOT_COLS, PLOT_ROWS = 2, 6
RIVER_WIDTH = 4
FAR_BANK_WIDTH = PLOT_COLS * PLOT_SIZE + PLOT_COLS + 1 + 2  # plots, paths between them, a strip by the river
MIN_MAINLAND_WIDTH = 40


@dataclass
class WorldObject:
    id: int
    kind: str
    x: int
    y: int
    data: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


class World:
    def __init__(self, width: int, height: int, seed: int):
        self.width = width
        self.height = height
        self.seed = seed
        self.rng = random.Random(seed)
        self.tiles: list[list[str]] = []
        self.objects: dict[int, WorldObject] = {}
        self._next_id = 1
        self.shore_x = width  # everything from this column on is out of reach
        self.version = 0  # bumps whenever objects change, so clients can resync

    # ------------------------------------------------------------------ gen
    def generate(self) -> None:
        w, h, rng = self.width, self.height, self.rng
        land_w = max(MIN_MAINLAND_WIDTH, w - FAR_BANK_WIDTH - RIVER_WIDTH) if w >= MIN_MAINLAND_WIDTH else w
        noise = _value_noise(w, h, rng, scale=7.0)
        moist = _value_noise(w, h, rng, scale=5.0)
        # a lake roughly in one quadrant guarantees water exists
        lx, ly = rng.randint(land_w // 4, 3 * land_w // 4), rng.randint(h // 4, 3 * h // 4)
        self.tiles = []
        for y in range(h):
            row = []
            for x in range(w):
                d = math.hypot((x - lx) / 1.4, y - ly)
                e = noise[y][x] - (0.45 if d < 4.2 else 0) + (0.12 if d > 14 else 0)
                if e < 0.25:
                    t = WATER
                elif e < 0.32:
                    t = SAND
                elif e > 0.78:
                    t = STONE
                elif moist[y][x] > 0.58:
                    t = FOREST
                elif moist[y][x] < 0.3:
                    t = DIRT
                else:
                    t = GRASS
                row.append(t)
            self.tiles.append(row)
        self._hold_land()
        self._populate()

    def _hold_land(self) -> None:
        """Cut a river down the east side and lay out the closed plots and the
        blank billboard behind it. Small worlds (tests, lab runs) skip this."""
        need_h = PLOT_ROWS * PLOT_SIZE + PLOT_ROWS + 1
        far_x = self.width - FAR_BANK_WIDTH
        river_x = far_x - RIVER_WIDTH
        if river_x < MIN_MAINLAND_WIDTH or self.height < need_h:
            return
        self.shore_x = river_x - 2
        for y in range(self.height):
            bend = round(1.5 * math.sin(y / 6) - 0.5)  # -2..1, so the river is never thinner than 3
            for x in range(self.shore_x, self.width):
                self.tiles[y][x] = GRASS if x >= far_x else WATER if x >= river_x + bend else SAND
        top = (self.height - need_h) // 2 + 1
        n = 0
        for row in range(PLOT_ROWS):
            for col in range(PLOT_COLS):
                n += 1
                self.add("plot", far_x + 3 + col * (PLOT_SIZE + 1), top + row * (PLOT_SIZE + 1),
                         number=n, w=PLOT_SIZE, h=PLOT_SIZE, status="reserved")
        self.add("billboard", far_x + 1, self.height // 2, blank=True)

    def _populate(self) -> None:
        rng = self.rng
        for y in range(self.height):
            for x in range(self.shore_x):
                t = self.tiles[y][x]
                near_water = self.is_near(x, y, WATER, 1)
                roll = rng.random()
                if t == FOREST and roll < 0.30:
                    self.add("tree", x, y, sticks=3, logs=3)
                elif t == FOREST and roll < 0.36:
                    self.add("mushroom_patch", x, y, mushrooms=2)
                elif t == GRASS and roll < 0.06:
                    self.add("berry_bush", x, y, berries=4)
                elif t == GRASS and roll < 0.10:
                    self.add("tree", x, y, sticks=3, logs=3)
                elif t == STONE and roll < 0.35:
                    self.add("rock", x, y, stones=6)
                elif t == SAND and near_water and roll < 0.25:
                    self.add("reeds", x, y, fiber=3)
                elif t == SAND and near_water and roll < 0.33:
                    self.add("clay_patch", x, y, clay=4)
                elif t == DIRT and roll < 0.05:
                    self.add("rock", x, y, stones=4)
        # make sure every essential resource exists at least twice
        for kind, tile_ok, data in [
            ("berry_bush", {GRASS, FOREST}, {"berries": 4}),
            ("reeds", {SAND, GRASS}, {"fiber": 3}),
            ("rock", {STONE, DIRT, GRASS}, {"stones": 6}),
            ("clay_patch", {SAND}, {"clay": 4}),
            ("tree", {FOREST, GRASS}, {"sticks": 3, "logs": 3}),
        ]:
            while sum(1 for o in self.objects.values() if o.kind == kind) < 3:
                x, y = rng.randrange(self.shore_x), rng.randrange(self.height)
                if self.tiles[y][x] in tile_ok and not self.objects_at(x, y):
                    self.add(kind, x, y, **data)

    def find_home_site(self, rng: random.Random) -> tuple[int, int]:
        """A grassy spot near water and trees: a good place for a first home."""
        best, best_score = None, -1.0
        for _ in range(400):
            x, y = rng.randrange(2, self.shore_x - 2), rng.randrange(2, self.height - 2)
            if self.tiles[y][x] not in (GRASS, DIRT):
                continue
            water = self.is_near(x, y, WATER, 6) and not self.is_near(x, y, WATER, 1)
            trees = sum(1 for o in self.objects_near(x, y, 5) if o.kind == "tree")
            score = (3 if water else 0) + min(trees, 4) + rng.random()
            if score > best_score:
                best, best_score = (x, y), score
        return best or self.random_walkable(rng)

    # -------------------------------------------------------------- objects
    def place_mysteries(self, hx: int, hy: int, rng: random.Random) -> None:
        """One of each mystery, far from home, apart from each other, and
        somewhere it can actually walk to."""
        placed: list[tuple[int, int]] = []
        tiles = {"marked_cave": {STONE, DIRT}, "fossil_rock": {STONE, DIRT, GRASS}, "hot_spring": {STONE, DIRT, GRASS, SAND}}
        for kind in MYSTERY_LOOKS:
            want = tiles.get(kind, WALKABLE)
            for attempt in range(600):
                far = MYSTERY_MIN_DISTANCE if attempt < 400 else MYSTERY_MIN_DISTANCE // 2
                x, y = rng.randrange(self.shore_x), rng.randrange(self.height)
                if self.tiles[y][x] not in (want if attempt < 300 else WALKABLE) or self.objects_at(x, y):
                    continue
                if abs(x - hx) + abs(y - hy) < far or any(abs(x - px) + abs(y - py) < 12 for px, py in placed):
                    continue
                if not self.path((hx, hy), (x, y), adjacent_ok=True):
                    continue
                data = {"slivers": 3} if kind == "fallen_star" else {}
                self.add(kind, x, y, **data)
                placed.append((x, y))
                break

    def add(self, kind: str, x: int, y: int, **data) -> WorldObject:
        obj = WorldObject(self._next_id, kind, x, y, dict(data))
        self.objects[obj.id] = obj
        self._next_id += 1
        self.version += 1
        return obj

    def remove(self, obj_id: int) -> None:
        if self.objects.pop(obj_id, None):
            self.version += 1

    def touch(self) -> None:
        self.version += 1

    def objects_at(self, x: int, y: int) -> list[WorldObject]:
        return [o for o in self.objects.values() if o.x == x and o.y == y]

    def objects_near(self, x: int, y: int, radius: int) -> list[WorldObject]:
        return [
            o for o in self.objects.values() if max(abs(o.x - x), abs(o.y - y)) <= radius
        ]

    def nearest(self, x: int, y: int, kind: str, pred=None) -> WorldObject | None:
        best, best_d = None, 10**9
        for o in self.objects.values():
            if o.kind != kind or (pred and not pred(o)):
                continue
            d = abs(o.x - x) + abs(o.y - y)
            if d < best_d:
                best, best_d = o, d
        return best

    # ---------------------------------------------------------------- tiles
    def in_bounds(self, x: int, y: int) -> bool:
        return 0 <= x < self.width and 0 <= y < self.height

    def tile(self, x: int, y: int) -> str:
        return self.tiles[y][x]

    def walkable(self, x: int, y: int) -> bool:
        return self.in_bounds(x, y) and self.tiles[y][x] in WALKABLE

    def is_near(self, x: int, y: int, tile: str, r: int) -> bool:
        for dy in range(-r, r + 1):
            for dx in range(-r, r + 1):
                nx, ny = x + dx, y + dy
                if self.in_bounds(nx, ny) and self.tiles[ny][nx] == tile:
                    return True
        return False

    def nearest_tile(self, x: int, y: int, tile: str) -> tuple[int, int] | None:
        best, best_d = None, 10**9
        for ty in range(self.height):
            for tx in range(self.width):
                if self.tiles[ty][tx] == tile:
                    d = abs(tx - x) + abs(ty - y)
                    if d < best_d:
                        best, best_d = (tx, ty), d
        return best

    def random_walkable(self, rng: random.Random) -> tuple[int, int]:
        for _ in range(10_000):
            x, y = rng.randrange(self.shore_x), rng.randrange(self.height)
            if self.walkable(x, y):
                return x, y
        raise RuntimeError("world has no walkable tiles")

    def path(self, start: tuple[int, int], goal: tuple[int, int], adjacent_ok: bool = False) -> list[tuple[int, int]] | None:
        """BFS over walkable tiles (8-directional). If adjacent_ok, stopping
        next to an unwalkable goal (e.g. water) counts as arrival."""
        if start == goal:
            return []
        q = deque([start])
        prev: dict[tuple[int, int], tuple[int, int] | None] = {start: None}
        while q:
            cur = q.popleft()
            if cur == goal or (adjacent_ok and max(abs(cur[0] - goal[0]), abs(cur[1] - goal[1])) <= 1):
                out = []
                while cur != start:
                    out.append(cur)
                    cur = prev[cur]  # type: ignore[assignment]
                return out[::-1]
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    nxt = (cur[0] + dx, cur[1] + dy)
                    if nxt not in prev and self.walkable(*nxt):
                        prev[nxt] = cur
                        q.append(nxt)
        return None

    # ----------------------------------------------------------- regrowth
    def regrow(self, rng: random.Random) -> None:
        """Called once per in-world hour."""
        changed = False
        for o in list(self.objects.values()):
            d = o.data
            if o.kind == "berry_bush" and d.get("berries", 0) < 4 and rng.random() < 0.15:
                d["berries"] += 1
                changed = True
            elif o.kind == "tree":
                if d.get("sticks", 0) < 3 and rng.random() < 0.2:
                    d["sticks"] += 1
                    changed = True
                if d.get("stump") and rng.random() < 0.01:
                    d.update(stump=False, logs=3, sticks=1)
                    changed = True
            elif o.kind == "reeds" and d.get("fiber", 0) < 3 and rng.random() < 0.15:
                d["fiber"] += 1
                changed = True
            elif o.kind == "mushroom_patch" and d.get("mushrooms", 0) < 2 and rng.random() < 0.1:
                d["mushrooms"] += 1
                changed = True
            elif o.kind == "clay_patch" and d.get("clay", 0) < 4 and rng.random() < 0.05:
                d["clay"] += 1
                changed = True
            elif o.kind == "rock" and d.get("stones", 0) <= 0:
                self.remove(o.id)
                changed = True
            elif o.kind == "item_pile" and not d.get("items"):
                self.remove(o.id)
                changed = True
        if changed:
            self.touch()

    # ------------------------------------------------------- persistence
    def to_dict(self) -> dict:
        return {
            "width": self.width,
            "height": self.height,
            "seed": self.seed,
            "shore_x": self.shore_x,
            "tiles": ["".join(r) for r in self.tiles],
            "objects": [o.to_dict() for o in self.objects.values()],
            "next_id": self._next_id,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "World":
        w = cls(d["width"], d["height"], d["seed"])
        w.shore_x = d.get("shore_x", d["width"])
        w.tiles = [list(r) for r in d["tiles"]]
        for o in d["objects"]:
            w.objects[o["id"]] = WorldObject(o["id"], o["kind"], o["x"], o["y"], o.get("data", {}))
        w._next_id = d["next_id"]
        return w

    def public_objects(self) -> list[dict]:
        return [o.to_dict() for o in self.objects.values()]


def _value_noise(w: int, h: int, rng: random.Random, scale: float) -> list[list[float]]:
    gw, gh = int(w / scale) + 2, int(h / scale) + 2
    grid = [[rng.random() for _ in range(gw)] for _ in range(gh)]

    def smooth(t: float) -> float:
        return t * t * (3 - 2 * t)

    out = []
    for y in range(h):
        row = []
        for x in range(w):
            gx, gy = x / scale, y / scale
            x0, y0 = int(gx), int(gy)
            tx, ty = smooth(gx - x0), smooth(gy - y0)
            a = grid[y0][x0] * (1 - tx) + grid[y0][x0 + 1] * tx
            b = grid[y0 + 1][x0] * (1 - tx) + grid[y0 + 1][x0 + 1] * tx
            row.append(a * (1 - ty) + b * ty)
        out.append(row)
    return out
