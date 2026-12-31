"""#1075: the LLM runs its intelligence agency itself, by the commands the intelligence screen
posts (#1073), with the game's AI held off that country's spies (#1074).

The orders are offered at ``intelligence=command`` only and posted only while the layouts are
allowed (``intelligence-unproven`` until a rig run confirms them); each is checked against a save
written for it and refused with the screen's reason, and answers with what the next save shows.
The game is a fake: it takes each recipe as the DLL would and writes the save, laid out as the
1.20.2.1 rig autosaves lay it out. The last test reads real rig saves when this PC has them: every
mission the game itself runs there must pass the harness's reading of the screen's rules."""

from __future__ import annotations

import copy
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import cmdchannel, espionage, hooks, live_routes, spy_plan, spycmd, tools
from hoi4_harness import control_profile as CP
from hoi4_harness.baked import Delivery
from hoi4_harness.identifiers import IdentifierIndex, Playset
from hoi4_harness.savescan import SaveScan

LAY = cmdchannel.load_layouts()
FACTORY = {int(LAY["commands"][n]["factory_rva"], 16): n for n in (*spycmd.COMMANDS, "CAutosave")}
INDEXES = {"GER": 1, "ENG": 2, "ITA": 3, "SWE": 4, "FRA": 5, "SLO": 6, "CAN": 7}

UPGRADES = """branch_intelligence = {
\tupgrade_economy_civilian = {
\t\tmodifiers_during_progress = { civilian_factory_use = 5 }
\t\tlevel = { modifier = { civilian_intel_factor = 0.25 } }
\t}
\tupgrade_passive_defense = {
\t\tmodifiers_during_progress = { civilian_factory_use = 5 }
\t\tlevel = { modifier = { intelligence_agency_defense = 1.5 } }
\t\tlevel = { modifier = { intelligence_agency_defense = 1 } }
\t}
}
"""
IDEAS = """ideas = {
\tcountry = {
\t\tplain_idea = {
\t\t\tmodifier = { stability_factor = 0.1 }
\t\t}
\t\tmeddling_idea = {
\t\t\trule = {
\t\t\t\tcan_boost_other_ideologies = yes
\t\t\t}
\t\t}
\t}
}
"""
OPERATIONS = """operation_infiltrate = {
\tdays = 60
\trisk_chance = 0.1
\toutcome_extra_chance = 0.25
\tnetwork_strength = 40
\toperatives = 2
\tvisible = { always = yes }
}
operation_contacts = {
\tdays = 30
\tnetwork_strength = 20
\toperatives = 1
\tselection_target_state = {
\t\thas_resistance = yes
\t}
}
operation_steal = {
\tdays = 90
\tnetwork_strength = 30
\toperatives = 2
\trequired_tokens = { token_army }
}
operation_heist = {
\tdays = 90
\tnetwork_strength = 90
\toperatives = 5
}
operation_french = {
\tdays = 90
\tallowed = { original_tag = FRA }
\tnetwork_strength = 1
\toperatives = 1
}
"""
#: state -> (owner, controller, provinces, victory points of the first, resistance active)
STATES = {1: ("GER", "", (11, 12), 50, False), 2: ("ENG", "", (21, 22), 50, False),
          3: ("ENG", "", (31,), 5, False), 4: ("ITA", "", (41,), 30, False),
          5: ("SWE", "", (51,), 3, False), 6: ("FRA", "GER", (61,), 20, True),
          7: ("FRA", "GER", (71,), 1, False), 8: ("SLO", "", (81,), 20, False),
          9: ("CAN", "", (91,), 20, False)}
CAPITALS = {"GER": 1, "ENG": 2, "ITA": 4, "SWE": 5, "FRA": 6, "SLO": 8, "CAN": 9}


@pytest.fixture(scope="module")
def index(tmp_path_factory):
    root = tmp_path_factory.mktemp("game")
    files = {"common/intelligence_agency_upgrades/u.txt": UPGRADES, "common/ideas/i.txt": IDEAS,
             "common/operations/o.txt": OPERATIONS,
             **{f"history/states/{s}-S.txt":
                f"state = {{\n\tid = {s}\n\tname = \"STATE_{s}\"\n\thistory = {{ owner = {row[0]} }}\n"
                f"\tprovinces = {{ {' '.join(map(str, row[2]))} }}\n}}\n" for s, row in STATES.items()}}
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return IdentifierIndex.build(Playset.from_paths(root))


def op(ident, name, state="on_mission", mission=None):
    return {"id": ident, "name": name, "state": state, "mission": mission}


#: a country with no agency asks 12000 for its cipher; using the bonus halves it (#1334)
AMOUNTS = {"working": 8450, "broken": 12000, "used": 6000}


