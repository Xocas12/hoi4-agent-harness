"""#1287: the faction's cryptology, counter-intelligence and operations posts. A free one is taken
by the faction screen's own command, one an ally holds is asked for; refused where the game would,
and offered only once each layout is confirmed."""

from __future__ import annotations

import copy
from pathlib import Path

import pytest

import test_1075_intelligence_orders as base
from hoi4_harness import cmdchannel, live_routes, spy_plan, tools
from test_1073_spy_live_check import live  # noqa: F401
from test_1075_intelligence_orders import LAY, Game, index, order, remember, route  # noqa: F401
from test_1237_spy_master import THREE, plain

ACTION = "CDiplomaticActionCommand"
TAKE = "NFactions::CUpdateIntelligenceAdvisorSlotCommand"
base.FACTORY.setdefault(int(LAY["commands"][ACTION]["ctor_rva"], 16), ACTION)
NUMBER = {"cryptology": 1, "counter_intelligence": 2, "operations": 3}


def save_with(a: dict) -> str:
    slots = ""
    for owner, advisor, since in a["posts"]:
        slots += ("\t\t\t{\n" + (f'\t\t\t\towner="{owner}"\n' if owner else "")
                  + (f"\t\t\t\tadvisor={advisor}\n" if advisor else "")
                  + (f'\t\t\t\tspymaster_change_date="{since}"\n' if since else "")
                  + '\t\t\t\tmodifier={\n\t\t\t\t\tname="Post"\n\t\t\t\t}\n\t\t\t}\n')
    text = plain(a).replace('\tname="Axis"\n}\n', '\tname="Axis"\n\tupgrades={\n\t\tslots={\n' + slots
                            + "\t\t}\n\t}\n}\nfaction_system={\n\tcountries={\n\t\t{\n\t\t\tindex=1\n"
                            f"\t\t\tdata={{\n\t\t\t\tinitiative={a.get('initiative', 2)}\n\t\t\t}}\n"
                            "\t\t}\n\t}\n}\n")
    assert "faction_system" in text
    if a.get("asked"):
        text = text.replace("\t\tdiplomacy={\n", "\t\tdiplomacy={\n\t\t\tproposed_diplo_action={\n"
                            f"\t\t\t\taction={a['asked']}\n\t\t\t\tindex=3\n\t\t\t}}\n", 1)
    return text


class Faction(Game):
    """GER and ITA's faction. ``answer``: what ITA does with a request."""

    answer = "yes"

    def do(self, name, v):
        posts = self.agency["posts"]
        if name == TAKE:
            posts[v["post"]] = ("GER", "", "1941.7.1.1")
            self.agency["initiative"] = self.agency.get("initiative", 2) - 1
        elif name == ACTION and self.answer == "yes":
            at = {"transfer_cryptology": 1, "transfer_counter_intelligence": 2,
                  "transfer_operations": 3}[v["action"]]
            posts[at] = ("GER", "", "1941.7.1.1")
        elif name == ACTION and self.answer == "listed":
            self.agency["asked"] = v["action"]
        elif name != ACTION:
            super().do(name, v)


@pytest.fixture(autouse=True)
def posts(monkeypatch):
    monkeypatch.setattr(base, "make_save", save_with)


def give(tmp_path, index, action, post, answer="yes", deaf=False, unproven=True,  # noqa: F811
         layouts=None, **kw):
    kw = {"upgrades": THREE, "posts": [("GER", "canaris", "1941.2.1.1"), ("", "", ""),
                                       ("ITA", "", "1940.12.1.1"), ("ITA", "", "1940.12.1.1")], **kw}
    game = Faction(tmp_path, **kw)
    game.answer, game.deaf = answer, deaf
    r = route(game, index, unproven=unproven, layouts=layouts)
    return r(order("run_agency", action=action, post=post)), game


