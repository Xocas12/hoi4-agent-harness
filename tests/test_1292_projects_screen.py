"""#1292: what a person does on the projects screen, and every condition checked before a command is
posted. #1295: dismantling. The game here is a fake that takes each recipe as the DLL would and
writes the save it is asked for."""

import os

import pytest

from hoi4_harness import cmdchannel, hooks, projectcmd, projects_raids
from hoi4_harness import control_profile as CP
from hoi4_harness import savescan as S

LAY = cmdchannel.load_layouts()["commands"]
FACTORY = {int(LAY[n]["factory_rva"], 16): n
           for n in ("CAutosave", projectcmd.START, projectcmd.ATTACH, projectcmd.STOP,
                     projectcmd.UNATTACH, projectcmd.RECRUIT, projectcmd.DISMANTLE, projectcmd.ABORT)}
DEFS = {
    "sp_land_tank": {"specialization": "land", "parents": [], "breakthrough_cost": "",
                     "conditions": 'FROM = { if = { limit = { has_dlc = "Tanks" } has_tech = t_new } '
                                   "else = { has_tech = t_old } }"},
    "sp_land_gun": {"specialization": "land", "parents": ["sp_land_tank"],
                    "breakthrough_cost": "specialization_land = 2", "conditions": ""},
    "sp_land_script": {"specialization": "land", "parents": [], "conditions": "",
                       "breakthrough_cost": "specialization_land = { base = 1 modifier = { add = 9 } }"},
    "sp_land_doc": {"specialization": "land", "parents": [], "breakthrough_cost": "",
                    "conditions": "FROM = { OR = { has_doctrine = d_a has_doctrine = d_b } }"},
    "sp_land_odd": {"specialization": "land", "parents": [], "breakthrough_cost": "",
                    "conditions": "FROM = { has_country_flag = x }"},
    "sp_naval_sub": {"specialization": "naval", "parents": [], "breakthrough_cost": "", "conditions": ""},
}


def _program(pid, province, building, project=None, lead=None, leaving=False, dismantle=False):
    out = f"\t\t\tprogram={{\n\t\t\t\tid={{ id={pid} type=83 }}\n\t\t\t\tprovince={province}\n"
    if project:
        out += f"\t\t\t\tproject={project}\n"
    if lead:
        out += (f"\t\t\t\tscientist={{\n\t\t\t\t\tscientist={{ id={lead} type=73 }}\n"
                "\t\t\t\t\tdelayed_unassigned_scientist={ target=10 current=0 "
                f"timed={'yes' if leaving else 'no'} }}\n\t\t\t\t}}\n")
    out += ("\t\t\t\tdelayed_dismantle_facility={ target=100 current=40 "
            f"timed={'yes' if dismantle else 'no'} }}\n")
    return out + f'\t\t\t\tbuilding="{building}"\n\t\t\t}}\n'


def _project(name, pid, start=False, done=False, state=0, iterations=0):
    return (f"\t\t\t\t\t{name}={{\n\t\t\t\t\t\tid={{ id={pid} type=86 }}\n\t\t\t\t\t\tprogress={{\n"
            f"\t\t\t\t\t\t\tcurrent_state={state}\n"
            f"\t\t\t\t\t\t\tprototype_state={{ iterations={iterations} }}\n"
            f"\t\t\t\t\t\t}}\n\t\t\t\t\t\tstart={'yes' if start else 'no'}\n"
            f"\t\t\t\t\t\tcompleted={'yes' if done else 'no'}\n\t\t\t\t\t}}\n")


POOL = "".join(_project(n, i) for i, n in enumerate(DEFS, 20))
#: id: skills; 1 land 2, 2 naval 1, 3 none; 8 (land) and 9 (naval) wait in the recruit pool
PEOPLE = {1: "land=2", 2: "naval=1", 3: "", 8: "land=1", 9: "naval=1"}


