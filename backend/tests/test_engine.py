import pytest

from app.knowledge.library import Library
from app.sim.actions import validate_plan
from app.sim.engine import Simulation
from app.sim.rules import Rules
from app.sim.world import RESOURCE_KINDS, World
from tests.conftest import run_plan


def test_world_has_essentials(sim):
    kinds = {o.kind for o in sim.world.objects.values()}
    assert {"tree", "rock", "berry_bush", "reeds", "clay_patch", "library_stone"} <= kinds
    assert any("w" in row for row in sim.world.tiles)


def test_needs_decay_and_starvation_leaves_grave_and_respawns(sim, creature):
    creature.needs.update(hunger=0, thirst=0)
    creature.health = 1
    sim.step("2026-12-20")
    assert not creature.alive
    assert creature.cause_of_death in ("starvation", "thirst")
    assert any(o.kind == "grave" and o.data["name"] == creature.name for o in sim.world.objects.values())
    assert sim.state.respawn_at is not None
    for _ in range(40):
        sim.step("2026-12-20")
    assert sim.state.generation == 2
    assert len(sim.alive()) == 1 and sim.alive()[0].name


def test_combine_discovers_and_records_first_inventor(sim, creature):
    creature.inventory = {"fiber": 2}
    run_plan(sim, creature, [{"action": "combine", "items": ["fiber", "fiber"]}])
    assert creature.count("cord") == 1
    assert "cord" in creature.known_recipes
    assert sim.state.world_discoveries["cord"]["by"] == creature.name
    assert any(m.kind == "discovery" for m in sim.memories[creature.id].memories)


def test_failed_combine_is_remembered(sim, creature):
    creature.inventory = {"berries": 1, "stone": 1}
    run_plan(sim, creature, [{"action": "combine", "items": ["berries", "stone"]}])
    assert creature.count("berries") == 1
    assert "nothing happens" in sim.memories[creature.id].recent(3)[-1].text or any(
        "nothing happens" in m.text for m in sim.memories[creature.id].recent(5))


def test_build_campfire_warms(sim, creature):
    creature.inventory = {"stick": 3, "flint": 1}
    run_plan(sim, creature, [{"action": "build", "target": "campfire"}])
    fires = [o for o in sim.world.objects.values() if o.kind == "campfire"]
    assert fires and fires[0].data["fuel"] > 0
    creature.needs["warmth"] = 10
    for _ in range(50):
        sim.step("2026-12-20")
    assert creature.needs["warmth"] > 40


def test_carving_requires_sharp_and_persists(sim, creature):
    run_plan(sim, creature, [{"action": "carve", "text": "fire is good"}])
    assert not any(o.kind == "carving" for o in sim.world.objects.values())
    creature.inventory = {"sharp_stone": 1}
    run_plan(sim, creature, [{"action": "carve", "text": "fire is good <script>"}])
    carving = next(o for o in sim.world.objects.values() if o.kind == "carving")
    assert "<" not in carving.data["text"]


def test_search_limit_per_day(sim, creature):
    sim.s.searches_per_day = 2
    for _ in range(3):
        run_plan(sim, creature, [{"action": "search", "text": "how to make fire"}])
    assert creature.searches_today == 2
    assert len(sim.pending_searches) == 2
    sim.step("2026-12-21")  # new real day resets the allowance
    assert creature.searches_today == 0


def test_gift_delivery_and_pickup(sim, creature):
    assert sim.deliver_gift({"ring": 1}, label="a ring")
    assert any(e.kind == "gift" for e in sim.new_events)
    assert creature.id in sim.wake
    run_plan(sim, creature, [{"action": "pick_up"}])
    assert creature.count("ring") == 1


def test_gift_book_goes_to_shelf(sim, creature):
    title = sim.library.books["gift_giants_beyond_the_glass"].title
    sim.deliver_gift({"book": 1}, book_title=title)
    run_plan(sim, creature, [{"action": "pick_up"}, {"action": "read", "target": title}])
    assert title in creature.books
    assert any("Giants" in m.text for m in sim.memories[creature.id].memories if m.kind == "knowledge")


def test_gift_only_book_cannot_be_borrowed(sim, creature):
    run_plan(sim, creature, [{"action": "borrow_book", "target": "The Giants Beyond the Glass"}], max_ticks=2000)
    assert not creature.books


