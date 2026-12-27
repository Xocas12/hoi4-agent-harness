"""#946: an idle research slot wakes the model the game day it empties, from the live state line's
slot count and the probe's research lines, and clears when every slot is busy again."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness import alerts as A
from hoi4_harness.responder import Responder


def day(d: int, slots: int, *techs: str, tag: str = "GER") -> list[str]:
    stamp = f"[12:00:00][1940.6.{d}.12]: "
    return ([stamp + f"LLMB|v5|state|date=x|tag={tag}|pp=100|rslots={slots}|surr=0"]
            + [stamp + f"LLMB|v5|research|tag={tag}|id={t}" for t in techs])


def _owner(tag: str = "GER"):
    return SimpleNamespace(tag=tag, _date=lambda: "1940-06-01", interest=lambda: {tag},
                           _push=lambda *a, **k: None, _log=lambda *a: None)


def _alerts(owner, lines):
    return [a for a in Responder.line_alerts(owner, list(lines)) if a.kind == "research_idle"]


def test_946_an_empty_slot_wakes_with_how_many_and_what_runs():
    owner = _owner()
    assert _alerts(owner, day(1, 3, "infantry_weapons2", "radio", "gw_artillery")) == []
    (alert,) = _alerts(owner, day(2, 3, "infantry_weapons2", "radio") + day(3, 3, "radio"))
    assert alert.severity == A.WAKE
    assert alert.text == ("Alert strip: Idle research slot: 1 of 3 research slots have nothing to "
                          "research (running: infantry_weapons2, radio)")
    assert alert.game_date == "1940-06-02"
    # day 3 (two idle) is still the same icon: said once
    assert _alerts(owner, day(4, 3, "radio")) == []


def test_946_it_clears_when_every_slot_is_busy():
    owner = _owner()
    _alerts(owner, day(1, 2, "radio") + day(2, 2, "radio"))
    (clear,) = _alerts(owner, day(3, 2, "radio", "cas1") + day(4, 2, "radio", "cas1"))
    assert clear.text == "Alert strip cleared: Idle research slot (all 2 slots busy)"


def test_946_an_icon_up_at_the_first_reading_is_said_and_another_country_is_not_read():
    owner = _owner()
    (first,) = _alerts(owner, day(1, 2) + day(2, 2, "radio", "cas1"))
    assert "2 of 2 research slots have nothing to research (running: nothing)" in first.text
    assert _alerts(owner, day(3, 4, tag="ENG") + day(4, 4, tag="ENG")) == []
    # an unexpanded slot count is no reading
    blank = [x.replace("rslots=2", "rslots=[?llmb_rslots]") for x in day(5, 2) + day(6, 2)]
    assert _alerts(_owner(), blank) == []
