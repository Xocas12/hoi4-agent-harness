"""#725: focus and doctrines by command. A focus pick is posted as ``CSetNationalFocusCommand``
(the focus window's command), a doctrine as ``CUnlockGrandDoctrineCommand`` or
``CUnlockSubDoctrineCommand`` (the officer corps screen's). Their constructors take game objects,
which the DLL finds by name the way each command's Read slot does. The layouts are read from the
executable and ``static``: nothing here is posted into a game. The game is a fake that takes each
recipe as the DLL would, and the DLL's by-name builder is compiled against a stand-in engine."""

import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import cmdchannel, deskcmd
from hoi4_harness import control_profile as CP
from hoi4_harness.baked import Delivered, Delivery

ROOT = Path(__file__).resolve().parents[1]
LAY = cmdchannel.load_layouts()
SAVE_FACTORY = int(LAY["commands"]["CAutosave"]["factory_rva"], 16)
CTORS = {int(LAY["commands"][n]["ctor_rva"], 16): n
         for n in (deskcmd.FOCUS, deskcmd.GRAND, deskcmd.SUB)}
GER = 1
INDEXES = {"GER": GER, "POL": 4}


# --- a save, and the game that writes it ------------------------------------------------------

def _focus_block(completed=(), current=None):
    body = "".join(f'\t\t\tcompleted="{f}"\n' for f in completed)
    if current:
        body += f'\t\t\tprogress=2\n\t\t\tcurrent="{current}"\n'
    return f"\t\tfocus={{\n{body}\t\t}}\n"


def _doctrine_record(folders, reductions=()):
    out = "\t\t{\n\t\t\tfolder={\n"
    for folder, (grand, subs) in folders.items():
        out += "\t\t\t\t{\n"
        if grand:
            out += f'\t\t\t\t\tgrand_doctrine="{grand}"\n'
        out += f'\t\t\t\t\tfolder="{folder}"\n'
        if subs is not None:
            out += "\t\t\t\t\ttracks={\n"
            for sub in subs:
                inner = f'\t\t\t\t\t\t\tsub_doctrine="{sub}"\n' if sub else ""
                out += f"\t\t\t\t\t\t{{\n{inner}\t\t\t\t\t\t\trewards=0\n\t\t\t\t\t\t}}\n"
            out += "\t\t\t\t\t}\n"
        out += "\t\t\t\t}\n"
    out += "\t\t\t}\n"
    if reductions:
        out += "\t\t\tcost_reduction={\n"
        for uses, factor, folder in reductions:
            out += (f'\t\t\t\t{{\n\t\t\t\t\tuses={uses}\n\t\t\t\t\tname="x"\n'
                    f'\t\t\t\t\tcost_factor={factor}\n\t\t\t\t\tfolder="{folder}"\n\t\t\t\t}}\n')
        out += "\t\t\t}\n"
    return out + '\t\t\tcountry="GER"\n\t\t}\n'


def _save(completed=(), current=None, tree="german_focus", folders=None, xp=(100, 0, 0),
          reductions=()):
    folders = {"land": ("grand_battleplan", (None, None, None)), "naval": (None, None)} \
        if folders is None else folders
    tree_line = f'\t\tfocus_tree="{tree}"\n' if tree else ""
    army, navy, air = xp
    return ('HOI4txt\nplayer="POL"\ndate="1939.1.1.1"\n'
            "doctrine={\n\tcountries={\n" + _doctrine_record(folders, reductions) + "\t}\n}\n"
            "countries={\n\tGER={\n" + tree_line + _focus_block(completed, current)
            + f"\t\texperience_status={{\n\t\t\tarmy_experience={army}\n"
              f"\t\t\tnavy_experience={navy}\n\t\t\tair_experience={air}\n\t\t}}\n"
            "\t}\n}\n" 'checksum="abc"')


