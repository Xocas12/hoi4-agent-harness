"""#1246: when an ally is the faction's spy master, the seat is asked for with the diplomacy
screen's own request; refused where the game would, and told no further than a save shows."""

from __future__ import annotations

import copy
import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest

import test_1075_intelligence_orders as base
from hoi4_harness import cli, cmdchannel, hooks, live_routes, spy_ops, spy_plan, spy_view, spycmd, tools
from hoi4_harness.baked import Delivery
from test_1073_spy_live_check import live  # noqa: F401
from test_1075_intelligence_orders import LAY, Game, index, order, remember, route  # noqa: F401
from test_1237_spy_master import THREE, save_with

ACTION = "CDiplomaticActionCommand"
base.FACTORY.setdefault(int(LAY["commands"][ACTION]["ctor_rva"], 16), ACTION)


def seat_save(a: dict) -> str:
    text = save_with(a)
    if a.get("since"):
        text = text.replace('\t\t\t\towner="ITA"\n', '\t\t\t\towner="ITA"\n\t\t\t\t'
                            f'spymaster_change_date="{a["since"]}"\n', 1)
    if a.get("asked"):
        text = text.replace("\t\tdiplomacy={\n", "\t\tdiplomacy={\n\t\t\tproposed_diplo_action={\n"
                            "\t\t\t\taction=transfert_spymaster\n\t\t\t\tindex=3\n\t\t\t}\n", 1)
    return text


class Ally(Game):
    """ITA holds the seat. ``answer``: what it does with the request the command sends."""

    answer = "yes"

    def do(self, name, v):
        if name != ACTION:
            return super().do(name, v)
        if self.answer == "yes":
            self.agency.update(seat="GER", initiative=self.agency["initiative"] - 1, since="1941.7.1.1")
        elif self.answer == "listed":
            self.agency["asked"] = True


@pytest.fixture(autouse=True)
def seats(monkeypatch):
    monkeypatch.setattr(base, "make_save", seat_save)


def ask(tmp_path, index, answer="yes", unproven=True, layouts=None, **kw):  # noqa: F811
    game = Ally(tmp_path, **{"upgrades": THREE, "seat": "ITA", "since": "1940.12.1.1",
                             "initiative": 2, **kw})
    game.answer = answer
    r = route(game, index, unproven=unproven, layouts=layouts)
    return r(order("run_agency", action="ask_for_spy_master")), game


def test_1246_the_ally_is_asked_with_the_screens_own_request(tmp_path, index):  # noqa: F811
    got, game = ask(tmp_path, index)
    assert got.ok and "ITA gave you the seat" in got.text
    (name, values), = game.posted
    assert name == ACTION
    assert values == {"action": "transfert_spymaster", "actor": 1, "target": 3, "country": 1}


def test_1246_the_answer_is_told_only_as_far_as_the_save_shows_it(tmp_path, index):  # noqa: F811
    got, _game = ask(tmp_path, index, answer="listed")
    assert got.ok and "ITA holds the seat; your request is listed as made, and no answer shows" in got.text
    (tmp_path / "b").mkdir()
    got, _game = ask(tmp_path / "b", index, answer="nothing")
    assert not got.ok and got.pending and "sent, not confirmed" in got.text
    assert "ITA holds the seat" in got.text and "no answer" not in got.text


@pytest.mark.parametrize("kw,why", [
    (dict(seat="GER"), "spy master already"),
    (dict(seat=""), "the seat is empty (become_spy_master)"),
    (dict(upgrades={"upgrade_passive_defense": 4}), "3 different agency upgrades and you have 1"),
    (dict(initiative=0.05), "costs 1 faction initiative and you have 0.05"),
    (dict(since="1941.1.3.1"), "took the seat 179 days ago")])
def test_1246_the_request_is_refused_where_the_game_would(tmp_path, index, kw, why):  # noqa: F811
    got, game = ask(tmp_path, index, **kw)
    assert not got.ok and not got.pending and why in got.text and not game.posted


