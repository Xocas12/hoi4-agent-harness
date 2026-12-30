"""#1293: the game's AI is held off a special project facility from the order that changes it until
the LLM's start shows in a save. The DLL's side of the hold is tests/test_1120_raid_ai_hold.py."""

from types import SimpleNamespace

import pytest

import test_1292_projects_screen as screen
from hoi4_harness import cmdchannel, projectcmd, responder

SITES = {int(h["site_rva"], 16): k for k, h in cmdchannel.load_layouts()["call_holds"].items()}
LAND, LED, BUSY, POOL = screen.LAND, screen.LED, screen.BUSY, screen.POOL
RUNS = screen._running()


class Game(screen.Game):
    """The screen's fake with the DLL's call holds: ``holds`` is what is held, in order of asking."""

    def __init__(self, folder, text, refuse=None, old_dll=False):
        super().__init__(folder, text, refuse)
        self.holds, self.log, self.old_dll, self.now = {}, [], old_dll, 0.0

    def post_wait(self, recipe, timeout=5.0, **kw):
        if recipe.flags != cmdchannel.FLAG_CALL_HOLD:
            before = len(self.posted)
            ack = super().post_wait(recipe, timeout, **kw)
            self.log += [name for name, _f in self.posted[before:]]
            return ack
        country, seconds, where, _off = recipe.args
        what = SITES[where & 0xFFFFFFFF]
        assert country == 7
        if self.old_dll:
            return cmdchannel.Ack(1, refused="another call is held already")
        self.holds[what] = seconds
        self.log.append(("hold" if seconds else "free", what))
        return cmdchannel.Ack(1, posted=True, line="LLMB|v5|dll|ack|seq=1|posted=1|patched=1|skipped=0"
                                                   f"|callhold={int(seconds > 0)}")

    def show(self, route, text, date):
        """A save the game or the harness wrote by itself, seen at the next tick."""
        self.text = text.replace('date="1939.1.1.1"', f'date="{date}.1"')
        screen.Game.post_wait(self, cmdchannel.recipe_for("CAutosave", allow_static=True))
        return route.keep_hold(date)

    def clock(self):
        self.now += 0.25
        return self.now


@pytest.fixture
def rig(tmp_path):
    def make(text, **kw):
        game = Game(tmp_path, text, **kw)
        route = projectcmd.ProjectRoute("GER", lambda: game, game.autosave, lambda: {"GER": 7},
                                        lambda: screen.DEFS, dlcs=frozenset(), unproven=True,
                                        clock=game.clock, sleep=lambda s: None, save_wait_s=5.0)
        return route, game
    return make


def _order(name, **args):
    return {"name": name, "arguments": args}


HELD = {"scientists": projectcmd.HOLD_LEASE_S, "project_start": projectcmd.HOLD_LEASE_S}


def test_1293_the_hold_is_on_before_the_first_command_and_ends_with_the_start_in_a_save(rig):
    route, game = rig(screen._save(LAND))
    got = route(_order(projectcmd.ORDER, project="sp_land_tank", scientist=1))
    assert got.ok and "until your start shows in a save, at the latest until 1939.1.31" in got.text
    assert game.log[:2] == [("hold", "scientists"), ("hold", "project_start")]
    assert game.log[2:] == [projectcmd.ATTACH, projectcmd.START] and game.holds == HELD
    assert game.show(route, screen._save(LAND), "1939.1.2") == []           # not there yet: still held
    assert game.holds == HELD
    said = game.show(route, screen._save(BUSY, RUNS), "1939.1.3")
    assert len(said) == 1 and "sp_land_tank runs there, led by scientist 1" in said[0]
    assert game.holds == {"scientists": 0, "project_start": 0} and not route.held
    assert route.keep_hold("1939.1.4") == []


def test_1293_nothing_is_held_for_an_order_that_changes_nothing(rig):
    route, game = rig(screen._save(LAND))
    assert not route(_order(projectcmd.ORDER, project="sp_land_gun", scientist=1)).ok
    assert route(_order("recruit_scientist", scientist=8)).ok
    assert game.holds == {} and not route.changes
    route, game = rig(screen._save(LED), refuse={projectcmd.START: 99})
    assert not route(_order(projectcmd.ORDER, project="sp_land_tank")).ok
    assert game.holds == {"scientists": 0, "project_start": 0} and not route.changes    # let go at once
    route, game = rig(screen._save(LAND), refuse={projectcmd.START: 99})
    got = route(_order(projectcmd.ORDER, project="sp_land_tank", scientist=1))
    assert not got.ok and game.holds == HELD and "at the latest until" in got.text      # a lead alone there