class Game:
    """The DLL's side: takes a recipe as the DLL would, writes the save when asked."""

    def __init__(self, folder: Path, **save):
        self.autosave = folder / "autosave.hoi4"
        self.save = save
        self.posted: list[tuple] = []
        self.tick, self.stamp = 0.0, 1_700_000_000
        self.guard = False                      # the engine's own check refuses
        self.answer = "ack"
        self.attached = True

    def post_wait(self, recipe, timeout=5.0, **_kw):
        if self.answer == "gone":
            raise cmdchannel.NotReady("the game left")
        if recipe.ctor_rva == SAVE_FACTORY:
            self.autosave.write_text(_save(**self.save), encoding="utf-8")
            self.stamp += 10
            os.utime(self.autosave, (self.stamp, self.stamp))
            return cmdchannel.Ack(1, posted=True)
        if self.answer is None:
            return None
        assert recipe.wire == 4 and recipe.flags & cmdchannel.FLAG_NAMED
        names = recipe.blob.rstrip(b"\0").split(b"\0")
        self.posted.append((CTORS[recipe.ctor_rva], recipe.args[0], recipe.args[2],
                            *(n.decode() for n in names)))
        if self.answer == "refused":
            return cmdchannel.Ack(1, refused="the first name finds nothing in the game")
        return cmdchannel.Ack(1, posted=not self.guard, guard=self.guard, check="wrapper")

    def clock(self):
        self.tick += 0.25
        return self.tick


def _focus(fid, prereq=(), exclusive=()):
    return SimpleNamespace(id=fid, prerequisites=[list(g) for g in prereq], exclusive=list(exclusive))


#: A playset index with one tree: rhineland needs nothing, anschluss needs rhineland, and two
#: exclusive branches.
INDEX = SimpleNamespace(
    trees=[SimpleNamespace(id="german_focus", focuses={
        "GER_rhineland": _focus("GER_rhineland"),
        "GER_anschluss": _focus("GER_anschluss", [["GER_rhineland"]]),
        "GER_west": _focus("GER_west", exclusive=["GER_east"]),
        "GER_east": _focus("GER_east", exclusive=["GER_west"])}),
           SimpleNamespace(id="generic_focus", focuses={"army_effort": _focus("army_effort")})],
    shared_focuses={})

#: baked_effects.doctrines' shape: grand_battleplan opens three tracks; a subdoctrine of the
#: infantry track, one of the support track with an xor, a naval grand doctrine.
KNOWN = {
    "grand_battleplan": {"kind": "grand", "cost": 100.0, "xp": "army", "folder": "land",
                         "tracks": ["infantry", "armor", "support"], "xor": []},
    "mobile_warfare": {"kind": "grand", "cost": 100.0, "xp": "army", "folder": "land",
                       "tracks": ["infantry", "armor", "support"], "xor": []},
    "trench_warfare": {"kind": "sub", "cost": 50.0, "xp": "army", "folder": "",
                       "tracks": ["infantry"], "xor": []},
    "assault_breaching": {"kind": "sub", "cost": 50.0, "xp": "army", "folder": "",
                          "tracks": ["support"], "xor": ["trench_warfare"]},
    "fleet_in_being": {"kind": "grand", "cost": 100.0, "xp": "navy", "folder": "naval",
                       "tracks": ["capital"], "xor": []},
    "convoy_escorts": {"kind": "sub", "cost": 50.0, "xp": "navy", "folder": "",
                       "tracks": ["capital"], "xor": []},
}


def _mod(log):
    def mod(order, rule=None):
        log.append(order)
        return Delivered("live", True, text="steered")
    return mod


def focus_route(game, unproven=True, index=INDEX, **kw):
    said, sent = [], []
    r = deskcmd.FocusRoute("GER", _mod(sent), lambda: game if game.attached else None,
                           game.autosave, lambda: dict(INDEXES), index=index, unproven=unproven,
                           log=said.append, clock=game.clock, sleep=lambda s: None, **kw)
    r.said, r.sent = said, sent
    return r


def doctrine_route(game, unproven=True, **kw):
    said, sent = [], []
    r = deskcmd.DoctrineRoute("GER", _mod(sent), lambda: game if game.attached else None,
                              game.autosave, lambda: dict(INDEXES), lambda: KNOWN,
                              unproven=unproven, log=said.append, clock=game.clock,
                              sleep=lambda s: None, **kw)
    r.said, r.sent = said, sent
    return r


def pick(fid):
    return {"name": "pick_focus", "arguments": {"focus": fid}}


def doctrine(ident):
    return {"name": "set_doctrine", "arguments": {"doctrine": ident}}