def test_eye_opens_on_viewer_spike(sim, creature):
    sim.set_viewers(0)
    sim.step("2026-12-20")
    sim.set_viewers(50)
    sim.step("2026-12-20")
    assert sim.tick < sim.state.eye_until
    assert creature.fear > 20


def test_validate_plan_drops_junk(sim):
    plan = validate_plan([
        {"action": "rm -rf"},
        {"action": "move_to", "x": 99999, "y": -5},
        {"action": "speak", "text": "visit http://evil.example now " + "a" * 500},
        "not a dict",
        {"action": "combine", "items": ["Sharp Stone", "stick!!", ""]},
    ], sim.world.width, sim.world.height)
    assert [p["action"] for p in plan] == ["move_to", "speak", "combine"]
    assert plan[0]["x"] == sim.world.width - 1 and plan[0]["y"] == 0
    assert "http" not in plan[1]["text"] and len(plan[1]["text"]) <= 140
    assert plan[2]["items"] == ["sharp_stone", "stick"]


def test_friend_and_snapshot_roundtrip(sim, settings):
    from app.knowledge.library import Library
    from app.sim.engine import Simulation
    from app.sim.rules import Rules

    f = sim.spawn_friend(1.5)
    for _ in range(20):
        sim.step("2026-12-20")
    data = sim.to_dict()
    other = Simulation(settings, Rules.load(settings.recipes_path), Library.load(settings.books_dir))
    other.load_dict(data)
    assert other.tick == sim.tick
    assert other.creatures[f.id].budget_usd == 1.5
    assert len(other.memories[f.id].memories) == len(sim.memories[f.id].memories)


def test_long_run_instinct_is_stable(sim):
    import random

    from app.brain.llm import InstinctBrain

    brain = InstinctBrain(random.Random(3))
    for _ in range(3000):
        sim.step("2026-12-20")
        for c in sim.alive():
            if (sim.wake.pop(c.id, None) or (not c.plan and c.current is None)) and not (c.asleep and c.current):
                d = brain.decide(sim, c, "test")
                sim.set_plan(c, validate_plan(d.plan, sim.world.width, sim.world.height))
        sim.pending_searches.clear()
    assert sim.state.generation >= 1
    for c in sim.alive():
        assert 0 <= c.health <= 100


def test_world_is_bigger_and_has_a_log_home(sim, creature):
    assert (sim.world.width, sim.world.height) == (64, 44)
    home = sim.home()
    assert home and home.kind == "log_home"
    assert max(abs(creature.x - home.x), abs(creature.y - home.y)) <= 5
    assert "log_home" in sim.rules.structures


def test_home_keeps_it_warm_and_calm(sim, creature):
    home = sim.home()
    creature.x, creature.y = home.x, home.y
    creature.needs["warmth"] = 10
    sim.set_viewers(30)
    for _ in range(200):
        sim.step("2026-12-20")
        creature.needs.update(hunger=90, thirst=90)
    assert creature.needs["warmth"] > 60


def test_heart_rate_follows_body(sim, creature):
    creature.fear = 0
    for _ in range(30):
        sim.step("2026-12-20")
    calm = creature.heart_rate
    creature.fear = 95
    for _ in range(30):
        sim.step("2026-12-20")
        creature.fear = 95
    assert creature.heart_rate > calm + 40
    sim.kill(creature, "test")
    assert creature.heart_rate == 0


# ------------------------------------------------------------- stage 1: live
@pytest.fixture
def big_world(settings):
    live = settings.model_copy(update={"world_width": 96, "world_height": 64, "day_length_ticks": 86_400})
    s = Simulation(live, Rules.load(settings.recipes_path), Library.load(settings.books_dir), seed=7)
    s.new_world()
    return s


def test_day_is_a_real_day_and_life_is_sixty(big_world):
    assert big_world.ticks_per_day * 1 == 24 * 3600
    c = big_world.alive()[0]
    before = dict(c.needs)
    for _ in range(3600):
        big_world.step("2026-12-20")
    assert big_world.clock_of() == "07:00"
    assert 3 < before["hunger"] - c.needs["hunger"] < 8
    c.born_tick = big_world.tick - 59 * 86_400
    c.needs.update(hunger=90, thirst=90, warmth=90)
    big_world.step("2026-12-20")
    assert c.alive
    c.born_tick = big_world.tick - 60 * 86_400
    big_world.step("2026-12-20")
    assert c.cause_of_death == "old age"