def agency(**kw) -> dict:
    return {"created": True, "creating": False, "slots": (4, 4),
            "ops": [op(100, "Anna", mission=("build_intel_network", "ENG", 2)), op(101, "Bruno"),
                    op(102, "Clara", "on_capture")],
            "pool": [op(200, "Dora"), op(201, "Emil")],
            "upgrades": {"upgrade_economy_civilian": 1}, "upgrade": "", "queue": [],
            "ciphers": {"ENG": "working", "FRA": "broken"}, "ideas": ["plain_idea"],
            "strength": {"ENG": 40, "FRA": 25}, "running": [], "tokens": {}, **kw}


def _operations_text(a: dict) -> str:
    out = "\t\toperations={\n\t\t\tpriority=1\n\t\t\trunning={\n"
    for o in a["running"]:
        out += (f"\t\t\t\t{o['kind']}={{\n\t\t\t\t\tid={{ id={o['id']} type=4713 }}\n"
                f"\t\t\t\t\tcivilian_factories={o['done']}\n\t\t\t\t\ttotal=60\n"
                + ('\t\t\t\t\tdate="1941.7.1.1"\n\t\t\t\t\tduration=60\n' if o["started"] else "")
                + f"\t\t\t\t\ttarget=\"{o['target']}\"\n\t\t\t\t\toperative_slots={{\n"
                + "".join(f"{{\n\t\t\t\t\t\t\toperative={{ id={i} type=4713 }}\n\t\t\t\t\t\t}}\n" if i
                          else "{\n\t\t\t\t\t\t}\n" for i in o["slots"])
                + "\t\t\t\t\t}\n\t\t\t\t}\n")
    out += "\t\t\t}\n\t\t}\n\t\ttokens={\n\t\t\toperation_assets={\n"
    out += "".join(f"\t\t\t\t{t}={{ {n} }}\n" for t, n in a["tokens"].items())
    return out + "\t\t\t}\n\t\t}\n"


def _op_text(o: dict, tabs: str) -> str:
    out = (f"{{\n{tabs}\tid={{ id={o['id']} type=4713 }}\n{tabs}\tname=\"GER_{o['name']}\"\n"
           f"{tabs}\tskill=1\n{tabs}\ttraits={{ operative_tough }}\n"
           f"{tabs}\tnationalities={{\n{tabs}\t\tGER \n{tabs}\t}}\n")
    if o["mission"]:
        kind, target, state, *ideology = o["mission"]
        out += (f"{tabs}\tmission={{\n{tabs}\t\t{kind}={{\n{tabs}\t\t\ttarget=\"{target}\"\n"
                + (f"{tabs}\t\t\tstate={state}\n" if state else "")
                + (f"{tabs}\t\t\tideology={ideology[0]}\n" if ideology else "")
                + f"{tabs}\t\t}}\n{tabs}\t}}\n")
    return out + f"{tabs}\tstate={o['state']}\t\t\t}}\n"


def _agency_text(a: dict) -> str:
    if not a["created"] and not a["creating"]:
        return "\t\tintelligence_agency={\n\t\t\tdefense=0\n\t\t}\n"
    out = ('\t\tintelligence_agency={\n\t\t\tname="Abwehr"\n'
           + ("\t\t\tis_created=yes\n" if a["created"] else "\t\t\tin_creation=yes\n"))
    out += "".join("\t\t\toperative=" + _op_text(o, "\t\t\t") for o in a["ops"])
    out += "\t\t\tupgrades={\n" + "".join(f"\t\t\t\t{k}={v}\n" for k, v in a["upgrades"].items()) \
        + "\t\t\t}\n"
    out += f"\t\t\tupgrade={a['upgrade']}\n" if a["upgrade"] else ""
    out += f"\t\t\tupgrade_queue={{ {' '.join(a['queue'])} }}\n" if a["queue"] else ""
    out += "\t\t\tcryptology={\n\t\t\t\ttargets={\n"
    for tag, how in a["ciphers"].items():
        out += (f"\t\t\t\t\t{{\n\t\t\t\t\t\ttarget=\"{tag}\"\n"
                + ("\t\t\t\t\t\tdecryption=yes\n" if how == "working" else "")
                + ("\t\t\t\t\t\tactive=yes\n" if how == "used" else "")
                + f"\t\t\t\t\t\tamount={a.get('amounts', {}).get(tag) or AMOUNTS.get(how, 8450)}\n"
                + ('\t\t\t\t\t\tdate="1941.1.1.1"\n' if how in ("broken", "used") else "")
                + "\t\t\t\t\t}\n")
    out += "\t\t\t\t}\n\t\t\t}\n\t\t\trecruitment={\n\t\t\t\trecruitable_operatives={\n"
    out += "".join("\t\t\t\t\t" + _op_text(o, "\t\t\t\t\t") + "\n" for o in a["pool"])
    return out + (f"\t\t\t\t}}\n\t\t\t}}\n\t\t\tdefense=0\n\t\t\tmax_operative_count={a['slots'][1]}\n"
                  f"\t\t\tusable_operative_slots={a['slots'][0]}\n\t\t}}\n")


