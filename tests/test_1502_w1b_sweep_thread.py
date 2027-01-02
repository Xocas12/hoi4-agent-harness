"""#1502 W1b: the game's daily raid read runs on its own thread, not in the responder's tick.

In W1b (livechecks/EDITW1B) the read ran once per tick, and SPR's tick was held by its plan jobs:
no read on 7.10 to 7.12, 7.14 to 7.15 and 7.17 to 7.25, so 558 (detected by 7.11) was first said
on 7.13, and both hits came from the save of 7.24, 6 and 7 days late. Here a plan job stays open
while the game's days go by: every day must still be read, each new raid must still wake the
LLM, and a launched raid that the game no longer shows must be told as ended on that day, never
as a hit: it may have failed or been stopped, and the result is the save's to say."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from hoi4_harness import deskcmd
from hoi4_harness import projects_raids as R
from hoi4_harness import responder as responder_mod

INDEX = SimpleNamespace(states={"41": SimpleNamespace(provinces=["3938"]),
                                "175": SimpleNamespace(provinces=["6832"])})

#: the DLL's answer each game day: raid:phase:type:by:province:state:prep:days (SPR is 5, USA 9)
_557 = "557:{}:nuclear_missile_strike:9:3938:41:223:0"
_558 = "558:{}:nuclear_missile_strike:9:6832:175:249:0"
DAYS = [
    ("1945-07-07", [_557.format(2)]),
    ("1945-07-08", [_557.format(2)]),
    ("1945-07-09", [_557.format(3)]),
    ("1945-07-10", [_557.format(3)]),
    ("1945-07-11", [_557.format(3), _558.format(2)]),      # 558 detected: said this day
    ("1945-07-12", [_557.format(4), _558.format(2)]),      # 557 launched
    ("1945-07-13", [_557.format(4), _558.format(3)]),
    ("1945-07-14", [_558.format(3)]),                      # 557 ended: said this day
]


class _Chan:
    def __init__(self, game):
        self.game, self.asked = game, []

    def post_wait(self, recipe, s):
        day = self.game.day
        self.asked.append(day)
        raids = ";".join(dict(DAYS)[day])
        return SimpleNamespace(line=f"LLMB|v5|dll|ack|seq=1|ctor=0x0|posted=0|guard=0|sweep=1|"
                                    f"found={len(dict(DAYS)[day])}|raids={raids}|check=wrapper|"
                                    "lax=1|us=400|paused=0|speed=3", refused=None, posted=False)


@pytest.fixture
def spr(tmp_path, monkeypatch):
    from test_baked_chat import World

    R.forget_raids()
    folder = tmp_path / "save games"
    folder.mkdir()
    game = SimpleNamespace(day=None)
    chan = _Chan(game)
    route = deskcmd.RaidRoute("SPR", lambda o, r=None: None, lambda: chan, folder / "autosave.hoi4",
                              lambda: {"SPR": 5, "USA": 9}, INDEX, unproven=True)
    # as cli._command_routes registers a country whose raids the LLM runs
    monkeypatch.setitem(deskcmd.RAID_WARNS, "SPR", route.read_saves)
    monkeypatch.setitem(deskcmd.RAID_SWEEPS, "SPR", route.sweep)
    R.SAVE_FED.add("SPR")
    monkeypatch.setattr(responder_mod, "RAID_SWEEP_S", 0.01)
    monkeypatch.setattr(responder_mod, "log_date", lambda path: game.day)
    w = World(tmp_path, monkeypatch, person="HAI", llm=("SPR", "USA"))
    prompts, release = [], threading.Event()

    def plan(text, session, **_):
        prompts.append(text)
        release.wait(60)                       # an LLM turn that takes minutes
        return {"rules": [], "summary": "hold"}

    r = w.responder("SPR", plan=plan)
    monkeypatch.setattr(r, "_game_log", lambda: tmp_path / "game.log")
    logged = []
    monkeypatch.setattr(r, "_log", lambda line: logged.append(line))
    woke = []
    real_wake = r.fast_wake
    monkeypatch.setattr(r, "fast_wake", lambda alerts: (real_wake(alerts), woke.extend(alerts))[0])
    yield SimpleNamespace(r=r, game=game, chan=chan, prompts=prompts, logged=logged, woke=woke,
                          release=release)
    release.set()
    r.close()
    R.forget_raids()
    R.SAVE_FED.discard("SPR")


def _until(test, s=10.0):
    end = time.monotonic() + s
    while time.monotonic() < end:
        if test():
            return True
        time.sleep(0.01)
    return False


def test_1502_w1b_every_day_is_read_and_woken_while_a_plan_job_runs(spr):
    spr.r.start_leases()
    assert any(t.name == "raidsweep-SPR" for t in threading.enumerate())
    spr.game.day = DAYS[0][0]
    assert _until(lambda: any(a.ident == "SPR:raid_detected:557" for a in spr.woke))
    job = threading.Thread(target=spr.r.run_pending_job, daemon=True)
    job.start()                                 # the plan turn for 557, held open
    assert _until(lambda: len(spr.prompts) == 1)
    assert "raid 557" in spr.prompts[0]
    for day, _raids in DAYS[1:]:
        spr.game.day = day
        assert _until(lambda day=day: any(f"incoming raids read for {day}:" in x
                                          for x in spr.logged)), f"no read on {day}"
    assert _until(lambda: len(spr.woke) >= 3)   # the wake follows the read's log line
    assert job.is_alive(), "the plan job ended early: the test did not hold the tick"
    assert sorted(set(spr.chan.asked)) == [d for d, _ in DAYS]          # every day, once
    # #1569: a day with a raid on us in progress (557 on 7.12 and 7.13) may be read again within
    # the day, so its end is told the day it ends; every other day is read once. The fake DLL
    # records the day when the answer is made, so a reread of 7.13 the test's day change
    # overtakes is recorded as 7.14 (macOS CI)
    launched = {"1945-07-12", "1945-07-13", "1945-07-14"}
    assert [d for d in spr.chan.asked if d not in launched] == [d for d, _ in DAYS if d not in launched]
    idents = [a.ident for a in spr.woke]
    assert idents.count("SPR:raid_detected:558") == 1
    assert [x for x in spr.logged if "read for 1945-07-11" in x][0].count("1 new") == 1
    assert idents == ["SPR:raid_detected:557", "SPR:raid_detected:558", "SPR:raid_ended:557"]
    ended = [a for a in spr.woke if a.kind == "raid_ended"][0]
    assert ended.game_date == "1945-07-14"
    assert "USA's nuclear_missile_strike raid 557 on province 3938" in ended.text
    assert "ended" in ended.text and "result follows" in ended.text
    assert " hit province" not in ended.text and "executed" not in ended.text
    spr.release.set()
    job.join(30)
    spr.r.run_pending_job()                     # the next turn: what came in meanwhile
    told = "\n".join(spr.prompts[1:])
    assert "raid 558" in told and "enemy raid ended" in told


def test_1502_w1b_the_result_still_comes_from_the_save_after_the_end_was_said(spr):
    R.ENDED_SAID.add(("SPR", "557"))           # the daily read said 557 ended
    before = {"557": {"victim": "SPR", "by": "USA", "phase": "IN_PROGRESS", "detected": True,
                      "type": "nuclear_missile_strike", "target": "province 3938",
                      "outcome": ""}}
    after = {"557": dict(before["557"], phase="ENDED", outcome="FAILURE")}
    alerts = R.raid_alerts(before, after, "SPR", "1945-07-24", incoming=True, own=False,
                           baseline=False)
    assert [a.kind for a in alerts] == ["got_raided"]
    assert "FAILURE" in alerts[0].text.upper()
