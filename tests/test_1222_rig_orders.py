"""#1222: a rig gives an LLM country one exact order through its responder's own route, and a save
shows whether the game did it."""

import importlib.util
import json
import re
from pathlib import Path

from hoi4_harness import responder as R
from hoi4_harness.baked import Delivered

ROOT = Path(__file__).resolve().parents[1]


class FakeDelivery:
    def __init__(self):
        self.got = []

    def deliver(self, order, rule=None):
        self.got.append(order)
        return Delivered("live", True, text="done")


def _responder(tmp_path):
    r = R.Responder.__new__(R.Responder)
    r.tag, r.run_dir, r.delivery, r.said = "ITA", tmp_path, FakeDelivery(), []
    r._log = r.said.append
    r._now_date = lambda: "1942.7.19"
    return r


def _give(tmp_path, *rows):
    with (tmp_path / R.ORDER_PROBE_FILE).open("a", encoding="utf-8") as handle:
        handle.writelines((row if isinstance(row, str) else json.dumps(row)) + "\n" for row in rows)


def _answers(tmp_path):
    return [json.loads(x) for x in (tmp_path / R.ORDER_PROBE_OUT).read_text().splitlines()]


START = {"name": "start_special_project", "arguments": {"project": "sp_x", "facility": 9534}}
STEER = {"name": "diplomacy_steer", "arguments": {"target": "SWE", "action": "non_aggression_pact",
                                                  "answer": "send"}}


def test_1222_an_order_row_is_delivered_once_on_the_llms_own_route(tmp_path, monkeypatch):
    monkeypatch.setenv(R.ORDER_PROBE_ENV, "1")
    r = _responder(tmp_path)
    desk = []
    r.desk_routes = {"diplomacy": lambda order: desk.append(order) or Delivered(
        "live", False, guard=True, text="the game's own check")}
    _give(tmp_path, {"id": "p", "order": START}, {"id": "d", "order": STEER}, "not json")
    r.order_probe().join(10)
    assert r.delivery.got == [START] and desk == [STEER]       # a desk order goes the desk's way
    got = _answers(tmp_path)
    assert [(a["id"], a["ok"]) for a in got] == [("p", True), ("d", False), (None, False)]
    assert got[1]["guard"] is True and got[1]["text"] == "the game's own check"
    assert got[0]["date"] == "1942.7.19"
    assert r.order_probe() is None                             # nothing new, nothing repeated
    again = _responder(tmp_path)                               # nor after a restart
    assert again.order_probe() is None and again.delivery.got == []


def test_1222_a_route_that_fails_is_answered_and_the_rest_still_goes(tmp_path, monkeypatch):
    monkeypatch.setenv(R.ORDER_PROBE_ENV, "1")
    r = _responder(tmp_path)

    def broken(order):
        raise RuntimeError("no save")
    r.desk_routes = {"diplomacy": broken}
    _give(tmp_path, {"id": "d", "order": STEER}, {"id": "p", "order": START})
    r.order_probe().join(10)
    assert [(a["ok"], a["text"]) for a in _answers(tmp_path)] == [
        (False, "RuntimeError: no save"), (True, "done")]


def test_1222_without_the_variable_the_file_is_never_read(tmp_path, monkeypatch):
    monkeypatch.delenv(R.ORDER_PROBE_ENV, raising=False)
    r = _responder(tmp_path)
    _give(tmp_path, {"id": "p", "order": START})
    assert r.order_probe() is None and r.delivery.got == []
    assert not (tmp_path / R.ORDER_PROBE_SEEN).exists()


def test_1222_the_tick_reads_the_file_and_the_desks_routes_reach_the_responder():
    tick = (ROOT / "src/hoi4_harness/responder.py").read_text(encoding="utf-8")
    assert re.search(r"try:\n\s+self\.order_probe\(\)", tick)
    assert "responder.desk_routes = desk.routes" in (
        ROOT / "src/hoi4_harness/cli.py").read_text(encoding="utf-8")


# --- what the save shows --------------------------------------------------------------------------

SAVE = '''HOI4txt
date="1942.7.19.9"
countries={
\tITA={
\t\tdiplomacy={
\t\t\tactive_relations={
\t\t\t\tSWE={
\t\t\t\t\tnon_aggression_pact={
\t\t\t\t\t\tfirst="ITA"
\t\t\t\t\t\tsecond="SWE"
\t\t\t\t\t\tstart_date="1942.7.20.1"
\t\t\t\t\t}
\t\t\t\t}
\t\t\t}
\t\t}
\t\tprogram_status={
\t\t\tproject_pool={
\t\t\t\tproject={
\t\t\t\t\tsp_x={
\t\t\t\t\t\tid={ id=729 type=86 }
\t\t\t\t\t\tprogress={
\t\t\t\t\t\t\tcurrent_state=0
\t\t\t\t\t\t\tprototype_state={
\t\t\t\t\t\t\t\tproject_progress=4
\t\t\t\t\t\t\t\titerations=1
\t\t\t\t\t\t\t\tphase_progress=2.5
\t\t\t\t\t\t\t}
\t\t\t\t\t\t}
\t\t\t\t\t\tstart=yes
\t\t\t\t\t\tcompleted=no
\t\t\t\t\t}
\t\t\t\t}
\t\t\t}
\t\t\tprogram={
\t\t\t\tid={ id=21 type=83 }
\t\t\t\tprovince=9534
\t\t\t\tproject=sp_x
\t\t\t\tscientist={
\t\t\t\t\tscientist={ id=2521 type=73 }
\t\t\t\t}
\t\t\t\tbuilding="land_facility"
\t\t\t}
\t\t\tbreakthrough={
\t\t\t\tspecialization_land=3492
\t\t\t}
\t\t}
\t}
\tSWE={
\t\tincoming_diplomatic_action={
\t\t\t0={
\t\t\t\tid={ id=1 type=2 }
\t\t\t\tdocking_rights={
\t\t\t\t\tactor="ITA"
\t\t\t\t\trecipient="SWE"
\t\t\t\t\tdate="1942.7.19.2"
\t\t\t\t}
\t\t\t}
\t\t}
\t}
}
'''


def _check():
    spec = importlib.util.spec_from_file_location("order_check", ROOT / "scripts" / "order_check.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_1222_order_check_shows_the_project_under_way_and_its_progress():
    got = _check().projects(SAVE, "ITA")
    assert got["facilities"] == [{"program": 21, "province": 9534, "building": "land_facility",
                                  "project": "sp_x", "lead": 2521}]
    assert got["points"] == {"land": 0.3492}
    assert got["progress"]["sp_x"] == {"start": "yes", "completed": "no", "project_progress": 4.0,
                                       "iterations": 1.0, "phase_progress": 2.5}
    assert _check().projects(SAVE, "SWE") == {}


def test_1222_order_check_shows_the_pact_either_way_round_and_the_waiting_request():
    for tag, other in (("ITA", "SWE"), ("SWE", "ITA")):
        got = _check().relations(SAVE, tag, [other])[other]
        assert got["pacts"] == ["non_aggression_pact"]
        assert got["waiting"] == ["docking_rights: ITA to SWE, 1942.7.19.2"] and got["access"] == []
