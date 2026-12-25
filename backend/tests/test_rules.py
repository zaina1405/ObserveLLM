from app.sim.rules import Rules


def rules(settings):
    return Rules.load(settings.recipes_path)


def test_simple_recipe(settings):
    r, why = rules(settings).match(["fiber", "fiber"], {"fiber": 2}, set())
    assert r and r.id == "cord" and why == "ok"


def test_order_does_not_matter(settings):
    inv = {"stick": 1, "cord": 1, "sharp_stone": 1}
    r, _ = rules(settings).match(["sharp_stone", "stick", "cord"], inv, set())
    assert r.id == "stone_axe"


def test_missing_items(settings):
    r, why = rules(settings).match(["fiber", "fiber"], {"fiber": 1}, set())
    assert r is None and "do not have" in why


def test_nonsense_combination(settings):
    r, why = rules(settings).match(["berries", "stone"], {"berries": 1, "stone": 1}, set())
    assert r is None and why == "nothing happens"


def test_needs_fire_gives_hint(settings):
    r, why = rules(settings).match(["fish"], {"fish": 1}, set())
    assert r is None and "fire" in why
    r, _ = rules(settings).match(["fish"], {"fish": 1}, {"campfire"})
    assert r.id == "cooked_fish"


def test_tool_tags_not_consumed_and_required(settings):
    rl = rules(settings)
    assert rl.match(["log"], {"log": 1}, set())[0] is None
    r, _ = rl.match(["log"], {"log": 1, "iron_knife": 1}, set())  # a gift counts as a chopping tool
    assert r.id == "plank"


def test_rules_file_is_consistent(settings):
    rl = rules(settings)
    for rec in rl.recipes:
        assert rec.inputs and rec.output