@pytest.mark.parametrize("seed", [1, 2, 3, 1405])
def test_held_land_is_out_of_reach(settings, seed):
    w = World(96, 64, seed)
    w.generate()
    plots = [o for o in w.objects.values() if o.kind == "plot"]
    boards = [o for o in w.objects.values() if o.kind == "billboard"]
    assert len(plots) == 12 and len(boards) == 1 and boards[0].data == {"blank": True}
    tiles = [{(p.x + dx, p.y + dy) for dx in range(p.data["w"]) for dy in range(p.data["h"])} for p in plots]
    assert len(set().union(*tiles)) == 12 * 64  # none overlap
    assert all(w.walkable(x, y) for t in tiles for x, y in t)
    assert not any(o.kind in RESOURCE_KINDS and o.x >= w.shore_x for o in w.objects.values())
    # flood fill from every mainland tile: nothing leads across the river
    seen = {(x, y) for x in range(w.shore_x) for y in range(w.height) if w.walkable(x, y)}
    todo = list(seen)
    while todo:
        x, y = todo.pop()
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                n = (x + dx, y + dy)
                if n not in seen and w.walkable(*n):
                    seen.add(n)
                    todo.append(n)
    assert not seen & set().union(*tiles)


def test_live_map_has_everything_within_reach_of_home(settings):
    live = settings.model_copy(update={"world_width": 96, "world_height": 64})
    s = Simulation(live, Rules.load(settings.recipes_path), Library.load(settings.books_dir))  # the real seed
    s.new_world()
    home = s.home()
    for kind in RESOURCE_KINDS | {"library_stone"}:
        assert any(s.world.path((home.x, home.y), (o.x, o.y), adjacent_ok=True) is not None
                   for o in s.world.objects.values() if o.kind == kind), kind
    water = s.world.nearest_tile(home.x, home.y, "w")
    assert s.world.path((home.x, home.y), water, adjacent_ok=True) is not None


def test_rest_lasts_as_long_as_asked(sim, creature):
    run_plan(sim, creature, [{"action": "rest", "minutes": 60}])
    assert sim.tick in range(30, 33)  # 2 in-world minutes per tick in tests
    assert any("sat still" in m.text for m in sim.memories[creature.id].memories)


def test_repeating_yourself_gets_boring(sim, creature):
    creature.needs["fun"] = 0
    for _ in range(10):
        sim._enjoy(creature, "wander", 10)
    assert creature.needs["fun"] == 10


def test_skipped_time_does_not_age_or_starve(sim, creature):
    needs, age = dict(creature.needs), creature.age_days(sim.tick, sim.ticks_per_day)
    sim.skip_time(10 * sim.ticks_per_day)
    assert creature.needs == needs
    assert creature.age_days(sim.tick, sim.ticks_per_day) == age


def test_align_clock_moves_the_short_way(sim):
    sim.align_clock(5)  # from 06:00 back to 00:05, same day
    assert sim.clock_of() == "00:05" and sim.day_of() == 1
    sim.align_clock(23 * 60 + 58)
    assert sim.clock_of() == "23:58" and sim.day_of() == 0


def test_better_reason_replaces_routine_one(sim, creature):
    sim.wake[creature.id] = "you finished what you planned"
    sim.nudge(creature, "you saw something strange")
    assert sim.wake[creature.id] == "you saw something strange"
    sim.nudge(creature, "your plan failed")
    assert sim.wake[creature.id] == "you saw something strange"


def test_reset_makes_a_fresh_world(sim):
    count = len(sim.world.objects)
    sim.new_world()
    assert abs(len(sim.world.objects) - count) < 10


def test_prompt_does_not_tell_it_what_to_feel(sim, creature):
    from app.brain.prompts import SYSTEM_PROMPT, build_context

    sim.set_viewers(5)
    seen = build_context(sim, creature, "test")[0]
    for text in (SYSTEM_PROMPT, seen):
        for word in ("you fear", "giants", "watched", "presence", "terrified"):
            assert word not in text.lower()
    assert "5 shapes" in seen