# --- the layouts and their recipes ------------------------------------------------------------

def test_725_the_three_layouts_are_static_named_with_their_evidence():
    want = {deskcmd.FOCUS: ("0x11d7320", 56, 0, "0x2a1f3b8"),
            deskcmd.GRAND: ("0x1b18290", 56, 0, "0x2ab7ee0"),
            deskcmd.SUB: ("0x1b182d0", 64, 1, "0x2ab7fa8")}
    for name, (ctor, size, shape, vtable) in want.items():
        cmd = LAY["commands"][name]
        assert cmd["status"] == "static" and cmd["mode"] == "named", name
        assert (cmd["ctor_rva"], cmd["size"], cmd["shape"]) == (ctor, size, shape), name
        assert "not posted (#725)" in cmd["evidence"] and vtable in cmd["evidence"], name
        assert "Validity" in cmd["evidence"] and "Execute" in cmd["evidence"], name
    focus = LAY["commands"][deskcmd.FOCUS]["objects"]
    assert focus == [{"name": "focus", "find": "finder", "getter_rva": "0x247a90",
                      "find_rva": "0x2eb610"}]
    assert [o["table_rva"] for o in LAY["commands"][deskcmd.SUB]["objects"]] == \
        ["0x33edc70", "0x33edc60"]
    assert LAY["commands"][deskcmd.GRAND]["objects"][0]["table_rva"] == "0x33edc68"


EXE = Path(os.environ.get("HOI4_EXE", "C:/Program Files (x86)/Steam/steamapps/common/"
                                      "Hearts of Iron IV/hoi4.exe"))


def test_725_the_layout_check_accepts_the_leaf_constructors_and_only_those():
    """The three constructors have no unwind entry, so the command map lists only the factories
    as builders; the layout check takes a leaf that loads the class's own vtable. Negative
    control: the function after the focus constructor, and the grand constructor given for the
    subdoctrine class, are refused."""
    if not EXE.is_file():
        pytest.skip("no hoi4.exe here")
    from hoi4_harness import cmdmap
    data = EXE.read_bytes()
    if cmdmap.read_image(data).timestamp != LAY["image"]["pe_timestamp"]:
        pytest.skip("another hoi4.exe build")
    assert cmdmap.check_layouts(data, LAY) == []
    bad = {"image": LAY["image"], "commands": {n: dict(LAY["commands"][n])
                                                for n in (deskcmd.FOCUS, deskcmd.SUB)}}
    bad["commands"][deskcmd.FOCUS]["ctor_rva"] = "0x11d7360"
    bad["commands"][deskcmd.SUB]["ctor_rva"] = "0x1b18290"
    got = cmdmap.check_layouts(data, bad)
    assert len(got) == 2 and all("does not build the class" in g for g in got), got


def test_725_recipe_for_builds_the_three_and_refuses_them_unless_static_is_allowed():
    with pytest.raises(ValueError, match="static, not confirmed"):
        cmdchannel.recipe_for(deskcmd.FOCUS, country=1, focus="GER_rhineland")
    r = cmdchannel.recipe_for(deskcmd.FOCUS, allow_static=True, country=5, focus="GER_rhineland")
    assert (r.wire, r.flags, r.ctor_rva, r.size) == (4, cmdchannel.FLAG_NAMED, 0x11d7320, 0x38)
    assert r.args == (5, 0, 0, 1, 0x247a90, 0x2eb610, 0, 0, 0)
    assert r.blob == b"GER_rhineland\0"
    g = cmdchannel.recipe_for(deskcmd.GRAND, allow_static=True, country=5, doctrine="mobile_warfare")
    assert g.args == (5, 0, 0, 2, 0x246f60, 0x33edc68, 0, 0, 0)
    s = cmdchannel.recipe_for(deskcmd.SUB, allow_static=True, country=5, doctrine="trench_warfare",
                              folder="land", track=2)
    assert s.args == (5, 1, 2, 2, 0x246f60, 0x33edc70, 2, 0x246f60, 0x33edc60)
    assert s.blob == b"trench_warfare\0land\0" and len(s.pack(7)) == cmdchannel.RECIPE3_BYTES