def _save(programs="", pool=POOL, land=13564, pp=100, mine=(1, 2, 3), hire=(8, 9)):
    char = "".join(
        f"\tcharacter={{\n\t\tid={{ id={i} type=73 }}\n\t\tname=\"N{i}\"\n\t\ttoken=GER_n{i}\n"
        "\t\tscientist={\n\t\t\tskills={\n"
        + "".join(f"\t\t\t\tspecialization_{k}={{ level={v} }}\n" for k, v in
                  [x.split("=") for x in s.split()])
        + "\t\t\t}\n\t\t}\n\t}\n" for i, s in PEOPLE.items())
    status = "".join(f"\t\t\tcharacter_status={{\n\t\t\t\tcharacter={{ id={c} type=73 }}\n"
                     "\t\t\t\tscientist=yes\n\t\t\t}\n" for c in mine)
    status += ("\t\t\trecruit_scientist={\n"
               + "".join(f"\t\t\t\tscientist={{ id={c} type=73 }}\n" for c in hire) + "\t\t\t}\n")
    return ('HOI4txt\nplayer="GER"\ndate="1939.1.1.1"\ncountries={\n\tGER={\n'
            f"\t\tpolitics={{\n\t\t\tpolitical_power={pp}\n\t\t}}\n"
            "\t\ttechnology={\n\t\t\ttechnologies={\n\t\t\t\tt_old={\n\t\t\t\t\tlevel=1\n\t\t\t\t}\n"
            "\t\t\t}\n\t\t}\n\t\tcharacters={\n" + status + "\t\t}\n"
            "\t\tprogram_status={\n\t\t\tproject_pool={\n\t\t\t\tproject={\n" + pool
            + f"\t\t\t\t}}\n\t\t\t}}\n{programs}\t\t\tbreakthrough={{\n"
            f"\t\t\t\tspecialization_land={land}\n\t\t\t\tspecialization_naval=9999\n\t\t\t}}\n\t\t}}\n\t}}\n}}\n"
            "character_manager={\n" + char + '}\nchecksum="abc"')


class Game:
    def __init__(self, folder, text, refuse=None):
        self.autosave, self.text = folder / "autosave.hoi4", text
        self.posted, self.asked, self.tick, self.stamp = [], [], 0.0, 1_700_000_000
        #: {command: how many times the game's own check says no first}
        self.no = dict(refuse or {})

    def post_wait(self, recipe, timeout=5.0, **_kw):
        name = FACTORY[recipe.ctor_rva]
        if name == "CAutosave":
            self.autosave.write_text(self.text, encoding="utf-8")
            self.stamp += 10
            os.utime(self.autosave, (self.stamp, self.stamp))
            return cmdchannel.Ack(1, posted=True)
        self.asked.append(name)
        if self.no.get(name, 0) > 0:
            self.no[name] -= 1
            return cmdchannel.Ack(1, posted=False, guard=True, check="wrapper")
        fields = {}
        for i in range(0, len(recipe.blob), cmdchannel._FIELD.size):
            off, _width, value = cmdchannel._FIELD.unpack_from(recipe.blob, i)
            fields[off] = value
        self.posted.append((name, fields))
        return cmdchannel.Ack(1, posted=True, check="wrapper")

    def class_tests_on(self, timeout=5.0, **kw):
        return True

    def clock(self):
        self.tick += 0.25
        return self.tick


def _give(tmp_path, text, name, refuse=None, dlcs=frozenset(), unproven=True, layouts=None, **args):
    game = Game(tmp_path, text, refuse)
    route = projectcmd.ProjectRoute("GER", lambda: game, game.autosave, lambda: {"GER": 7}, lambda: DEFS,
                                    dlcs=dlcs, unproven=unproven, layouts=layouts, clock=game.clock,
                                    sleep=lambda s: None,
                                    save_wait_s=5.0)
    return route({"name": name, "arguments": args}), game


