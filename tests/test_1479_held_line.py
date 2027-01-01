"""#1479: an LLM whose line to the person is held back is told at once, and to decide itself: nobody
will answer it. Nothing here touches a game."""

from __future__ import annotations

from hoi4_harness import cmdchannel, deskcmd
from hoi4_harness import responder as R
from test_397_rehearsal6_chat import _ger, _quick_quiet
from test_1329_request_kinds import FRA, alone  # noqa: F401 - a fixture

ASKS = "Germany calls us into its war. I advise refusing, and I'm waiting for your word."


def _plan(said):
    def plan(text, session, **_):
        said.append(text)
        return {"rules": [], "summary": "", "messages": [{"to": "person", "text": ASKS}]}
    return plan


def _country(tmp_path, monkeypatch, said):
    _w, _clock, _news, ger = _ger(tmp_path, monkeypatch, _quick_quiet, start=1_797_648_073.0)
    ger.plan_session.script = _plan(said)
    ger.threaded = False                                    # the queued turn stays to be looked at
    return ger


def test_1479_a_held_line_queues_a_turn_that_says_so(tmp_path, monkeypatch):
    said = []
    ger = _country(tmp_path, monkeypatch, said)
    assert ger.plan_job(R.Job(reasons=["GER was called to arms"])).sent == []
    job = ger._take_job()
    reason, = job.reasons
    assert ASKS in reason and "No answer will come" in reason and "decide it yourself now" in reason
    assert not R._can_wait(job)                             # at once: it does not gather
    ger.plan_job(job)
    assert ASKS in said[1]                                  # and the turn's prompt has it


def test_1479_a_second_held_line_waits_for_the_next_turn(tmp_path, monkeypatch):
    ger = _country(tmp_path, monkeypatch, [])
    ger.plan_job(R.Job(reasons=["a look"]))
    ger.plan_job(ger._take_job())                           # the turn about it writes to them again
    assert ger._take_job() is None                          # no chain of turns
    ger.queue_plan("the month ended")
    told, month = ger._take_job().reasons
    assert told.startswith(R.HELD_LINE) and month == "the month ended"
    ger.queue_plan("another")
    assert ger._take_job().reasons == ["another"]           # told once


def test_1479_the_waiting_requests_are_named(tmp_path, monkeypatch, alone):  # noqa: F811
    game, route = alone
    game.sends("offer_docking_rights", 7, sender=FRA)
    route.watch("1942-02-01")
    ger = _country(tmp_path, monkeypatch, [])
    monkeypatch.setattr(deskcmd, "REQUEST_HOLDS", {"GER": route})
    ger.plan_job(R.Job(reasons=["a look"]))
    assert "FRA's offer_docking_rights, id 7" in ger._take_job().reasons[0]
    game.said = [cmdchannel.HeldRequest(2, FRA, 0, 4713, 7, 2)]
    route.watch("1942-02-01")
    assert route.unanswered() == ""


def test_1479_a_line_the_person_asked_for_still_goes_out(tmp_path, monkeypatch):
    ger = _country(tmp_path, monkeypatch, [])
    kept = ger._plan_lines_to_person([{"to": "person", "text": ASKS}], R.Job(reply_to=["person"]), 10**9)
    assert kept == [{"to": "person", "text": ASKS}] and ger._take_job() is None
