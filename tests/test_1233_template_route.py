"""#1233: ``set_template``: a division template made, copied, changed or renamed in the running game,
refused where the designer screen would refuse, at the full price a person pays. The game is a fake
that takes each command as the DLL and the game would (half the price, as from an AI-run country)."""

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import cli, cmdchannel, control_profile, live_routes, mb_ops, templatecmd
from hoi4_harness import template_designer as T

LAY = cmdchannel.load_layouts()
SAVE_FACTORY = int(LAY["commands"]["CAutosave"]["factory_rva"], 16)
UNIT = templatecmd.UNIT


def sub(ident, group, **kw):
    return T.SubUnit(ident, group, 2, 20, 60, 1000, 90, {}, None, True, {}, 0, **kw)


#: ``mod_guard`` stands for any mod's own battalion: nothing here knows the names
SUBS = [sub("infantry", "infantry"), sub("artillery_brigade", "combat_support"),
        sub("mod_guard", "infantry"), sub("medium_armor", "armor"), sub("late_armor", "armor"),
        sub("engineer", "support", regimental=False), sub("recon", "support", regimental=False),
        sub("signal", "support", regimental=False), sub("dlc_company", "support", dlcs=("No Such DLC",)),
        sub("hq_company", "support", hq_only=True),
        sub("at_battery", "support", divisional=False),
        sub("inf_guns", "support", divisional=False, regiment_groups=("infantry", "mobile"))]


def index(**defines):
    d = {"MAX_DIVISION_BRIGADE_WIDTH": 5, "MAX_DIVISION_BRIGADE_HEIGHT": 5, "MAX_DIVISION_SUPPORT_HEIGHT": 3,
         "MAX_REGIMENTAL_SUPPORT_WIDTH": 5, "MAX_REGIMENTAL_SUPPORT_HEIGHT": 1,
         "REGIMENTAL_SUPPORT_SLOT_COST_MULTIPLIER": 0.5, "BASE_DIVISION_BRIGADE_GROUP_COST": 20,
         "BASE_DIVISION_BRIGADE_CHANGE_COST": 5, "BASE_DIVISION_SUPPORT_SLOT_COST": 10,
         "DIVISION_TEMPLATE_XP_COST_FACTOR": 0.5, **defines}
    return SimpleNamespace(
        _llmb_units=T.UnitData({s.id: s for s in SUBS}, {}, d, [3]), playset=SimpleNamespace(dlcs={"One"}),
        designers=lambda: SimpleNamespace(chassis={}),
        subunit_unlock=lambda u: (u not in ("late_armor",), ["late_tech"] if u == "late_armor" else []))


INF = {("regiments", x, y): "infantry" for x in range(2) for y in range(3)}
START = {2: {"name": "Infanterie", "cells": {**INF, ("support", 0, 0): "engineer",
                                             ("regimental_support", 0, 0): "at_battery"}},
         3: {"name": "Garde", "cells": {("regiments", 0, 0): "infantry"}, "extra": "\t\tis_locked=yes\n"},
         4: {"name": "Miliz", "cells": {("regiments", 0, 0): "infantry"}, "extra": "\t\tdivision_cap=5\n"},
         5: {"name": "Stab", "cells": {("regiments", 0, 0): "infantry", ("support", 0, 0): "hq_company"}}}


def _unit(block, *more):
    return f"\t\t\t{block}={{\n" + "".join(f"\t\t\t\t{m}\n" for m in more) + "\t\t\t}\n"


USES = "division_template_id={{ id={} type=52 }}"
USED = ("\t\tunits={\n" + _unit("division", "id={ id=9 type=51 }", USES.format(2)) * 2
        + _unit("division", USES.format(3)) + "\t\t}\n\t\tdeployment={\n"
        + _unit("military_deployment_conveyor", USES.format(2)) + "\t\t}\n")