LAND = _program(2, 3499, "land_facility")
LED = _program(2, 3499, "land_facility", lead=1)
BUSY = _program(2, 3499, "land_facility", "sp_land_tank", 1)


def _running(state=0, iterations=0):
    return POOL.replace(_project("sp_land_tank", 20),
                        _project("sp_land_tank", 20, True, state=state, iterations=iterations))


def test_1292_every_order_is_offered_at_command_only():
    p = CP.DOMAINS["projects"]
    assert set(projectcmd.ORDERS) == set(p.kinds["command"])
    assert not set(projectcmd.ORDERS) & set(p.offered(CP.DECIDE))
    hooks.load()
    for name, commands in projectcmd.ORDERS.items():
        with pytest.raises(hooks.OrderError, match="command DLL"):
            hooks.ORDERS[name].fn({}, "GER", None)
        for c in commands:
            assert LAY[c]["needs"] == "class_tests"


def test_1292_recruit_posts_the_character_and_the_country(tmp_path):
    got, game = _give(tmp_path, _save(LAND, pp=100), "recruit_scientist", scientist=8)
    assert got.ok, got.text
    assert game.posted == [(projectcmd.RECRUIT, {0x28: 73, 0x2c: 8, 0x30: 7})]
    assert "up to 100 political power" in got.text          # three scientists: the fourth step


@pytest.mark.parametrize(("args", "save", "why"), [
    ({"scientist": 8}, {"pp": 99}, "costs up to 100 political power, you have 99"),
    ({"scientist": 8}, {"pp": 40, "mine": (1,)}, "costs up to 50 political power, you have 40"),
    ({"scientist": 1}, {}, "yours already"),
    ({"scientist": 77}, {}, "not in your recruit pool; it has: 8, 9"),
])
def test_1292_recruit_refused_before_posting(tmp_path, args, save, why):
    got, game = _give(tmp_path, _save(LAND, **save), "recruit_scientist", **args)
    assert not got.ok and why in got.text, got.text
    assert game.asked == []


def test_1292_assign_replaces_the_lead_of_an_idle_facility(tmp_path):
    got, game = _give(tmp_path, _save(LAND), "assign_scientist", facility=3499, scientist=1)
    assert got.ok and game.posted == [
        (projectcmd.ATTACH, {0x28: 83, 0x2c: 2, 0x30: 1, 0x34: 73, 0x38: 1})]
    got, game = _give(tmp_path, _save(_program(2, 3499, "land_facility", lead=3)), "assign_scientist",
                      facility=3499, scientist=1)
    assert got.ok, got.text
    assert game.posted[0] == (projectcmd.UNATTACH, {0x28: 73, 0x2c: 3, 0x30: 83, 0x34: 2})
    assert game.posted[1][0] == projectcmd.ATTACH


@pytest.mark.parametrize(("programs", "scientist", "why"), [
    (LAND, 2, "scientist 2 has no land skill, and a land facility needs a lead with it; free "
              "scientists with it: 1 (skill 2)"),
    (LAND, 8, "not one of your scientists; recruit_scientist brings them in first"),
    (BUSY, 3, "its lead can only be taken out first"),
    (LED, 1, "already leads"),
    (_program(2, 3499, "land_facility", dismantle=True), 1, "being dismantled (60 days left)"),
    (_program(2, 3499, "land_facility", lead=3, leaving=True), 1, "still leaving"),
    (LAND + _program(5, 11, "naval_facility", "sp_naval_sub", 1), 1, "works in another facility"),
    (_program(5, 11, "naval_facility"), 2, "no facility in province 3499; yours: 11 (naval_facility)"),
])
def test_1292_assign_refused_before_posting(tmp_path, programs, scientist, why):
    got, game = _give(tmp_path, _save(programs), "assign_scientist", facility=3499, scientist=scientist)
    assert not got.ok and why in got.text, got.text
    assert game.asked == []


