"""#721: read_world reads at most MAX_COUNTRIES countries. An enemy across a land border is now
read whatever the cap, so a front against it never prints as empty ("enemy seen 0", "empty
province: walk in"). The map is the 4x3 grid of test_world_observation: SWE holds the two west
columns, GER the two east ones; ITA is at war with SWE too but shares no border."""

from __future__ import annotations

from hoi4_harness import world as W
from hoi4_harness.combat_rules import CombatRules, TerrainRule
from hoi4_harness.frontodds import approaches, brief_lines, by_sector, verdict
from hoi4_harness.rivers import Crossings
from orders_helpers import load_layer, write_grid_game
from test_world_observation import save_text

WARS = ('\tSWE={\n\t\tdiplomacy={\n\t\t\tactive_relations={\n'
        '\t\t\t\tGER={\n\t\t\t\t\twar_relation={ first="SWE" second="GER" }\n\t\t\t\t}\n'
        '\t\t\t\tITA={\n\t\t\t\t\twar_relation={ first="SWE" second="ITA" }\n\t\t\t\t}\n'
        '\t\t\t}\n\t\t}\n')


def _world(tmp_path, monkeypatch, cap=0):
    layer = load_layer(write_grid_game(tmp_path / "game"))
    text = save_text().replace("\n\tGER={\n", '\n\tITA={\n\t\tcapital=1\n\t}\n\tGER={\n', 1)
    text = text.replace("\n\tSWE={\n", "\n" + WARS, 1)
    folder = tmp_path / "save games"
    folder.mkdir()
    path = folder / "autosave.hoi4"
    path.write_text(text, encoding="utf-8")
    # Every foreign country past the reader's limit: before #721 GER went unread.
    monkeypatch.setattr(W, "MAX_COUNTRIES", cap)
    return W.read_world(path, "SWE", layer=layer), layer


def test_721_an_enemy_across_the_border_is_read_past_the_cap(tmp_path, monkeypatch):
    world, _layer = _world(tmp_path, monkeypatch)
    assert world.enemies == {"GER", "ITA"}
    assert "GER" in world.countries and len(world.countries["GER"].divisions) == 5
    # The cap still holds for an enemy with no border: the lift costs only bordering countries.
    assert "ITA" not in world.countries


def test_721_under_the_cap_the_enemy_with_no_border_is_read_too(tmp_path, monkeypatch):
    world, _layer = _world(tmp_path, monkeypatch, cap=16)
    assert {"GER", "ITA"} <= set(world.countries)


def test_721_a_front_against_an_enemy_past_the_cap_finds_no_walk_in(tmp_path, monkeypatch):
    world, layer = _world(tmp_path, monkeypatch)
    pic = W.picture(world, "SWE", {}, layer)
    rules = CombatRules(terrain={"plains": TerrainRule(0.0, 70, 35)})
    found = approaches(pic, layer, rules, Crossings({}))
    seven = next(a for a in found if a.target == 7)  # two German divisions stand in 7
    assert seven.foe == 2 and verdict(seven.ratio) != "empty province: walk in"
    lines = "\n".join(brief_lines(by_sector(found), lambda s: f"state {s}", limit=99))
    assert "province 7 " in lines
    assert not any("province 7 " in line and "walk in" in line for line in lines.splitlines()), lines
    assert len(pic.contact.get("GER", [])) == 3      # theirs in sight: 7, 7 and 12
