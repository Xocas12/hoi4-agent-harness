"""#1300: an advisor of ours is put in a faction intelligence post we hold, or the post is given up. The
DLL's own lookup is tested against a stand-in engine in test_1073_intelligence_commands.py."""

from __future__ import annotations

import copy
from pathlib import Path
from types import SimpleNamespace

import pytest

import test_1075_intelligence_orders as base
import test_1287_faction_posts as posts
from hoi4_harness import cmdchannel, live_routes, spy_plan, tools
from test_1075_intelligence_orders import LAY, index, order, remember, route  # noqa: F401
from test_1237_spy_master import THREE

PUT = "NFactions::CUpdateIntelligenceAdvisorSlotCommand"
TAKE_OUT = "NFactions::CRemoveIntelligenceAdvisorFromSlotCommand"
base.FACTORY.setdefault(int(LAY["commands"][TAKE_OUT]["factory_rva"], 16), TAKE_OUT)
SPY = "head_of_intelligence"
#: id: (token, slot, idea, trait)
CAST = {1: ("GER_wilhelm_canaris", "political_advisor", "GER_wilhelm_canaris", SPY),
        2: ("GER_hans_oster", "political_advisor", "oster_idea", SPY),
        3: ("GER_hanns_kerrl", "political_advisor", "GER_hanns_kerrl", SPY),
        4: ("GER_fritz_todt", "political_advisor", "todt", "GER_reich_engineer"),
        5: ("GER_a_theorist", "theorist", "GER_a_theorist", SPY),
        6: ("ENG_alan_turing", "political_advisor", "eng_alan_turing", SPY)}
OURS, HIRED = (1, 2, 3, 4, 5), 3


def save_with(a: dict) -> str:
    text = posts.save_with(a)
    block = "\t\tcharacters={\n" + "".join(
        f"\t\t\tcharacter_status={{\n\t\t\t\tcharacter={{ id={i} type=73 }}\n\t\t\t\tadvisor=yes\n\t\t\t}}\n"
        for i in OURS) + (f"\t\t\tappointed_advisors={{\n\t\t\t\t{{\n\t\t\t\t\tslot=\"political_advisor\"\n"
                          f"\t\t\t\t\tcharacter={{ id={HIRED} type=73 }}\n\t\t\t\t}}\n\t\t\t}}\n\t\t}}\n")
    text = text.replace("\t\tdiplomacy={\n", block + "\t\tdiplomacy={\n", 1)
    people = "".join(
        f'\t\tcharacter={{\n\t\t\tid={{ id={i} type=73 }}\n\t\t\ttoken="{token}"\n\t\t\tadvisors={{\n'
        f'\t\t\t\tadvisor={{\n\t\t\t\t\tslot="{slot}"\n\t\t\t\t\tidea_token="{idea}"\n'
        f'\t\t\t\t\ttraits={{\n"{trait}"\n\t\t\t\t\t}}\n\t\t\t\t}}\n\t\t\t}}\n\t\t}}\n'
        for i, (token, slot, idea, trait) in CAST.items())
    return text.replace('checksum="abc"\n', f'character_manager={{\n\tdatabase={{\n{people}\t}}\n}}\n'
                                            'checksum="abc"\n')


class Seats(posts.Faction):
    def do(self, name, v):
        held = self.agency["posts"]
        if name in (PUT, TAKE_OUT):
            owner, _who, since = held[v["post"]]
            if name == TAKE_OUT:            # P8ADV: the whole post goes
                held[v["post"]] = ("", "", "")
                return
            who = next((t for t, _s, idea, _tr in CAST.values() if idea == v.get("advisor")), "")
            held[v["post"]] = (owner, who, since)
        else:
            super().do(name, v)


@pytest.fixture(autouse=True)
def cast(monkeypatch):
    monkeypatch.setattr(base, "make_save", save_with)
    cached = spy_plan.S.cached
    monkeypatch.setattr(spy_plan.S, "cached", lambda idx, key, build: frozenset({SPY})
                        if key == "post_traits" else cached(idx, key, build))


def give(tmp_path, index, action, post, deaf=False, unproven=True, layouts=None, **args):  # noqa: F811
    game = Seats(tmp_path, upgrades=THREE, posts=[
        ("GER", "GER_wilhelm_canaris", "1941.6.1.1"), ("GER", "", "1941.6.1.1"),
        ("ITA", "", "1940.12.1.1"), ("", "", "")])
    game.deaf = deaf
    r = route(game, index, unproven=unproven, layouts=layouts)
    return r(order("run_agency", action=action, post=post, **args)), game


@pytest.mark.parametrize("asked", ["oster_idea", "GER_hans_oster"])
@pytest.mark.parametrize("post,number", [("cryptology", 1), ("spy_master", 0)])
def test_1300_an_advisor_is_put_in_a_post_we_hold(tmp_path, index, asked, post, number):  # noqa: F811
    got, game = give(tmp_path, index, "appoint_post_advisor", post, advisor=asked)
    assert got.ok and "held by GER with GER_hans_oster" in got.text, got.text
    assert game.posted == [(PUT, {"country": 1, "post": number, "advisor": "oster_idea"})]
    assert game.agency.get("initiative", 2) == 2


def test_1300_the_remove_command_gives_up_the_post_and_says_so(tmp_path, index):  # noqa: F811
    got, game = give(tmp_path, index, "leave_faction_post", "cryptology", unproven=False)
    assert got.ok and "cryptology post is held by nobody; you have" in got.text, got.text
    assert game.posted == [(TAKE_OUT, {"country": 1, "post": 1})]
    assert "gives up a post" in tools.SPY_MASTER_NOTES["leave_faction_post"]
    (tmp_path / "b").mkdir()
    got, _game = give(tmp_path / "b", index, "leave_faction_post", "cryptology", deaf=True)
    assert not got.ok and got.pending