class Game:
    """The DLL and the game: the save when asked, the template changed, ``factor`` of the price
    taken; and the mod's side of the charge, with its variable in the save."""

    def __init__(self, folder, xp=100.0, factor=0.5, price=10.0):
        self.autosave = folder / "autosave.hoi4"
        self.templates = {k: {**v, "cells": dict(v["cells"])} for k, v in START.items()}
        self.xp, self.factor, self.price, self.paid = xp, factor, price, 0
        self.posted, self.done, self.charges, self.seq = [], {}, [], 0
        self.live, self.answers, self.runs, self.noise = True, True, True, 0.0
        self.tick, self.stamp = 0.0, 1_700_000_000

    # the DLL
    def post_wait(self, recipe, timeout=5.0, **_kw):
        if getattr(recipe, "wire", 0) != 5:
            assert recipe.ctor_rva == SAVE_FACTORY
            self.autosave.write_text(self.text(), encoding="utf-8")
            self.stamp += 10
            os.utime(self.autosave, (self.stamp, self.stamp))
            return cmdchannel.Ack(1, posted=True)
        self.seq += 1
        self.posted.append(recipe)
        full = round(self.price * UNIT)
        if self.xp < self.price:
            return cmdchannel.Ack(self.seq, refused="not enough army experience")
        asked = round(full * self.factor)
        if self.runs:
            self.run(recipe, full, asked)
        if not self.answers:
            return cmdchannel.Pending(self.seq)
        return cmdchannel.Ack(self.seq, posted=True, full=full, asked=asked)

    def run(self, r, full, asked):
        ident = r.base[1] if r.edit else max(self.templates) + 1
        self.templates[ident] = {"name": r.now_name, "cells": {tuple(c[:3]): c[4] for c in r.cells if c[4]}}
        self.xp -= asked / UNIT
        self.done[self.seq] = cmdchannel.Applied(self.seq, True, asked - round(self.noise * UNIT), full,
                                                 asked, (52, ident))

    def late(self, seq):
        return None

    def applied(self, seq):
        return self.done.pop(seq, None)

    # the mod
    def charge(self, order, centi):
        if not self.live:
            return "the live channel is not attached"
        if order == 0:
            return "paid"
        self.charges.append((order, centi))
        if order > self.paid:
            if self.xp < centi / 100:
                return "short"
            self.xp -= centi / 100
            self.paid = order
        return "paid"

    def text(self):
        rows = []
        for ident, t in self.templates.items():
            grids = "".join(
                f"\t\t{g}={{\n" + "".join(f"\t\t\t{k}={{ x={x} y={y} }}\n"
                                          for (gg, x, y), k in t["cells"].items() if gg == g) + "\t\t}\n"
                for g in cmdchannel.GRIDS)
            rows.append(f'\tdivision_template={{\n\t\tid={{ id={ident} type=52 }}\n\t\tname="{t["name"]}"\n'
                        f'{t.get("extra", "")}\t\tcountry="GER"\n{grids}\t}}\n')
        var = f"\t\tvariables={{\n\t\t\tllmb_tpl_paid={self.paid}\n\t\t}}\n" if self.paid else ""
        return ('HOI4txt\nplayer="POL"\ndate="1939.7.2.1"\ncountries={\n\tGER={\n\t\ttechnology={\n'
                f"\t\t\ttechnologies={{\n\t\t\t}}\n\t\t}}\n{var}{USED}\t}}\n}}\n"
                f'division_templates={{\n{"".join(rows)}}}\nchecksum="abc"')

    def clock(self):
        self.tick += 0.25
        return self.tick


def route(game, run, **kw):
    kw.setdefault("unproven", True)
    return templatecmd.TemplateRoute("GER", lambda: game, game.autosave, lambda: {"GER": 5},
                                     kw.pop("index", None) or index(), game.charge, run, clock=game.clock,
                                     sleep=lambda s: None, **kw)


def give(r, **args):
    return r({"name": "set_template", "arguments": args})


@pytest.fixture
def game(tmp_path):
    return Game(tmp_path)


# --- what it makes ------------------------------------------------------------------------------


