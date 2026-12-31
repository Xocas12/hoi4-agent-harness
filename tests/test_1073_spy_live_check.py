"""#1073 to #1076: the rig script that proves the intelligence orders judges by the save, not the ack:
an order the game acknowledged and did not carry out fails, and so does a hold the AI got past."""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import pytest

from hoi4_harness import cmdchannel, espionage, spy_plan
from hoi4_harness.savescan import SaveScan
from test_1075_intelligence_orders import Game, index, make_save, remember, route  # noqa: F401

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "spy_live_check.py"


@pytest.fixture(scope="module")
def live():
    spec = importlib.util.spec_from_file_location("spy_live_check", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


HOME = ("counter_intelligence", "GER", None)


class World(Game):
    """The fake game with a clock: a day passes at every look, and the AI acts when not held."""

    days, held, ai_leaks, stopped = 0, True, False, False

    def text(self) -> str:
        if not self.stopped:
            self.days += 1
        idle = next((o for o in self.agency["ops"] if o["state"] == "on_mission" and not o["mission"]),
                    None)
        idle = idle or next((o for o in self.agency["ops"] if o["mission"] == HOME), None)
        if idle and self.held and not self.ai_leaks and not self.deaf:
            idle["mission"] = HOME                      # #1339: the agency's own update
        if idle and (self.ai_leaks or not self.held) and self.days > 1:
            idle["mission"] = ("control_trade", "SWE", None)
        text = make_save(self.agency)
        return text.replace("1941.7.1.1", f"1941.{7 + self.days // 28}.{1 + self.days % 28}.1")


def session(live, tmp_path, index, **kw):  # noqa: F811
    game = World(tmp_path)
    for key, value in kw.items():
        setattr(game, key, value)
    calls = [0]

    def hold(tag, seconds):
        game.held = bool(seconds)
        calls[0] += 1
        return cmdchannel.Ack(1, posted=True, held=8, skipped=calls[0])
    said = []
    ticks = iter(range(0, 10 ** 6, 30))
    s = live.Session({"GER": route(game, index)}, game.text, hold, tmp_path / "out",
                     sleep=lambda x: None, clock=lambda: next(ticks), say=said.append)
    s.tags, s.said, s.game = {"GER"}, said, game
    s.save()
    return s


def mission(live, s):
    return s.step("mission", "GER", live.simple(
        s, "GER", "set_operative_mission", lambda x: live.doing(s, "GER", 101, "counter_intelligence"),
        operatives=[101], mission="counter_intelligence"))


def test_1073_a_step_passes_on_what_the_save_shows_and_leaves_its_evidence(live, tmp_path, index):  # noqa: F811
    s = session(live, tmp_path, index)
    assert mission(live, s)
    report = json.loads((tmp_path / "out" / "report.json").read_text(encoding="utf-8"))
    assert report["steps"]["mission"]["pass"] is True
    block, = (tmp_path / "out" / "steps").glob("01-mission.txt")
    assert "counter_intelligence" in block.read_text(encoding="utf-8")
    posted = len(s.game.posted)
    assert mission(live, s) and len(s.game.posted) == posted        # a passed step is not repeated


def test_1073_an_ack_alone_is_no_pass(live, tmp_path, index):  # noqa: F811
    s = session(live, tmp_path, index, deaf=True)
    assert not mission(live, s) and s.game.posted
    assert "sent, not confirmed" in s.said[-1] and (tmp_path / "out" / "FAIL_mission.hoi4").is_file()


def test_1074_the_held_month_and_the_release(live, tmp_path, index):  # noqa: F811
    s = session(live, tmp_path, index)
    assert s.step("quiet", "GER", live.undisturbed(s, "GER", 10)), s.said
    assert s.step("released", "GER", live.handed_back(s, "GER", 101, 3)), s.said
    assert "free under the hold until" in s.said[-1]


def test_1074_an_ai_that_gets_past_the_hold_fails_it(live, tmp_path, index):  # noqa: F811
    s = session(live, tmp_path, index)
    s.game.ai_leaks = True
    assert not s.step("quiet", "GER", live.undisturbed(s, "GER", 10))
    s.game.agency["ops"][1]["mission"] = None
    s.game.days = 0
    s.save()
    assert not s.step("released", "GER", live.handed_back(s, "GER", 101, 3))


def test_1073_a_stopped_clock_ends_the_session_with_the_reason(live, tmp_path, index):  # noqa: F811
    s = session(live, tmp_path, index, stopped=True)
    with pytest.raises(live.Stop, match="has not moved"):
        s.wait(5)


def test_1219_every_operative_on_offer_is_seen_whichever_list_the_save_has_it_in(index):  # noqa: F811
    """KaiserreduX's recruits are all in the second list; the recruit screen shows the lists as one."""
    text = make_save({**Game(Path(".")).agency})
    both = re.sub(r"recruitable_operatives=", "recruitable_operatives_not_to_spy_master=", text)
    assert set(spy_plan.world(both, "GER").recruits) == {200, 201}
    agency = {"intelligence_agency": SaveScan(both).country("GER", "intelligence_agency")}
    assert [o["id"] for o in espionage.read_agency(agency)["recruitable"]] == [200, 201]


def test_1074_the_held_days_count_from_the_last_order(live, tmp_path, index):  # noqa: F811
    s = session(live, tmp_path, index)
    live.quiet_from_here(s, "GER")
    s.wait(8)
    day_was = s.game.days
    assert s.step("quiet", "GER", live.undisturbed(s, "GER", 10)), s.said
    assert s.game.days - day_was <= 4                               # eight of the ten were waited already


def test_1073_a_step_left_out_is_not_a_pass(live, tmp_path, index):  # noqa: F811
    s = session(live, tmp_path, index)
    s.skip = {"mission"}
    assert not mission(live, s) and not s.game.posted
    assert s.report["steps"]["mission"]["skipped"] is True
    s.skip = set()
    assert mission(live, s)
