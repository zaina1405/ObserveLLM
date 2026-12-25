import random

import pytest

from app.config import Settings
from app.knowledge.library import Library
from app.security import limiter
from app.sim.engine import Simulation
from app.sim.rules import Rules


@pytest.fixture
def settings(tmp_path):
    return Settings(
        _env_file=None,
        environment="test",
        database_path=tmp_path / "test.db",
        brain_provider="instinct",
        payment_provider="dev",
        tick_seconds=0.05,
        day_length_ticks=720,  # a 12-minute day, so tests can live through whole days
        realtime=False,
        world_width=64,
        world_height=44,
    )


@pytest.fixture
def sim(settings):
    s = Simulation(settings, Rules.load(settings.recipes_path), Library.load(settings.books_dir), seed=7)
    s.new_world()
    s.new_events.clear()
    return s


@pytest.fixture
def creature(sim):
    return sim.alive()[0]


@pytest.fixture(autouse=True)
def _reset_limiter():
    limiter._buckets.clear()
    yield


def run_plan(sim, c, plan, max_ticks=500):
    """Set a plan and step until it is done."""
    from app.sim.actions import validate_plan

    sim.set_plan(c, validate_plan(plan, sim.world.width, sim.world.height))
    for _ in range(max_ticks):
        if c.current is None and not c.plan:
            return
        sim.step("2026-12-20")
    raise AssertionError("plan did not finish")


@pytest.fixture
def rng():
    return random.Random(0)