def make_save(a: dict) -> str:
    out = 'HOI4txt\ndate="1941.7.1.1"\nplayer="POL"\ncountries={\n'
    for tag, capital in CAPITALS.items():
        out += f"\t{tag}={{\n\t\tcapital={capital}\n\t\tcores={{ {capital} }}\n"
        if tag == "GER":
            out += _agency_text(a) + _operations_text(a)
            out += ('\t\tdiplomacy={\n\t\t\tactive_relations={\n\t\t\t\tSLO={\n\t\t\t\t\tpuppet={\n'
                    '\t\t\t\t\t\tfirst="GER"\n\t\t\t\t\t\tsecond="SLO"\n\t\t\t\t\t}\n\t\t\t\t}\n'
                    '\t\t\t}\n\t\t}\n\t\twar_relation={\n\t\t\tfirst="GER"\n\t\t\tsecond="ENG"\n\t\t}\n'
                    "\t\tpolitics={\n\t\t\truling_party=fascism\n"
                    f"\t\t\tideas={{\n\t\t\t\t{' '.join(a['ideas'])} \n\t\t\t}}\n\t\t}}\n")
        out += "\t}\n"
    out += ("}\nfaction={\n\tmembers={ \"GER\" \"ITA\" }\n\tname=\"Axis\"\n}\n"
            "faction={\n\tmembers={ \"ENG\" \"CAN\" }\n\tname=\"Allies\"\n}\nstates={\n")
    for sid, (owner, controller, _p, _v, active) in STATES.items():
        out += (f"\t{sid}={{\n\t\towner=\"{owner}\"\n"
                + (f"\t\tcontroller=\"{controller}\"\n" if controller else "")
                + ("\t\tresistance={\n\t\t\tresistance=20\n\t\t\toperational_status=yes\n\t\t}\n"
                   if active else "\t\tresistance={\n\t\t}\n") + "\t}\n")
    out += "}\nprovinces={\n" + "".join(f"\t{p[0]}={{\n\t\tvictory_points={v}\n\t}}\n"
                                         for _o, _c, p, v, _a in STATES.values())
    out += ("}\nstrategic_operatives={\n\tstrategic_operative={\n\t\t0={\n\t\t}\n\t\t1={\n"
            + "".join(f"\t\t\tintel_network={{\n\t\t\t\ttarget=\"{t}\"\n\t\t\t\tintel_network={{\n"
                      f"\t\t\t\t\tstate_id={{\n\t\t\t\t\t\t{'2 3' if t == 'ENG' else '61 62'} \n"
                      f"\t\t\t\t\t}}\n\t\t\t\t\tstrength={{\n\t\t\t\t\t\t{v} 0 \n\t\t\t\t\t}}\n"
                      f"\t\t\t\t}}\n\t\t\t\tsub_intel_networks={{\n{{\n\t\t\t\t\t\tstrength={v}\n"
                      "\t\t\t\t\t}\n\t\t\t\t}\n\t\t\t}\n" for t, v in a["strength"].items())
            + "\t\t}\n\t}\n}\n")
    return out + 'checksum="abc"\n'