def test_1233_a_template_is_made_from_nothing_copied_and_renamed(game, tmp_path):
    r = route(game, tmp_path)
    got = give(r, action="create", name="Panzer", add_battalions=[{"type": "medium_armor", "count": 6}],
               add_support=["recon"])
    assert got.ok and "6 medium_armor" in got.text and "10 army experience" in got.text
    made = game.templates[6]["cells"]
    assert [made["regiments", 0, y] for y in range(5)] == ["medium_armor"] * 5
    assert made["regiments", 1, 0] == "medium_armor" and made["support", 0, 0] == "recon"
    assert give(r, action="copy", template="Infanterie", name="Infanterie 2").ok
    assert game.templates[7]["cells"] == START[2]["cells"] and game.templates[2]["name"] == "Infanterie"
    assert give(r, action="edit", template="Infanterie 2", name="Reserve").ok
    assert game.templates[7]["name"] == "Reserve" and game.posted[-1].edit


def test_1233_battalions_and_companies_are_added_and_removed(game, tmp_path):
    r = route(game, tmp_path)
    got = give(r, action="edit", template="Infanterie",
               add_battalions=[{"type": "mod_guard", "count": 2}, {"type": "artillery_brigade"}],
               add_support=["recon"], add_regimental=[{"type": "inf_guns"}])
    assert got.ok, got.text
    cells = game.templates[2]["cells"]
    assert [cells["regiments", 0, y] for y in (3, 4)] == ["mod_guard"] * 2       # the first column with room
    assert cells["regiments", 2, 0] == "artillery_brigade"                       # another group: a new column
    assert cells["support", 0, 1] == "recon" and cells["regimental_support", 1, 0] == "inf_guns"
    got = give(r, action="edit", template="Infanterie", remove_support=["engineer"],
               remove_battalions=[{"type": "infantry", "count": 1, "column": 1},
                                  {"type": "artillery_brigade"}],
               remove_regimental=[{"type": "inf_guns"}])
    assert got.ok, got.text
    cells = game.templates[2]["cells"]
    assert [cells.get(("regiments", 0, y)) for y in range(5)] == ["infantry", "infantry", "mod_guard",
                                                                 "mod_guard", None]
    assert cells["support", 0, 0] == "recon" and ("regiments", 2, 0) not in cells
    assert ("regimental_support", 1, 0) not in cells


# --- what the designer would refuse ---------------------------------------------------------------

@pytest.mark.parametrize("args,why", [
    (dict(action="edit", template="Garde", add_battalions=["infantry"]), "Garde is locked"),
    (dict(action="copy", template="Garde", name="Mine"), "Garde is locked"),
    (dict(action="edit", template="Miliz", add_battalions=["infantry"]), "limited to 5 divisions"),
    (dict(action="edit", template="Stab", add_battalions=["infantry"]), "Army HQ template"),
    (dict(action="edit", template="Infanterie", add_battalions=[{"type": "infantry", "count": 20}]),
     "5 columns of 5"),
    (dict(action="edit", template="Infanterie", add_battalions=[{"type": "medium_armor", "column": 1}]),
     "one kind of battalion group"),
    (dict(action="edit", template="Infanterie", add_battalions=["late_armor"]),
     "late_armor is not researched"),
    (dict(action="edit", template="Infanterie", add_support=["dlc_company"]), "needs No Such DLC"),
    (dict(action="edit", template="Infanterie", add_support=["hq_company"]), "only in an Army HQ"),
    (dict(action="edit", template="Infanterie", add_support=["at_battery"]), "only in the regimental"),
    (dict(action="edit", template="Infanterie", add_regimental=["recon"]), "not a regimental"),
    (dict(action="edit", template="Infanterie", add_support=["engineer"]), "takes one engineer"),
    (dict(action="edit", template="Infanterie", add_support=["recon", "signal", "nothing"]), "not a support"),
    (dict(action="edit", template="Infanterie", add_battalions=["medium_armor"],
          add_regimental=[{"type": "at_battery", "column": 3}]), "needs 3 battalions and has 1"),
    (dict(action="edit", template="Infanterie", add_battalions=[{"type": "medium_armor", "count": 3}],
          add_regimental=[{"type": "inf_guns", "column": 3}]), "goes only with infantry, mobile"),
    (dict(action="edit", template="Infanterie", remove_battalions=[{"type": "infantry", "column": 1}]),
     "still has its regimental at_battery"),
    (dict(action="edit", template="Infanterie", remove_battalions=["mod_guard"]), "no mod_guard left"),
    (dict(action="edit", template="Infanterie"), "nothing in the order changes"),
    (dict(action="edit", template="Infantrie", add_support=["recon"]), "nearest: Infanterie"),
    (dict(action="create", name="Leer"), "needs a battalion"),
    (dict(action="create", name="Garde", add_battalions=["infantry"]), "already have a template named"),
    (dict(action="create", name='x" }', add_battalions=["infantry"]), "a template's name is"),
    (dict(action="create", add_battalions=["infantry"]), "needs name"),
    (dict(action="create", name="New", add_battalions=["unicorns"]), "not a battalion of this playset"),
])
def test_1233_what_the_designer_refuses_is_refused_and_nothing_is_posted_or_paid(game, tmp_path, args, why):
    got = give(route(game, tmp_path), **args)
    assert not got.ok and why in got.text and "nothing was paid" in got.text, got.text
    assert game.posted == [] and game.charges == [] and game.xp == 100


