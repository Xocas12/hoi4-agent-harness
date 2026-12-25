"""#502: the production command route. A production_target becomes edits of the country's own
production lines, posted through the command DLL, with the mod's minimum set as well.

The game here is a fake that reads each recipe as the DLL would (by constructor and blob), keeps
lines, refuses what the engine refused in the rig, and writes a text save when asked to.
"""

import os
import struct
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import cmdchannel, decisions, prodcmd
from hoi4_harness import industry_save as save
from hoi4_harness.baked import Delivered

LAY = cmdchannel.load_layouts()
RVA = {int(LAY["commands"][n].get("ctor_rva") or LAY["commands"][n]["factory_rva"], 16): n
       for n in (*prodcmd.NEEDED, "CSetProductionLineCommand", "CChangeProductionLinePriorityCommand")}
HAI = 74
#: design id -> (equipment, creator)
DESIGNS = {222: ("infantry_equipment_0", "HAI"), 4862: ("infantry_equipment_1", "HAI"),
           5285: ("artillery_equipment_1", "HAI"), 3: ("infantry_equipment_2", "GER"),
           900: ("ship_hull_light_1", "HAI")}


class Index:
    """The playset's equipment files: family of an equipment, types of a family."""

    def equipment_archetype(self, ident):
        for family in ("infantry_equipment", "artillery_equipment", "ship_hull_light"):
            if ident == family or ident.startswith(family + "_"):
                return family
        return None

    def equipment_archetype_types(self, family):
        return ("screen_ship",) if family.startswith("ship_hull") else ("infantry",)


class Game:
    """A country's military lines, edited by the commands the route posts."""

    def __init__(self, folder: Path, lines=(), attached: bool = True):
        self.autosave = folder / "autosave.hoi4"
        self.lines = [dict(row) for row in lines]      # id, design, factories
        self.next_id, self.attached = 6100, attached
        #: how the game answers: "ack", None (no answer in time; the command is still taken),
        #: "no game yet" (the menu), "gone" (the game left)
        self.answer = "ack"
        self.cut_save = False
        self.posted: list[tuple] = []
        self.saves = 0
        self.refuse_designs: set[int] = set()
        self.wrong_country = False
        self.tick = 0.0
        self.date = "1944.12.12.20"
        self.stamp = 1_700_000_000

    # the DLL's side
    def post_wait(self, recipe, timeout=5.0, **_kw):
        if self.answer == "gone":
            raise cmdchannel.NotReady("the game left")
        if self.answer == "no game yet":
            return cmdchannel.Ack(1, refused="no game yet")
        ack = self._take(recipe)
        return ack if self.answer == "ack" else None

    def _take(self, recipe):
        name = RVA[recipe.ctor_rva]
        blob = recipe.blob
        ok = True
        if name == "CAutosave":
            self.saves += 1
            self.write()
            self.posted.append((name,))
            return cmdchannel.Ack(1, posted=True)
        if name == "CAddProductionLineCommand":
            country, = struct.unpack_from("<I", blob, recipe.args[0].offset)
            kind, design = struct.unpack_from("<8xII", blob, recipe.args[1].offset)
            ok = country == HAI and kind == 70 and design in DESIGNS and design not in self.refuse_designs
            if ok and not self.wrong_country:
                self.lines.append({"id": self.next_id, "design": design, "factories": 1})
                self.next_id += 1
            self.posted.append((name, country, design, ok))
        else:
            kind, ident = struct.unpack_from("<8xII", blob, recipe.args[0].offset)
            row = next((r for r in self.lines if r["id"] == ident), None) if kind == 56 else None
            delta = recipe.args[1]
            # the rig: +88 was taken on a country with a handful of factories; +200, -9 and a
            # line that is not there were refused
            ok = row is not None and row["factories"] + delta >= 1 and delta < 200
            if ok:
                row["factories"] += delta
            self.posted.append((name, ident, delta, ok))
        return cmdchannel.Ack(1, posted=ok, guard=not ok)

    def write(self):
        rows = "".join(
            f"\t\t\tmilitary_lines={{\n\t\t\t\tid={{\n\t\t\t\t\tid={r['id']}\n\t\t\t\t\ttype=56\n\t\t\t\t}}\n"
            f"\t\t\t\tequipment_variant_index={{\n\t\t\t\t\tid={r['design']}\n\t\t\t\t\ttype=70\n\t\t\t\t}}\n"
            f"\t\t\t\tpriority={i}\n\t\t\t\tactive_factories={r['factories']}\n"
            f"\t\t\t\trequested_factories={r['factories']}\n\t\t\t}}\n"
            for i, r in enumerate(self.lines))
        designs = "".join(f"\t{kind}={{\n\t\tid={{\n\t\t\tid={ident}\n\t\t\ttype=70\n\t\t}}\n"
                          f"\t\tcreator=\"{who}\"\n\t}}\n" for ident, (kind, who) in DESIGNS.items())
        text = (f'HOI4txt\ndate="{self.date}"\n'
                f"countries={{\n\tHAI={{\n\t\tproduction={{\n{rows}\t\t}}\n\t}}\n}}\n"
                f"equipments={{\n{designs}}}\n")
        if self.cut_save:                              # still being written: the first line and no more
            text = text[:text.index("\t\t\tmilitary_lines", text.index("military_lines") + 1)]
        self.autosave.write_text(text, encoding="utf-8")
        self.stamp += 10                   # a later write is a later file, whatever the disk's clock
        os.utime(self.autosave, (self.stamp, self.stamp))

    # the route's clock: every look moves it on, so a wait ends
    def clock(self):
        self.tick += 0.25
        return self.tick

    def total(self, family):
        return sum(r["factories"] for r in self.lines if DESIGNS[r["design"]][0].startswith(family))