class Game:
    """The DLL's side, and the agency the commands change."""

    def __init__(self, folder: Path, **kw):
        self.autosave, self.agency = folder / "autosave.hoi4", agency(**kw)
        self.posted: list[tuple[str, dict]] = []
        self.holds: list[int] = []
        self.saves, self.tick, self.stamp = 0, 0.0, 1_700_000_000
        self.guard = self.deaf = self.old_dll = False
        self.wrapper = True
        #: operatives the game silently leaves out of an operation
        self.unwilling: set[int] = set()

    def class_tests_on(self, *_a, **_kw):
        return self.wrapper

    def post_wait(self, recipe, timeout=5.0, **_kw):
        if recipe.flags & cmdchannel.FLAG_HOLD:
            self.holds.append(recipe.args[1])
            return cmdchannel.Ack(1, refused="flags") if self.old_dll \
                else cmdchannel.Ack(1, posted=True, held=8, skipped=12)
        name = FACTORY.get(recipe.ctor_rva) or FACTORY[recipe.factory_rva]
        if name == "CAutosave":
            self.saves += 1
            self.stamp += 10
            self.autosave.write_text(make_save(self.agency), encoding="utf-8")
            os.utime(self.autosave, (self.stamp, self.stamp))
            return cmdchannel.Ack(1, posted=True)
        values = VALUES[-1][1]
        assert VALUES[-1][0] == name
        self.posted.append((name, values))
        if self.guard:
            return cmdchannel.Ack(1, guard=True, check="wrapper")
        if not self.deaf:
            self.do(name, values)
        return cmdchannel.Ack(1, posted=True, check="wrapper")

    def do(self, name: str, v: dict) -> None:
        a, tags = self.agency, {n: t for t, n in INDEXES.items()}
        if name == "CIntelligenceAgencyCreationCommand":
            a["creating"] = True
        elif name == "CIntelligenceAgencyQueueUpgradeCommand":
            (a["queue"].remove if v["action"] else a["queue"].append)(v["upgrade"])
        elif name == "CIntelligenceAgencyCancelUpgradeCommand":
            a["upgrade"] = ""
        elif name == "CRecruitOperativeCommand":
            one = next(o for o in a["pool"] if o["id"] == v["operative_id"])
            a["pool"].remove(one)
            a["ops"].append(one)
        elif name == "CDismissOperativeCommand":
            a["ops"] = [o for o in a["ops"] if o["id"] != v["operative_id"]]
        elif name == "CSetOperativeMissionCommand":
            kind = next(k for k, (n, _w) in spy_plan.MISSIONS.items() if n == v["mission"])
            for o in a["ops"]:
                if o["id"] in v["operative_id"]:
                    o["mission"] = None if kind == "none" else (
                        kind, tags.get(v["target"], ""), v.get("state"),
                        *([v["ideology"]] if "ideology" in v else []))
        elif name == "CCreateOperationCommand":
            crew = {"operation_infiltrate": 2, "operation_steal": 2}.get(v["operation"], 1)
            a["running"].append({"kind": v["operation"], "id": 500 + len(a["running"]), "done": 0,
                                 "started": False, "target": tags[v["target"]], "slots": [0] * crew})
        elif name == "CReserveOperativeForOperationCommand":
            it = next(o for o in a["running"] if o["id"] == v["operation_id"])
            if v["operative_id"] not in self.unwilling:
                it["slots"][v["slot"]] = v["operative_id"]
        elif name == "CLaunchOperationCommand":
            next(o for o in a["running"] if o["id"] == v["operation_id"])["started"] = True
        elif name == "CDeleteOperationCommand":
            a["running"] = [o for o in a["running"] if o["id"] != v["operation_id"]]
        elif name == "CStartStopDecryptionCommand":
            a["ciphers"][tags[v["target"]]] = "working" if v["start"] else "stopped"
        elif name == "CActivateActiveDecryptionBonuses":
            a["ciphers"][tags[v["target"]]] = "used"

    def clock(self):
        self.tick += 0.25
        return self.tick


#: (command, values) of every recipe the route asked for: the encoding itself is #1073's test.
VALUES: list[tuple[str, dict]] = []


@pytest.fixture(autouse=True)
def remember(monkeypatch):
    real = cmdchannel.recipe_for
    VALUES.clear()

    def recipe_for(name, **kw):
        VALUES.append((name, {k: v for k, v in kw.items() if k not in (
            "layouts", "allow_static", "class_tests", "pe_timestamp")}))
        return real(name, **kw)
    monkeypatch.setattr(cmdchannel, "recipe_for", recipe_for)
    monkeypatch.setattr(espionage, "ROUTED", set())
    monkeypatch.setattr(live_routes, "_COMMAND", set())
    monkeypatch.setattr(live_routes, "_REPLACED", {})
    monkeypatch.setattr(live_routes, "_OPENED", set())


def route(game, index, unproven=True, **kw):
    said = []
    r = spycmd.SpyRoute("GER", lambda order, rule=None: pytest.fail("no mod route for spies"),
                        lambda: game, game.autosave, lambda: dict(INDEXES), index,
                        unproven=unproven, log=said.append, clock=game.clock, sleep=lambda s: None,
                        **kw)
    r.said = said
    return r


def order(name, **args):
    return {"name": name, "arguments": args}


def ctx(index, **kw):
    return hooks.ViewContext(index, "GER", "SOV", None, None, _text=make_save(agency(**kw)))


# --- posted as the screen's command, and read back -------------------------------------------------


