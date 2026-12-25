"""Boredom and novelty, exploring, mysteries, its own aims, names, questions
and the books it writes."""

import asyncio

from app.brain.budget import Usage
from app.brain.llm import Decision, Diary, Reflection
from app.brain.prompts import DECISION_SCHEMA, DIARY_SCHEMA, REFLECT_SCHEMA, build_perception
from app.db import Database
from app.runtime import Runtime
from app.sim.engine import STALE_AFTER_MINUTES, Simulation
from app.sim.world import MYSTERY_KINDS

from conftest import run_plan


def _far_walkable(sim, c, min_d=12):
    w = sim.world
    for y in range(w.height):
        for x in range(w.shore_x):
            if w.walkable(x, y) and abs(x - c.x) + abs(y - c.y) >= min_d and w.path((c.x, c.y), (x, y)):
                return x, y
    raise AssertionError("no far tile")


def test_schemas_require_every_property():
    # structured outputs need every property listed as required
    for schema in (DECISION_SCHEMA, REFLECT_SCHEMA, DIARY_SCHEMA):
        assert set(schema["required"]) == set(schema["properties"])
    names = DECISION_SCHEMA["properties"]["names"]["items"]
    assert set(names["required"]) == set(names["properties"])


def test_new_land_relieves_boredom_and_sameness_makes_it_worse(sim, creature):
    c = creature
    w = sim.world
    seen_before = c.explored_count(w.width * w.height)
    assert seen_before > 0  # it looked around when it woke
    c.needs["fun"] = 30
    x, y = _far_walkable(sim, c)
    run_plan(sim, c, [{"action": "move_to", "x": x, "y": y}])
    assert c.explored_count(w.width * w.height) > seen_before
    assert c.needs["fun"] > 30 - 5  # walking somewhere new more than paid for the time

    # same spot, nothing new: after hours of sameness boredom climbs faster
    c.needs["fun"] = 80
    c.fun_log["_new"] = sim.tick
    sim._update_body(c)
    fresh_drop = 80 - c.needs["fun"]
    c.needs["fun"] = 80
    c.fun_log["_new"] = sim.tick - sim.ticks(STALE_AFTER_MINUTES + 10)
    sim._update_body(c)
    stale_drop = 80 - c.needs["fun"]
    assert stale_drop > fresh_drop * 1.4


def test_perception_shows_boredom_not_fun_and_unseen_directions(sim, creature):
    text = build_perception(sim, creature, "test")
    assert "Boredom" in text and "fun " not in text
    assert "barely seen" in text


def test_mysteries_are_far_from_home_and_reachable(settings):
    settings.world_width, settings.world_height = 96, 64
    from app.knowledge.library import Library
    from app.sim.rules import Rules

    sim = Simulation(settings, Rules.load(settings.recipes_path), Library.load(settings.books_dir), seed=3)
    sim.new_world()
    home = sim.home()
    found = [o for o in sim.world.objects.values() if o.kind in MYSTERY_KINDS]
    assert {o.kind for o in found} == MYSTERY_KINDS
    for o in found:
        assert abs(o.x - home.x) + abs(o.y - home.y) >= 11
        assert sim.world.path((home.x, home.y), (o.x, o.y), adjacent_ok=True)


def test_finding_a_mystery_once(sim, creature):
    c = creature
    star = next(o for o in sim.world.objects.values() if o.kind == "fallen_star")
    c.needs["fun"] = 20
    run_plan(sim, c, [{"action": "inspect", "x": star.x, "y": star.y}], max_ticks=2000)
    assert "fallen_star" in c.found
    assert c.count("star_metal") == 1
    assert c.needs["fun"] > 50
    assert any(m.kind == "knowledge" and "black stone" in m.text for m in sim.memories[c.id].memories)
    assert "found:fallen_star" in sim.state.world_discoveries
    assert any(e.kind == "mystery" for e in sim.feed)
    fun = c.needs["fun"]
    run_plan(sim, c, [{"action": "inspect", "x": star.x, "y": star.y}], max_ticks=50)
    assert c.found.count("fallen_star") == 1
    assert c.needs["fun"] <= fun + 1  # the second look is not new
    # the sliver behaves strangely when hung from a thread
    c.give("fiber", 1)
    run_plan(sim, c, [{"action": "use", "items": ["star_metal"]}])
    assert "north" in sim.memories[c.id].memories[-1].text


def test_writing_needs_tools_and_books_outlive_the_writer(sim, creature):
    c = creature
    run_plan(sim, c, [{"action": "write", "target": "What I Know", "text": "Berries are red and good."}])
    assert not sim.state.written
    assert "need" in sim.memories[c.id].memories[-1].text
    c.give("sharp_stone", 1)
    c.give("clay", 2)
    run_plan(sim, c, [{"action": "write", "target": "What I Know", "text": "Berries are red and good."},
                      {"action": "write", "target": "What I Know", "text": "The steaming water is warm."}])
    book = next(iter(sim.state.written.values()))
    assert book["title"] == "What I Know" and len(book["pages"]) == 2 and not book["shelved"]
    assert c.count("clay") == 0 and "What I Know" in c.books and "What I Know" in c.wrote

    # it can read its own book
    run_plan(sim, c, [{"action": "read", "target": "What I Know"}])
    assert "Berries are red" in sim.memories[c.id].memories[-1].text

    sim.kill(c, "test")
    assert book["shelved"]
    assert sim.state.graves[-1]["books"] == ["What I Know"]
    sim.step("2026-12-20")
    for _ in range(sim.ticks(70)):
        sim.step("2026-12-20")
    heir = next(x for x in sim.alive() if x.id != c.id)
    stone = next(o for o in sim.world.objects.values() if o.kind == "library_stone")
    run_plan(sim, heir, [{"action": "inspect", "x": stone.x, "y": stone.y}], max_ticks=3000)
    assert "What I Know (marked by" in sim.memories[heir.id].memories[-1].text
    run_plan(sim, heir, [{"action": "borrow_book", "target": "what i know"},
                         {"action": "read", "target": "What I Know"}], max_ticks=3000)
    assert "What I Know" in heir.books
    assert "Berries are red" in sim.memories[heir.id].memories[-1].text


