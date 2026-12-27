"""#832 (perception package P1): the alert strip's top-bar alerts wake the LLM country when an icon
would appear and when it clears, from the live state line, once per change."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hoi4_harness import alerts as alerts_mod
from hoi4_harness import topbar_alerts
from hoi4_harness.responder import Responder

HEAD = "[12:00:00][1940.6.{d}.12]: LLMB|v5|state|date=x|tag={tag}|pp=120|stab=72|ws=64|civ=40|mil=60|doc=10"
CALM = {"fuel_k": "400", "max_fuel_k": "800", "fuelr": "50", "avail_civ": "0", "avail_mil": "0",
        "avail_doc": "0", "mpf_k": "500", "dep_k": "1000", "mpf_over": "0",
        **{f"rs_{r}": "5" for r in topbar_alerts.RESOURCES}}


def _line(day: int, tag: str = "GER", **change) -> str:
    fields = {**CALM, **{k: str(v) for k, v in change.items()}}
    return HEAD.format(d=day, tag=tag) + "".join(f"|{k}={v}" for k, v in fields.items())


def _fake(tag: str = "GER"):
    return SimpleNamespace(tag=tag, _date=lambda: "1940-06-01", interest=lambda: {tag},
                           _push=lambda *a, **k: None, _log=lambda *a: None)


def _feed(owner, *lines):
    return [a for a in Responder.line_alerts(owner, list(lines)) if a.kind == "topbar"]


CASES = [  # name, the change that raises it, severity on appearing
    ("out_of_fuel", {"fuel_k": "0.4", "fuelr": "0"}, alerts_mod.URGENT),
    ("idle_civ", {"avail_civ": "3"}, alerts_mod.WAKE),
    ("idle_mil", {"avail_mil": "2"}, alerts_mod.WAKE),
    ("idle_doc", {"avail_doc": "1"}, alerts_mod.WAKE),
    ("few_manpower", {"mpf_k": "100"}, alerts_mod.WAKE),
    ("short_oil", {"rs_oil": "-12"}, alerts_mod.WAKE),
    ("short_chromium", {"rs_chromium": "-1"}, alerts_mod.WAKE),
]


@pytest.mark.parametrize("name,change,severity", CASES, ids=[c[0] for c in CASES])
def test_832_each_alert_appears_once_and_clears_once(name, change, severity):
    me = _fake()
    assert _feed(me, _line(1)) == []                               # calm: no icon, nothing said
    up = [a for a in _feed(me, _line(2, **change), _line(3, **change)) if name in a.ident]
    assert [a.ident for a in up] == [f"topbar|{name}|on"]           # once, not a line each
    assert up[0].severity == severity and up[0].text.startswith("Alert strip: ")
    assert up[0].game_date == "1940-06-02" and up[0].tag == "GER"
    down = [a for a in _feed(me, _line(4), _line(5)) if name in a.ident]
    assert [a.ident for a in down] == [f"topbar|{name}|off"]
    assert down[0].severity == alerts_mod.WAKE and down[0].text.startswith("Alert strip cleared: ")
    # both wake the model through the debounce
    assert alerts_mod.Debounce().wake(up + down) == up + down


def test_832_low_fuel_opens_under_25_and_stays_open_until_over_35():
    me = _fake()
    _feed(me, _line(1))
    up = _feed(me, _line(2, fuelr=24, fuel_k=192))
    assert [a.ident for a in up] == ["topbar|low_fuel|on"] and "fuel 192k of 800k, 24%" in up[0].text
    assert _feed(me, _line(3, fuelr=30, fuel_k=240)) == []        # inside the buffer: still open
    assert [a.ident for a in _feed(me, _line(4, fuelr=36, fuel_k=288))] == ["topbar|low_fuel|off"]


def test_832_an_icon_already_up_at_the_first_reading_is_said():
    found = _feed(_fake(), _line(1, avail_mil=4))
    assert [a.ident for a in found] == ["topbar|idle_mil|on"] and "4 military factories idle" in found[0].text


def test_832_an_older_mods_line_and_another_countrys_line_raise_nothing():
    me = _fake()
    old = HEAD.format(d=1, tag="GER") + "|mp=1234000"
    broken = HEAD.format(d=2, tag="GER") + "|fuel_k=[?llmb_fuel_k]|avail_civ=[?llmb_avail_civ]|rs_oil=[?x]"
    assert _feed(me, old, broken) == []
    assert _feed(me, _line(3, tag="ENG", avail_civ=9, fuel_k=0, fuelr=0)) == []
    assert me._topbar_watch.active == {}


def test_832_free_manpower_over_the_cap_is_not_low():
    found = _feed(_fake(), _line(1, mpf_k=2000, mpf_over=1, dep_k=20000))
    assert [a for a in found if "few_manpower" in a.ident] == []