@pytest.mark.parametrize("name,args,command,values,shown", [
    ("run_agency", dict(action="queue_upgrade", upgrade="upgrade_passive_defense"),
     "CIntelligenceAgencyQueueUpgradeCommand", dict(upgrade="upgrade_passive_defense", action=0),
     "queued: upgrade_passive_defense"),
    ("hire_operative", dict(operative=201), "CRecruitOperativeCommand",
     dict(operative_type=4713, operative_id=201), "Emil is one of your 4 operatives"),
    ("dismiss_operative", dict(operative=101), "CDismissOperativeCommand",
     dict(operative_type=4713, operative_id=101), "the operative is gone"),
    ("set_operative_mission", dict(operatives=[100, 101], mission="build_intel_network", state=2),
     "CSetOperativeMissionCommand", dict(mission=1, target=2, state=2, operative_type=[4713, 4713],
                                         operative_id=[100, 101]),
     "Bruno: build_intel_network in state 2 (ENG)"),
    ("set_operative_mission", dict(operatives=[101], mission="counter_intelligence"),
     "CSetOperativeMissionCommand", dict(mission=3, target=1, operative_type=[4713],
                                         operative_id=[101]), "Bruno: counter_intelligence (GER)"),
    ("set_operative_mission", dict(operatives=[101], mission="root_out_resistance", state=6),
     "CSetOperativeMissionCommand", dict(mission=4, target=1, state=6, operative_type=[4713],
                                         operative_id=[101]), "Bruno: root_out_resistance in state 6"),
    ("set_operative_mission", dict(operatives=[101], mission="boost_ideology", state=2),
     "CSetOperativeMissionCommand", dict(mission=5, target=2, state=2, ideology="fascism",
                                         operative_type=[4713], operative_id=[101]),
     "Bruno: boost_ideology in state 2 (ENG)"),
    ("set_operative_mission", dict(operatives=[101], mission="control_trade", target="SWE"),
     "CSetOperativeMissionCommand", dict(mission=6, target=4, operative_type=[4713],
                                         operative_id=[101]), "Bruno: control_trade (SWE)"),
    ("set_operative_mission", dict(operatives=[100], mission="none"),
     "CSetOperativeMissionCommand", dict(mission=0, target=0, operative_type=[4713],
                                         operative_id=[100]), "Anna: idle"),
    ("run_decryption", dict(target="SWE", action="start"), "CStartStopDecryptionCommand",
     dict(target=4, start=1), "SWE's cipher is being decrypted"),
    ("run_decryption", dict(target="ENG", action="stop"), "CStartStopDecryptionCommand",
     dict(target=2, start=0), "ENG's cipher is not being decrypted"),
    ("run_decryption", dict(target="FRA", action="use"), "CActivateActiveDecryptionBonuses",
     dict(target=5), "FRA's cipher is in use"),
])
def test_1075_an_order_is_posted_as_the_screens_command_and_read_back(tmp_path, index, name, args,
                                                                      command, values, shown):
    game = Game(tmp_path)
    got = route(game, index)(order(name, **args))
    assert got.ok, got.text
    assert game.posted == [(command, {"country": 1, **values})]
    assert shown in got.text and "the next save" in got.text


def test_1075_the_agency_is_founded_by_order(tmp_path, index):
    game = Game(tmp_path, created=False, ops=[], pool=[])
    got = route(game, index)(order("run_agency", action="found"))
    assert got.ok and "the agency is being founded" in got.text
    got = route(game, index)(order("run_agency", action="found"))
    assert not got.ok and "being founded already" in got.text and len(game.posted) == 1
    got = route(game, index)(order("hire_operative", operative=200))
    assert "still being founded" in got.text


# --- refused as the screen would, before anything is posted ------------------------------------------