@pytest.mark.parametrize("post", NUMBER)
def test_1287_a_free_post_is_taken_and_the_save_says_so(tmp_path, index, post):  # noqa: F811
    got, game = give(tmp_path, index, "take_faction_post", post,
                     posts=[("GER", "canaris", "1941.2.1.1"), *[("", "", "")] * 3])
    assert got.ok and f"{post} post is held by GER" in got.text and "1 (it was 2)" in got.text
    assert game.posted == [(TAKE, {"country": 1, "post": NUMBER[post]})]


@pytest.mark.parametrize("post", ["counter_intelligence", "operations"])
def test_1287_an_ally_is_asked_for_the_post_it_holds(tmp_path, index, post):  # noqa: F811
    got, game = give(tmp_path, index, "ask_for_faction_post", post)
    assert got.ok and "ITA gave you the post" in got.text
    assert game.posted == [(ACTION, {"action": f"transfer_{post}", "actor": 1, "target": 3,
                                     "country": 1})]


def test_1287_the_answer_is_told_only_as_far_as_the_save_shows_it(tmp_path, index):  # noqa: F811
    for name in "abc":
        (tmp_path / name).mkdir()
    got, _game = give(tmp_path / "a", index, "ask_for_faction_post", "operations", "listed")
    assert got.ok and "held by ITA" in got.text and "listed as made, and no answer shows" in got.text
    got, _game = give(tmp_path / "b", index, "ask_for_faction_post", "operations", "nothing")
    assert not got.ok and got.pending and "sent, not confirmed" in got.text
    got, game = give(tmp_path / "c", index, "take_faction_post", "cryptology", deaf=True)
    assert game.posted and not got.ok and got.pending and "held by nobody" in got.text


@pytest.mark.parametrize("action,post,kw,why", [
    ("take_faction_post", "operations", {}, "ITA holds your faction's operations post"),
    ("ask_for_faction_post", "cryptology", {}, "nobody holds your faction's cryptology post"),
    ("take_faction_post", "operations", {"posts": [("GER", "", "")] * 4}, "you hold your faction's"),
    ("ask_for_faction_post", "operations", {"posts": [("GER", "", "")] * 4}, "you hold your faction's"),
    ("take_faction_post", "spy_master", {}, "become_spy_master"),
    ("take_faction_post", "operations", {"posts": [("", "", "")]}, "has no operations post"),
    ("take_faction_post", "cryptology", {"upgrades": {"upgrade_passive_defense": 4}},
     "3 different agency upgrades and you have 1"),
    ("take_faction_post", "cryptology", {"initiative": 0.4}, "faction initiative and you have 0.4"),
    ("take_faction_post", "cryptology", {"initiative": 0}, "faction initiative and you have 0"),
    ("ask_for_faction_post", "operations",
     {"posts": [("", "", "")] * 3 + [("ITA", "", "1941.1.3.1")]}, "changed hands 179 days ago")])
def test_1287_a_post_is_refused_with_the_games_reason(tmp_path, index, action, post, kw, why):  # noqa: F811
    got, game = give(tmp_path, index, action, post, **kw)
    assert not got.ok and not got.pending and why in got.text, got.text
    assert not game.posted


def test_1287_a_subject_whose_autonomy_rules_it_out_is_refused(monkeypatch):
    w = spy_plan.World("GER", founded=True, upgrades=THREE, faction={"GER", "ITA"}, initiative=2.0,
                       posts=(spy_plan.Post(),) * 4, autonomy="autonomy_puppet")
    monkeypatch.setattr(spy_plan.S, "cached", lambda *a: {"autonomy_puppet"})
    take = {"action": "take_faction_post", "post": "operations"}
    for args in (take, {"action": "become_spy_master"}):
        with pytest.raises(spy_plan.Refused, match="autonomy level"):
            spy_plan.agency(args, w, object())
    w.autonomy = "autonomy_dominion"
    assert spy_plan.agency(take, w, object())[1] == {"post": 3}