@pytest.mark.parametrize("values, why", [
    ({"focus": "GER rhineland"}, "not a game id"),
    ({"focus": ""}, "not a game id"),
    ({"focus": "x" * 101}, "not a game id"),
    ({"focus": "GER_rhineland", "country": 0}, "out of range"),
])
def test_725_recipe_for_refuses_a_name_that_is_no_game_id(values, why):
    values = {"country": 5, **values}
    with pytest.raises(ValueError, match=why):
        cmdchannel.recipe_for(deskcmd.FOCUS, allow_static=True, **values)


def test_725_a_subdoctrine_recipe_needs_its_folder_and_track():
    with pytest.raises(ValueError, match="needs track"):
        cmdchannel.recipe_for(deskcmd.SUB, allow_static=True, country=5, doctrine="a", folder="land")
    with pytest.raises(ValueError, match="folder '' is not a game id"):
        cmdchannel.recipe_for(deskcmd.SUB, allow_static=True, country=5, doctrine="a", track=0)
    with pytest.raises(ValueError, match="track 300 is out of range"):
        cmdchannel.recipe_for(deskcmd.SUB, allow_static=True, country=5, doctrine="a",
                              folder="land", track=300)


# --- the control profile ----------------------------------------------------------------------

def test_725_focus_and_doctrines_take_the_command_level_and_unproven():
    p = CP.parse("standard,focus=command,doctrines=command")
    assert (p.level("focus"), p.level("doctrines")) == ("command", "command")
    assert sorted(p.route_words()) == ["doctrines", "focus"]
    u = CP.parse("standard,focus=command,doctrines=command,unproven=focus,unproven=doctrines")
    assert sorted(u.route_words()) == ["doctrines-unproven", "focus-unproven"]
    assert CP.parse(u.text()).unproven == u.unproven
    # the old flag's words, both ways
    r = CP.resolve(command_route="focus-unproven,doctrines", environ={})
    assert (r.level("focus"), r.level("doctrines"), sorted(r.unproven)) == \
        ("command", "command", ["focus"])
    assert sorted(r.route_words()) == ["doctrines", "focus-unproven"]
    # command is as decide for the desk and the plan copies
    assert r.decide()["focus"] == "llm" and r.plan_copies()
    assert "set_doctrine" in r.offered_kinds()
    with pytest.raises(CP.ControlError, match="unproven= takes"):
        CP.parse("unproven=research")


def test_725_the_cli_wires_the_focus_route_and_the_doctrine_route(tmp_path, monkeypatch):
    from hoi4_harness import cli

    said = []
    delivery = Delivery("GER", None, enabled=False, queue=False)
    link = SimpleNamespace(channel=lambda: None, dll=Path("x.dll"))
    monkeypatch.setattr(cli, "_command_link", lambda args, run_dir, user, say: link)
    args = SimpleNamespace(command_route="focus-unproven,doctrines", game_dir=str(tmp_path))
    got = cli._command_routes(args, "GER", delivery, None, tmp_path, tmp_path, said.append)
    assert isinstance(got["focus"], deskcmd.FocusRoute) and got["focus"].unproven is True
    route = delivery.command_routes["set_doctrine"]
    assert isinstance(route, deskcmd.DoctrineRoute) and route.unproven is False
    assert route.mod == delivery.deliver_mod                 # its fallback is the mod's route
    assert got["events"] is not route and "doctrines" not in got
    assert any("doctrines-unproven" in line for line in said)


def test_725_delivery_sends_set_doctrine_to_its_command_route_and_the_rest_to_the_mod():
    delivery = Delivery("GER", None, enabled=False, queue=False)
    seen = []
    delivery.command_routes["set_doctrine"] = lambda order, rule: seen.append((order, rule)) or \
        Delivered("live", True, text="by command")
    got = delivery.deliver(doctrine("mobile_warfare"), "r1")
    assert got.text == "by command" and seen == [(doctrine("mobile_warfare"), "r1")]
    other = delivery.deliver({"name": "change_law", "arguments": {}})
    assert other.channel == "plan" and len(seen) == 1


# --- the save readers -------------------------------------------------------------------------