@pytest.mark.parametrize("name,args,why", [
    ("run_agency", dict(action="found"), "your agency exists already"),
    ("run_agency", dict(action="queue_upgrade", upgrade="upgrade_economy_civilian"),
     "at its last level (1)"),
    ("run_agency", dict(action="queue_upgrade", upgrade="nope"), "no agency upgrade 'nope'"),
    ("run_agency", dict(action="unqueue_upgrade", upgrade="upgrade_passive_defense"), "is not queued"),
    ("run_agency", dict(action="cancel_upgrade"), "is not under way"),
    ("run_agency", dict(action="become_spy_master"), "needs 3 different agency upgrades and you have 1"),
    ("hire_operative", dict(operative=999), "999 is not on offer (on offer: 200 Dora, 201 Emil)"),
    ("dismiss_operative", dict(operative=102), "Clara is captured"),
    ("set_operative_mission", dict(operatives=[300], mission="none"), "300 is not an operative of yours"),
    ("set_operative_mission", dict(operatives=[102], mission="none"), "Clara is captured"),
    ("set_operative_mission", dict(operatives=[101], mission="build_intel_network", state=1),
     "held by GER, which is you"),
    ("set_operative_mission", dict(operatives=[101], mission="build_intel_network", state=4),
     "held by ITA, an ally"),
    ("set_operative_mission", dict(operatives=[101], mission="build_intel_network", state=8),
     "held by SLO, an ally"),
    ("set_operative_mission", dict(operatives=[101], mission="build_intel_network", state=3),
     "no victory point worth 15 or more (its best is 5)"),
    ("set_operative_mission", dict(operatives=[101], mission="build_intel_network", state=2,
                                   target="SWE"), "controlled by ENG, not SWE"),
    ("set_operative_mission", dict(operatives=[101], mission="build_intel_network", state=99),
     "there is no state 99"),
    ("set_operative_mission", dict(operatives=[101], mission="propaganda", state=9),
     "network of yours in state 9 is required (you have none on CAN)"),
    ("set_operative_mission", dict(operatives=[101], mission="propaganda", state=3),
     "yours on ENG does not reach it"),
    ("set_operative_mission", dict(operatives=[101], mission="quiet_network", state=5),
     "no intel network in state 5"),
    ("set_operative_mission", dict(operatives=[101], mission="boost_ideology", state=2,
                                   ideology="communism"), "only your own ideology (fascism)"),
    ("set_operative_mission", dict(operatives=[101], mission="counter_intelligence", target="ENG"),
     "ENG is not an ally"),
    ("set_operative_mission", dict(operatives=[101], mission="control_trade", target="ENG"),
     "cannot target an enemy (ENG)"),
    ("set_operative_mission", dict(operatives=[101], mission="diplomatic_pressure", target="CAN"),
     "CAN is a member of a faction you are at war with"),
    ("set_operative_mission", dict(operatives=[101], mission="root_out_resistance", state=2),
     "do not control state 2"),
    ("set_operative_mission", dict(operatives=[101], mission="root_out_resistance", state=7),
     "not subject to resistance activity"),
    ("run_decryption", dict(target="ENG", action="start"), "already decrypting ENG's cipher"),
    ("run_decryption", dict(target="SWE", action="stop"), "not decrypting SWE's cipher"),
    ("run_decryption", dict(target="ENG", action="use"), "not fully decrypted yet"),
    ("run_decryption", dict(target="GER", action="start"), "your own"),
])
def test_1075_the_route_refuses_what_the_screen_would_refuse(tmp_path, index, name, args, why):
    game = Game(tmp_path)
    got = route(game, index)(order(name, **args))
    assert not got.ok and why in got.text, got.text
    assert not game.posted


def test_1075_a_full_roster_hires_nobody(tmp_path, index):
    """The recruit command's own check does not ask for a free slot; the screen does."""
    game = Game(tmp_path, slots=(3, 4))
    got = route(game, index)(order("hire_operative", operative=200))
    assert "no operative slot is free (3 operatives, 3 usable slots of 4)" in got.text
    assert not game.posted


def test_1075_a_capital_holds_a_network_without_a_big_city(tmp_path, index):
    game = Game(tmp_path)
    got = route(game, index)(order("set_operative_mission", operatives=[101],
                                   mission="build_intel_network", state=5))
    assert got.ok and "in state 5 (SWE)" in got.text


def test_1075_an_idea_with_the_rule_opens_the_other_ideologies(tmp_path, index):
    game = Game(tmp_path, ideas=["plain_idea", "meddling_idea"])
    got = route(game, index)(order("set_operative_mission", operatives=[101], mission="boost_ideology",
                                   state=2, ideology="communism"))
    assert got.ok and game.posted[0][1]["ideology"] == "communism"


# --- what is said when it did not happen ------------------------------------------------------------


def test_1075_an_order_the_next_save_does_not_show_is_not_reported_done(tmp_path, index):
    game = Game(tmp_path)
    game.deaf = True
    got = route(game, index)(order("set_operative_mission", operatives=[101], mission="control_trade",
                                   target="SWE"))
    assert game.posted and not got.ok and "sent, not confirmed" in got.text and "Bruno: idle" in got.text


def test_1075_the_games_own_check_and_a_wrong_thread_are_said(tmp_path, index):
    game = Game(tmp_path)
    game.guard = True
    got = route(game, index)(order("run_agency", action="queue_upgrade",
                                   upgrade="upgrade_passive_defense"))
    assert not got.ok and got.guard and "refused by the game's own check" in got.text
    game.wrapper = False
    got = route(game, index)(order("hire_operative", operative=200))
    assert not got.ok and "cannot check the operative" in got.text and len(game.posted) == 1


