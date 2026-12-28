"""#1198: direct orders that name a country, in a playset with its own country tags. The number is
the country's place in the running game's save, posted only when the playset's files agree, the
save is this game's and the orders were turned on after a live check."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import country_index, prodcmd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import country_index_probe as probe  # noqa: E402

FILES = ["GER", "RUS", "FRA", "D01", "D02"]


def text(order, lines=(), sent=()) -> str:
    """A save as the game writes it. ``lines``: (country, line id, design id). ``sent``: (action,
    actor, recipient)."""
    out = ['HOI4txt\ndate="1936.1.1.1"\ncountries={']
    for tag in order:
        out.append(f"\n\t{tag}={{\n\t\tinstances_counter=0")
        for _owner, line, design in [x for x in lines if x[0] == tag]:
            out.append(f"\n\t\t\tmilitary_lines={{\n\t\t\t\tid={{ id={line} type=56 }}\n\t\t\t\tpriority=0"
                       f"\n\t\t\t\tequipment_variant_index={{ id={design} type=70 }}\n\t\t\t}}")
        # the game breaks lines like this inside a country (KX_1936_GER, resource rights)
        out.append('\n\t\trights={\n{ coal "CAN"\n}\n { oil "FRA"\n}\n\t\t}\n\t}')
    return "".join(out) + "\n}\n"


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("HOI4_HARNESS_HOME", str(tmp_path / "home"))
    for root, rows in (("game", "GER\nENG\nFRA\n"), ("mod", "GER\nRUS\nFRA\n")):
        folder = tmp_path / root / "common" / "country_tags"
        folder.mkdir(parents=True)
        (folder / "00_countries.txt").write_text(
            "".join(f'{t} = "countries/x.txt"\n' for t in rows.split()), encoding="utf-8")
        (folder / "zz_dynamic.txt").write_text(
            'dynamic_tags = yes\nD01 = "countries/d.txt"\nD02 = "countries/d.txt"\n', encoding="utf-8")
    (tmp_path / "mod" / "descriptor.mod").write_text(
        'name="Conversion"\nreplace_path="common/country_tags"\n', encoding="utf-8")
    saves = tmp_path / "save games"
    saves.mkdir()
    w = SimpleNamespace(mods=[tmp_path / "mod"], started=1000.0, said=[], saves=saves, root=tmp_path)

    def write(order=FILES, at=2000.0, name="autosave.hoi4", data=None):
        (saves / name).write_bytes(data or text(order).encode())
        os.utime(saves / name, (at, at))
    w.write = write
    w.indexes = country_index.CountryIndexes(tmp_path / "game", lambda: w.mods, saves / "autosave.hoi4",
                                             lambda: w.started, log=w.said.append)
    return w


def test_1198_the_number_is_the_place_in_the_running_games_save(world):
    world.write()
    country_index.switch(FILES, True)
    assert world.indexes() == {"GER": 1, "RUS": 2, "FRA": 3, "D01": 4, "D02": 5}


def test_1198_the_orders_are_off_until_they_are_turned_on_and_one_list_is_one_switch(world):
    world.write()
    for _ in range(2):
        with pytest.raises(prodcmd.NotNow, match="not confirmed in a running game"):
            world.indexes()
    assert len(world.said) == 1 and "country_index on" in world.said[0]       # said once
    country_index.switch(FILES, True)
    assert world.indexes()["RUS"] == 2                                     # the same session sees it
    tags = world.root / "mod" / "common" / "country_tags" / "00_countries.txt"
    tags.write_text(tags.read_text(encoding="utf-8") + 'NEW = "countries/n.txt"\n', encoding="utf-8")
    with pytest.raises(prodcmd.NotNow, match="not confirmed"):              # an updated mod is off
        world.indexes()
    country_index.switch(FILES, False)
    assert not country_index.switched_on(FILES)


@pytest.mark.parametrize("order, why", [
    (["GER", "FRA", "RUS", "D01", "D02"], "country 2 is FRA in the running game and RUS in"),
    (FILES[:-1], "has 4 countries and the playset's files 5")])
def test_1198_a_game_with_another_list_gets_no_number(world, order, why):
    country_index.switch(FILES, True)
    world.write(order)
    with pytest.raises(prodcmd.NotNow, match=why):
        world.indexes()


def test_1198_only_a_save_of_the_running_game_counts(world):
    country_index.switch(FILES, True)
    with pytest.raises(prodcmd.NotNow, match="no save yet") as got:
        world.indexes()
    assert got.value.later
    world.write(at=999.0)                                 # written before this game started
    with pytest.raises(prodcmd.NotNow, match="no save yet"):
        world.indexes()
    world.write(at=2000.0, name="llmb_fresh.hoi4")        # the copy kept when a person plays
    assert world.indexes()["RUS"] == 2
    world.started = None                                  # not known: no save can be trusted
    with pytest.raises(prodcmd.NotNow, match="no save yet"):
        world.indexes()


def test_1198_a_save_that_cannot_be_read_waits(world):
    country_index.switch(FILES, True)
    world.write(data=b"HOI4bin\ncountries={\n\tGER={\n\t\tinstances_counter=0")
    with pytest.raises(prodcmd.NotNow, match="lists no countries") as got:
        world.indexes()
    assert got.value.later


def test_1198_the_newest_save_is_read_again_when_it_changes(world):
    country_index.switch(FILES, True)
    world.write()
    assert world.indexes()["RUS"] == 2
    world.write(["GER", "FRA", "RUS", "D01", "D02"], at=3000.0)
    with pytest.raises(prodcmd.NotNow, match="country 2 is FRA"):
        world.indexes()


def test_1198_a_playset_with_the_base_games_tags_is_as_before(world):
    world.mods = []
    assert world.indexes() == prodcmd.tag_indexes(world.root / "game") == {
        "GER": 1, "ENG": 2, "FRA": 3, "D01": 4, "D02": 5}                 # no save, no switch


def test_1198_the_session_routes_use_it(world, monkeypatch):
    from hoi4_harness import cli, playset_files

    monkeypatch.setattr(playset_files, "enabled_mod_dirs", lambda user: ([], world.mods))
    dll = world.root / "llmb_cmd.dll"
    dll.write_bytes(b"MZ")
    args = SimpleNamespace(command_route="production,events,diplomacy,focus", command_dll=str(dll),
                           pid_files=[], live_save=None, game_dir=str(world.root / "game"))
    delivery = SimpleNamespace(deliver=lambda order: None, command_routes={})
    routes = cli._command_routes(args, "GER", delivery, None, world.root, world.root, world.said.append)
    for kind in ("production", "events", "diplomacy", "focus"):
        with pytest.raises(prodcmd.NotNow, match="not confirmed in a running game"):
            routes[kind].indexes()


def test_1198_the_switch_from_the_command_line(world, monkeypatch, capsys):
    from hoi4_harness import playset_files

    monkeypatch.setattr(playset_files, "enabled_mod_dirs", lambda user: ([], world.mods))
    monkeypatch.setattr(os, "environ", dict(os.environ))
    where = ["--user-dir", str(world.root), "--game-dir", str(world.root / "game")]
    for what, state in (("status", "off"), ("on", "on"), ("status", "on"), ("off", "off")):
        assert country_index.main([what, *where]) == 0
        assert f"are {state}." in capsys.readouterr().out
        assert country_index.switched_on(FILES) == (state == "on")


# --- the live check ---------------------------------------------------------------------------

class Game:
    """A paused game whose engine numbers its countries ``shift`` places off the list."""

    def __init__(self, monkeypatch, shift=0, target_shift=0, paused=True, silent=False):
        self.shift, self.target_shift, self.is_paused, self.silent = shift, target_shift, paused, silent
        self.lines = [("GER", 50, 7), ("RUS", 51, 8), ("FRA", 52, 9)]
        self.sent, self.posted, self.said = [], [], []
        monkeypatch.setattr(probe, "requests",
                            lambda _t, tag: {(a, to, "") for a, by, to in self.sent if by == tag})

    def post(self, name, **v):
        self.posted.append(name)
        if name == prodcmd.ADD:
            n = v["country"] - 1 + self.shift
            if not 0 <= n < len(FILES):
                return SimpleNamespace(posted=False)
            self.lines.append((FILES[n], 60, v["design_id"]))
        elif name == "CRemoveProductionLineCommand":
            self.lines = [x for x in self.lines if x[1] != v["line_id"]]
        elif not self.silent:
            self.sent.append((v["action"], FILES[v["actor"] - 1],
                              FILES[v["target"] - 1 + self.target_shift]))
        return SimpleNamespace(posted=True)

    def run(self, files=FILES):
        return probe.probe(lambda: text(FILES, self.lines), self.post, lambda: self.is_paused, files,
                           "GER", "RUS", self.said.append)


def test_1198_the_live_check_passes_on_right_numbers_and_leaves_no_line(monkeypatch):
    game = Game(monkeypatch)
    assert game.run() == 0
    assert [x[1] for x in game.lines] == [50, 51, 52]
    assert game.sent == [("docking_rights", "GER", "RUS")]


@pytest.mark.parametrize("shift, words", [(1, "opened under RUS; RUS is number 2, +1 from GER"),
                                          (-1, "opened under no country")])
def test_1198_the_live_check_stops_at_the_first_wrong_country(monkeypatch, shift, words):
    game = Game(monkeypatch, shift=shift)
    assert game.run() == 1
    assert words in game.said[-1] and game.sent == []       # the order naming RUS was never posted
    assert len(game.lines) == 3                             # and the wrong line is gone


def test_1198_the_live_check_sees_a_request_to_the_wrong_country(monkeypatch):
    game = Game(monkeypatch, target_shift=1)
    assert game.run() == 1 and "went to FRA" in game.said[-1]


def test_1198_the_live_check_posts_nothing_when_it_cannot_judge(monkeypatch):
    game = Game(monkeypatch, paused=False)
    assert game.run() == 2 and game.posted == []
    game = Game(monkeypatch)
    assert game.run(["GER", "FRA", "RUS", "D01", "D02"]) == 1 and game.posted == []


def test_1198_no_trace_of_the_request_is_not_a_pass(monkeypatch):
    game = Game(monkeypatch, silent=True)
    assert game.run() == 3 and "INCONCLUSIVE" in game.said[-1]