def route(game, tmp_path, mod=None, layouts=None, indexes=None, **kw):
    said = []
    mod = mod or (lambda order: Delivered("live", True, text="minimum set"))
    r = prodcmd.ProductionRoute(
        "HAI", mod, lambda: game if game.attached else None, game.autosave, Index(),
        indexes or (lambda: {"GER": 1, "HAI": HAI}), layouts=layouts, log=said.append,
        clock=game.clock, sleep=lambda s: None, **kw)
    r.said = said
    return r


def order(equipment, factories=None):
    args = {"equipment": equipment, "clear": True} if factories is None else {
        "equipment": equipment, "factories": factories}
    return {"name": "production_target", "arguments": args}


THREE = ({"id": 6103, "design": 5285, "factories": 1}, {"id": 6094, "design": 222, "factories": 1},
         {"id": 6102, "design": 4862, "factories": 3})


def test_502_more_factories_go_on_the_familys_first_line(tmp_path):
    game = Game(tmp_path, THREE)
    got = route(game, tmp_path)(order("infantry_equipment", 6))
    assert game.total("infantry_equipment") == 6 and game.total("artillery") == 1
    assert ("CAddProductionLineFactoriesCommand", 6094, 2, True) in game.posted
    assert got.channel == "live" and got.ok and "minimum set" in got.text and "line 6094 +2" in got.text


def test_502_a_target_is_a_floor_nothing_is_taken_off_a_line(tmp_path):
    game = Game(tmp_path, THREE)
    got = route(game, tmp_path)(order("infantry_equipment", 2))       # the lines ask for 4
    assert [p[0] for p in game.posted] == ["CAutosave"] and game.total("infantry_equipment") == 4
    assert got.ok and "already ask for 2 or more" in got.text


def test_502_a_dropped_target_closes_nothing_and_costs_no_save(tmp_path):
    game = Game(tmp_path, THREE)
    got = route(game, tmp_path)(order("infantry_equipment"))
    assert game.posted == [] and [row["id"] for row in game.lines] == [6103, 6094, 6102]
    assert got.ok and "left as they are" in got.text


def test_502_a_family_with_no_line_gets_one_for_the_newest_own_design(tmp_path):
    game = Game(tmp_path, THREE[:1])
    got = route(game, tmp_path)(order("infantry_equipment", 4))
    adds = [p for p in game.posted if p[0] == "CAddProductionLineCommand"]
    # infantry_equipment_1 (4862), not _0 (222), and never GER's infantry_equipment_2
    assert adds == [("CAddProductionLineCommand", HAI, 4862, True)]
    assert game.total("infantry_equipment") == 4 and "opened line 6100" in got.text
    assert game.saves == 2                             # one to see the lines, one for the new id


def test_502_a_design_the_engine_refuses_is_followed_by_the_next_one(tmp_path):
    game = Game(tmp_path, THREE[:1])
    game.refuse_designs = {4862}
    got = route(game, tmp_path)(order("infantry_equipment", 2))
    assert [p[2:] for p in game.posted if p[0] == "CAddProductionLineCommand"] == [(4862, False), (222, True)]
    assert got.ok and game.total("infantry_equipment") == 2


