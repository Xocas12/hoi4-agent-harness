"""#1235: the retest plan run end to end with its real parts: choose(), the real
deskcmd.AirNavyRoute, the real planner and recipe builder, and a stand-in for the command DLL.
P10R stopped before its first order because choose() called raid_plan.state_province, which #1325
had replaced; the plan's other tests mock choose() and the route, so nothing in CI ran it. Here a
renamed or removed harness name fails this file instead of a rig slot."""

from __future__ import annotations

import copy
import importlib.util
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))


def _load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


nlc = _load("navy_live_check")
dry = _load("navy_live_dryrun")

from hoi4_harness import air_navy, cmdchannel, raid_plan  # noqa: E402

anc = nlc.anc
CRASH = re.compile(r"\b[A-Z]\w*(Error|Exception)\b")

#: every harness name navy_live_check.py and navy_live_dryrun.py reach; a rename on main must
#: fail here (the P10R crash was raid_plan.state_province, gone since #1325)
NAMES = {
    "hoi4_harness.raid_plan": ("base_province", "province_state", "World", "base_positions",
                               "BASE_SPAWN"),
    "hoi4_harness.air_navy": ("region_map", "AIR_MISSIONS", "read_air_bases"),
    "hoi4_harness.airnavy_cmd": ("world", "World", "TaskForce", "Wing", "plan_fleet", "plan_wing",
                                 "port_holder", "Refused"),
    "hoi4_harness.mapmodes": ("read_save",),
    "hoi4_harness.prodcmd": ("NotNow", "tag_indexes"),
    "hoi4_harness.baked": ("offline_channel", "Delivered"),
    "hoi4_harness.playset_files": ("enabled_mod_dirs",),
    "hoi4_harness.deskcmd": ("AirNavyRoute",),
    "hoi4_harness.cmdchannel": ("connect", "parse_ack", "recipe_for", "FLAG_AI_FILTER", "Ack"),
}


@pytest.mark.parametrize("module", sorted(NAMES))
def test_1235_every_harness_name_the_check_uses_exists(module):
    mod = importlib.import_module(module)
    missing = [n for n in NAMES[module] if not hasattr(mod, n)]
    assert not missing, f"{module} has no {missing}: navy_live_check.py would crash on the rig"


def test_1235_the_names_list_covers_what_the_scripts_import():
    """A new ``from hoi4_harness import x`` / ``x.name`` in the scripts must be listed above."""
    used: set[tuple[str, str]] = set()
    for script in ("navy_live_check.py", "navy_live_dryrun.py"):
        text = (ROOT / "scripts" / script).read_text(encoding="utf-8")
        aliases = {}
        for m in re.finditer(r"from hoi4_harness import ([\w, ]+?)(?: as (\w+))?\s*(?:#|$)",
                             text, re.M):
            mods = [x.strip() for x in m.group(1).split(",")]
            for x in mods:
                aliases[m.group(2) or x] = x
        for m in re.finditer(r"from hoi4_harness\.(\w+) import ([\w, ]+)", text):
            for x in m.group(2).split(","):
                used.add((m.group(1), x.strip()))
        for alias, mod in aliases.items():
            for m in re.finditer(rf"\b{alias}\.([A-Za-z_]\w*)", text):
                used.add((mod, m.group(1)))
    listed = {(k.split(".")[1], n) for k, v in NAMES.items() for n in v}
    for mod, name in sorted(used):
        if (mod, name) in listed:
            continue
        real = importlib.import_module(f"hoi4_harness.{mod}")
        assert hasattr(real, name), f"hoi4_harness.{mod}.{name} is used by the check and gone"


def game_world() -> anc.World:
    """GER at P10R's start, in small: two task forces of fleet 5790 at home, one patrolling the
    AI's regions, three wings at three air bases, two friendly ports."""
    TF, W = anc.TaskForce, anc.Wing
    return anc.World(
        wings={3: W(3, "", "fighter", 100, 13, 0, 0, 2, 1),
               6: W(6, "", "fighter", 80, 14, 0, 0, 2, 1),
               16: W(16, "", "fighter", 60, 15, 4, 0, 2, 1),
               20: W(20, "", "fighter", 40, 13, 0, 0, 2, 1),      # period, aggressiveness
               21: W(21, "", "fighter", 10, 13, 0, 0, 2, 1)},     # disband (the smallest)
        bases={13: {"state": 1}, 14: {"state": 2}, 15: {"state": 3}},
        usable_bases={13, 14, 15},
        task_forces={585: TF(585, 5790, "", "", 0, [], 2542, 241, 0, 5, (2542, 242, 2908)),
                     590: TF(590, 912, "", "", 1, [173, 206, 207], 2256, 241, 0, 5)},
        hour=0, naval_bases={241: 10, 6389: 5}, states={1: ("GER", ""), 2: ("GER", ""),
                                                        3: ("GER", "")},
        friends={"GER"})


INDEX = SimpleNamespace(states={"1": SimpleNamespace(provinces=["241", "242"]),
                                "2": SimpleNamespace(provinces=["6389"]),
                                "3": SimpleNamespace(provinces=["3552"])})