def test_725_focus_and_doctrine_state_read_from_a_text_save():
    text = _save(completed=("GER_rhineland",), current="GER_anschluss",
                 folders={"land": ("grand_battleplan", ("trench_warfare", None, None))},
                 xp=(32.79998, 5, 0), reductions=((1, -0.25, "land"), (0, -0.5, "land")))
    f = deskcmd.focus_state(text, "GER")
    assert f == deskcmd.FocusState(("GER_rhineland",), "GER_anschluss", "german_focus")
    d = deskcmd.doctrine_state(text, "GER")
    assert d.folders == {"land": ("grand_battleplan", ("trench_warfare", None, None))}
    assert d.xp == {"army": pytest.approx(32.79998), "navy": 5.0, "air": 0.0}
    assert d.reductions == (("land", -0.25),)          # a reduction with no uses left is spent
    assert deskcmd.doctrine_cost(100, "land", d) == 75 and deskcmd.doctrine_cost(100, "naval", d) == 100
    assert deskcmd.focus_state(text, "POL") is None and deskcmd.doctrine_state(text, "POL") is None


REAL_SAVE = Path("C:/dev/hoi4-rehearse/user/save games/R10_S1_1939.hoi4")


@pytest.mark.skipif(not REAL_SAVE.is_file(), reason="the rehearsal's 1939 save is on the rig only")
def test_725_the_readers_take_a_real_1939_save():
    text = REAL_SAVE.read_text(encoding="utf-8", errors="replace")
    f = deskcmd.focus_state(text, "GER")
    assert f.tree == "german_focus" and f.current == "GER_establish_production_targets"
    assert "GER_fuhrerprinzip" in f.completed
    d = deskcmd.doctrine_state(text, "GER")
    assert d.folders["land"][0] == "new_mobile_warfare"
    assert d.folders["land"][1][0] == "mobile_infantry" and d.xp["army"] > 0


# --- the focus route --------------------------------------------------------------------------

def test_725_a_pick_with_the_slot_free_is_posted_after_the_pick_gate(tmp_path):
    game = Game(tmp_path, completed=())
    r = focus_route(game)
    got = r(pick("GER_rhineland"))
    assert r.sent == [pick("GER_rhineland")]                  # the mod's pick gate first
    assert game.posted == [(deskcmd.FOCUS, GER, 0, "GER_rhineland")]
    assert got.ok and "started by the focus window's command" in got.text and r.standing is None


@pytest.mark.parametrize("save, fid, why", [
    ({"completed": ("GER_rhineland",)}, "GER_rhineland", "completed already"),
    ({"completed": ()}, "GER_anschluss", "needs one of GER_rhineland completed first"),
    ({"completed": ()}, "army_effort", "not in the focus tree german_focus"),
    ({"completed": (), "tree": "generic_focus"}, "GER_rhineland", "not in the focus tree generic_focus"),
    ({"completed": ("GER_east",)}, "GER_west", "closed by GER_east"),
])
def test_725_the_focus_route_refuses_what_the_window_would_not_offer(tmp_path, save, fid, why):
    game = Game(tmp_path, **save)
    r = focus_route(game)
    got = r(pick(fid))
    assert game.posted == [] and r.sent == [pick(fid)]
    assert not got.ok and why in got.text and r.standing is None


def test_725_a_pick_while_a_focus_runs_is_held_and_posted_when_the_slot_frees(tmp_path):
    game = Game(tmp_path, completed=("GER_rhineland",), current="GER_west")
    r = focus_route(game)
    got = r(pick("GER_anschluss"))
    # Execute would drop the running focus and its progress: nothing is posted while it runs
    assert game.posted == [] and got.ok and r.standing == "GER_anschluss"
    assert any("GER_west is running" in line for line in r.said)
    assert r.retry() == [] and game.posted == []
    game.save = {"completed": ("GER_rhineland", "GER_west")}
    assert r.retry() == ["GER_anschluss started by the focus window's command"]
    assert game.posted == [(deskcmd.FOCUS, GER, 0, "GER_anschluss")] and r.standing is None


def test_725_a_pick_that_is_running_already_is_not_posted_again(tmp_path):
    game = Game(tmp_path, current="GER_rhineland")
    r = focus_route(game)
    got = r(pick("GER_rhineland"))
    assert game.posted == [] and got.ok and "GER_rhineland is running" in got.text
    with pytest.raises(deskcmd.Refused, match="running already"):
        deskcmd.check_focus("GER_rhineland", deskcmd.FocusState((), "GER_rhineland", None), None)