def test_502_one_save_serves_a_whole_answer_and_the_lines_follow_what_was_posted(tmp_path):
    game = Game(tmp_path, THREE)
    r = route(game, tmp_path)
    r(order("infantry_equipment", 6))
    r(order("artillery_equipment", 2))
    r(order("infantry_equipment", 7))                  # from 6, as posted: +1, not the save's 4 and +3
    assert game.saves == 1 and game.posted[-1] == ("CAddProductionLineFactoriesCommand", 6094, 1, True)
    assert game.total("infantry_equipment") == 7 and game.total("artillery") == 2


def test_502_what_the_lines_already_ask_for_posts_nothing(tmp_path):
    game = Game(tmp_path, THREE)
    got = route(game, tmp_path)(order("infantry_equipment", 4))
    assert [p[0] for p in game.posted] == ["CAutosave"] and "already ask for 4 or more" in got.text


# --- negative controls ----------------------------------------------------------------------------

def test_502_the_engines_refusal_is_reported_as_the_guard_and_the_mod_minimum_stands(tmp_path):
    game = Game(tmp_path, THREE)
    asked = []
    r = route(game, tmp_path, mod=lambda o: asked.append(o) or Delivered("live", True, text="minimum set"))
    got = r(order("infantry_equipment", 204))          # +200: the engine refuses it
    assert asked and game.total("infantry_equipment") == 4          # the mod route ran; no line moved
    assert got.channel == "live" and not got.ok and got.guard and "refused +200" in got.text
    r(order("infantry_equipment", 7))                  # a refusal forgets the lines: the next looks again
    assert game.saves == 2 and game.total("infantry_equipment") == 7


def test_502_without_the_dll_in_the_game_the_mod_route_carries_it_alone(tmp_path):
    game = Game(tmp_path, THREE, attached=False)
    r = route(game, tmp_path)
    got = r(order("infantry_equipment", 6))
    assert game.posted == [] and got.channel == "live" and got.ok
    assert "not edited" in got.text and "not in the game" in got.text


@pytest.mark.parametrize("name", prodcmd.NEEDED)
def test_502_an_unconfirmed_layout_keeps_the_mod_route(tmp_path, name):
    import copy

    lay = copy.deepcopy(LAY)
    lay["commands"][name]["status"] = "static"
    game = Game(tmp_path, THREE)
    got = route(game, tmp_path, layouts=lay)(order("infantry_equipment", 6))
    assert game.posted == [] and got.ok and name in got.text


def test_502_an_order_the_mod_route_refuses_is_not_posted(tmp_path):
    game = Game(tmp_path, THREE)
    got = route(game, tmp_path, mod=lambda o: Delivered("plan", False, text="no such equipment"))(
        order("infantry_equipment", 6))
    assert game.posted == [] and got.text == "no such equipment"


def test_502_ship_lines_stay_with_the_mod_route(tmp_path):
    game = Game(tmp_path, THREE)
    got = route(game, tmp_path)(order("ship_hull_light", 2))
    assert game.posted == [] and got.ok and "ship" in got.text


def test_502_a_playset_with_its_own_country_tags_keeps_the_mod_route_for_a_new_line(tmp_path):
    game = Game(tmp_path, THREE[:1])

    def indexes():
        raise prodcmd.NotNow("the playset's bigmod changes the country tags")

    got = route(game, tmp_path, indexes=indexes)(order("infantry_equipment", 2))
    assert not [p for p in game.posted if p[0] == "CAddProductionLineCommand"]
    assert got.ok and "country tags" in got.text


def test_502_a_line_that_is_not_in_the_countrys_save_is_said_not_assumed(tmp_path):
    game = Game(tmp_path, THREE[:1])
    game.wrong_country = True                          # the command was taken; the line went elsewhere
    got = route(game, tmp_path)(order("infantry_equipment", 3))
    assert "not in HAI's save" in got.text
    assert not [p for p in game.posted if p[0] == "CAddProductionLineFactoriesCommand"]


def test_502_no_save_written_means_no_edit(tmp_path):
    game = Game(tmp_path, THREE)
    game.write = lambda: None
    got = route(game, tmp_path, save_wait_s=3.0)(order("infantry_equipment", 6))
    assert [p[0] for p in game.posted] == ["CAutosave"] and "did not write the save" in got.text


# --- the parts ------------------------------------------------------------------------------------

