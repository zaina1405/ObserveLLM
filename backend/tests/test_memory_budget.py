from types import SimpleNamespace

from app.brain.budget import Budget, Usage
from app.brain.memory import MAX_MEMORIES, MemoryStream


def test_retrieval_prefers_relevant_and_important():
    m = MemoryStream()
    m.add(0, "observation", "You saw a berry bush near the river.", 3)
    m.add(1, "discovery", "DISCOVERY: fiber + fiber makes cord.", 9)
    for i in range(30):
        m.add(2 + i, "action", f"You walked around aimlessly {i}.", 1)
    top = m.retrieve("I want to make cord from fiber", now=40, k=2)
    assert any("cord" in x.text for x in top)


def test_duplicates_collapse_and_prune():
    m = MemoryStream()
    m.add(0, "action", "You drank deeply from the water.", 2)
    m.add(1, "action", "You drank deeply from the water.", 2)
    assert len(m.memories) == 1
    for i in range(MAX_MEMORIES + 50):
        m.add(i, "action", f"step {i}", 1 if i % 2 else 5)
    assert len(m.memories) <= MAX_MEMORIES


def test_reflection_threshold():
    m = MemoryStream()
    for i in range(10):
        m.add(i, "observation", f"thing {i}", 7)
    assert m.should_reflect(60)


def _settings(**kw):
    base = dict(price_input_per_mtok=1.0, price_output_per_mtok=5.0, daily_budget_usd_global=1.0, daily_budget_usd_per_creature=0.5)
    base.update(kw)
    return SimpleNamespace(**base)


def _creature(**kw):
    return SimpleNamespace(**{"spent_usd": 0.0, "spent_today_usd": 0.0, "budget_usd": None, **kw})


def test_cost_includes_cache_pricing():
    b = Budget(_settings())
    u = Usage(input_tokens=1_000_000, output_tokens=100_000, cache_creation_input_tokens=1_000_000, cache_read_input_tokens=1_000_000)
    assert abs(b.cost(u) - (1 + 0.5 + 1.25 + 0.1)) < 1e-9


def test_caps_stop_spending():
    b = Budget(_settings())
    c = _creature()
    assert b.can_spend(c)
    b.record(c, Usage(input_tokens=600_000))
    assert not b.can_spend(c)  # per-creature cap hit at $0.60 > $0.50
    friend = _creature(budget_usd=0.01)
    friend.spent_usd = 0.02
    assert not b.can_spend(friend)
    b.roll("next-day")
    assert b.spent_today == 0


def test_yesterday_still_counts_and_sleep_tidies_up():
    hour = 3600
    m = MemoryStream()
    m.add(0, "social", "The visitor with three marks came to the glass.", 6)
    for i in range(48):
        m.add(i * hour, "action", f"You gathered berries number {i}.", 2)
    top = m.retrieve("visitor at the glass", now=48 * hour, k=1, ticks_per_hour=hour)
    assert "visitor" in top[0].text
    forgotten = m.consolidate(before_tick=24 * hour)
    assert forgotten == 24 and any("visitor" in x.text for x in m.memories)
    m.core = ["Berries grow by the river."]
    assert MemoryStream.from_dict(m.to_dict()).core == m.core


def test_diary_uses_its_own_price():
    b = Budget(_settings(price_diary_input_per_mtok=2.0, price_diary_output_per_mtok=10.0))
    u = Usage(input_tokens=1_000_000, output_tokens=100_000)
    assert b.cost(u) == 1.5 and b.cost(u, diary=True) == 3.0