def test_725_the_engines_own_refusal_of_a_focus_is_a_guard(tmp_path):
    game = Game(tmp_path, completed=())
    game.guard = True
    r = focus_route(game)
    got = r(pick("GER_rhineland"))
    assert game.posted and not got.ok and got.guard and "game's own check refused" in got.text


def test_725_a_static_focus_layout_posts_nothing_without_unproven(tmp_path):
    game = Game(tmp_path, completed=())
    r = focus_route(game, unproven=False)
    got = r(pick("GER_rhineland"))
    assert game.posted == [] and got.ok and got.text == "steered"
    assert any("not confirmed" in line for line in r.said)


# --- the doctrine route -----------------------------------------------------------------------

def test_725_a_grand_doctrine_is_posted_alone_without_the_mods_order(tmp_path):
    game = Game(tmp_path, folders={"land": (None, None)}, xp=(150, 0, 0))
    r = doctrine_route(game)
    got = r(doctrine("mobile_warfare"))
    assert game.posted == [(deskcmd.GRAND, GER, 0, "mobile_warfare")]
    assert r.sent == [] and got.ok and "officer corps screen" in got.text


def test_725_a_subdoctrine_goes_in_the_first_empty_track_of_its_grand_doctrine(tmp_path):
    game = Game(tmp_path, folders={"land": ("grand_battleplan", ("trench_warfare", None, None))})
    r = doctrine_route(game)
    got = r(doctrine("assault_breaching"))
    assert not got.ok and "cannot be taken with trench_warfare" in got.text and game.posted == []
    game.save = {"folders": {"land": ("grand_battleplan", (None, None, None)),
                             "naval": ("fleet_in_being", (None,))}, "xp": (100, 60, 0)}
    got = r(doctrine("assault_breaching"))
    assert game.posted == [(deskcmd.SUB, GER, 2, "assault_breaching", "land")] and got.ok
    got = r(doctrine("convoy_escorts"))
    assert game.posted[-1] == (deskcmd.SUB, GER, 0, "convoy_escorts", "naval") and r.sent == []


@pytest.mark.parametrize("save, ident, why", [
    ({"xp": (40, 0, 0)}, "trench_warfare", "costs 50 army experience and 40 is held"),
    ({"xp": (99, 0, 0), "folders": {"land": (None, None)}}, "mobile_warfare", "costs 100 army"),
    ({"folders": {"land": (None, None)}}, "trench_warfare", "needs a grand doctrine that opens"),
    ({"folders": {"land": ("grand_battleplan", ("trench_warfare", None, None))}}, "trench_warfare",
     "held already"),
    ({}, "grand_battleplan", "held already"),
    ({}, "no_such_doctrine", "not a doctrine of this playset"),
])
def test_725_the_doctrine_route_refuses_without_xp_or_prerequisite_and_posts_nothing(
        tmp_path, save, ident, why):
    game = Game(tmp_path, **save)
    r = doctrine_route(game)
    got = r(doctrine(ident))
    assert game.posted == [] and r.sent == [] and not got.ok and why in got.text


def test_725_a_cost_reduction_lowers_the_experience_asked(tmp_path):
    game = Game(tmp_path, xp=(40, 0, 0), reductions=((1, -0.25, "land"),))
    got = doctrine_route(game)(doctrine("trench_warfare"))
    assert got.ok and game.posted[0][3] == "trench_warfare"      # 50 less a quarter: 38


def test_725_the_engines_own_refusal_of_a_doctrine_is_a_guard_and_not_retried_by_the_mod(tmp_path):
    game = Game(tmp_path)
    game.guard = True
    r = doctrine_route(game)
    got = r(doctrine("trench_warfare"))
    assert len(game.posted) == 1 and got.guard and not got.ok and r.sent == []