def test_1233_the_support_column_and_the_grid_are_the_playsets(game, tmp_path):
    r = route(game, tmp_path, index=index(MAX_DIVISION_BRIGADE_HEIGHT=3, MAX_DIVISION_SUPPORT_HEIGHT=1,
                                          MAX_REGIMENTAL_SUPPORT_HEIGHT=0))
    assert "at most 1 support" in give(r, action="edit", template="Infanterie", add_support=["recon"]).text
    assert "5 columns of 3" in give(r, action="edit", template="Infanterie",
                                    add_battalions=[{"type": "infantry", "column": 1}]).text
    assert "no regimental support row" in give(r, action="edit", template="Infanterie",
                                               add_regimental=[{"type": "at_battery", "column": 2}]).text


# --- the price --------------------------------------------------------------------------------------

ADD = dict(action="edit", template="Infanterie", add_support=["recon"])


@pytest.mark.parametrize("factor,left", [(0.5, 500), (0.25, 750), (1.0, 0), (0.0, 1000)])
def test_1233_the_llm_pays_the_full_price_whatever_the_game_took(game, tmp_path, factor, left):
    game.factor = factor
    assert give(route(game, tmp_path), **ADD).ok
    assert game.charges == [(1, left)] and game.xp == pytest.approx(90)


def test_1233_experience_earned_in_the_same_moment_is_not_charged(game, tmp_path):
    game.noise = 0.3
    assert give(route(game, tmp_path), **ADD).ok
    assert game.charges == [(1, 500)]


def test_1233_a_reading_that_is_no_price_falls_back_to_the_define_and_says_so(game, tmp_path):
    game.noise, said = 40.0, []
    assert give(route(game, tmp_path, log=said.append), **ADD).ok
    assert game.charges == [(1, 500)] and any("by the define in force" in s for s in said)
    assert templatecmd.taken(1000 * UNIT, 500 * UNIT, 1000 * UNIT) == (1000 * UNIT, "read")


def test_1233_a_refused_order_costs_nothing(game, tmp_path):
    game.xp = 9.0
    got = give(route(game, tmp_path), **ADD)
    assert not got.ok and "not enough army experience" in got.text
    assert (game.xp, game.charges) == (9.0, [])


def test_1233_nothing_is_posted_when_the_rest_could_not_be_collected(game, tmp_path):
    game.live = False
    got = give(route(game, tmp_path), **ADD)
    assert not got.ok and "full price could not be collected" in got.text and game.posted == []