def test_someone_elses_unfinished_book_cannot_be_borrowed(sim, creature):
    sim.state.written["w99_1"] = {"title": "Secret", "author": "Other", "author_id": 99, "generation": 1,
                                  "pages": ["x"], "shelved": False, "tick": 0}
    assert sim._find_book("Secret", creature, borrow=True) is None


class ThinkingBrain:
    def __init__(self, aim, names):
        self.aim, self.names = aim, names

    async def decide(self, sim, c, reason, perception=None):
        return Decision("Hm.", "curious", [{"action": "rest", "minutes": 5}], usage=Usage(10, 5), source="llm",
                        aim=self.aim, names=self.names)

    async def reflect(self, sim, c):
        return Reflection(["Stones are hard."], Usage(10, 5), ["Why does the sky go dark?"])

    async def write_diary(self, sim, c, previous):
        u = Usage(10, 5)
        return Diary("A quiet day.", ["Stones are hard."], "m", u, True, ["Where does the river go?"]), [(u, True)]

    async def web_whisper(self, q):
        return None


def test_aim_names_and_questions_come_from_the_mind(settings):
    async def go():
        rt = Runtime(settings, Database(settings.database_path))
        rt.boot()
        c = rt.sim.alive()[0]
        c.give("stone", 1)
        rt.brain = ThinkingBrain("find where the river goes", [
            {"thing": "stone", "name": "Hardling"},
            {"thing": "spaceship", "name": "nope"},  # never met: ignored
        ])
        await rt._think(c.id, "test")
        assert c.aim == "find where the river goes"
        assert c.names == {"stone": "Hardling"}
        assert "Hardling" in build_perception(rt.sim, c, "x")
        assert "find where the river goes" in build_perception(rt.sim, c, "x")
        rt.brain.aim, rt.brain.names = "", []
        await rt._think(c.id, "test")
        assert c.aim == "find where the river goes"  # "" keeps it
        rt.brain.aim = "none"
        await rt._think(c.id, "test")
        assert c.aim == ""

        await rt._reflect(c)
        assert rt.sim.memories[c.id].questions == ["Why does the sky go dark?"]
        await rt._write_diary(c, 1)
        assert rt.sim.memories[c.id].questions == ["Where does the river go?"]
        assert "Where does the river go?" in build_perception(rt.sim, c, "x")
        public = rt.sim.public_state()["creatures"][0]
        assert public["questions"] == ["Where does the river go?"] and "boredom" in public

    asyncio.run(go())


def test_everything_new_survives_a_snapshot(sim, creature):
    c = creature
    c.aim = "learn the stars"
    c.names["stone"] = "Hardling"
    c.found.append("old_bones")
    sim.memories[c.id].questions = ["Why?"]
    sim.state.written["w1_1"] = {"title": "T", "author": c.name, "author_id": c.id, "generation": 1,
                                 "pages": ["p"], "shelved": False, "tick": 0}
    size = sim.world.width * sim.world.height
    seen = c.explored_count(size)
    data = sim.to_dict()
    other = Simulation(sim.s, sim.rules, sim.library, seed=1)
    other.load_dict(data)
    d = other.creatures[c.id]
    assert d.aim == "learn the stars" and d.names == {"stone": "Hardling"} and d.found == ["old_bones"]
    assert d.explored_count(size) == seen
    assert other.memories[c.id].questions == ["Why?"]
    assert other.state.written["w1_1"]["pages"] == ["p"]


def test_fog_goes_out_in_hello_and_reveals_in_ticks(settings):
    async def go():
        rt = Runtime(settings, Database(settings.database_path))
        rt.boot()
        hello = rt.hello_message()
        assert hello["fog"]["bits"] and hello["site"] == settings.site_name
        assert "shore_x" in hello["world"]
        rt._tick_message([])  # first tick sends the full map for this creature
        c = rt.sim.alive()[0]
        x, y = _far_walkable(rt.sim, c)
        rt.sim.set_plan(c, [{"action": "move_to", "x": x, "y": y}])
        reveals = []
        for _ in range(40):
            rt.sim.step("2026-12-20")
            msg = rt._tick_message([])
            if "reveal" in msg:
                reveals += msg["reveal"]["idx"]
        assert reveals

    asyncio.run(go())


def test_tapping_the_glass_is_gone(settings):
    from fastapi.testclient import TestClient

    from app.main import create_app

    with TestClient(create_app(settings, start_loop=False)) as client:
        assert client.post("/api/poke").status_code in (404, 405)