def test_1246_no_faction_no_request():
    text = seat_save(base.agency(upgrades=THREE)).replace('members={ "GER" "ITA" }', 'members={ "ITA" }')
    with pytest.raises(spy_plan.Refused, match="you are in no faction"):
        spy_plan.agency({"action": "ask_for_spy_master"}, spy_plan.world(text, "GER"), None)


def test_1246_a_confirmed_command_does_not_confirm_this_request(tmp_path, index):  # noqa: F811
    """Its own status counts: another action posted by the same command proves nothing about it."""
    lay = copy.deepcopy(LAY)
    for entry in (*lay["commands"].values(), lay["ai_modules"]["intelligence"]):
        entry["status"] = "confirmed"
    lay["commands"][ACTION]["actions"]["transfert_spymaster"]["status"] = "static"
    got, game = ask(tmp_path, index, unproven=False, layouts=lay)
    assert not got.ok and "transfert_spymaster is not confirmed" in got.text and not game.posted
    with pytest.raises(ValueError, match="transfert_spymaster is static, not confirmed"):
        cmdchannel.recipe_for(ACTION, layouts=lay, action="transfert_spymaster", actor=5, target=7)
    assert cmdchannel.recipe_for(ACTION, layouts=lay, action="non_aggression_pact", actor=5, target=7)
    lay["commands"][ACTION]["actions"]["transfert_spymaster"]["status"] = "confirmed"
    (tmp_path / "b").mkdir()
    assert ask(tmp_path / "b", index, unproven=False, layouts=lay)[0].ok


@pytest.mark.parametrize("unproven,own,offered", [
    (False, "static", False), (True, "static", True), (False, "confirmed", True)])
def test_1246_the_request_is_offered_by_its_own_status(tmp_path, monkeypatch, unproven, own, offered):
    """The command confirmed and the request static, as after ORDERS_1942: by default the LLM is not
    offered it, a call that names it is refused, and nothing is posted."""
    lay = copy.deepcopy(LAY)
    for entry in (*lay["commands"].values(), lay["ai_modules"]["intelligence"]):
        entry["status"] = "confirmed"
    lay["commands"][ACTION]["actions"]["transfert_spymaster"]["status"] = own
    monkeypatch.setattr(live_routes, "_COMMAND", set())
    monkeypatch.setattr(live_routes, "_REPLACED", {})
    monkeypatch.setattr(live_routes, "_OPENED", set())
    monkeypatch.setattr(cmdchannel, "load_layouts", lambda *a, **k: lay)
    monkeypatch.setattr(spycmd.Holder, "start", lambda self: None)
    delivery = Delivery("GER", None, enabled=False, queue=False)
    args = SimpleNamespace(command_route="intelligence-unproven" if unproven else "intelligence",
                           game_dir=str(tmp_path))
    link = SimpleNamespace(channel=lambda: None, dll=Path("x.dll"))
    monkeypatch.setattr(cli, "_command_link", lambda *a: link)
    cli._command_routes(args, "GER", delivery, None, tmp_path, tmp_path, lambda line: None)
    assert "run_agency" in delivery.command_routes
    enum = tools.order_schema("run_agency")["properties"]["action"]["enum"]
    assert ("ask_for_spy_master" in enum) is offered and "become_spy_master" in enum
    assert ("ask_for_spy_master" in tools._description("run_agency")) is offered
    wrong = tools.validate("run_agency", {"action": "ask_for_spy_master"})
    assert (not wrong) is offered
    if not offered:
        assert "not confirmed" in wrong[0]