def test_1292_remove_and_cancel(tmp_path):
    got, game = _give(tmp_path, _save(BUSY, _running()), "remove_scientist", facility=3499)
    assert got.ok and "10 days" in got.text
    assert game.posted == [(projectcmd.UNATTACH, {0x28: 73, 0x2c: 1, 0x30: 83, 0x34: 2})]
    got, game = _give(tmp_path, _save(BUSY, _running()), "cancel_special_project", project="sp_land_tank")
    assert got.ok and "points come back" in got.text
    assert game.posted == [(projectcmd.STOP, {0x28: 86, 0x2c: 20})]
    got, _game = _give(tmp_path, _save(BUSY, _running(iterations=1)), "cancel_special_project",
                       project="sp_land_tank")
    assert got.ok and "do not come back" in got.text


@pytest.mark.parametrize(("state", "project", "why"), [
    (2, "sp_land_tank", "being cancelled already"), (3, "sp_land_tank", "waits for a prototype reward"),
    (0, "sp_land_gun", "not under way; under way: sp_land_tank")])
def test_1292_cancel_refused_before_posting(tmp_path, state, project, why):
    got, game = _give(tmp_path, _save(BUSY, _running(state)), "cancel_special_project", project=project)
    assert not got.ok and why in got.text and game.asked == []


def test_1292_starting_a_project_that_is_being_cancelled_takes_it_back(tmp_path):
    got, game = _give(tmp_path, _save(BUSY, _running(2), land=0), projectcmd.ORDER, project="sp_land_tank")
    assert got.ok, got.text
    assert game.posted == [(projectcmd.START, {0x28: 83, 0x2c: 2, 0x30: 86, 0x34: 20})]


@pytest.mark.parametrize(("args", "save", "why"), [
    # the live refusal of 12-30: a lead without the skill
    ({"project": "sp_land_tank", "scientist": 2}, {"programs": LAND},
     "scientist 2 has no land skill"),
    ({"project": "sp_land_tank"}, {"programs": _program(2, 3499, "land_facility", lead=2)},
     "the lead scientist 2 of the facility in province 3499 has no land skill"),
    # no breakthrough_cost: one point of its own kind
    ({"project": "sp_land_tank"}, {"programs": LED, "land": 9999},
     "costs 1 land breakthrough point, you have 1.00"),
    ({"project": "sp_land_gun"}, {"programs": LED},
     "complete first: sp_land_tank; costs 2 land breakthrough points, you have 1.36"),
    ({"project": "sp_land_script"}, {"programs": LED, "land": 5000}, "costs 1 land breakthrough point"),
    ({"project": "sp_land_doc"}, {"programs": LED}, None),
    ({"project": "sp_land_tank"}, {"programs": _program(2, 3499, "land_facility", lead=1, leaving=True)},
     "is leaving"),
    ({"project": "sp_land_tank"}, {"programs": _program(2, 3499, "land_facility", lead=1, dismantle=True)},
     "being dismantled"),
    ({"project": "sp_land_tank"}, {"programs": LAND, "mine": (2,)},
     "none of your free scientists has it; recruit_scientist 8 has it, for up to 50 political power"),
])
def test_1292_a_start_that_cannot_pass_posts_nothing(tmp_path, args, save, why):
    save = dict(save)
    got, game = _give(tmp_path, _save(save.pop("programs"), **save), projectcmd.ORDER, **args)
    if why is None:                     # the save has no doctrine record: left to the game's check
        assert got.ok and game.asked == [projectcmd.START]
        return
    assert not got.ok and why in got.text, got.text
    assert game.asked == []