def test_502_steps():
    line = prodcmd.Line
    a, b = line(1, 56, 10, "x_1", 3, 0), line(2, 56, 11, "x_2", 2, 1)
    assert prodcmd.steps([a, b], 8) == [("factories", 1, 3)]
    for floor_met in (5, 4, 1, 0):
        assert prodcmd.steps([a, b], floor_met) == []
    assert prodcmd.steps([], 4) == [("add", 4)] and prodcmd.steps([], 0) == []


def test_502_a_family_the_country_has_no_design_for_is_said(tmp_path):
    game = Game(tmp_path, THREE)
    r = route(game, tmp_path)
    r.index.equipment_archetype = lambda ident: (
        "support_equipment" if ident.startswith("support_equipment") else Index().equipment_archetype(ident))
    got = r(order("support_equipment", 1))
    assert got.ok and "no design of its own for support_equipment" in got.text and r.pending == {}
    assert not [p for p in game.posted if p[0] == "CAddProductionLineCommand"]


def test_502_lines_are_read_from_the_save_in_list_order(tmp_path):
    game = Game(tmp_path, THREE)
    game.write()
    got = prodcmd.lines(save.read(game.autosave.read_text(encoding="utf-8"), "HAI"))
    assert [(r.id, r.type, r.design, r.kind, r.factories) for r in got] == [
        (6103, 56, 5285, "artillery_equipment_1", 1), (6094, 56, 222, "infantry_equipment_0", 1),
        (6102, 56, 4862, "infantry_equipment_1", 3)]


def test_502_the_tag_index_is_the_place_in_the_installs_country_tags(tmp_path):
    folder = tmp_path / "game" / "common" / "country_tags"
    folder.mkdir(parents=True)
    (folder / "00_countries.txt").write_text(
        '#comment\nGER = "countries/Germany.txt"\nENG\t= "countries/United Kingdom.txt"\n', encoding="utf-8")
    (folder / "zz_dynamic_countries.txt").write_text('dynamic_tags = yes\nD01 = "countries/D01.txt"\n',
                                                     encoding="utf-8")
    assert prodcmd.tag_indexes(tmp_path / "game") == {"GER": 1, "ENG": 2, "D01": 3}
    mod = tmp_path / "mod" / "common" / "country_tags"
    mod.mkdir(parents=True)
    assert prodcmd.tag_indexes(tmp_path / "game", [tmp_path / "mod"])     # an empty folder changes nothing
    (mod / "01_more.txt").write_text('XXX = "countries/X.txt"\n', encoding="utf-8")
    with pytest.raises(prodcmd.NotNow, match="country tags"):
        prodcmd.tag_indexes(tmp_path / "game", [tmp_path / "mod"])


def test_502_the_recipes_are_the_bytes_the_rig_took():
    r = cmdchannel.recipe_for("CAddProductionLineCommand", country=74, design_type=70, design_id=222)
    assert r.blob.hex() == "4a00000000000000000000000000000046000000de000000"
    assert r.args == (cmdchannel.Blob(0), cmdchannel.Blob(8), 0, 0) and r.ctor_rva == 0x11d37d0
    r = cmdchannel.recipe_for("CAddProductionLineFactoriesCommand", line_type=56, line_id=6102, delta=2)
    assert r.blob == struct.pack("<8xII", 56, 6102) and r.args == (cmdchannel.Blob(0), 2)
    r = cmdchannel.recipe_for("CSetProductionLineCommand", line_type=56, line_id=6094, design_type=70,
                              design_id=4862)
    assert r.blob == struct.pack("<8xII", 56, 6094) + struct.pack("<8xII", 70, 4862)
    assert r.args == (cmdchannel.Blob(0), cmdchannel.Blob(16))
    for name in ("CAddProductionLineCommand", "CAddProductionLineFactoriesCommand",
                 "CSetProductionLineCommand", "CChangeProductionLinePriorityCommand"):
        assert cmdchannel.confirmed(name) and "38748" in LAY["commands"][name]["evidence"], name


# --- the wiring -----------------------------------------------------------------------------------

def _args(tmp_path, **kw):
    base = dict(command_route=None, command_dll=None, pid_files=[], live_save=None,
                game_dir=str(tmp_path / "game"))
    return SimpleNamespace(**{**base, **kw})