def test_1227_a_request_the_rig_saw_is_posted_and_opens_no_other(tmp_path, index):  # noqa: F811
    """The shipped layouts: the command stays static for the desk's own eight requests."""
    assert LAY["commands"][ACTION]["status"] == "static"
    got, game = ask(tmp_path, index, unproven=False)
    assert got.ok and "ITA gave you the seat" in got.text and len(game.posted) == 1
    for action in ("docking_rights", "offer_join_faction", "transfer_cryptology"):
        with pytest.raises(ValueError, match="static, not confirmed"):
            cmdchannel.recipe_for(ACTION, action=action, actor=5, target=7)
    lay = copy.deepcopy(LAY)
    lay["commands"][ACTION]["status"] = "unsafe"
    (tmp_path / "b").mkdir()
    got, game = ask(tmp_path / "b", index, unproven=False, layouts=lay)
    assert not got.ok and not game.posted


def test_1246_the_recipe_carries_the_id_and_never_zero():
    r = cmdchannel.recipe_for(ACTION, allow_static=True, action="transfert_spymaster", actor=5, target=7)
    assert r.args == (0x1189670, 120, 5, 7, 0x27A1440, 0x27A1470, 0x468, 0x165)
    assert "transfert_spymaster" not in cmdchannel.actions()        # not the decision desk's to send
    lay = copy.deepcopy(LAY)
    lay["commands"][ACTION]["actions"]["transfert_spymaster"]["id"] = "0x0"
    with pytest.raises(ValueError, match="names no request"):
        cmdchannel.recipe_for(ACTION, layouts=lay, allow_static=True, action="transfert_spymaster",
                              actor=5, target=7)


def test_1246_the_other_requests_are_packed_byte_for_byte_as_before():
    """The digest was taken from the code before the eighth argument existed."""
    seen = hashlib.sha256()
    for action in ("non_aggression_pact", "offer_military_access", "offer_join_faction",
                   "military_access", "docking_rights", "air_base_access", "offer_docking_rights",
                   "offer_air_base_access"):
        r = cmdchannel.recipe_for(ACTION, allow_static=True, action=action, actor=5, target=7)
        assert len(r.args) == 7
        seen.update(r.pack(1))
    assert seen.hexdigest() == "9f7f3abb316cae95c92659c77d2fb9f093fdf690d9326d15372e769a8834d1fc"


@pytest.mark.parametrize("kw,want", [(dict(seat="ITA", since="1940.12.1.1"), "ITA since 1940.12.1.1"),
                                     (dict(seat=""), "nobody: the seat is empty")])
def test_1246_the_view_names_the_holder(index, monkeypatch, kw, want):  # noqa: F811
    monkeypatch.setattr(spy_view, "read", lambda ctx: (
        spy_plan.world(ctx._text, "GER"), spy_ops.board(ctx._text, "GER")))
    ctx = hooks.ViewContext(index, "GER", "SOV", None, None, _text=seat_save(base.agency(**kw)))
    assert spy_view.overview(ctx)["faction_spy_master"] == want


@pytest.mark.parametrize("answer", ["yes", "listed", "nothing"])
def test_1246_the_rig_step_passes_only_on_a_seat_handed_over(live, tmp_path, index, answer):  # noqa: F811
    game = Ally(tmp_path, upgrades=THREE, seat="ITA", since="1940.12.1.1", initiative=2)
    game.answer, looks = answer, iter(range(10 ** 6))

    def save(_channel=None):
        n = next(looks)
        return seat_save(game.agency).replace("1941.7.1.1", f"1941.{7 + n // 28}.{1 + n % 28}.1", 1)
    s = live.Session({"GER": route(game, index)}, save,
                     lambda tag, seconds: cmdchannel.Ack(1, posted=True, held=8, skipped=1),
                     tmp_path / "out", sleep=lambda x: None, say=lambda line: None)
    s.tags = {"GER"}
    s.save()
    assert s.step("handover", "GER", live.ask_for_seat(s, "GER", 5)) is (answer == "yes")
    says = s.report["steps"]["handover"]["says"]
    assert ("initiative 2 -> 1" in says) is (answer == "yes")
    assert ("listed in the save: True" in says) is (answer == "listed")
    kept = {p.name for p in (tmp_path / "out" / "steps").glob("handover-*")}
    assert {"handover-before-GER.txt", "handover-asked-ITA.txt"} <= kept
