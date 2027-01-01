"""#1089: a technology put in a research slot by the research screen's own command. The layout is read
from the executable and ``static``: nothing here is posted into a game. The game is a fake that takes
each recipe as the DLL would; the DLL's builder is compiled against a stand-in engine."""

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import cli, cmdchannel, control_profile, live_routes, researchcmd, tech_view, tools
from hoi4_harness import savescan as S
from hoi4_harness.baked import Delivery
from llmb_cc import require_cc

ROOT = Path(__file__).resolve().parents[1]
LAY = cmdchannel.load_layouts()
SAVE_FACTORY = int(LAY["commands"]["CAutosave"]["factory_rva"], 16)


def spec(year=1936, cost=1.0, prereq=(), xor=(), cats=()):
    return {"year": year, "cost": cost, "folder": "f", "folders": ["f"], "leads_to": [],
            "xor": list(xor), "categories": list(cats), "prerequisites": list(prereq)}


TECHS = {"radio": spec(), "guns": spec(1936, 2.0, cats=["weapons"]),
         "tanks": spec(1940, 1.0, ["guns"], cats=["armor"]), "planes": spec(1938, 1.0),
         "ships": spec(1939, 1.0), "alps": spec(1936, 1.0, xor=["engineers"]), "engineers": spec(),
         "late": spec(1942, 1.0, ["tanks"])}
#: slot 1 busy, 2 empty with saved points, 3 busy, 4 empty
SLOTS = (("planes", 1.5), 12, ("ships", 1.25), 0)


def save_text(slots=SLOTS, date="1939.7.2.1"):
    done = "".join(f"\t\t\t\t{t}={{\n\t\t\t\t\tlevel=1\n\t\t\t\t\tresearch_points=110\n\t\t\t\t}}\n"
                   for t in ("radio", "guns", "engineers"))
    under = "".join(f"\t\t\t\t{s[0]}={{\n\t\t\t\t\tresearch_points=55\n\t\t\t\t}}\n"
                    for s in slots if isinstance(s, tuple))
    rows = "".join(f"\t\t\t\t{s[0]}={{\n\t\t\t\t\tpoints_factor={s[1]}\n\t\t\t\t}}\n"
                   if isinstance(s, tuple) else
                   "\t\t\t\tempty={\n" + (f"\t\t\t\t\tpoints={s}\n" if s else "") + "\t\t\t\t}\n"
                   for s in slots)
    return (f'HOI4txt\nplayer="POL"\ndate="{date}"\ncountries={{\n\tGER={{\n\t\ttechnology={{\n'
            f"\t\t\ttechnologies={{\n{done}{under}\t\t\t}}\n\t\t\tslots={{\n{rows}\t\t\t}}\n"
            '\t\t\tlimited_use_bonus={\n\t\t\t\tbonus=0.5\n\t\t\t\tuses=1\n\t\t\t\tid=2\n'
            '\t\t\t\tname="GER_panzer"\n\t\t\t\tcategory=armor\n\t\t\t}\n'
            '\t\t}\n\t}\n}\nchecksum="abc"')


class Game:
    """The DLL's side: writes the save when asked, takes the command."""

    def __init__(self, folder: Path, **save):
        self.autosave, self.save = folder / "autosave.hoi4", save
        self.posted, self.answer = [], cmdchannel.Ack(1, posted=True)
        self.tick, self.stamp = 0.0, 1_700_000_000

    def post_wait(self, recipe, timeout=5.0, **_kw):
        if recipe.ctor_rva == SAVE_FACTORY:
            self.autosave.write_text(save_text(**self.save), encoding="utf-8")
            self.stamp += 10
            os.utime(self.autosave, (self.stamp, self.stamp))
            return cmdchannel.Ack(1, posted=True)
        self.posted.append((recipe.blob.rstrip(b"\0").decode(), recipe.args[0], recipe.args[2],
                            recipe.args[6]))
        return self.answer

    def clock(self):
        self.tick += 0.25
        return self.tick


def route(game, unproven=True):
    return researchcmd.ResearchRoute("GER", lambda: game, game.autosave, lambda: {"GER": 5},
                                     lambda: TECHS, unproven=unproven, clock=game.clock,
                                     sleep=lambda s: None)


def order(**args):
    return {"name": "set_research", "arguments": args}


# --- the slots and the price ------------------------------------------------------------------

def test_1089_the_slots_come_in_the_saves_order_with_the_empty_ones_in_place():
    text = save_text()
    block = S.SaveScan(text).country("GER", "technology")
    rows = tech_view.slots(block, text, researchcmd._country(text, "GER"))
    assert rows == [{"slot": 1, "technology": "planes", "points": 55.0, "points_per_day": 1.5},
                    {"slot": 2, "empty": True, "saved_points": 12.0},
                    {"slot": 3, "technology": "ships", "points": 55.0, "points_per_day": 1.25},
                    {"slot": 4, "empty": True, "saved_points": 0.0}]