def test_1293_the_lease_is_renewed_and_the_hold_ends_after_thirty_days(rig):
    route, game = rig(screen._save(LED))
    assert route(_order("remove_scientist", facility=3499)).ok
    game.log.clear()
    assert route.keep_hold("1939.1.2") == [] and game.log == []                         # not due
    game.now += projectcmd.HOLD_RENEW_S
    assert route.keep_hold("1939.1.3") == []
    assert game.log == [("hold", "scientists"), ("hold", "project_start")]
    assert projectcmd.HOLD_LEASE_S > 2 * projectcmd.HOLD_RENEW_S
    assert route(_order("assign_scientist", facility=3499, scientist=3)).ok is False    # no skill
    said = route.keep_hold("1939.1.31")
    assert len(said) == 1 and "30 days" in said[0]
    assert game.holds == {"scientists": 0, "project_start": 0}


def test_1293_a_second_order_does_not_make_the_hold_longer(rig):
    route, game = rig(screen._save(LED))
    assert route(_order("remove_scientist", facility=3499)).ok
    game.text = screen._save(LAND).replace('"1939.1.1.1"', '"1939.1.20.1"')
    got = route(_order("assign_scientist", facility=3499, scientist=1))
    assert got.ok and "until 1939.1.31" in got.text


def test_1293_a_start_waits_for_a_cancelled_project_and_is_posted_when_the_facility_is_free(rig):
    route, game = rig(screen._save(BUSY, RUNS))
    assert route(_order("cancel_special_project", project="sp_land_tank")).ok
    stopping = screen._save(BUSY, screen._running(2))
    game.text = stopping
    # a start that could not pass then either is refused now
    got = route(_order(projectcmd.ORDER, project="sp_land_gun"))
    assert not got.ok and "complete first" in got.text and route.waiting is None
    got = route(_order(projectcmd.ORDER, project="sp_land_script"))
    assert got.ok and "about 1939.1.11" in got.text
    assert projectcmd.START not in game.log
    assert route.keep_hold("1939.1.9") == [] and projectcmd.START not in game.log
    game.text = stopping.replace('"1939.1.1.1"', '"1939.1.11.1"')           # not free yet: a day later
    assert route.keep_hold("1939.1.11") == [] and projectcmd.START not in game.log
    game.text = screen._save(LED).replace('"1939.1.1.1"', '"1939.1.12.1"')
    said = route.keep_hold("1939.1.12")
    assert game.log[-1] == projectcmd.START
    assert len(said) == 1 and "started by the projects screen's own command" in said[0]
    assert route.waiting is None and game.holds == HELD


def test_1293_the_llm_hears_that_a_facility_is_free(rig):
    route, game = rig(screen._save(BUSY, RUNS))
    assert route(_order("cancel_special_project", project="sp_land_tank")).ok
    said = game.show(route, screen._save(LED), "1939.1.12")
    assert len(said) == 1 and "province 3499 is free" in said[0] and "until 1939.1.31" in said[0]
    assert game.show(route, screen._save(LED), "1939.1.13") == [] and game.holds == HELD


def test_1293_an_older_dll_leaves_the_order_and_says_the_ai_may_be_first(rig):
    route, game = rig(screen._save(LAND), old_dll=True)
    got = route(_order("assign_scientist", facility=3499, scientist=1))
    assert got.ok and "it may fill an idle facility" in got.text and not route.held


def test_1293_an_earlier_save_ends_the_hold(rig):
    route, game = rig(screen._save(LED).replace('"1939.1.1.1"', '"1939.3.1.1"'))
    assert route(_order("remove_scientist", facility=3499)).ok
    assert "earlier save" in route.keep_hold("1939.1.5")[0] and not route.held


def test_1293_the_responder_wakes_the_llm_with_what_the_hold_says(monkeypatch):
    said, woke = [], []
    me = SimpleNamespace(tag="GER", _log=said.append, queue_plan=woke.append, _date=lambda: "1939.1.2")
    monkeypatch.setattr(projectcmd, "ROUTES", {})
    assert responder.Responder.project_hold_tick(me) is None
    route = SimpleNamespace(changes={}, held=False, keep_hold=lambda day: [f"free on {day}"])
    projectcmd.ROUTES["GER"] = route
    assert responder.Responder.project_hold_tick(me) is None                # nothing changes hands
    route.held = True
    responder.Responder.project_hold_tick(me).join(5)
    assert woke == [responder.GAME_NEWS + "free on 1939.1.2"] and "free on" in said[0]