def test_1233_a_debt_survives_a_restart_is_paid_once_and_blocks_the_next_order(game, tmp_path):
    r = route(game, tmp_path)
    game_charge, r.charge = r.charge, lambda order, centi: "paid" if order == 0 else "lost"
    got = give(r, **ADD)
    assert got.ok and "still to be paid" in got.text and game.charges == []
    assert "one template change at a time" in give(r, **ADD).text and len(game.posted) == 1
    again = route(game, tmp_path)                       # a new responder, the same run folder
    assert again.tick() == "" and game.charges == [(1, 500)] and game.xp == pytest.approx(90)
    again.tick()
    assert game.charges == [(1, 500)]
    assert game_charge(1, 500) == "paid" and game.xp == pytest.approx(90)       # sent twice, taken once


def test_1233_a_command_nothing_was_heard_of_is_settled_from_the_save(game, tmp_path):
    game.answers = False
    r = route(game, tmp_path)
    got = give(r, **ADD)
    game.done.clear()
    assert got.pending or got.ok
    rec = json.loads((tmp_path / "GER_template_orders.json").read_text())["orders"][0]
    rec.update(state="sent", pid=0)                     # the responder stopped before it heard
    (tmp_path / "GER_template_orders.json").write_text(json.dumps({"next": 2, "orders": [rec]}))
    game.paid, game.xp, game.charges = 0, 95.0, []
    route(game, tmp_path).tick()
    assert game.charges == [(1, 500)] and game.xp == pytest.approx(90)          # the define's price: 10


def test_1233_a_command_that_never_ran_is_not_charged(game, tmp_path):
    game.runs = game.answers = False
    r = route(game, tmp_path)
    assert give(r, **ADD).pending
    game.tick += templatecmd.QUIET_S
    r.tick()
    assert r.orders[0]["state"] == "void" and game.charges == [] and game.xp == 100


def test_1233_an_earlier_save_says_again_what_is_owed(game, tmp_path):
    r = route(game, tmp_path)
    assert give(r, **ADD).ok and give(r, action="edit", template="Infanterie", name="Neu").ok
    assert game.paid == 2
    # loaded: a save from between the game's charge for the second order and ours
    game.paid, game.xp = 1, 85.0
    r.new_timeline()
    r.tick()
    assert [o["state"] for o in r.orders] == ["paid", "paid"]
    assert game.charges[-1] == (2, 500) and game.xp == pytest.approx(80)
    # loaded: a save from before both
    game.paid, game.xp, game.templates = 0, 100, {k: dict(v) for k, v in START.items()}
    game.tick += 100
    r.new_timeline()
    r.tick()
    assert [o["state"] for o in r.orders] == ["void", "void"] and game.xp == 100
    # and the next order has a number of its own, past the save's
    game.paid = 7
    assert give(r, **ADD).ok and game.charges[-1][0] == 8


def test_1233_too_little_left_waits_and_never_goes_below_zero(game, tmp_path):
    r = route(game, tmp_path)
    take = game.run

    def run(recipe, full, asked):
        take(recipe, full, asked)
        game.xp = 2.0                                   # the game's AI spent it meanwhile
    game.run = run
    got = give(r, **ADD)
    assert got.ok and "too little" in got.text and game.xp == 2.0
    game.xp = 6.0
    r.tick()
    assert game.xp == pytest.approx(1.0) and r._open() is None


def test_1233_the_charge_is_one_op_that_answers_for_itself():
    op = next(o for o in templatecmd.LIVE_OPS if o.name == "template_charge")
    assert "templatecmd.template_charge" in mb_ops.ANSWERS_ITSELF and op.raw
    body = op.effect_body("GER", {"order": 0, "centi": 0})
    assert body.count("{") == body.count("}")
    assert "llmb_mb_a0 > llmb_tpl_paid" in body and "army_experience < llmb_tpl_due" in body


# --- the save after, and the gate ----------------------------------------------------------------------