def test_1075_the_save_after_an_order_is_the_next_ones_fresh_save(tmp_path, index):
    game = Game(tmp_path)
    r = route(game, index)
    r(order("hire_operative", operative=200))
    r(order("set_operative_mission", operatives=[200], mission="counter_intelligence"))
    assert game.saves == 3                                  # before, after, after
    game.tick += spycmd.REUSE_S
    r(order("set_operative_mission", operatives=[200], mission="none"))
    assert game.saves == 5


def test_1075_static_layouts_post_and_hold_nothing_without_unproven(tmp_path, index):
    game = Game(tmp_path)
    static = copy.deepcopy(LAY)
    for entry in (*(static["commands"][n] for n in spycmd.COMMANDS), static["ai_modules"]["intelligence"]):
        entry["status"] = "static"
    r = route(game, index, unproven=False, layouts=static)
    assert not r.usable() and route(game, index).usable()
    got = r(order("hire_operative", operative=200))
    assert not got.ok and "switched off in this setup" in got.text
    assert not r.holder.beat() and "not confirmed" in r.holder.error
    assert not game.posted and not game.holds


def test_1075_the_agency_is_the_models_by_default_and_an_old_profile_still_reads(tmp_path, index):
    """The rig run confirmed the layouts: no ``unproven`` is needed, and one written before is no error."""
    game = Game(tmp_path)
    r = route(game, index, unproven=False)
    assert r.usable() and r(order("hire_operative", operative=200)).ok and r.holder.beat()
    assert r._usable("CBecomeSpyMasterCommand")                        # P8b (#1237)
    assert not r._usable("CIntelligenceAgencyUpgradeCommand")
    assert CP.parse("commander,unproven=intelligence") == CP.parse("commander")
    assert CP.parse("commander").route_gap("intelligence", True) == ""


# --- the AI held off the spies (#1074) -----------------------------------------------------------------


def test_1074_the_hold_takes_the_steers_away_and_losing_it_brings_them_back(tmp_path, index):
    game = Game(tmp_path)
    seen = []

    def on_hold(held):
        seen.append(held)
        live_routes.replace_by_command(spycmd.STEERS, spycmd.STEERS_OFF if held else None)
    r = route(game, index, on_hold=on_hold)
    before = live_routes.route("steer_intelligence")
    got = r(order("hire_operative", operative=200))
    assert "the game's AI still runs your spies as well" in got.text
    assert r.holder.beat() and game.holds == [spycmd.HOLD_S] and r.holder.skipped == 12
    assert "nothing to steer" in live_routes.hidden(["steer_intelligence"])["steer_intelligence"]
    got = r(order("run_decryption", target="SWE", action="start"))
    assert got.ok and "still runs your spies" not in got.text
    # the DLL stops answering: the hold stands until its time is up, then the AI is back
    game.old_dll = True
    assert r.holder.beat() and r.holder.error
    game.tick += spycmd.HOLD_S
    assert not r.holder.beat() and seen == [True, False]
    assert live_routes.route("steer_intelligence") == before


def test_1074_releasing_gives_the_spies_back_at_once(tmp_path, index):
    game = Game(tmp_path)
    r = route(game, index)
    r.holder.beat()
    r.holder.release()
    assert game.holds == [spycmd.HOLD_S, 0] and not r.holder.held


# --- the control level and the view -----------------------------------------------------------------------


def test_1075_the_orders_are_offered_only_at_intelligence_command():
    steer = CP.resolve("commander,intelligence=steer", environ={})
    command = CP.resolve("commander,unproven=intelligence", environ={})
    assert not set(spycmd.ORDERS) & steer.offered_kinds()
    assert set(spycmd.ORDERS) <= command.offered_kinds()
    assert "intelligence" in command.route_words()
    assert not {"intelligence", "intelligence-unproven"} & set(steer.route_words())


def test_1075_the_orders_need_the_route(index):
    compiled = hooks.ORDERS["hire_operative"]
    with pytest.raises(hooks.OrderError, match="only by the command DLL"):
        espionage.hire_operative({"operative": 200}, "GER", index)
    assert compiled and not live_routes.is_live("hire_operative")
    espionage.ROUTED.add("GER")
    live_routes.carry_by_command(spycmd.ORDERS)
    assert espionage.hire_operative({"operative": 200}, "GER", index)
    assert live_routes.is_live("hire_operative") and set(spycmd.ORDERS) <= set(tools.kinds())