#: 2900: the sea province nearest task force 585 (at 241) that is off its path, where move goes
WHERE = {241: (10.0, 10.0), 2542: (10.0, 11.0), 6389: (400.0, 30.0), 3552: (200.0, 200.0), 2900: (14.0, 10.0),
         2908: (12.0, 10.0)}


@pytest.fixture
def plan(tmp_path, monkeypatch):
    """Runs the retest through the real route on GER's small world; the stand-in acks every post.
    ``takes``: every wait is met, so the steps after an accepted sweep are built too."""
    def run(takes: bool):
        state = game_world()
        monkeypatch.setattr(anc, "world", lambda text, tag: copy.deepcopy(state))
        monkeypatch.setattr(raid_plan, "base_positions",
                            lambda index: {"air_base": {1: [241], 2: [6389], 3: [3552]}})
        monkeypatch.setattr(air_navy, "region_map",
                            lambda index: ({241: 274, 242: 274, 6389: 275, 3552: 276,
                                            2900: 206, 2908: 206}, {}, set(nlc.SWEEP)))
        monkeypatch.setattr(nlc, "positions", lambda game_dir: WHERE)
        text = 'HOI4txt\ndate="1941.1.10.22"\n'
        standin, notes, lines = dry.StandIn(), [], []
        route = dry.route_for(text, INDEX, {"GER": 1}, standin, notes.append)

        def filt(on):
            route.filtered = {"air", "navy"} if on else set()
            notes.append(route.keep_filter() if on else route.release_filter())

        s = nlc.Session(route, lambda: text, tmp_path / ("takes" if takes else "refuses"),
                        sleep=lambda x: None, say=lines.append, tick=route.keep_filter,
                        filt=filt)
        s.wait = ((lambda days, until=None: True) if takes
                  else (lambda days, until=None: bool(until and until())))
        nlc.run(s, lambda s: nlc.retest(s, INDEX, nlc.positions(None)))
        return s, standin, notes
    return run


def _crashes(s) -> list[str]:
    said = [f"{k}: {v['says']}" for k, v in s.report["steps"].items()]
    said += [f"{k}: {v}" for n in s.report["notes"] for k, v in n.items() if k != "date"]
    return [x for x in said if CRASH.search(x)]


def test_1235_retest_runs_end_to_end_through_the_real_route(plan):
    s, standin, _notes = plan(takes=False)
    assert not s.report.get("stopped"), s.report.get("stopped")
    assert not _crashes(s), _crashes(s)
    pick = next(n["choices"] for n in s.report["notes"] if "choices" in n)
    for key in ("tf_far", "tf_patrol", "home", "move", "split", "rebase", "air"):
        assert f'"{key}": null' not in pick, pick
    names = {getattr(r, "name", "") for _, r in standin.posts}
    for command in ("CNavalMissionAddRegionCommand", "CNavalMissionRemoveRegionCommand",
                    "CSetFleetHomeBaseCommand", "CNavalMissionMoveCommand",
                    "CStratAirSplitCommand", "CStratAirTransferCommand",
                    "CStratAirEnableMissionCommand", "CSetNavyEngagementCommand",
                    "CNavyRepairModeCommand", "CStratAirDayNightCommand",
                    "CStratAirChangeAggressivnessCommand", "CDeleteAirWingCommand"):
        assert command in names, (command, names)
    assert any(getattr(r, "flags", 0) & cmdchannel.FLAG_AI_FILTER for _, r in standin.posts)


def test_1235_retest_builds_every_later_step_when_the_game_takes_the_orders(plan):
    s, standin, _notes = plan(takes=True)
    assert not _crashes(s), _crashes(s)
    steps = set(s.report["steps"])
    assert {"patrol", "set_regions", "add_region", "remove_region", "set_regions_fleet2",
            "add_region_fleet2", "remove_region_fleet2", "home_base", "refuse_home_base", "move",
            "split", "refuse_split", "rebase_then_cancel", "refuse_cancel_rebase",
            "held_10_days_filter_on", "engagement", "repair"} <= steps, steps
    notes = {k for n in s.report["notes"] for k in n}
    assert {"held_10_days_filter_off", "after_release"} <= notes, notes
    names = {getattr(r, "name", "") for _, r in standin.posts}
    for command in ("CNavalMissionSetTypeCommand", "CNavalMissionSetRegionsCommand",
                    "CStratAirSetMissionCommand"):
        assert command in names, (command, names)


def test_1235_cancel_rebase_builds_through_the_real_route(monkeypatch):
    """The one order neither run reaches: their save never shows the transfer under way."""
    w = game_world()
    w.wings[6].transferring = 15
    monkeypatch.setattr(anc, "world", lambda text, tag: copy.deepcopy(w))
    standin = dry.StandIn()
    route = dry.route_for('date="1941.1.10.22"\n', INDEX, {"GER": 1}, standin, lambda m: None)
    got = route({"name": "wing_order", "arguments": {"action": "cancel_rebase", "wing": 6}})
    assert got.ok, got.text
    assert [getattr(r, "name", "") for _, r in standin.posts][0] == \
        "CStratAirCancelTransferCommand"


def test_1235_the_stand_in_ack_reads_as_posted():
    ack = dry.StandIn().post_wait(SimpleNamespace(name="x", flags=0))
    assert ack and ack.posted