def test_725_the_mods_order_carries_the_doctrine_only_when_nothing_was_sent(tmp_path):
    game = Game(tmp_path)
    r = doctrine_route(game, unproven=False)                  # the layout is static
    assert r(doctrine("trench_warfare")).text == "steered" and game.posted == []
    assert r.sent == [doctrine("trench_warfare")]
    game.attached = False                                       # no DLL in the game
    r = doctrine_route(game)
    assert r(doctrine("trench_warfare")).text == "steered" and len(r.sent) == 1
    game.attached, game.answer = True, "refused"                # the DLL built nothing
    r = doctrine_route(game)
    assert r(doctrine("trench_warfare")).text == "steered" and len(r.sent) == 1
    game.answer = None                                          # sent and not answered: not twice
    r = doctrine_route(game)
    got = r(doctrine("trench_warfare"))
    assert got.pending and not got.ok and r.sent == []
    assert r({"name": "change_law", "arguments": {}}).text == "steered"   # not its order


# --- the DLL's by-name builder, compiled -------------------------------------------------------

def _cc() -> str | None:
    for cand in (os.environ.get("LLMB_CC"), "clang"):
        if cand and shutil.which(cand):
            return shutil.which(cand)
    return None


@pytest.mark.skipif(sys.platform != "win32", reason="the DLL is a Windows build")
def test_725_the_dll_builds_the_three_commands_by_name_and_refuses_a_name_it_cannot_find(tmp_path):
    """post_command, build_named and find_named compiled against a stand-in engine, fed the bytes
    ``recipe_for`` packs from the layouts: each command is built by its constructor with the
    objects the names find (a symbol behind a collision included). Negatives, in the same
    program: an unknown focus, symbol or folder, a symbol from the wrong map, a database global
    in .text or past the image, no database, one name for a subdoctrine, the wrong count, no
    country, two builders, not v4, not the main thread; each refused by name with nothing
    allocated or built. Skipped without the toolchain (LLMB_CC or clang)."""
    from test_502_event_diplomacy_commands import _SIGNATURES

    cc = _cc()
    if cc is None:
        pytest.skip("no C compiler (set LLMB_CC to the llvm-mingw clang)")
    (tmp_path / "signatures.h").write_text(_SIGNATURES, encoding="utf-8")
    (tmp_path / "focus.bin").write_bytes(cmdchannel.recipe_for(
        deskcmd.FOCUS, allow_static=True, country=5, focus="GER_rhineland").pack(1))
    (tmp_path / "grand.bin").write_bytes(cmdchannel.recipe_for(
        deskcmd.GRAND, allow_static=True, country=5, doctrine="new_mobile_warfare").pack(1))
    (tmp_path / "sub.bin").write_bytes(cmdchannel.recipe_for(
        deskcmd.SUB, allow_static=True, country=5, doctrine="mobile_infantry", folder="land",
        track=2).pack(1))
    exe = tmp_path / "t.exe"
    made = subprocess.run(
        [cc, "--target=x86_64-w64-windows-gnu", "-O1", "-w", "-I", str(tmp_path),
         str(ROOT / "tests" / "data" / "llmb_cmd_named.c"), "-o", str(exe),
         "-I", str(ROOT / "mod" / "command_dll"), "-static-libgcc", "-lkernel32", "-luser32",
         "-ld3d11", "-ldxgi"], capture_output=True, text=True)
    assert made.returncode == 0, made.stderr
    run = subprocess.run([str(exe), str(tmp_path), str(tmp_path / "acks.log")], capture_output=True,
                         text=True, timeout=60)
    assert run.returncode == 0 and run.stdout.strip() == "ok 8", run.stdout + run.stderr
    lines = (tmp_path / "acks.log").read_text().splitlines()
    acks = {a.seq: a for a in (cmdchannel.parse_ack(line) for line in lines) if a is not None}
    assert all((acks[n].posted, acks[n].check) == (True, "wrapper") for n in (1, 2, 3))
    first, second = "the first name finds nothing in the game", "the second name finds nothing in the game"
    assert [acks[n].refused for n in range(4, 17)] == [
        first, first, second, second, first, first, first,
        "a subdoctrine recipe carries two names", "a named recipe has nine arguments",
        "bad named recipe", "one of event, action or named, and not a factory",
        acks[15].refused, "not on the game's main thread"]
    assert "malformed recipe" in acks[15].refused
    assert (acks[17].posted, acks[17].guard) == (False, True)
