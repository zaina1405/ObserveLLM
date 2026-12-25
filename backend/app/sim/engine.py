"""The simulation engine: time, needs, boredom and novelty, action execution,
books, mysteries, death, generations and gifts. Pure Python and synchronous: no network,
no LLM. The async runtime (app/runtime.py) drives it and plugs in a brain."""

from __future__ import annotations

import math
import random
from collections import deque
from dataclasses import dataclass, field

from app.brain.memory import Memory, MemoryStream
from app.knowledge.library import Book, Library
from app.sim.actions import MAX_PAGE, clean_text, norm_item
from app.sim.creature import Creature, make_name
from app.sim.rules import Rules
from app.sim.world import HOME_KINDS, MYSTERY_KINDS, MYSTERY_LOOKS, RESOURCE_KINDS, STRUCTURE_KINDS, WATER, World

# Need lost per in-world minute. Tuned for a day as long as ours: it has to
# eat and drink several times a day, and is tired after about 17 hours awake.
DECAY = {"hunger": 0.09, "thirst": 0.14, "energy": 0.08, "fun": 0.08}
WAKE_HOUR, NIGHT_HOUR = 5, 20
MAX_SLEEP_HOURS = 11
SNAPSHOT_VERSION = 2  # raise it when an old saved world can no longer be loaded
THOUGHT_CREDIT_MAX = 40.0  # unused thoughts it can save up for a busy moment
RESPAWN_MINUTES = 60  # the world stays empty for an hour after a death
# Boredom is 100 - needs["fun"]. Sameness makes it climb faster; anything it
# has not met before brings it down. Nothing here is a score: it is a body
# signal like hunger, and the mind decides what (if anything) to do about it.
STALE_AFTER_MINUTES = 180  # this long with nothing new and boredom climbs faster
STALE_FACTOR = 1.6
NOVEL_TILE = 0.02  # each tile of land it has never seen; the map runs out, so this fades over a life
NOVEL_KIND = 5.0  # a kind of thing it has never seen
NOVEL_MYSTERY = 45.0
SIGHT_DAY, SIGHT_NIGHT = 4, 2
MAX_OWN_BOOKS = 6
MAX_BOOK_PAGES = 40
MAX_NAMES = 40
NEAR_KINDS_IGNORED = {"plot"}
# Reasons to think that can wait. Anything else replaces them.
ROUTINE_REASONS = {"you finished what you planned", "your plan failed"}
URGENT_LEVELS = (35, 15)  # crossing these interrupts the current plan
GIFT_LABELS = {
    "ring": "a small shining circle",
    "iron_knife": "a cold gray blade",
    "log": "a bundle of logs",
    "berries": "a basket of berries",
    "book": "a bundle of marked leaves",
}


@dataclass
class FeedEvent:
    tick: int
    kind: str
    text: str
    creature_id: int | None = None
    name: str | None = None

    def to_dict(self, sim: "Simulation") -> dict:
        return {
            "tick": self.tick,
            "day": sim.day_of(self.tick),
            "clock": sim.clock_of(self.tick),
            "kind": self.kind,
            "text": self.text,
            "creature_id": self.creature_id,
            "name": self.name,
        }


@dataclass
class SimState:
    tick: int = 0
    generation: int = 0
    next_creature_id: int = 1
    start_minute: int = 6 * 60  # in-world minute of the day at tick 0
    respawn_at: int | None = None
    eye_until: int = 0
    started_unix: float | None = None  # wall-clock time of tick 0, when the clock is locked
    real_day: str = ""  # date (in world_timezone) the daily allowances belong to
    world_discoveries: dict[str, dict] = field(default_factory=dict)  # recipe/structure -> {by, gen, tick}
    graves: list[dict] = field(default_factory=list)
    reading: dict[str, int] = field(default_factory=dict)  # "cid:slug" -> next page
    # books the creatures wrote themselves: slug -> {title, author, author_id, generation, pages, shelved, tick}
    written: dict[str, dict] = field(default_factory=dict)