@pytest.mark.parametrize("name", ["take_faction_post", "ask_for_faction_post", "operations_priority"])
def test_1287_offered_only_when_its_own_layout_may_be_posted(tmp_path, index, name):  # noqa: F811
    lay = copy.deepcopy(LAY)
    commands = lay["commands"]
    for entry in (*commands.values(), lay["ai_modules"]["intelligence"]):
        entry["status"] = "confirmed"
    own = {"take_faction_post": [commands[TAKE]],
           "ask_for_faction_post": [commands[ACTION]["actions"][a]
                                    for a in spy_plan.POST_REQUESTS.values()],
           "operations_priority": [commands["CSetCountryOperationsPriorityCommand"]]}[name]
    for entry in own:
        entry["status"] = "static"
    assert name in tools._removed("run_agency")["action"]                   # nothing opened it
    assert name not in tools._description("run_agency")
    game = Faction(tmp_path, upgrades=THREE, posts=[("", "", "")] * 4)
    assert name not in route(game, index, unproven=False, layouts=lay).master_orders()
    assert name in route(game, index, unproven=True, layouts=lay).master_orders()
    if name == "ask_for_faction_post":
        got, game = give(tmp_path, index, name, "operations", unproven=False, layouts=lay)
        assert not got.ok and "transfer_operations is not confirmed" in got.text and not game.posted
    for entry in own:
        entry["status"] = "confirmed"
    r = route(game, index, unproven=False, layouts=lay)
    live_routes.open_values("run_agency", "action", r.master_orders())
    assert name in tools.order_schema("run_agency")["properties"]["action"]["enum"]
    assert name in tools._description("run_agency")


def test_1287_the_recipes_carry_the_post_and_the_requests_seven_arguments():
    r = cmdchannel.recipe_for(TAKE, allow_static=True, class_tests=True, country=5, post=3)
    assert r.ctor_rva == 0x1C3FD90 and not r.flags & cmdchannel.FLAG_OBJECTS
    for action, ctor in (("transfer_cryptology", 0x11894D0),
                         ("transfer_counter_intelligence", 0x1189400),
                         ("transfer_operations", 0x11895A0)):
        r = cmdchannel.recipe_for(ACTION, allow_static=True, action=action, actor=5, target=7)
        assert r.args == (ctor, 120, 5, 7, 0x27A1440, 0x27A1470, 0x468)
        assert action not in cmdchannel.actions()               # not the decision desk's to send


V1B = Path("C:/dev/hoi4-rehearse/start-saves/v1b/V1B_1942-01-12.hoi4")


@pytest.mark.skipif(not V1B.is_file(), reason="needs the rig's save")
def test_1287_a_real_save_names_the_posts():
    w = spy_plan.world(V1B.read_text(encoding="utf-8", errors="replace"), "ITA")
    assert [p.owner for p in w.posts] == ["GER", "", "", "GER"]
    assert w.posts[3].advisor == "GER_reinhard_heydrich"


def test_1227_what_the_rig_runs_showed_is_offered_and_nothing_else(tmp_path, index):  # noqa: F811
    """P8R: a post taken, the seat and the operations post asked of an ally. P8ADV and P8ADV2: a post
    left, an advisor put in one. Not the other two posts' requests."""
    game = Faction(tmp_path, upgrades=THREE, posts=[("", "", "")] * 4)
    r = route(game, index, unproven=False)
    assert r.master_orders() == ("become_spy_master", "ask_for_spy_master", "take_faction_post",
                                 "ask_for_faction_post", "operations_priority",
                                 "appoint_post_advisor", "leave_faction_post")
    assert r.change_orders() == ("move", "auto_launch", "repeat")
    for post, seen in (("operations", True), ("cryptology", False), ("counter_intelligence", False)):
        assert r._asks(spy_plan.POST_REQUESTS[post]) is seen