def test_1233_a_newer_save_says_whether_the_template_is_still_as_ordered(game, tmp_path, monkeypatch):
    from hoi4_harness import designs
    said = []
    r = route(game, tmp_path, log=said.append)
    assert give(r, **ADD).ok
    monkeypatch.setattr(designs, "own_save", lambda tag, ctx=None: SimpleNamespace(text=now[0], tag=tag))
    now = [game.text()]
    assert r.kept() == ["Infanterie: as ordered, used by 2 divisions and 1 training lines"]
    assert "0 of 1 charges were not read" in said[-1]
    del game.templates[2]["cells"]["support", 0, 1]
    now[0] = game.text()
    assert r.kept()[0].startswith("Infanterie: not as ordered: 6 infantry")


def test_1233_it_is_off_unless_asked_for(game, tmp_path):
    r = route(game, tmp_path, unproven=False)
    assert not r.usable() and not give(r, **ADD).ok and game.posted == []
    assert "set_template" in live_routes.HIDDEN
    default = control_profile.resolve(environ={})
    assert not any(w == "templates-unproven" for w in default.route_words())
    assert "not confirmed" in default.route_gap("templates", True)
    asked = control_profile.resolve(command_route="templates-unproven", environ={})
    assert asked.route_words() == ["templates-unproven"] and asked.route_gap("templates", True) == ""


def test_1233_the_command_route_word_puts_the_order_on_the_route(tmp_path, monkeypatch):
    said = []
    link = SimpleNamespace(channel=lambda: None)
    monkeypatch.setattr(cli, "_command_link", lambda *a, **k: link)
    monkeypatch.setattr(templatecmd, "ROUTES", {})
    monkeypatch.setattr(live_routes, "_COMMAND", set())
    for words, on in (("templates", False), ("templates-unproven", True)):
        delivery = SimpleNamespace(deliver=lambda o: None, deliver_mod=lambda o: None, command_routes={})
        args = SimpleNamespace(command_route=words, game_dir=str(tmp_path), _profile=None)
        cli._command_routes(args, "GER", delivery, index(), tmp_path, tmp_path, said.append)
        assert (templatecmd.ORDER in delivery.command_routes) is on, said
        assert ("GER" in templatecmd.ROUTES) is on


def test_1233_the_rig_probe_leaves_a_debt_the_next_process_pays_once(game, tmp_path, monkeypatch, capsys):
    """scripts/templateprobe.py: a new process a call; --leave holds the charge back, settle pays it."""
    import importlib.util

    from hoi4_harness import identifiers, prodcmd
    from hoi4_harness import responder as R
    spec = importlib.util.spec_from_file_location(
        "templateprobe", Path(__file__).resolve().parents[1] / "scripts" / "templateprobe.py")
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)
    saves = tmp_path / "save games"
    saves.mkdir()
    game.autosave = saves / "autosave.hoi4"
    monkeypatch.setattr(cmdchannel, "connect", lambda *a, **k: game)
    monkeypatch.setattr(prodcmd, "tag_indexes", lambda *a: {"GER": 5})
    monkeypatch.setattr(identifiers.IdentifierIndex, "build", lambda *a, **k: index())
    monkeypatch.setattr(identifiers.Playset, "from_paths", lambda *a, **k: None)
    monkeypatch.setattr(R, "LiveLink", lambda *a, **k: SimpleNamespace(
        start=lambda: SimpleNamespace(session=None, stop=lambda: None)))
    monkeypatch.setattr(templatecmd, "charger", lambda delivery, tag: game.charge)
    base = ["--pid", "1", "--pids", "x", "--dll", "x", "--user-dir", str(tmp_path), "--mod-dir", "x",
            "--run", str(tmp_path / "run"), "--tag", "GER"]
    assert probe.main([*base, "--leave", "owed", "order", json.dumps(ADD)]) == 0
    assert game.xp == 95 and game.charges == []
    assert probe.main([*base, "settle"]) == 0 and probe.main([*base, "settle"]) == 0
    assert game.xp == 90 and len(game.charges) == 1
    capsys.readouterr()
    assert probe.main([*base, "show"]) == 0
    got = json.loads(capsys.readouterr().out)
    assert got["last_paid"] == 1 and got["templates"][0]["divisions"] == 2