def test_1089_the_ahead_of_time_penalty_counts_days_not_whole_years():
    # 2 July 1939 is 183 days before 1 January 1940
    assert tech_view.days_ahead(1940, "1939.7.2") == 183 == tech_view.days_ahead(1940, "1939-07-02")
    assert tech_view.days_ahead(1939, "1939.7.2") == 0
    assert tech_view.points_needed(1.0, 365) == 330 and tech_view.points_needed(1.0, 0) == 110
    got = tech_view.price(TECHS["tanks"], "1939.7.2", [])
    assert got == {"years_ahead": 0.5, "ahead_penalty": "+100%", "points_needed_today": 220}
    # a bonus that takes a year off the penalty leaves none
    less = tech_view.price(TECHS["tanks"], "1939.7.2", [{"years_ahead_reduction": 1.0}])
    assert less["points_needed_today"] == 110 and less["ahead_penalty"] == "+0%"


def test_1089_days_left_counts_the_penalty_falling_day_by_day():
    assert tech_view.days_left(1.0, 0, 55, 1.0) == 55
    need, days, done = 330.0, 0, 0.0
    while done < need:                              # a year ahead at 2 points a day, day by day
        days, done = days + 1, done + 2
        need = tech_view.points_needed(1.0, 365 - days)
    assert tech_view.days_left(1.0, 365, 0, 2.0) == days
    assert tech_view.days_left(1.0, 10, 0, 1.0) == 110           # its year comes first


# --- the layout, the recipe and the DLL's builder ------------------------------------------------

def test_1089_the_layout_is_confirmed_and_its_recipe_carries_the_slot_and_the_flags():
    assert LAY["commands"][researchcmd.RESEARCH]["status"] == "confirmed"
    values = dict(country=5, technology="armor_tech_2", slot=3, use_experience=0, use_bonus=1, quiet=1)
    r = cmdchannel.recipe_for(researchcmd.RESEARCH, **values)
    assert r.args == (5, 2, 3, 0x4003, 0x33bf40, 0xb22720, 0b110, 0, 0) and r.blob == b"armor_tech_2\0"
    with pytest.raises(ValueError, match="slot 300 is out of range"):
        cmdchannel.recipe_for(researchcmd.RESEARCH, allow_static=True, **{**values, "slot": 300})


@pytest.mark.skipif(sys.platform != "win32", reason="the DLL is a Windows build")
def test_1089_the_dll_builds_the_command_and_refuses_the_null_technology(tmp_path):
    """post_command and build_named compiled against a stand-in engine. An unknown name gives the
    null technology, which would empty the slot: refused with nothing built. Skipped without
    the toolchain (LLMB_CC or clang)."""
    from test_502_event_diplomacy_commands import _SIGNATURES

    cc = require_cc()
    (tmp_path / "signatures.h").write_text(_SIGNATURES, encoding="utf-8")
    for name, tech, slot, bonus in (("short", "armor_tech_2", 3, 1),
                                    ("long", "improved_infantry_weapons_2", 0, 0)):
        (tmp_path / f"{name}.bin").write_bytes(cmdchannel.recipe_for(
            researchcmd.RESEARCH, allow_static=True, country=5, technology=tech, slot=slot,
            use_experience=0, use_bonus=bonus, quiet=1).pack(1))
    exe = tmp_path / "t.exe"
    made = subprocess.run(
        [cc, "--target=x86_64-w64-windows-gnu", "-O1", "-w", "-I", str(tmp_path),
         str(ROOT / "tests" / "data" / "llmb_cmd_research.c"), "-o", str(exe),
         "-I", str(ROOT / "mod" / "command_dll"), "-static-libgcc", "-lkernel32", "-luser32",
         "-ld3d11", "-ldxgi"], capture_output=True, text=True)
    assert made.returncode == 0, made.stderr
    run = subprocess.run([str(exe), str(tmp_path), str(tmp_path / "acks.log")], capture_output=True,
                         text=True, timeout=60)
    assert run.returncode == 0 and run.stdout.strip() == "ok 6", run.stdout + run.stderr
    lines = (tmp_path / "acks.log").read_text().splitlines()
    acks = {a.seq: a for a in (cmdchannel.parse_ack(line) for line in lines) if a is not None}
    assert acks[1].posted and acks[2].posted and (acks[7].posted, acks[7].guard) == (False, True)
    nothing = "the first name finds nothing in the game"
    assert [acks[n].refused for n in (3, 4, 5, 6)] == [nothing, nothing, "bad named recipe",
                                                       "bad named recipe"]