class Simulation:
    def __init__(self, settings, rules: Rules, library: Library, seed: int | None = None):
        self.s = settings
        self.rules = rules
        self.library = library
        self.rng = random.Random(seed if seed is not None else settings.world_seed)
        self.world = World(settings.world_width, settings.world_height, settings.world_seed)
        self.state = SimState()
        self.creatures: dict[int, Creature] = {}
        self.memories: dict[int, MemoryStream] = {}
        self.feed: deque[FeedEvent] = deque(maxlen=300)
        self.new_events: list[FeedEvent] = []  # drained by the runtime each tick
        self.new_memories: deque[tuple[int, Memory]] = deque(maxlen=5000)  # drained into the research log
        self.new_reveals: dict[int, list[int]] = {}  # creature id -> tiles it just saw for the first time, drained per broadcast
        self.wake: dict[int, str] = {}  # creature id -> reason it should think now
        self.pending_searches: list[tuple[int, str]] = []  # (creature id, query) for async providers
        self.viewers = 0
        self._viewer_history: deque[int] = deque(maxlen=60)
        self.paused = False

    # ================================================================ time
    @property
    def ticks_per_day(self) -> int:
        return self.s.day_length_ticks

    @property
    def minutes_per_tick(self) -> float:
        return 1440 / self.s.day_length_ticks

    def ticks(self, minutes: float) -> int:
        """In-world minutes as a whole number of ticks."""
        return max(1, round(minutes / self.minutes_per_tick))

    def _minutes_since_start(self, tick: int | None) -> int:
        t = self.state.tick if tick is None else tick
        return t * 1440 // self.s.day_length_ticks + self.state.start_minute

    @property
    def tick(self) -> int:
        return self.state.tick

    def minute_of_day(self, tick: int | None = None) -> int:
        return self._minutes_since_start(tick) % 1440

    def day_of(self, tick: int | None = None) -> int:
        return self._minutes_since_start(tick) // 1440 + 1

    def clock_of(self, tick: int | None = None) -> str:
        m = self.minute_of_day(tick)
        return f"{m // 60:02d}:{m % 60:02d}"

    def daylight(self) -> float:
        """0 at midnight, 1 at noon."""
        m = self.minute_of_day()
        return max(0.0, math.sin((m / 1440) * 2 * math.pi - math.pi / 2) * 0.5 + 0.5)

    def is_night(self) -> bool:
        m = self.minute_of_day()
        return m < WAKE_HOUR * 60 or m >= NIGHT_HOUR * 60

    def night_key(self) -> int:
        """One number per night: an evening and the early morning after it
        belong together, so the diary is written once."""
        return (self._minutes_since_start(None) - 12 * 60) // 1440 + 1

    def align_clock(self, minute_of_day: int) -> None:
        """Move the in-world clock to a wall-clock minute (at world creation,
        after downtime, and when daylight saving time changes)."""
        diff = (minute_of_day - self.minute_of_day() + 720) % 1440 - 720
        self.state.start_minute += diff

    def skip_time(self, ticks: int) -> None:
        """Time passed while the server was off or paused. The world was frozen
        for it, so bodies, fires and plans are as they were left."""
        if ticks <= 0:
            return
        self.state.tick += ticks
        for c in self.alive():
            c.speech = None
            c.born_tick += ticks  # frozen time does not age anyone
            self.remember(c, "observation", "The light jumped. Time has passed that you do not remember.", 6)
            self.wake[c.id] = "time seems to have jumped"
        self.emit("skip", "The world was frozen for a while and has started again.")

    def ambient_warmth(self) -> float:
        return 20 + 60 * self.daylight()

    # ============================================================= setup
    def new_world(self) -> None:
        self.world = World(self.s.world_width, self.s.world_height, self.s.world_seed)
        self.world.generate()
        hx, hy = self.world.find_home_site(self.rng)
        for o in self.world.objects_near(hx, hy, 1):
            self.world.remove(o.id)
        self.world.add("log_home", hx, hy, builder="unknown", generation=0, home=True)
        for _ in range(200):  # somewhere it can walk to from home
            x, y = self.world.random_walkable(self.rng)
            if self.world.path((hx, hy), (x, y)):
                break
        self.world.add("library_stone", x, y, label="Library Stone")
        self.world.place_mysteries(hx, hy, self.rng)
        self.state = SimState()
        self.creatures.clear()
        self.memories.clear()
        self.spawn_generation()

    def spawn_generation(self) -> Creature:
        self.state.generation += 1
        c = self._spawn(is_friend=False)
        self.remember(c, "observation", "You open your eyes. You have no memories from before this.", 6)
        home = self.home()
        if home:
            c.x, c.y = self._free_tile_near(home.x, home.y)
            self.remember(c, "observation", f"You woke beside a house of stacked logs at ({home.x},{home.y}). Nobody else is near it. It is warmer inside.", 8)
        self.emit("birth", f"{c.name} of generation {c.generation} opens its eyes.", c)
        self._look_around(c)
        self.wake[c.id] = "you just woke into the world"
        return c

    def spawn_friend(self, budget_usd: float) -> Creature:
        c = self._spawn(is_friend=True)
        c.budget_usd = round(budget_usd, 4)
        self.remember(c, "observation", "You open your eyes. You have no memories from before this. Another creature is somewhere in this world.", 7)
        self.emit("birth", f"{c.name} appears out of nowhere.", c)
        for other in self.alive():
            if other.id != c.id:
                self.remember(other, "social", f"A new creature named {c.name} appeared in the world.", 8)
                self.wake[other.id] = "a stranger appeared"
        return c

    def home(self):
        return next((o for o in self.world.objects.values() if o.kind == "log_home" and o.data.get("home")), None) \
            or self.world.nearest(self.world.width // 2, self.world.height // 2, "log_home")

    def _free_tile_near(self, x: int, y: int) -> tuple[int, int]:
        for r in range(1, 6):
            for dy in range(-r, r + 1):
                for dx in range(-r, r + 1):
                    if self.world.walkable(x + dx, y + dy) and not self.world.objects_at(x + dx, y + dy):
                        return x + dx, y + dy
        return x, y

    def _spawn(self, is_friend: bool) -> Creature:
        x, y = self.world.random_walkable(self.rng)
        cid = self.state.next_creature_id
        self.state.next_creature_id += 1
        c = Creature(cid, make_name(self.rng), self.state.generation, x, y, born_tick=self.tick, is_friend=is_friend)
        c.inventory = {}
        self.creatures[cid] = c
        self.memories[cid] = MemoryStream()
        return c

    # ============================================================ helpers
    def alive(self) -> list[Creature]:
        return [c for c in self.creatures.values() if c.alive]

    def emit(self, kind: str, text: str, c: Creature | None = None) -> None:
        ev = FeedEvent(self.tick, kind, text, c.id if c else None, c.name if c else None)
        self.feed.append(ev)
        self.new_events.append(ev)

    def remember(self, c: Creature, kind: str, text: str, importance: int) -> None:
        m = self.memories[c.id].add(self.tick, kind, text, importance)
        self.new_memories.append((c.id, m))

    def nudge(self, c: Creature, reason: str) -> None:
        """Give it a reason to think, unless it already has a better one."""
        if self.wake.get(c.id) is None or self.wake[c.id] in ROUTINE_REASONS:
            self.wake[c.id] = reason

    def say(self, c: Creature, text: str) -> None:
        c.speech = text
        c.speech_until = self.tick + 20
        self.emit("speech", f"{c.name}: \u201c{text}\u201d", c)
        for other in self.alive():
            if other.id != c.id and max(abs(other.x - c.x), abs(other.y - c.y)) <= 8:
                self.remember(other, "social", f'{c.name} said: "{text}"', 6)
                self.nudge(other, f"{c.name} spoke to you")

    def structures_near(self, c: Creature, r: int = 2) -> set[str]:
        out = set()
        for o in self.world.objects_near(c.x, c.y, r):
            if o.kind == "campfire" and o.data.get("fuel", 0) <= 0:
                continue
            out.add(o.kind)
        return out

    # =============================================================== tick
    def step(self, utc_date: str) -> None:
        if self.paused:
            return
        self.state.tick += 1
        t = self.state.tick
        self._roll_real_day(utc_date)
        self._viewer_history.append(self.viewers)
        if t % self.ticks(60) == 0:
            self.world.regrow(self.rng)
        self._burn_fires()
        for c in list(self.alive()):
            self._update_body(c)
            if not c.alive:
                continue
            self._advance_action(c)
            if c.speech and t >= c.speech_until:
                c.speech = None
        self._check_eye()
        if self.state.respawn_at is not None and t >= self.state.respawn_at:
            self.state.respawn_at = None
            self.spawn_generation()

    def _roll_real_day(self, utc_date: str) -> None:
        if self.state.real_day != utc_date:
            self.state.real_day = utc_date
            for c in self.creatures.values():
                c.thoughts_today = 0
                c.searches_today = 0
                c.borrows_today = 0
                c.spent_today_usd = 0.0

    def _burn_fires(self) -> None:
        changed = False
        for o in self.world.objects.values():
            if o.kind == "campfire" and o.data.get("fuel", 0) > 0:
                before = o.data["fuel"]  # fuel is measured in in-world minutes
                o.data["fuel"] = max(0.0, before - self.minutes_per_tick)
                if o.data["fuel"] <= 0 or before >= 30 > o.data["fuel"]:
                    changed = True
        if changed:
            self.world.touch()

    # ============================================================== body
    def _update_body(self, c: Creature) -> None:
        k = self.minutes_per_tick
        before = dict(c.needs)
        near = self.structures_near(c)
        sheltered = bool(HOME_KINDS & near)
        cozy = "log_home" in near
        c.needs["hunger"] -= DECAY["hunger"] * k
        c.needs["thirst"] -= DECAY["thirst"] * k
        stale = (self.tick - c.fun_log.get("_new", c.born_tick)) * self.minutes_per_tick > STALE_AFTER_MINUTES
        c.needs["fun"] -= DECAY["fun"] * k * (STALE_FACTOR if stale and not c.asleep else 0.5 if c.asleep else 1.0)
        if c.asleep:
            c.needs["energy"] += (0.24 if cozy else 0.21 if sheltered else 0.16) * k
            c.needs["hunger"] += DECAY["hunger"] * k * 0.4  # slower metabolism asleep
        else:
            c.thought_credit = min(THOUGHT_CREDIT_MAX, c.thought_credit
                                   + self.s.max_thoughts_per_day / (self.ticks_per_day * 17 / 24))
            c.needs["energy"] -= DECAY["energy"] * k * (1.4 if c.fear > 70 else 1.0)
        # warmth drifts toward the surroundings
        target = self.ambient_warmth()
        if "campfire" in near:
            target = 95
        elif "hot_spring" in near:
            target = max(target, 85)
        elif sheltered:
            target = max(target, 78 if cozy else 65)
        if c.count("torch"):
            target = max(target, 55)
        c.needs["warmth"] += (target - c.needs["warmth"]) * 0.02 * k
        # fear: being watched, softened by totems and shelter
        fear_target = min(85.0, 12 * math.log2(1 + self.viewers))
        if self.tick < self.state.eye_until:
            fear_target = max(fear_target, 80)
        if "totem" in self.structures_near(c, 4):
            fear_target -= 35
        if sheltered:
            fear_target -= 25 if cozy else 15
        c.fear += (max(0.0, fear_target) - c.fear) * min(1.0, 0.05 * k)
        # health
        dmg = 0.0
        if c.needs["hunger"] <= 0:
            dmg += 0.2
        if c.needs["thirst"] <= 0:
            dmg += 0.3
        if c.needs["warmth"] < 10:
            dmg += 0.12
        if c.sick_minutes > 0:
            c.sick_minutes = max(0.0, c.sick_minutes - k)
            dmg += 0.25
        if dmg:
            c.health -= dmg * k
        elif min(c.needs["hunger"], c.needs["thirst"], c.needs["warmth"]) > 40:
            c.health += 0.08 * k
        c.clamp()
        self._update_heart(c)
        # interrupts when a need crosses an urgent line
        for name in ("hunger", "thirst", "energy", "warmth"):
            for level in URGENT_LEVELS:
                if before[name] >= level > c.needs[name]:
                    self.remember(c, "observation", f"Your {name} is getting dangerous ({int(c.needs[name])}/100).", 5 if level > 20 else 8)
                    if c.asleep and level < 20 and name != "energy":
                        c.asleep = False
                        c.current = None
                    self.wake[c.id] = f"{name} is low"
        # death
        cause = None
        if c.health <= 0:
            cause = "starvation" if c.needs["hunger"] <= 0 else "thirst" if c.needs["thirst"] <= 0 else "cold" if c.needs["warmth"] < 10 else "sickness"
        elif not c.is_friend and c.age_days(self.tick, self.ticks_per_day) >= self.s.max_lifespan_days:
            cause = "old age"
        if cause:
            self.kill(c, cause)

    def _update_heart(self, c: Creature) -> None:
        """Heart rate as a readable body signal: resting ~80, up with fear,
        effort, sickness and hunger; down in sleep; weak and slow near death."""
        target = 80.0
        if c.asleep:
            target = 58.0
        else:
            cur = c.current or {}
            if cur.get("path"):
                target += 28  # walking
            elif cur.get("action") in ("gather", "build", "carve", "combine"):
                target += 18
        target += c.fear * 0.9
        if c.sick_minutes:
            target += 22
        if c.needs["hunger"] < 15 or c.needs["thirst"] < 15:
            target += 15
        if c.needs["warmth"] < 15:
            target -= 12  # cold slows the body
        if c.health < 25:
            target = target * (0.5 + c.health / 50)  # failing heart
        if self.tick < self.state.eye_until:
            target += 25
        c.heart_rate += (target - c.heart_rate) * 0.15
        c.heart_rate = max(20.0, min(220.0, c.heart_rate))

    def kill(self, c: Creature, cause: str) -> None:
        c.die(self.tick, cause)
        mem = self.memories[c.id]
        wisdom = [m.text for m in mem.reflections(1)] or mem.core[:1]
        epitaph = wisdom[0] if wisdom else (c.thought or "")
        days = round(c.age_days(self.tick, self.ticks_per_day), 1)
        grave = {
            "name": c.name,
            "generation": c.generation,
            "days": days,
            "cause": cause,
            "epitaph": clean_text(epitaph, 200),
            "discoveries": list(c.known_recipes),
            "tick": self.tick,
        }
        shelved = self._shelve_books(c)
        if shelved:
            grave["books"] = shelved
        self.state.graves.append(grave)
        self.world.add("grave", c.x, c.y, **grave)
        if c.inventory:
            self.world.add("item_pile", c.x, c.y, items=dict(c.inventory))
            c.inventory = {}
        self.emit("death", f"{c.name} died of {cause} after {days} days.", c)
        for t in shelved:
            self.emit("book", f"\u201c{t}\u201d, written by {c.name}, now rests in the Library Stone.", c)
        for other in self.alive():
            self.remember(other, "social", f"{c.name} stopped moving forever ({cause}).", 9)
            self.wake[other.id] = f"{c.name} died"
        if not c.is_friend and not any(not o.is_friend for o in self.alive()):
            self.state.respawn_at = self.tick + self.ticks(RESPAWN_MINUTES)

    # ============================================================ actions
    def set_plan(self, c: Creature, plan: list[dict]) -> None:
        c.plan = list(plan)
        if c.current and not c.asleep:
            c.current = None

    def _advance_action(self, c: Creature) -> None:
        if c.current is None:
            if not c.plan:
                return
            step = c.plan.pop(0)
            if not self._begin(c, step):
                c.plan = []  # a failed step usually breaks the rest of the plan
                self.nudge(c, "your plan failed")
                return
        cur = c.current
        assert cur is not None
        path = cur.get("path")
        if path:
            nx, ny = path.pop(0)
            if not self.world.walkable(nx, ny):
                c.current = None
                return
            c.x, c.y = nx, ny
            self._notice(c)
            return
        cur["work"] -= 1
        if cur["work"] > 0 and not (c.asleep and self._slept_enough(c)):
            return
        c.current = None
        self._finish(c, cur)
        if not c.plan and c.current is None:
            self.nudge(c, "you finished what you planned")

    def _slept_enough(self, c: Creature) -> bool:
        return c.needs["energy"] >= (98 if self.is_night() else 85)

    def _enjoy(self, c: Creature, activity: str, amount: float) -> None:
        """Doing the same thing again within the hour is less fun, so
        boredom keeps meaning something."""
        since = (self.tick - c.fun_log.get(activity, -10**9)) * self.minutes_per_tick
        c.needs["fun"] = min(100.0, c.needs["fun"] + amount * min(1.0, since / 60))
        c.fun_log[activity] = self.tick

    def _novel(self, c: Creature, amount: float) -> None:
        """Something it has never met before. Boredom falls and the clock
        on sameness starts again."""
        c.needs["fun"] = min(100.0, c.needs["fun"] + amount)
        c.fun_log["_new"] = self.tick

    def boredom(self, c: Creature) -> float:
        return 100.0 - c.needs["fun"]

    def _route(self, c: Creature, x: int, y: int, adjacent: bool) -> list | None:
        if adjacent and max(abs(c.x - x), abs(c.y - y)) <= 1:
            return []
        return self.world.path((c.x, c.y), (x, y), adjacent_ok=adjacent)

    def _fail(self, c: Creature, text: str) -> bool:
        self.remember(c, "action", text, 4)
        return False

    def _begin(self, c: Creature, step: dict) -> bool:
        """Resolve a plan step into a concrete action with a path and work
        time. Returns False (and remembers why) when it cannot start."""
        a = step["action"]
        target = (step.get("target") or "").lower().replace(" ", "_")
        items = step.get("items") or []
        dest: tuple[int, int] | None = None
        adjacent = True
        work = 1
        info: dict = {}

        if a == "move_to":
            if "x" not in step or "y" not in step:
                return self._fail(c, "You wanted to walk somewhere but did not know where.")
            dest, adjacent = (step["x"], step["y"]), not self.world.walkable(step["x"], step["y"])
            work = 0
        elif a == "wander":
            for _ in range(20):
                x = max(0, min(self.world.shore_x - 1, c.x + self.rng.randint(-6, 6)))
                y = max(0, min(self.world.height - 1, c.y + self.rng.randint(-6, 6)))
                if self.world.walkable(x, y):
                    dest, adjacent = (x, y), False
                    break
            work = 0
        elif a in ("go_to", "gather", "inspect"):
            if a == "inspect" and "x" in step and "y" in step and not target:
                dest = (step["x"], step["y"])
                at = self.world.objects_at(*dest)
                if at:
                    info["obj"] = at[0].id
            elif target == "water" or target == "fish":
                pos = self.world.nearest_tile(c.x, c.y, WATER)
                if not pos:
                    return self._fail(c, "You could not find any water.")
                dest = pos
                target = "water"
            else:
                pred = None
                if a == "gather":
                    if target not in RESOURCE_KINDS:
                        return self._fail(c, f"You don't know how to gather from '{target}'.")
                    pred = lambda o: _has_yield(o)  # noqa: E731
                obj = self.world.nearest(c.x, c.y, target, pred)
                if not obj:
                    return self._fail(c, f"You looked around but found no {target} you could use.")
                dest = (obj.x, obj.y)
                info["obj"] = obj.id
            work = {"go_to": 0, "gather": 3, "inspect": 2}[a]
        elif a in ("drink", "fill_pot"):
            if a == "drink" and c.count("water_pot"):
                info["pot"] = True
            else:
                if a == "fill_pot" and not c.count("fired_pot"):
                    return self._fail(c, "You have no hard pot to fill.")
                dest = self.world.nearest_tile(c.x, c.y, WATER)
                if not dest:
                    return self._fail(c, "There is no water anywhere you know.")
            work = 2
        elif a == "eat":
            if not items or not c.count(items[0]):
                return self._fail(c, f"You have no {items[0] if items else 'food'} to eat.")
            work = 1
        elif a == "sleep":
            work = self.ticks(MAX_SLEEP_HOURS * 60)
        elif a == "rest":
            work = self.ticks(step.get("minutes") or 10)
            info["minutes"] = step.get("minutes") or 10
        elif a == "combine":
            if len(items) < 1:
                return self._fail(c, "You tried to combine nothing.")
            work = 4
        elif a == "build":
            if target not in self.rules.structures:
                return self._fail(c, f"You don't know what a '{target}' is.")
            work = 12
        elif a == "add_fuel":
            fire = self.world.nearest(c.x, c.y, "campfire")
            if not fire:
                return self._fail(c, "There is no fire to feed.")
            dest, info["obj"] = (fire.x, fire.y), fire.id
            work = 1
        elif a == "pick_up":
            pile = (self.world.nearest(c.x, c.y, "item_pile", lambda o: o.data.get("dropped_by") != c.name)
                    or self.world.nearest(c.x, c.y, "item_pile"))
            if not pile or abs(pile.x - c.x) + abs(pile.y - c.y) > 14:
                return self._fail(c, "There is nothing lying around to pick up.")
            dest, info["obj"] = (pile.x, pile.y), pile.id
            adjacent = False
            work = 2
        elif a == "drop":
            work = 1
        elif a == "carve":
            if not step.get("text"):
                return self._fail(c, "You wanted to carve but had nothing to say.")
            work = 8
        elif a == "write":
            if not step.get("text"):
                return self._fail(c, "You wanted to write but had nothing to put down.")
            work = 10
        elif a in ("speak", "search", "use"):
            work = 1 if a != "search" else 3
        elif a in ("borrow_book",):
            stone = self.world.nearest(c.x, c.y, "library_stone")
            if not stone:
                return self._fail(c, "There is no Library Stone.")
            dest, info["obj"] = (stone.x, stone.y), stone.id
            work = 3
        elif a == "read":
            work = 15
        else:
            return self._fail(c, f"You don't know how to {a}.")

        path: list = []
        if dest is not None:
            p = self._route(c, dest[0], dest[1], adjacent)
            if p is None:
                return self._fail(c, f"You could not find a way to get there ({a}).")
            path = p
        c.current = {"action": a, "target": target, "title": step.get("target", ""), "items": items, "text": step.get("text", ""),
                     "path": path, "work": work, **info}
        if a == "sleep":
            c.asleep = True
            self.emit("sleep", f"{c.name} curls up to sleep.", c)
        return True

    def _finish(self, c: Creature, cur: dict) -> None:
        a = cur["action"]
        handler = getattr(self, f"_do_{a}", None)
        if handler:
            handler(c, cur)

    # ---- action effects --------------------------------------------------
    def _do_move_to(self, c, cur):
        pass

    def _do_wander(self, c, cur):
        self._enjoy(c, "wander", 2)

    def _do_go_to(self, c, cur):
        self.remember(c, "action", f"You arrived near the {cur['target'] or 'place'} at ({c.x},{c.y}).", 2)

    def _do_rest(self, c, cur):
        c.needs["energy"] += 0.12 * cur["minutes"]
        if cur["minutes"] >= 20:
            self.remember(c, "action", f"You sat still at ({c.x},{c.y}) for {cur['minutes']} minutes.", 2)

    def _do_sleep(self, c, cur):
        c.asleep = False
        self.remember(c, "action", f"You woke up. Energy {int(c.needs['energy'])}.", 2)

    def _do_gather(self, c, cur):
        target = cur["target"]
        if target == "water":
            if not self.rules.has_tag(c.inventory, "spear"):
                self.remember(c, "action", "You splash at the fish with your hands. They are too fast. Something pointy might help.", 5)
                self._enjoy(c, "splash", 3)
                return
            if self.rng.random() < 0.55:
                c.give("fish")
                self.remember(c, "action", "You speared a fish!", 5)
            else:
                self.remember(c, "action", "Your spear misses the fish.", 2)
            return
        obj = self.world.objects.get(cur.get("obj", -1))
        if not obj:
            self.remember(c, "action", f"The {target} was gone when you got there.", 3)
            return
        if c.carried() >= c.capacity():
            self.remember(c, "action", "Your arms are full. You must put something down before you can gather more.", 6)
            return
        got = _harvest(obj, c, self.rules, self.rng)
        self.world.touch()
        if not got:
            self.remember(c, "action", f"You found nothing more to take from the {target}.", 3)
            return
        msg = ", ".join(f"{n} {k}" for k, n in got.items())
        self.remember(c, "action", f"You gathered {msg} from the {target}.", 3)
        if c.carried() >= c.capacity():
            self.remember(c, "observation", "Your arms are full. You cannot carry more.", 5)

    def _do_drink(self, c, cur):
        if cur.get("pot"):
            c.take("water_pot")
            c.give("fired_pot")
            c.needs["thirst"] += self.rules.items["water_pot"].get("water", 40)
            self.remember(c, "action", "You drank from your pot.", 2)
        else:
            c.needs["thirst"] = 100
            self.remember(c, "action", "You drank deeply from the water.", 2)

    def _do_fill_pot(self, c, cur):
        if c.take("fired_pot"):
            c.give("water_pot")
            self.remember(c, "action", "You filled your pot with water. Now water can travel with you.", 5)

    def _do_eat(self, c, cur):
        item = cur["items"][0]
        spec = self.rules.items.get(item, {})
        if not c.take(item):
            return
        if "food" not in spec:
            self._enjoy(c, "taste", 2)
            c.sick_minutes += 40
            self.remember(c, "action", f"You tried to eat the {item}. It was not food. Your belly hurts.", 6)
            return
        c.needs["hunger"] += spec["food"]
        c.needs["thirst"] += spec.get("water", 0)
        if self.rng.random() < spec.get("poison_chance", 0):
            c.sick_minutes += 180
            self.remember(c, "action", f"You ate the {item}... and now you feel very sick.", 8)
            self.emit("sick", f"{c.name} ate a bad {item} and feels sick.", c)
        else:
            self.remember(c, "action", f"You ate {item}. Hunger is now {int(c.needs['hunger'])}.", 2)

    def _do_combine(self, c, cur):
        items = cur["items"]
        recipe, reason = self.rules.match(items, c.inventory, self.structures_near(c))
        tried = " + ".join(items)
        if not recipe:
            self.remember(c, "action", f"You tried {tried}: {reason}.", 3)
            self._enjoy(c, f"try {tried}", 1)
            return
        for k, v in recipe.inputs.items():
            c.take(k, v)
        made = []
        for k, v in recipe.output.items():
            c.give(k, v)
            made.append(f"{v} {k}")
        new = recipe.id not in c.known_recipes
        if new:
            c.known_recipes.append(recipe.id)
            self._novel(c, 30)
            self.remember(c, "discovery", f"DISCOVERY: {tried} makes {', '.join(made)}.", 9)
            first = recipe.id not in self.state.world_discoveries
            if first:
                self.state.world_discoveries[recipe.id] = {"by": c.name, "generation": c.generation, "tick": self.tick, "output": list(recipe.output)}
            what = " and ".join(o.replace("_", " ") for o in recipe.output)
            how = " and ".join(i.replace("_", " ") for i in items)
            self.emit("discovery", f"{c.name} found out that {how} make {what}." + ("" if first else " Someone before it knew this too."), c)
            self.wake[c.id] = "you discovered something new"
        else:
            self.remember(c, "action", f"You made {', '.join(made)}.", 2)

    def _do_build(self, c, cur):
        name = cur["target"]
        spec = self.rules.structures[name]
        missing = [f"{v - c.count(k)} more {k}" for k, v in spec["cost"].items() if c.count(k) < v]
        if missing:
            self.remember(c, "action", f"You tried to build a {name} but need {', '.join(missing)}.", 4)
            return
        for k, v in spec["cost"].items():
            c.take(k, v)
        data = {"builder": c.name, "generation": c.generation}
        if "fuel" in spec:
            data["fuel"] = spec["fuel"]
        self.world.add(name, c.x, c.y, **data)
        first = name not in self.state.world_discoveries
        if name not in c.known_structures:
            c.known_structures.append(name)
            self._novel(c, 25)
        if first:
            self.state.world_discoveries[name] = {"by": c.name, "generation": c.generation, "tick": self.tick, "output": [name]}
        self.remember(c, "discovery", f"You built a {name} at ({c.x},{c.y}).", 8)
        self.emit("build", f"{c.name} put together a {name.replace('_', ' ')}.", c)

    def _do_add_fuel(self, c, cur):
        fire = self.world.objects.get(cur.get("obj", -1))
        item = (cur["items"] or ["stick"])[0]
        if not fire or not c.take(item):
            self.remember(c, "action", f"You had no {item} to feed the fire.", 3)
            return
        if "fuel" not in self.rules.tags(item):
            self.remember(c, "action", f"The fire would not eat the {item}.", 3)
            return
        fire.data["fuel"] = min(600, fire.data.get("fuel", 0) + (120 if item == "log" else 45))
        self.world.touch()
        self.remember(c, "action", "You fed the fire. It grows brighter.", 2)

    def _do_pick_up(self, c, cur):
        pile = self.world.objects.get(cur.get("obj", -1))
        if not pile:
            return
        got = []
        for item, qty in list(pile.data.get("items", {}).items()):
            n = c.give(item, qty)
            if n:
                got.append(f"{n} {item}")
                pile.data["items"][item] -= n
                if pile.data["items"][item] <= 0:
                    del pile.data["items"][item]
        title = pile.data.pop("book_title", None)
        if title and title not in c.books:
            c.books.append(title)
        if not pile.data.get("items"):
            self.world.remove(pile.id)
        else:
            self.world.touch()
        if got:
            gift = " It fell from beyond the glass." if pile.data.get("gift") else ""
            self.remember(c, "action", f"You picked up {', '.join(got)}.{gift}", 6 if gift else 3)
        else:
            self.remember(c, "action", "Your arms are too full to pick anything up.", 4)

    def _do_drop(self, c, cur):
        dropped = {}
        for item in cur["items"]:
            n = c.count(item)
            if n and c.take(item, n):
                dropped[item] = n
        if dropped:
            pile = next((o for o in self.world.objects_at(c.x, c.y) if o.kind == "item_pile"), None)
            if pile:
                for k, v in dropped.items():
                    pile.data["items"][k] = pile.data["items"].get(k, 0) + v
                self.world.touch()
            else:
                self.world.add("item_pile", c.x, c.y, items=dropped, dropped_by=c.name)
            self.remember(c, "action", f"You put down {', '.join(dropped)}.", 2)

    def _do_inspect(self, c, cur):
        obj = None
        if cur.get("obj"):
            obj = self.world.objects.get(cur["obj"])
        else:
            near = self.world.objects_near(c.x, c.y, 1)
            obj = near[0] if near else None
        if not obj:
            self.remember(c, "observation", "You look closely but see only ground.", 1)
            return
        d = obj.data
        if obj.kind == "grave":
            text = (f"A grave. Scratched marks say: here lies {d['name']}, generation {d['generation']}, "
                    f"who lived {d['days']} days and died of {d['cause']}.")
            if d.get("epitaph"):
                text += f" Its last wisdom: \"{d['epitaph']}\""
            if d.get("discoveries"):
                text += f" Near it are traces of things it made: {', '.join(d['discoveries'])}."
            self.remember(c, "knowledge", text, 9)
            self.emit("inspect", f"{c.name} studies the grave of {d['name']}.", c)
        elif obj.kind == "carving":
            self.remember(c, "knowledge", f"A carving by {d.get('author', 'someone')}: \"{d.get('text', '')}\"", 8)
            self.emit("inspect", f"{c.name} reads a carving.", c)
        elif obj.kind == "item_pile":
            items = ", ".join(f"{v} {k}" for k, v in d.get("items", {}).items()) or "nothing"
            self.remember(c, "observation", f"A pile of things on the ground: {items}.", 4)
        elif obj.kind == "library_stone":
            titles = self.library.titles() + [f"{b['title']} (marked by {b['author']})" for b in self.state.written.values() if b["shelved"]]
            self.remember(c, "knowledge", "The Library Stone. Marked leaves rest inside it: " + "; ".join(titles) + ".", 6)
        elif obj.kind in MYSTERY_KINDS:
            self._find_mystery(c, obj)
        else:
            self.remember(c, "observation", f"A {obj.kind.replace('_', ' ')}. {_describe(obj)}", 3)

    def _do_carve(self, c, cur):
        if not (self.rules.has_tag(c.inventory, "sharp") or c.count("charcoal")):
            self.remember(c, "action", "You scratch at the stone with your claws. Nothing stays. You need something sharp, or something that leaves black marks.", 5)
            return
        text = clean_text(cur["text"])
        self.world.add("carving", c.x, c.y, text=text, author=c.name, generation=c.generation)
        self.remember(c, "action", f'You carved: "{text}"', 6)
        self.emit("carving", f"{c.name} carved: \u201c{text}\u201d", c)
        self._enjoy(c, "carve", 10)

    def _do_speak(self, c, cur):
        self.say(c, clean_text(cur["text"]) or "...")
        self._enjoy(c, "speak", 2)

    def _do_search(self, c, cur):
        if c.searches_today >= self.s.searches_per_day:
            self.remember(c, "action", "You called out to the Whisper but it is silent. It will return when the great light turns over.", 5)
            return
        q = clean_text(cur["text"] or cur["target"], 120)
        if not q:
            return
        c.searches_today += 1
        self.emit("search", f"{c.name} asks the Whisper: \u201c{q}\u201d", c)
        self.pending_searches.append((c.id, q))

    def answer_search(self, cid: int, query: str, answer: str) -> None:
        c = self.creatures.get(cid)
        if not c or not c.alive:
            return
        answer = clean_text(answer, 400)
        self.remember(c, "knowledge", f'You asked the Whisper "{query}". It answered: {answer}', 8)
        self._novel(c, 10)
        self.emit("whisper", f"The Whisper answers {c.name}: {answer}", c)
        self.wake[c.id] = "the Whisper answered"

    def _do_borrow_book(self, c, cur):
        if c.borrows_today >= self.s.book_borrows_per_day:
            self.remember(c, "action", "The Library Stone stays closed. No more leaves until the great light turns over.", 4)
            return
        book = self._find_book(cur.get("title") or cur["target"], c, borrow=True)
        if not book:
            self.remember(c, "action", "You reached into the Library Stone but did not know which leaves to take. Inspect it to see the titles.", 4)
            return
        if book.title in c.books:
            self.remember(c, "action", f"You already hold '{book.title}'.", 2)
            return
        c.borrows_today += 1
        c.books.append(book.title)
        self.remember(c, "action", f"You took the leaves called '{book.title}' from the Library Stone.", 6)
        self.emit("book", f"{c.name} borrows \u201c{book.title}\u201d.", c)

    def _do_read(self, c, cur):
        book = self._find_book(cur.get("title") or cur["target"], c)
        if not book and c.books:
            book = self._find_book(c.books[0], c)
        if not book or book.title not in c.books:
            self.remember(c, "action", "You have no such leaves to read.", 3)
            return
        key = f"{c.id}:{book.slug}"
        page = self.state.reading.get(key, 0)
        if page >= len(book.pages):
            self.remember(c, "action", f"You have read all of '{book.title}'.", 2)
            return
        self.state.reading[key] = page + 1
        self._novel(c, 12)
        self.remember(c, "knowledge", f"From '{book.title}' (page {page + 1}/{len(book.pages)}): {book.pages[page]}", 8)
        self.emit("read", f"{c.name} reads a page of \u201c{book.title}\u201d.", c)
        if "giant" in book.title.lower():
            c.fear = min(100.0, c.fear + 8)

    def _find_book(self, query: str, c: Creature, borrow: bool = False) -> Book | None:
        """A book from the Library Stone or one the creatures wrote. A
        creature's own book is always within reach; anyone else's only once
        it rests in the Library Stone."""
        q = (query or "").strip().lower().replace("_", " ")
        if not q:
            return None
        pool = [(slug, b) for slug, b in self.state.written.items() if b["shelved"] or b["author_id"] == c.id]
        for match in (lambda t: t == q, lambda t: q in t or t in q):
            for slug, b in pool:
                if match(b["title"].lower()):
                    return Book(slug, b["title"], tuple(b["pages"]))
        return self.library.find(q, include_gift_only=not borrow) or self.library.find(query, include_gift_only=not borrow)

    def _do_write(self, c, cur):
        marker = self.rules.has_tag(c.inventory, "sharp") or self.rules.has_tag(c.inventory, "draw")
        surface = next((k for k in sorted(c.inventory) if "surface" in self.rules.tags(k)), None)
        if not marker or not surface:
            need = [] if marker else ["something that leaves marks"]
            if not surface:
                need.append("something flat or soft to mark")
            self.remember(c, "action", f"You tried to set down words, but you need {' and '.join(need)}.", 5)
            return
        text = clean_text(cur["text"], MAX_PAGE)
        title = clean_text(cur.get("title") or "", 48) or f"Marks of {c.name}"
        own = next((slug for slug, b in self.state.written.items()
                    if b["author_id"] == c.id and b["title"].lower() == title.lower()), None)
        if own is None:
            if len([b for b in self.state.written.values() if b["author_id"] == c.id]) >= MAX_OWN_BOOKS:
                self.remember(c, "action", "You already keep as many books as you can look after.", 4)
                return
            own = f"w{c.id}_{len(self.state.written) + 1}"
            self.state.written[own] = {"title": title, "author": c.name, "author_id": c.id, "generation": c.generation,
                                       "pages": [], "shelved": False, "tick": self.tick}
            c.wrote.append(title)
            if title not in c.books:
                c.books.append(title)
        book = self.state.written[own]
        if len(book["pages"]) >= MAX_BOOK_PAGES:
            self.remember(c, "action", f"'{title}' has no room for more pages.", 4)
            return
        c.take(surface)
        book["pages"].append(text)
        n = len(book["pages"])
        self.remember(c, "action", f"You wrote page {n} of '{title}' on {surface.replace('_', ' ')}: \"{text}\"", 7)
        self.emit("write", f"{c.name} writes page {n} of \u201c{title}\u201d: \u201c{text}\u201d", c)
        if n == 1:
            self._novel(c, 15)
        self._enjoy(c, "write", 10)

    def _shelve_books(self, c: Creature) -> list[str]:
        """When a writer dies its books go into the Library Stone."""
        titles = []
        for b in self.state.written.values():
            if b["author_id"] == c.id and b["pages"] and not b["shelved"]:
                b["shelved"] = True
                titles.append(b["title"])
        return titles

    def _find_mystery(self, c: Creature, obj) -> None:
        d = obj.data
        first = obj.kind not in c.found
        text = _mystery_text(obj, self.world)
        if obj.kind == "fallen_star" and d.get("slivers", 0) > 0 and c.give("star_metal"):
            d["slivers"] -= 1
            text += " A sliver of the black stone comes loose in your hand."
            self.world.touch()
        if not first:
            self.remember(c, "observation", f"You look again at the {MYSTERY_LOOKS[obj.kind]}. " + text, 5)
            return
        c.found.append(obj.kind)
        self._novel(c, NOVEL_MYSTERY)
        self.remember(c, "knowledge", text, 9)
        key = f"found:{obj.kind}"
        if key not in self.state.world_discoveries:
            self.state.world_discoveries[key] = {"by": c.name, "generation": c.generation, "tick": self.tick, "output": [obj.kind]}
        self.emit("mystery", f"{c.name} found {MYSTERY_LOOKS[obj.kind]}.", c)
        self.wake[c.id] = "you found something you cannot explain"

    def _do_use(self, c, cur):
        item = (cur["items"] or [""])[0]
        if not c.count(item):
            self.remember(c, "action", f"You have no {item}.", 2)
            return
        tags = self.rules.tags(item)
        if "shiny" in tags:
            self._enjoy(c, "shiny", 25)
            c.fear = max(0.0, c.fear - 10)
            self.remember(c, "action", f"You turn the {item} in the light. It glimmers.", 6)
        elif item == "star_metal":
            self._enjoy(c, "star_metal", 15)
            if c.count("fiber") or c.count("cord"):
                self.remember(c, "observation", "You hang the dark sliver from a thread. It turns, slows, and stops pointing north. You push it away and it swings back to north. Every time.", 8)
            else:
                self.remember(c, "observation", "The dark sliver is heavier than it looks. Tiny grains of black sand cling to it and will not shake off.", 6)
        elif item == "torch":
            c.needs["warmth"] += 10
            self.remember(c, "action", "The torch warms your hands.", 3)
        elif "drink" in tags:
            self._do_drink(c, {"pot": True})
        elif "food" in tags:
            self._do_eat(c, {"items": [item]})
        else:
            self.remember(c, "action", f"You poke and shake the {item}. Nothing happens by itself. Maybe it is for making or working things.", 4)

    # ============================================================ senses
    def _look_around(self, c: Creature) -> None:
        """Mark the land it can see as seen. New land is a little less boring."""
        w = self.world
        r = SIGHT_NIGHT if self.is_night() and not c.count("torch") else SIGHT_DAY
        idxs = [y * w.width + x
                for y in range(max(0, c.y - r), min(w.height, c.y + r + 1))
                for x in range(max(0, c.x - r), min(w.width, c.x + r + 1))
                if (x - c.x) ** 2 + (y - c.y) ** 2 <= r * r + 1]
        new = c.explore(idxs, w.width * w.height)
        if new:
            self._novel(c, NOVEL_TILE * len(new))
            self.new_reveals.setdefault(c.id, []).extend(new)

    def _notice(self, c: Creature) -> None:
        """First-time sightings become memories and can trigger a thought."""
        self._look_around(c)
        for o in self.world.objects_near(c.x, c.y, 3):
            if o.kind in NEAR_KINDS_IGNORED:
                continue
            if o.kind not in c.seen_kinds:
                c.seen_kinds.append(o.kind)
                self._novel(c, NOVEL_KIND)
                if o.kind in MYSTERY_KINDS:
                    self.remember(c, "observation", f"You see something you have never seen: {MYSTERY_LOOKS[o.kind]}, at ({o.x},{o.y}).", 7)
                    self.nudge(c, "you saw something strange")
                    continue
                self.remember(c, "observation", f"You see something new: a {o.kind.replace('_', ' ')} at ({o.x},{o.y}).", 5)
                if o.kind in ("grave", "carving", "item_pile", "library_stone", "totem"):
                    self.nudge(c, f"you noticed a {o.kind}")

    def unseen_directions(self, c: Creature) -> list[str]:
        """Which parts of the land it has barely looked at, as directions
        from the middle of what it has seen. Coarse on purpose."""
        w = self.world
        bits = c._grid(w.width * w.height)
        cols, rows = 3, 3
        cw, rh = max(1, w.shore_x // cols), max(1, w.height // rows)
        names = [["northwest", "north", "northeast"], ["west", "middle", "east"], ["southwest", "south", "southeast"]]
        out = []
        for ry in range(rows):
            for rx in range(cols):
                seen = total = 0
                for y in range(ry * rh, min(w.height, (ry + 1) * rh), 2):
                    for x in range(rx * cw, min(w.shore_x, (rx + 1) * cw), 2):
                        i = y * w.width + x
                        total += 1
                        seen += bool(bits[i >> 3] & (1 << (i & 7)))
                if total and seen / total < 0.3:
                    out.append(names[ry][rx])
        return out

    def frontier(self, c: Creature) -> tuple[int, int] | None:
        """A walkable tile it has never seen, preferring nearer ones."""
        w = self.world
        bits = c._grid(w.width * w.height)
        best = None
        for _ in range(80):
            x, y = self.rng.randrange(w.shore_x), self.rng.randrange(w.height)
            i = y * w.width + x
            if bits[i >> 3] & (1 << (i & 7)) or not w.walkable(x, y):
                continue
            d = abs(x - c.x) + abs(y - c.y)
            if best is None or d < best[0]:
                best = (d, x, y)
        return (best[1], best[2]) if best else None

    def _check_eye(self) -> None:
        hist = self._viewer_history
        if len(hist) < 2:
            return
        jump = hist[-1] - min(hist)
        if jump >= self.s.eye_spike_threshold and (self.state.eye_until == 0 or self.tick >= self.state.eye_until + 60):
            self.state.eye_until = self.tick + 40
            self.emit("eye", "The sky darkens. A great Eye opens above the world.")
            for c in self.alive():
                c.fear = min(100.0, c.fear + 25)
                self.remember(c, "observation", f"The sky darkened and a huge round eye opened in it for a while. About {hist[-1]} shapes stood beyond the edge of the world.", 9)
                self.wake[c.id] = "the Eye opened"

    def set_viewers(self, n: int) -> None:
        self.viewers = max(0, n)

    # ============================================================== gifts
    def deliver_gift(self, items: dict[str, int], book_title: str | None = None, label: str | None = None) -> bool:
        targets = [c for c in self.alive() if not c.is_friend] or self.alive()
        if not targets:
            return False
        c = targets[0]
        for _ in range(30):
            x = max(0, min(self.world.shore_x - 1, c.x + self.rng.randint(-3, 3)))
            y = max(0, min(self.world.height - 1, c.y + self.rng.randint(-3, 3)))
            if self.world.walkable(x, y):
                break
        else:
            x, y = c.x, c.y
        data: dict = {"items": {k: v for k, v in items.items() if self.rules.is_item(k)}, "gift": True}
        if book_title:
            data["book_title"] = book_title
        self.world.add("item_pile", x, y, **data)
        what = label or GIFT_LABELS.get(next(iter(items), ""), "something")
        self.emit("gift", f"Something falls out of the sky: {what}.")
        for cr in self.alive():
            self.remember(cr, "observation", f"Something fell from the sky and landed at ({x},{y}). It came from beyond the edge of the world.", 8)
            self.wake[cr.id] = "something fell from the sky"
        return True

    # =========================================================== snapshot
    def public_state(self) -> dict:
        return {
            "tick": self.tick,
            "day": self.day_of(),
            "clock": self.clock_of(),
            "daylight": round(self.daylight(), 3),
            "night": self.is_night(),
            "viewers": self.viewers,
            "eye": self.tick < self.state.eye_until,
            "generation": self.state.generation,
            "paused": self.paused,
            "respawning": self.state.respawn_at is not None,
            "creatures": [self._public_creature(c) for c in self.creatures.values() if c.alive],
            "world_version": self.world.version,
        }

    def _public_creature(self, c: Creature) -> dict:
        d = c.public()
        d["boredom"] = round(self.boredom(c), 1)
        d["questions"] = list(self.memories[c.id].questions) if c.id in self.memories else []
        return d

    def to_dict(self) -> dict:
        from dataclasses import asdict

        return {
            "version": SNAPSHOT_VERSION,
            "state": asdict(self.state),
            "world": self.world.to_dict(),
            "creatures": [c.to_dict() for c in self.creatures.values()],
            "memories": {str(k): v.to_dict() for k, v in self.memories.items()},
            "feed": [e.__dict__ for e in self.feed],
        }

    def load_dict(self, d: dict) -> None:
        if d.get("version") != SNAPSHOT_VERSION:
            raise ValueError(f"snapshot version {d.get('version')} is not {SNAPSHOT_VERSION}")
        self.state = SimState(**d["state"])
        self.world = World.from_dict(d["world"])
        self.creatures = {c["id"]: Creature.from_dict(c) for c in d["creatures"]}
        self.memories = {int(k): MemoryStream.from_dict(v) for k, v in d["memories"].items()}
        self.feed = deque((FeedEvent(**e) for e in d.get("feed", [])), maxlen=300)
        if not any(o.kind in MYSTERY_KINDS for o in self.world.objects.values()):
            home = self.home()
            if home:
                self.world.place_mysteries(home.x, home.y, self.rng)
        for c in self.creatures.values():
            c.thinking = False  # in-flight thoughts do not survive a restart
        # drop creatures dead long ago from the live table
        self.creatures = {k: c for k, c in self.creatures.items() if c.alive or self.tick - (c.died_tick or 0) < 500}
        if not any(not c.is_friend for c in self.alive()) and self.state.respawn_at is None:
            self.state.respawn_at = self.tick + 5


# ---------------------------------------------------------------- helpers
def _has_yield(o) -> bool:
    d = o.data
    return any(d.get(k, 0) > 0 for k in ("berries", "sticks", "logs", "stones", "fiber", "clay", "mushrooms"))


def _harvest(obj, c: Creature, rules: Rules, rng: random.Random) -> dict[str, int]:
    d = obj.data
    got: dict[str, int] = {}

    def take(field_name: str, item: str, n: int = 1):
        if d.get(field_name, 0) > 0:
            n = min(n, d[field_name])
            added = c.give(item, n)
            d[field_name] -= added
            if added:
                got[item] = got.get(item, 0) + added

    if obj.kind == "berry_bush":
        take("berries", "berries", 2)
    elif obj.kind == "tree":
        if rules.has_tag(c.inventory, "chop") and d.get("logs", 0) > 0:
            take("logs", "log", 1)
            if d.get("logs", 0) <= 0:
                d["stump"] = True
        else:
            take("sticks", "stick", 2)
    elif obj.kind == "rock":
        if rng.random() < 0.3:
            if c.give("flint"):
                d["stones"] = d.get("stones", 0) - 1
                got["flint"] = 1
        else:
            take("stones", "stone", 1)
    elif obj.kind == "reeds":
        take("fiber", "fiber", 2)
    elif obj.kind == "clay_patch":
        take("clay", "clay", 1)
    elif obj.kind == "mushroom_patch":
        take("mushrooms", "mushroom", 1)
    return got


def _mystery_text(obj, world: World) -> str:
    k = obj.kind
    if k == "fallen_star":
        return ("A black stone sits in a scorched hollow, as if it came down hard from above. The ground around it has melted "
                "into something glassy. It is heavier than any stone you know and cold to the touch.")
    if k == "old_bones":
        return ("Bones lie half buried here, each one longer than you are tall. One is a skull with a hollow you could curl up in. "
                "Whatever this was, it was alive once, and nothing that size lives here now.")
    if k == "marked_cave":
        return ("A dark opening in the rock. Inside, the wall is covered in scratched marks: rows of short lines, and one large round "
                "shape with a dot in its middle. Nobody you know made them. Dust lies thick in the grooves.")
    if k == "hot_spring":
        return ("Water in a stone basin, steaming. It is as warm as the edge of a fire and smells sharp. "
                "No fire burns under it that you can see.")
    if k == "fossil_rock":
        far = not world.is_near(obj.x, obj.y, WATER, 8)
        return ("Pressed into this rock is the shape of a spiral shell, and the shell is stone too, all the way through."
                + (" There is no water anywhere near here." if far else ""))
    return ""


def _describe(obj) -> str:
    d = obj.data
    if obj.kind == "tree":
        return "A stump." if d.get("stump") else f"It has about {d.get('sticks', 0)} loose sticks. The trunk is thick."
    if obj.kind == "berry_bush":
        return f"It holds {d.get('berries', 0)} bunches of berries."
    if obj.kind == "campfire":
        return "It burns." if d.get("fuel", 0) > 0 else "Only cold ashes."
    if obj.kind in STRUCTURE_KINDS:
        return f"Built by {d.get('builder', 'someone')}."
    return ""