@pytest.mark.parametrize("word,built", [("intelligence-unproven", True), ("intelligence", True), ("", False)])
def test_1075_the_cli_wires_the_route_only_when_it_may_post(tmp_path, monkeypatch, word, built):
    from hoi4_harness import cli

    started = []
    monkeypatch.setattr(spycmd.Holder, "start", lambda self: started.append(self.tag))
    link = SimpleNamespace(channel=lambda: None, dll=Path("x.dll"))
    monkeypatch.setattr(cli, "_command_link", lambda args, run_dir, user, say: link)
    said, delivery = [], Delivery("GER", None, enabled=False, queue=False)
    args = SimpleNamespace(command_route=word, game_dir=str(tmp_path))
    cli._command_routes(args, "GER", delivery, None, tmp_path, tmp_path, said.append)
    assert set(delivery.command_routes) == (set(spycmd.ORDERS) if built else set())
    assert started == (["GER"] if built else []) and espionage.ROUTED == ({"GER"} if built else set())
    assert live_routes.is_live("run_agency") is built
    assert built is any("run_agency" in s for s in said)


def test_1219_a_mod_whose_country_numbers_are_not_confirmed_keeps_the_steers(tmp_path, monkeypatch):
    """#1198: with no country number there is neither an order nor a hold, so nothing is offered."""
    from hoi4_harness import cli
    from hoi4_harness.prodcmd import NotNow

    monkeypatch.setattr(spycmd.Holder, "start", lambda self: pytest.fail("no hold"))
    link = SimpleNamespace(channel=lambda: None)

    def off(later):
        def indexes():
            raise NotNow("the country numbers are not confirmed", later=later)
        return indexes
    said, delivery = [], Delivery("GER", None, enabled=False, queue=False)
    cli._intelligence_route("GER", delivery, link, tmp_path, off(False), None, True, said.append)
    assert not delivery.command_routes and not espionage.ROUTED and "steering orders stand" in said[0]
    monkeypatch.setattr(spycmd.Holder, "start", lambda self: None)      # no save yet: it passes
    cli._intelligence_route("GER", delivery, link, tmp_path, off(True), None, True, said.append)
    assert set(delivery.command_routes) == set(spycmd.ORDERS)


def test_1075_the_view_gives_the_ids_the_orders_take(index):
    espionage.ROUTED.add("GER")
    out = espionage._overview(ctx(index), espionage.Picture(
        espionage.read_agency({"intelligence_agency":
                               SaveScan(make_save(agency())).country("GER", "intelligence_agency")}),
        [], {}, [], {}))
    assert [o["id"] for o in out["operatives"]] == [100, 101, 102]
    assert [(o["id"], o["name"]) for o in out["recruitable"]] == [(200, "Dora"), (201, "Emil")]
    assert out["free_slots"] == 1 and "set_operative_mission" in out["orders"]


# --- real rig saves, when this PC has them -----------------------------------------------------------------

SAVES = Path("C:/dev/hoi4-rehearse/user/save games")
INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")


@pytest.mark.skipif(not ((SAVES / "R10_S4c_1941.hoi4").exists() and INSTALL.exists()),
                    reason="needs the rig's 1941 save and the install")
def test_1075_every_mission_the_game_runs_in_a_real_save_passes_the_screens_rules():
    text = (SAVES / "R10_S4c_1941.hoi4").read_text(encoding="utf-8", errors="replace")
    real = IdentifierIndex.build(Playset.from_paths(INSTALL))
    scan, seen = SaveScan(text), 0
    for tag in ("GER", "ENG", "SOV", "JAP", "ITA"):
        w = spy_plan.world(text, tag)
        for o in w.operatives.values():
            if o.mission == "none" or o.status != "on_mission":
                continue
            args = {"operatives": [o.id], "mission": o.mission, "state": o.state, "target": o.target}
            spy_plan.mission(args, w, real, lambda t: 1)     # Refused fails the test
            seen += 1
    assert seen >= 10 and scan.has_country("GER")


def test_1074_the_probe_tells_what_changed_in_the_held_country_from_the_others(tmp_path):
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "spyprobe", Path(__file__).resolve().parents[1] / "scripts" / "spyprobe.py")
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)
    before, same, after = (tmp_path / f"{n}.hoi4" for n in "abc")
    before.write_text(make_save(agency()), encoding="utf-8")
    same.write_text(make_save(agency()), encoding="utf-8")
    moved = [op(100, "Anna", mission=("control_trade", "SWE", None)), op(101, "Bruno"),
             op(102, "Clara", "on_capture")]
    after.write_text(make_save(agency(ops=moved)), encoding="utf-8")
    assert probe.compare(before, same, "GER")["changed"] == {}
    got = probe.compare(before, after, "GER")["changed"]
    assert list(got) == ["operatives"] and got["operatives"]["is"][100] == "control_trade SWE"