def test_502_the_desk_gets_the_command_route_only_when_asked_and_only_with_a_dll(tmp_path, monkeypatch):
    from hoi4_harness import cli

    monkeypatch.delenv(cmdchannel.ENV, raising=False)
    monkeypatch.setattr(cli, "_playset_mods", lambda user: [])
    delivery = SimpleNamespace(deliver=lambda order: Delivered("live", True))
    said = []
    dll = tmp_path / "llmb_cmd.dll"
    dll.write_bytes(b"MZ")

    def routes(**kw):
        return cli._command_routes(_args(tmp_path, **kw), "GER", delivery, Index(), tmp_path, tmp_path,
                                   said.append)

    # not asked: every kind on the mod route, DLL or not
    assert set(routes(command_dll=str(dll)).values()) == {delivery.deliver}
    # asked without a DLL: the mod route, and a line saying why
    assert set(routes(command_route="production").values()) == {delivery.deliver}
    assert any("no command DLL" in line for line in said)
    # asked with one: production alone goes through the command route
    got = routes(command_route="production,prototypes", command_dll=str(dll))
    assert isinstance(got["production"], prodcmd.ProductionRoute)
    assert all(got[k] is delivery.deliver for k in decisions.KINDS if k != "production")
    assert got["production"].autosave == tmp_path / "save games" / "autosave.hoi4"
    assert any("prototypes has no command route" in line for line in said)



# --- an answer given before the game could take commands ------------------------------------------

def test_502_a_target_asked_at_the_menu_is_carried_when_the_game_takes_commands(tmp_path):
    game = Game(tmp_path, THREE, attached=False)       # the desk asks at start: the game is at the menu
    r = route(game, tmp_path)
    got = r(order("infantry_equipment", 6))
    assert r.pending == {"infantry_equipment": 6} and "next month's review" in got.text
    assert r.retry() == [] and r.pending                                # still at the menu: kept
    game.attached = True
    assert r.retry() == ["infantry_equipment -> 6: line 6094 +2 factories"]
    assert game.total("infantry_equipment") == 6 and r.pending == {} and r.retry() == []


def test_502_a_later_answer_replaces_the_waiting_one_and_a_lasting_cause_is_not_kept(tmp_path):
    game = Game(tmp_path, THREE, attached=False)
    r = route(game, tmp_path)
    r(order("infantry_equipment", 6))
    game.attached = True
    game.tick += 60                                    # past the wait the first failure set
    r(order("infantry_equipment", 5))                  # carried now: nothing left waiting for it
    assert r.pending == {} and game.total("infantry_equipment") == 5
    game.attached = False
    r(order("infantry_equipment", 9))
    r(order("infantry_equipment"))                     # dropped while it waited: nothing is carried later
    game.attached = True
    assert r.pending == {} and r.retry() == [] and game.total("infantry_equipment") == 5
    r(order("ship_hull_light", 2))                     # never the command route's: not kept
    assert r.pending == {}


def test_502_the_desk_carries_waiting_targets_each_month(tmp_path):
    game = Game(tmp_path, THREE, attached=False)
    r = route(game, tmp_path)
    settings = decisions.parse("all=game_ai")
    desk = decisions.Desk("HAI", settings, ask=lambda prompt: None, deliver=r.mod, run_dir=tmp_path,
                          routes=decisions.routes_for(r.mod, r, ["production"]))
    r(order("artillery_equipment", 3))
    game.attached = True
    desk.month()
    assert game.total("artillery") == 3 and r.pending == {}
    rows = (tmp_path / "decisions.jsonl").read_text(encoding="utf-8")
    assert "carried late" in rows and "line 6103 +2 factories" in rows


# --- what the review found (#536) -----------------------------------------------------------------

def test_502_a_save_that_is_not_whole_opens_no_line(tmp_path):
    """Cut after its first line, the save shows no infantry line although the game has two: the
    route must not open a third."""
    game = Game(tmp_path, THREE)
    game.cut_save = True
    r = route(game, tmp_path)
    got = r(order("infantry_equipment", 6))
    assert not [p for p in game.posted if p[0] != "CAutosave"] and "not whole" in got.text
    assert r.pending == {"infantry_equipment": 6}      # a cause that passes: kept
    game.cut_save = False
    assert r.retry() == ["infantry_equipment -> 6: line 6094 +2 factories"]


def test_502_an_older_save_than_the_last_one_read_is_not_taken(tmp_path):
    game = Game(tmp_path, THREE)
    r = route(game, tmp_path)
    r(order("infantry_equipment", 5))
    game.date = "1944.12.01.00"                        # another writer's save from before
    assert r.retry() == [] and r._read_at is None
    r.pending["artillery_equipment"] = 2
    assert r.retry() == [] and "artillery_equipment" in r.pending
    assert game.total("artillery") == 1