def test_1300_a_save_that_does_not_show_it_is_no_success(tmp_path, index):  # noqa: F811
    got, _game = give(tmp_path, index, "appoint_post_advisor", "cryptology", deaf=True,
                      advisor="oster_idea")
    assert not got.ok and got.pending and "sent, not confirmed" in got.text


@pytest.mark.parametrize("action,post,advisor,why", [
    ("appoint_post_advisor", "counter_intelligence", "oster_idea", "ITA holds your faction's"),
    ("appoint_post_advisor", "operations", "oster_idea", "nobody holds your faction's operations"),
    ("leave_faction_post", "counter_intelligence", "", "ITA holds your faction's"),
    ("leave_faction_post", "operations", "", "nobody holds your faction's"),
    ("leave_faction_post", "spy_master", "", "post is one of cryptology"),
    ("appoint_post_advisor", "cryptology", "GER_wilhelm_canaris", "is in the spy_master post already"),
    ("appoint_post_advisor", "cryptology", "GER_hanns_kerrl", "one of your hired advisors"),
    ("appoint_post_advisor", "cryptology", "todt", "has no trait for an intelligence post; those who "
                                                   "may take one: oster_idea"),
    ("appoint_post_advisor", "cryptology", "GER_a_theorist", "is not a political advisor of yours"),
    ("appoint_post_advisor", "cryptology", "eng_alan_turing", "is not a political advisor of yours"),
    ("appoint_post_advisor", "navy", "oster_idea", "post is one of spy_master, cryptology")])
def test_1300_the_refusal_says_the_games_reason(tmp_path, index, action, post, advisor, why):  # noqa: F811
    got, game = give(tmp_path, index, action, post, advisor=advisor)
    assert not got.ok and not got.pending and why in got.text, got.text
    assert not game.posted


def test_1300_the_traits_come_from_the_last_define(tmp_path):
    one, two = tmp_path / "a.lua", tmp_path / "b.lua"
    one.write_text('NFactions = {\nFACTION_INTELLIGENCE_ALLOWED_ADVISOR_TRAIT = { -- "no"\n\t"spymaster",\n'
                   '\t"head_of_intelligence" },\n}', encoding="utf-8")
    idx = SimpleNamespace(playset=SimpleNamespace(layered=lambda *a: [one]))
    assert spy_plan._post_traits(idx) == {"spymaster", "head_of_intelligence"}
    two.write_text('NDefines.NFactions.FACTION_INTELLIGENCE_ALLOWED_ADVISOR_TRAIT = { "mine" }',
                   encoding="utf-8")
    idx.playset.layered = lambda *a: [one, two]
    assert spy_plan._post_traits(idx) == {"mine"}


@pytest.mark.parametrize("name", ["appoint_post_advisor", "leave_faction_post"])
def test_1300_offered_only_when_its_own_layout_may_be_posted(tmp_path, index, name):  # noqa: F811
    """The post command proven without an advisor does not open naming one."""
    lay = copy.deepcopy(LAY)
    for entry in (*lay["commands"].values(), lay["ai_modules"]["intelligence"]):
        entry["status"] = "confirmed"
    own = lay["commands"][PUT]["objects"][0] if name == "appoint_post_advisor" else \
        lay["commands"][TAKE_OUT]
    own["status"] = "static"
    assert name in tools._removed("run_agency")["action"]
    game = Seats(tmp_path, upgrades=THREE, posts=[("GER", "", "")] * 4)
    r = route(game, index, unproven=False, layouts=lay)
    assert name not in r.master_orders() and "take_faction_post" in r.master_orders()
    got, game = give(tmp_path, index, name, "cryptology", unproven=False, layouts=lay,
                     advisor="oster_idea")
    # the route says its orders are switched off (#1359); a value the route withholds keeps
    # live_routes' own reason
    assert not got.ok and not game.posted
    assert "switched off in this setup" in got.text or "not confirmed for this game build" in got.text
    assert name in route(game, index, unproven=True, layouts=lay).master_orders()
    own["status"] = "confirmed"
    r = route(game, index, unproven=False, layouts=lay)
    live_routes.open_values("run_agency", "action", r.master_orders())
    assert name in tools.order_schema("run_agency")["properties"]["action"]["enum"]
    assert name in tools._description("run_agency")


def test_1300_the_recipe_names_the_advisor_and_its_slot():
    r = cmdchannel.recipe_for(PUT, allow_static=True, class_tests=True, country=5, post=3, advisor="todt")
    assert r.flags & cmdchannel.FLAG_OBJECTS and r.blob.endswith(b"todt\0political_advisor\0")
    assert r.args[1] & 0xFF == cmdchannel.OBJ_ADVISOR and r.args[1] >> 24 & 0xFF == 0x28


V1B = Path("C:/dev/hoi4-rehearse/start-saves/v1b/V1B_1942-01-12.hoi4")


@pytest.mark.skipif(not V1B.is_file(), reason="needs the rig's save")
def test_1300_a_real_save_tells_the_hired_from_those_in_a_post():
    """As #1238 counts them: Canaris and Heydrich sit in posts and take no hire slot."""
    w = spy_plan.world(V1B.read_text(encoding="utf-8", errors="replace"), "GER")
    assert w.hired == {"GER_franz_seldte", "GER_hanns_kerrl"}
    assert {w.posts[0].advisor, w.posts[3].advisor} <= {a.name for a in w.advisors.values()}
