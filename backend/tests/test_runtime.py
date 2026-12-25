import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo

from app.brain.budget import Usage
from app.brain.llm import Decision, Diary, Reflection
from app.db import Database
from app.config import Settings
from app.runtime import Runtime


class FakeBrain:
    def __init__(self):
        self.decisions = 0
        self.reflections = 0

    async def decide(self, sim, c, reason, perception=None):
        self.decisions += 1
        return Decision("I wonder what is over there.", "curious",
                        [{"action": "wander"}, {"action": "speak", "text": "hello, giants?"}],
                        remember="The Giants may be listening.", importance=9,
                        usage=Usage(input_tokens=2000, output_tokens=200), source="llm")

    async def reflect(self, sim, c):
        self.reflections += 1
        return Reflection(["Talking to the sky does nothing, yet."], Usage(input_tokens=500, output_tokens=50))

    async def web_whisper(self, q):
        return None


def test_runtime_thinks_with_llm_and_tracks_spend(settings):
    async def go():
        db = Database(settings.database_path)
        rt = Runtime(settings, db)
        rt.boot()
        rt.brain = FakeBrain()
        for _ in range(120):
            await rt.step()
            await asyncio.sleep(0)
        await asyncio.gather(*rt._jobs)
        return rt, db

    rt, db = asyncio.run(go())
    c = rt.sim.alive()[0]
    assert rt.brain.decisions > 0
    assert c.brain_mode == "llm"
    assert rt.budget.spent_today > 0 and db.spend_for_day(rt.budget.day) > 0
    assert rt.brain.reflections >= 1
    kinds = {e["kind"] for e in db.history(("thought", "speech", "reflection"), 200)}
    assert {"thought", "speech", "reflection"} <= kinds
    trace = rt.traces[c.id][-1]
    assert trace["source"] == "llm" and trace["tokens_in"] == 2000
    assert "Needs:" in trace["perception"] and trace["accepted"]
    assert db.thoughts(5)[0]["name"] == c.name


def test_runtime_falls_back_to_instinct_when_capped(settings):
    settings.daily_budget_usd_global = 0.0

    async def go():
        rt = Runtime(settings, Database(settings.database_path))
        rt.boot()
        rt.brain = FakeBrain()
        for _ in range(30):
            await rt.step()
            await asyncio.sleep(0)
        await asyncio.gather(*rt._jobs)
        return rt

    rt = asyncio.run(go())
    assert rt.brain.decisions == 0
    assert rt.sim.alive()[0].brain_mode == "instinct"


def test_snapshot_survives_restart(settings):
    async def go():
        db = Database(settings.database_path)
        rt = Runtime(settings, db)
        rt.boot()
        for _ in range(15):
            await rt.step()
        rt.save()
        name = rt.sim.alive()[0].name
        tick = rt.sim.tick
        rt2 = Runtime(settings, Database(settings.database_path))
        rt2.boot()
        return name, tick, rt2

    name, tick, rt2 = asyncio.run(go())
    assert rt2.sim.tick == tick and rt2.sim.alive()[0].name == name


class SleepyBrain(FakeBrain):
    async def decide(self, sim, c, reason, perception=None):
        self.decisions += 1
        plan = [{"action": "sleep"}] if sim.is_night() else [{"action": "rest", "minutes": 5}]
        c.needs.update(hunger=90, thirst=90, warmth=90)
        return Decision("Hm.", "calm", plan, usage=Usage(input_tokens=100, output_tokens=10), source="llm")

    async def write_diary(self, sim, c, diaries):
        self.pages = getattr(self, "pages", 0) + 1
        usage = Usage(input_tokens=1000, output_tokens=100)
        return Diary(f"Page {self.pages}.", ["Nights are long."], "claude-sonnet-5-6", usage, True), [(usage, True)]


def test_one_diary_page_a_night_and_a_full_research_log(settings):
    async def go():
        db = Database(settings.database_path)
        rt = Runtime(settings, db)
        rt.boot()
        rt._begin_run()
        rt.brain = SleepyBrain()
        for _ in range(720 * 3):
            await rt.step()
            await asyncio.sleep(0)
        await asyncio.gather(*rt._jobs)
        return rt, db

    rt, db = asyncio.run(go())
    pages = db.diaries()
    assert [p["day"] for p in pages] == [3, 2, 1]
    c = rt.sim.alive()[0]
    assert rt.sim.memories[c.id].core == ["Nights are long."]
    assert len(list(db.iter_table("samples"))) == 720 * 3 // settings.sample_every_ticks
    thought = next(db.iter_table("thoughts"))
    assert thought["run_id"] == 1 and thought["prompt_version"] and "Needs:" in thought["perception"]
    assert len(list(db.iter_table("memory_log"))) > 10
    config = next(db.iter_table("runs"))["config"]
    assert settings.admin_token not in config and "admin_token" not in config


def test_thoughts_are_rationed_but_urgent_ones_get_through(settings):
    settings.max_thoughts_per_day = 30

    async def go():
        rt = Runtime(settings, Database(settings.database_path))
        rt.boot()
        rt.brain = FakeBrain()
        c = rt.sim.alive()[0]
        c.thought_credit = 3.0
        rt.s.max_thoughts_per_day = 1  # refills very slowly
        rt.s.think_cooldown_ticks = 0
        rt.sim.wake[c.id] = "you finished what you planned"
        for _ in range(20):
            await rt.step()
        quiet = rt.brain.decisions
        rt.sim.wake[c.id] = "hunger is low"
        await rt.step()
        await asyncio.gather(*rt._jobs)
        return quiet, rt.brain.decisions

    quiet, after = asyncio.run(go())
    assert quiet == 0 and after == 1


def test_clock_follows_real_time_and_skips_downtime(settings, monkeypatch):
    settings.realtime, settings.tick_seconds, settings.day_length_ticks = True, 1.0, 86_400
    now = [1_800_000_000.0 + 18 * 3600]  # 21:00 in Toronto
    monkeypatch.setattr("app.runtime.time.time", lambda: now[0])
    monkeypatch.setattr("app.runtime.world_now", lambda s: datetime.fromtimestamp(now[0], ZoneInfo(s.world_timezone)))
    local = lambda: datetime.fromtimestamp(now[0], ZoneInfo("America/Toronto")).strftime("%H:%M")  # noqa: E731
    db = Database(settings.database_path)
    rt = Runtime(settings, db)
    rt.boot()
    assert rt.sim.clock_of() == local() == "21:00" and rt.sim.day_of() == 1
    needs = dict(rt.sim.alive()[0].needs)
    now[0] += 9 * 3600
    rt2 = Runtime(settings, db)
    rt2.boot()
    assert rt2.sim.tick == 9 * 3600 and rt2.sim.clock_of() == local()
    assert rt2.sim.alive()[0].needs == needs
    assert rt2._ticks_behind() == 0


def test_unreadable_world_is_archived_not_lost(settings):
    db = Database(settings.database_path)
    db.save_snapshot({"state": {}, "old": "world"})
    Runtime(settings, db).boot()
    row = db._exec("SELECT data FROM snapshot_archive").fetchone()
    assert "old" in row["data"]


def test_host_lists_are_read_from_the_environment_as_plain_commas(monkeypatch):
    monkeypatch.setenv("ALLOWED_HOSTS", "pet.example.com, 127.0.0.1")
    monkeypatch.setenv("CORS_ORIGINS", "")
    s = Settings(_env_file=None)
    assert s.allowed_hosts == ["pet.example.com", "127.0.0.1"] and s.cors_origins == []