# --- the route --------------------------------------------------------------------------------

def test_1089_a_pick_goes_in_the_first_empty_slot_with_its_price_said(tmp_path):
    game = Game(tmp_path)
    got = route(game)(order(technology="tanks"))
    assert got.ok and game.posted == [("tanks", 5, 1, 0b110)]        # slot 2 for the model, 1 on the wire
    assert "in slot 2; it needs 220 points today (0.5 years ahead of its time: +100%" in got.text
    assert "+50%" in got.text
    route(game)(order(technology="tanks", use_bonus=False))
    assert game.posted[-1] == ("tanks", 5, 1, 0b100)


def test_1089_naming_a_busy_slot_changes_it(tmp_path):
    game = Game(tmp_path)
    got = route(game)(order(technology="tanks", slot=3))
    assert got.ok and game.posted == [("tanks", 5, 2, 0b110)]
    assert "in slot 3, instead of ships (55 points so far)" in got.text


@pytest.mark.parametrize("args, why", [
    ({"technology": "nope"}, "no technology 'nope'"),
    ({"technology": "radio"}, "it is researched"),
    ({"technology": "ships"}, "under way already in slot 3"),
    ({"technology": "late"}, "locked: research a prerequisite first"),
    ({"technology": "alps"}, "excluded by an alternative"),
    ({"technology": "tanks", "slot": 5}, "slot is 1 to 4, got 5"),
    ({"technology": "tanks", "slot": 0}, "slot is 1 to 4, got 0"),
])
def test_1089_what_the_screen_would_not_offer_is_refused_and_nothing_is_posted(tmp_path, args, why):
    game = Game(tmp_path)
    got = route(game)(order(**args))
    assert not got.ok and why in got.text and game.posted == []


def test_1089_every_slot_busy_is_refused_with_what_runs_in_each(tmp_path):
    game = Game(tmp_path, slots=(("planes", 1.5), ("ships", 1.25)))
    got = route(game)(order(technology="tanks"))
    assert not got.ok and game.posted == []
    assert "slot 1: planes (55 points so far); slot 2: ships" in got.text and "steer_research" in got.text


def test_1089_the_engines_own_refusal_and_an_unproven_layout_are_said(tmp_path):
    game = Game(tmp_path)
    game.answer = cmdchannel.Ack(1, posted=False, guard=True)
    got = route(game)(order(technology="tanks"))
    assert not got.ok and got.guard and "game's own check" in got.text
    quiet = Game(tmp_path)
    r = route(quiet, unproven=False)
    r.layouts = {**LAY, "commands": {**LAY["commands"], researchcmd.RESEARCH: {
        **LAY["commands"][researchcmd.RESEARCH], "status": "static"}}}  # another build: only read
    got = r(order(technology="tanks"))
    assert not got.ok and "switched off in this setup" in got.text and quiet.posted == []


# --- the wiring ------------------------------------------------------------------------------

def wire(tmp_path, monkeypatch, words):
    monkeypatch.setattr(live_routes, "_COMMAND", set())
    monkeypatch.setattr(cli, "_command_link", lambda args, run_dir, user, say:
                        SimpleNamespace(channel=lambda: None, dll=Path("x.dll")))
    delivery, said = Delivery("GER", None, enabled=False, queue=False), []
    args = SimpleNamespace(command_route=words, game_dir=str(tmp_path))
    cli._command_routes(args, "GER", delivery, None, tmp_path, tmp_path, said.append)
    return delivery, said


def test_1089_set_research_is_offered_only_where_its_route_can_post(tmp_path, monkeypatch):
    delivery, _said = wire(tmp_path, monkeypatch, "events")
    assert "set_research" not in delivery.command_routes and not live_routes.is_live("set_research")
    for word in ("research", "research-unproven"):          # the old word still reads
        delivery, _said = wire(tmp_path, monkeypatch, word)
        assert isinstance(delivery.command_routes["set_research"], researchcmd.ResearchRoute)
        assert live_routes.is_live("set_research")
    profile = control_profile.parse("standard,research=command,unproven=research")
    assert profile.route_words() == ["research-unproven"]
    names = {s.name for s in tools.order_specs("GER", live=True, profile=profile)}
    assert {"set_research", "steer_research"} <= names


def test_1089_the_coverage_table_and_the_spec_agree():
    rows = json.loads((ROOT / "docs" / "action-coverage.json").read_text(encoding="utf-8"))
    row = next(r for r in rows["rows"] if r["id"] == "R1")
    assert row["grade"] == "exact" and "set_research" in row["route"]
    assert row["proof"] in ("static", "live")       # which one: tests/test_1020_live_evidence.py