def test_1292_conditions_follow_the_dlc_branch(tmp_path):
    want = {"project": "sp_land_tank"}
    got, _game = _give(tmp_path, _save(LED), projectcmd.ORDER, dlcs=frozenset(), **want)
    assert got.ok                                               # else: t_old, known
    got, game = _give(tmp_path, _save(LED), projectcmd.ORDER, dlcs=frozenset({"Tanks"}), **want)
    assert not got.ok and "needs the technology t_new" in got.text and game.asked == []
    state = projectcmd.project_state(_save(LED), "GER")
    assert projectcmd.conditions(state, DEFS["sp_land_tank"], None) == (None, [])     # DLCs unknown
    both = {"conditions": 'if = { limit = { has_dlc = "Tanks" } FROM = { has_tech = a } } '
                          "else = { FROM = { has_tech = b } }"}
    assert projectcmd.conditions(state, both, None) == (False, ["the technology a or the technology b"])
    assert projectcmd.conditions(state, DEFS["sp_land_odd"], None)[0] is None


def test_1292_the_start_is_asked_again_while_the_attach_runs(tmp_path):
    got, game = _give(tmp_path, _save(LAND), projectcmd.ORDER, refuse={projectcmd.START: 2},
                      project="sp_land_tank", scientist=1)
    assert got.ok, got.text
    assert game.asked == [projectcmd.ATTACH] + [projectcmd.START] * 3


def test_1292_a_start_refused_after_the_attach_says_the_scientist_stays(tmp_path):
    got, game = _give(tmp_path, _save(LAND), projectcmd.ORDER, refuse={projectcmd.START: 99},
                      project="sp_land_tank", scientist=1)
    assert not got.ok and got.guard
    assert "scientist 1 is now the facility's lead" in got.text
    # with the lead already in place there is nothing to wait for: asked once
    got, game = _give(tmp_path, _save(LED), projectcmd.ORDER, refuse={projectcmd.START: 99},
                      project="sp_land_tank")
    assert game.asked == [projectcmd.START] and "now the facility's lead" not in got.text


def test_1292_static_layouts_post_nothing_without_unproven(tmp_path):
    static = cmdchannel.load_layouts()
    for command in {c for needs in projectcmd.ORDERS.values() for c in needs}:
        static["commands"][command]["status"] = "static"
    for name, args in (("recruit_scientist", {"scientist": 8}),
                       ("assign_scientist", {"facility": 3499, "scientist": 1})):
        got, game = _give(tmp_path, _save(LAND), name, unproven=False, layouts=static, **args)
        assert not got.ok and "switched off in this setup" in got.text and game.asked == []


def test_1292_the_view_says_what_can_start_and_who_can_be_recruited():
    out = projects_raids._screen_facts(S.SaveScan(_save(LAND)), None, "GER", DEFS,
                                       rows := [{"province": "3499"}])
    row = rows[0]
    assert row["can_start"] == ["sp_land_script"]
    assert set(row["can_start_if_this_holds"]) == {"sp_land_tank", "sp_land_doc", "sp_land_odd"}
    assert "complete first: sp_land_tank" in row["cannot_start_yet"]["sp_land_gun"]
    assert "sp_naval_sub" not in str(row) and "1 (skill 2)" in row["needs_lead"]
    assert out["recruit_cost_up_to_pp"] == 100 and [r["id"] for r in out["recruits"]] == [8, 9]
    assert out["recruits"][0]["skills"] == {"land": 1}


def test_1295_dismantle_and_abort(tmp_path):
    got, game = _give(tmp_path, _save(LED), "dismantle_facility", facility=3499)
    assert got.ok and game.posted == [(projectcmd.DISMANTLE, {0x28: 83, 0x2c: 2})]
    gone = _save(_program(2, 3499, "land_facility", dismantle=True))
    got, game = _give(tmp_path, gone, "dismantle_facility", facility=3499, abort=True)
    assert got.ok and game.posted == [(projectcmd.ABORT, {0x28: 83, 0x2c: 2})]
    for text, args, why in ((gone, {}, "60 days left"), (_save(LED), {"abort": True}, "not being dismantled"),
                            (_save(BUSY, _running()), {}, "cancel it first")):
        got, game = _give(tmp_path, text, "dismantle_facility", facility=3499, **args)
        assert not got.ok and why in got.text and game.asked == []