@pytest.mark.parametrize("channel, edits", [("live", True), ("queued", False), ("plan", False)])
def test_502_the_lines_are_edited_only_behind_a_minimum_that_is_in_the_game(tmp_path, channel, edits):
    game = Game(tmp_path, THREE)
    mod = Delivered(channel, True, text="minimum", item="q7")
    r = route(game, tmp_path, mod=lambda o: mod)
    got = r(order("infantry_equipment", 6))
    assert (game.total("infantry_equipment") == 6) is edits
    assert got.channel == channel and got.item == "q7"             # the mod's result is not painted over
    assert r.pending == ({"infantry_equipment": 6} if channel == "queued" else {})
    if channel == "plan":
        assert got is mod and game.posted == []


def test_502_a_wait_is_paid_once_for_an_answer_not_once_per_order(tmp_path):
    game = Game(tmp_path, THREE)
    game.write = lambda: None                          # the save never comes
    r = route(game, tmp_path, save_wait_s=5.0)
    for family, n in (("infantry_equipment", 6), ("artillery_equipment", 3), ("infantry_equipment", 8)):
        assert "not edited" in r(order(family, n)).text
    assert game.saves == 1 and r.pending == {"infantry_equipment": 8, "artillery_equipment": 3}


def test_502_a_command_whose_answer_was_lost_is_not_posted_twice(tmp_path):
    game = Game(tmp_path, THREE)
    r = route(game, tmp_path)
    r(order("artillery_equipment", 1))                 # reads the lines
    game.answer = None                                 # the game takes commands; the answers are lost
    got = r(order("infantry_equipment", 7))
    assert game.total("infantry_equipment") == 7 and "no answer" in got.text and r.pending
    game.answer = "ack"
    assert r.retry() == ["infantry_equipment -> 7: the lines already ask for 7 or more"]
    assert game.total("infantry_equipment") == 7       # read again: not +3 a second time


def test_502_one_target_that_can_never_be_carried_does_not_hold_the_others_back(tmp_path):
    game = Game(tmp_path, THREE)
    r = route(game, tmp_path)
    r.pending = {"ship_hull_light": 2, "infantry_equipment": 6, "artillery_equipment": 3}
    r._unsure = False
    r.indexes = lambda: {}                             # no new line can be opened for the hull
    done = r.retry()
    assert [d.split(" ->")[0] for d in done] == ["infantry_equipment", "artillery_equipment"]
    assert r.pending == {} and game.total("infantry_equipment") == 6 and game.total("artillery") == 3


@pytest.mark.parametrize("answer", ["gone", "no game yet"])
def test_502_a_game_that_left_or_is_at_the_menu_keeps_the_target(tmp_path, answer):
    game = Game(tmp_path, THREE)
    game.answer = answer
    r = route(game, tmp_path)
    got = r(order("infantry_equipment", 6))
    assert r.pending == {"infantry_equipment": 6} and "next month's review" in got.text
    assert r.retry() == [] and r.pending == {"infantry_equipment": 6}
    game.answer = "ack"
    assert r.retry() and game.total("infantry_equipment") == 6


def test_502_a_dropped_target_stops_waiting_even_when_the_mod_refuses_the_drop(tmp_path):
    game = Game(tmp_path, THREE, attached=False)
    said = [Delivered("live", True, text="minimum")]
    r = route(game, tmp_path, mod=lambda o: said[-1])
    r(order("infantry_equipment", 9))
    said.append(Delivered("live", False, text="refused"))
    r(order("infantry_equipment"))
    assert r.pending == {}


def test_502_a_line_the_save_does_not_explain_means_no_new_line(tmp_path):
    game = Game(tmp_path, ({"id": 6103, "design": 77777, "factories": 2},))      # a design not in the save
    got = route(game, tmp_path)(order("infantry_equipment", 3))
    assert not [p for p in game.posted if p[0] == "CAddProductionLineCommand"]
    assert "could not be read" in got.text


def test_502_the_desk_survives_a_retry_that_fails(tmp_path):
    class Broken:
        def __call__(self, order):
            return Delivered("live", True)

        def retry(self):
            raise RuntimeError("boom")

    said = []
    desk = decisions.Desk("HAI", decisions.parse("all=game_ai"), ask=lambda prompt: None,
                          deliver=lambda o: Delivered("live", True), run_dir=tmp_path, log=said.append,
                          routes={"production": Broken()})
    desk.month()
    assert any("retry: RuntimeError: boom" in line for line in said)
