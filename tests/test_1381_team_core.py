"""#1381: the team's roster, alert routing, notes on disk, budget, requests and the order gate."""

from __future__ import annotations

import json
import threading
from types import SimpleNamespace

import pytest

from hoi4_harness import baked, control_profile
from hoi4_harness.team import ledger as L
from hoi4_harness.team import prices, routing
from hoi4_harness.team.budget import Budget, Stock, stocks_from_save
from hoi4_harness.team.gate import Gate
from hoi4_harness.team.roster import HEAD, PERSON, STANDARD, deputy, parse
from hoi4_harness.team.state import StateError, TeamState, date_text, hours
from hoi4_harness.team.talk import Talk

START = hours("1939.9.1")
LAW = {"name": "change_law", "arguments": {"law": "war_economy", "law_type": "economy"}}
WING = {"name": "wing_order", "arguments": {"wing": 7, "mission": "cas", "region": 6}}
QUEUE = {"name": "queue_construction", "arguments": {"building": "arms_factory", "state": 64, "levels": 1}}


class Rig:
    """The parts below the crew, with a stock the test sets and a queue that keeps what it gets."""

    def __init__(self, tmp_path, spec="full", seat="llm", campaign="c1", tag="GER", pp=200.0, **gate):
        self.stock = {"political_power": Stock(pp, START)}
        self.now = [1000.0]
        self.state = TeamState(tmp_path, tag, parse(spec, seat), campaign=campaign,
                               clock=lambda: self.now[0], pid=1, alive=lambda pid: False)
        if self.state.hour is None:
            self.state.clock_at(START)
        self.ledger = L.Ledger(tmp_path, clock=lambda: self.now[0])
        self.budget = Budget(self.state, self.ledger, lambda: self.stock)
        self.gate = Gate(self.state, self.ledger, self.budget, clock=lambda: self.now[0],
                         price=lambda o: {"political_power": 150.0} if o["name"] == "change_law" else {},
                         **gate)
        self.talk = Talk(self.state, clock=lambda: self.now[0])
        self.sent: list[dict] = []
        self.items = 0

    @staticmethod
    def no(text, again=False):
        return baked.Delivered("refused", False, text=text, guard=again)

    def send(self, order, turn=None, rule=None, out=None):
        def go():
            self.sent.append(order)
            return out or baked.Delivered("live", True, text="ran live")

        with self.gate.acting(turn):
            return self.gate.send(order, rule, go, self.no)

    def queue(self, order, turn=None, rule=None):
        """Admitted and waiting in the live queue."""
        self.items += 1
        item = SimpleNamespace(id=f"i{self.items}", kind="order", order=order)

        def go():
            self.gate.queued(item.id)
            return baked.Delivered("queued", True, item=item.id)

        with self.gate.acting(turn):
            out = self.gate.send(order, rule, go, self.no)
        return item if out.channel == "queued" else None

    def post(self, item):
        """The queue's thread: ask again, write, settle. False when it was stopped."""
        why = self.gate.may_post(item)
        if why is not None:
            self.gate.settled(item, baked.Delivered("superseded", True, text=why))
            return False
        self.sent.append(item.order)
        self.gate.settled(item, baked.Delivered("live", True, text="ran live"))
        return True


# --- who owns what -------------------------------------------------------------------------------

def test_1381_every_area_has_one_owner_and_the_head_keeps_what_nobody_was_given():
    owners = parse("full").owners()
    assert set(owners) == set(control_profile.DOMAINS)
    assert owners["air"] == "air" and owners["raids"] == "air" and owners["fronts"] == "army"
    assert owners["strategy"] == owners["timing"] == HEAD
    two = parse("air,navy").owners()
    assert two["air"] == "air" and two["fronts"] == HEAD
    assert parse("air", PERSON).owners()["fronts"] == PERSON
    given = [a for areas, _t in STANDARD.values() for a in areas]
    assert len(given) == len(set(given))


@pytest.mark.parametrize("spec, word", [("war=air,xx=air", "both"), ("air,air", "twice"),
                                        ("head", "cannot be"), ("sky", "not a standard"),
                                        ("a1=clouds", "not an area"), ("a1=strategy", "stays with")])
def test_1381_a_bad_roster_is_refused_with_the_reason(spec, word):
    with pytest.raises(ValueError, match=word):
        parse(spec)


def test_1381_no_team_is_no_roster_and_a_custom_member_takes_the_areas_it_names():
    assert parse(None) is None and parse("none") is None
    mixed = parse("war=fronts+micro+air,air,army")
    assert mixed.owners()["air"] == "war" and mixed.members["air"].areas == ("raids",)
    assert parse(mixed.text()).owners() == mixed.owners()
    assert deputy(mixed, ["air"]) == "air" and deputy(mixed, []) is None


def test_1381_an_alert_goes_to_the_owner_and_an_unknown_one_to_the_head():
    owners = parse("full").owners()

    def alert(ident, kind="", severity=2):
        return SimpleNamespace(ident=ident, kind=kind, severity=severity)

    out = routing.split([alert("ctl|550|ENG|ITA", "control"), alert("bomb|6", "bombed"),
                         alert("what|is|this", "brand_new")], owners)
    assert {k: len(v) for k, v in out.items()} == {"army": 1, "air": 1, HEAD: 1}
    landing = [alert("landing|42", "landing", 3)]
    assert set(routing.split(landing, owners)) == {"army", "navy"}
    assert set(routing.split([alert("landing|42", "landing", 2)], owners)) == {"army"}


def test_1381_every_area_the_routing_names_exists():
    named = {a for table in (routing.KINDS.values(), (v for _p, v in routing.KEYS),
                             (v for _p, v in routing.PREFIXES)) for areas in table for a in areas}
    assert named <= set(control_profile.DOMAINS)


# --- the notes on disk ---------------------------------------------------------------------------

def test_1381_hours_and_dates_round_trip():
    assert date_text(hours("1939.08.16.12")) == "1939-08-16"
    assert hours("1939-08-17") - hours("1939.8.16") == 24
    assert hours("not a date") is None


def test_1381_the_notes_survive_a_restart_and_a_failed_change_is_undone(tmp_path):
    a = Rig(tmp_path)
    with a.state.change() as s:
        s.set_goal("air", "Cover the crossing", priority="high")
    with pytest.raises(RuntimeError), a.state.change() as s:
        s.set_goal("air", "half a thought")
        raise RuntimeError("the turn broke")
    assert a.state.goal("air")["text"] == "Cover the crossing"
    b = Rig(tmp_path)
    assert b.state.resumed and b.state.goal("air")["text"] == "Cover the crossing"


def test_1381_a_write_that_fails_leaves_the_old_state_in_memory_and_on_disk(tmp_path, monkeypatch):
    from hoi4_harness.team import state as S

    a = Rig(tmp_path)
    with a.state.change() as s:
        s.set_goal("air", "one")
    monkeypatch.setattr(S, "_atomic", lambda path, text: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(StateError), a.state.change() as s:
        s.set_goal("air", "two")
    assert a.state.goal("air")["text"] == "one"
    out = a.send(LAW, a.gate.begin("politics"))
    assert out.channel == "refused" and "cannot be written" in out.text and not a.sent
    monkeypatch.undo()
    assert Rig(tmp_path).state.goal("air")["text"] == "one"


def test_1381_damaged_notes_fall_back_to_the_last_good_copy(tmp_path):
    a = Rig(tmp_path)
    for text in ("one", "two"):
        with a.state.change() as s:
            s.set_goal("air", text)
    a.state.path.write_text('{"v": 1, "tag": "GER", "areas"', encoding="utf-8")
    b = Rig(tmp_path)
    assert b.state.goal("air")["text"] == "one" and "damaged" in b.state.start_note
    assert list(tmp_path.glob("team_state.damaged.*"))
    b.state.path.write_text('{"v": 1, "areas": []}', encoding="utf-8")
    (tmp_path / "team_state.last.json").write_text("null", encoding="utf-8")
    c = Rig(tmp_path)
    assert c.state.goal("air") is None and c.state.owner("air") == "air"


@pytest.mark.parametrize("other", [{"campaign": "c2"}, {"tag": "SOV"}])
def test_1381_another_game_or_country_never_reads_the_notes(tmp_path, other):
    a = Rig(tmp_path)
    with a.state.change() as s:
        s.set_goal("air", "secret")
    b = Rig(tmp_path, **other)
    assert b.state.goal("air") is None and not b.state.resumed


def test_1381_a_second_live_process_may_not_run_the_same_team(tmp_path):
    Rig(tmp_path)
    with pytest.raises(StateError, match="already runs"):
        TeamState(tmp_path, "GER", parse("full"), campaign="c1", clock=lambda: 1000.0, pid=2,
                  alive=lambda pid: True)
    TeamState(tmp_path, "GER", parse("full"), campaign="c1", clock=lambda: 5000.0, pid=2,
              alive=lambda pid: True)                    # its heartbeat is over an hour old


def test_1381_an_earlier_save_takes_back_what_came_after_it_but_not_who_owns_what(tmp_path):
    a = Rig(tmp_path)
    with a.state.change() as s:
        s.set_goal("air", "early")
        a.talk.ask("air", "army", "Hold the airfields at Lille")
    a.state.clock_at(START + 60 * 24)
    with a.state.change() as s:
        s.set_goal("air", "late")
        s.set_owner("navy", HEAD)
        a.budget.reserve("air", "political_power", 50, "later")
        a.talk.ask("air", "navy", "Escort the convoys to Tunis")
    stale = a.gate.begin("air")
    void = a.state.clock_at(START + 10 * 24)
    assert void["void"] == {"goals": 1, "shares": 0, "floors": 0, "reservations": 1, "requests": 1}
    assert a.state.goal("air")["text"] == "early" and a.state.owner("navy") == HEAD
    out = a.send(WING, stale)
    assert out.channel == "refused" and "earlier save" in out.text
    assert a.send(WING, a.gate.begin("air")).channel == "live"      # the same order in a new turn


# --- the gate ------------------------------------------------------------------------------------

def test_1381_two_members_wanting_the_same_power_at_the_same_moment_only_one_gets_it(tmp_path):
    a = Rig(tmp_path, spec="p1=politics,p2=focus+events")
    orders = {"p1": LAW, "p2": {"name": "change_law", "arguments": {"law": "x", "law_type": "trade"}}}
    a.gate._areas_of = lambda kind, args: ("politics",) if args["law_type"] == "economy" else ("focus",)
    turns = {m: a.gate.begin(m) for m in orders}
    start, out = threading.Barrier(2), {}

    def run(member):
        start.wait()
        out[member] = a.send(orders[member], turns[member])

    threads = [threading.Thread(target=run, args=(m,)) for m in orders]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert sorted(o.channel for o in out.values()) == ["live", "refused"] and len(a.sent) == 1
    lost = next(o for o in out.values() if o.channel == "refused")
    assert "150 already ordered" in lost.text and "50 is free" in lost.text


def test_1381_a_new_reading_of_the_stock_already_shows_what_was_spent(tmp_path):
    a = Rig(tmp_path)
    assert a.send(LAW, a.gate.begin("politics")).ok
    assert a.budget.free("politics", "political_power")[0] == 50
    a.state.clock_at(START + 48)
    a.stock["political_power"] = Stock(54.0, START + 48)
    assert a.budget.free("politics", "political_power")[0] == 54


def test_1381_an_order_outside_the_members_area_is_refused_and_names_the_owner(tmp_path):
    a = Rig(tmp_path)
    turn = a.gate.begin("air")
    out = a.send(LAW, turn)
    assert out.channel == "refused" and "run by politics" in out.text and not a.sent
    assert turn.refused and a.send(WING, turn).ok
    rows = [json.loads(x) for x in (tmp_path / "team.jsonl").read_text(encoding="utf-8").splitlines()]
    no = next(r for r in rows if r["what"] == "refused")
    assert no["member"] == "air" and no["code"] == "owner" and no["order"] == LAW


def test_1381_a_late_order_from_an_old_picture_is_refused(tmp_path):
    a = Rig(tmp_path)
    turn = a.gate.begin("air")
    a.state.clock_at(START + 29 * 24)
    assert a.gate.check(WING, turn=turn).ok
    a.state.clock_at(START + 31 * 24)
    out = a.send(WING, turn)
    assert out.channel == "refused" and "31 game days old" in out.text


def test_1381_an_object_ordered_by_another_turn_meanwhile_is_not_ordered_from_the_old_picture(tmp_path):
    a = Rig(tmp_path)
    slow, urgent = a.gate.begin("air"), a.gate.begin("air")
    assert a.send(WING, urgent).ok
    other = {"name": "wing_order", "arguments": {"wing": 7, "mission": "naval_strike"}}
    assert "ordered by another turn" in a.send(other, slow).text
    assert a.send({"name": "wing_order", "arguments": {"wing": 8, "mission": "cas"}}, slow).ok


def test_1381_the_head_overrules_a_running_turn(tmp_path):
    a = Rig(tmp_path)
    turn = a.gate.begin("air")
    with a.state.change() as s:
        s.bump("air")
    assert "overruled" in a.send(WING, turn).text
    assert a.send(WING, a.gate.begin("air")).ok


def test_1381_the_same_order_is_never_sent_twice_after_a_retry(tmp_path):
    a = Rig(tmp_path)
    first = a.gate.begin("economy", job="j7")
    assert a.send(QUEUE, first).ok
    again = a.gate.begin("economy", job="j7")
    assert "first try" in a.send(QUEUE, again).text
    later = a.gate.begin("economy")
    assert "done twice" in a.send(QUEUE, later).text
    more = {**QUEUE, "arguments": {**QUEUE["arguments"], "levels": 2}}
    assert a.send(more, later).ok
    a.state.clock_at(START + 8 * 24)
    assert a.send(QUEUE, a.gate.begin("economy")).ok


def test_1381_what_was_being_sent_when_the_harness_died_is_not_sent_again(tmp_path):
    a = Rig(tmp_path)
    item = a.queue(WING, a.gate.begin("air"))
    waiting = a.queue({"name": "wing_order", "arguments": {"wing": 9, "mission": "cas"}},
                      a.gate.begin("air"))
    assert a.gate.may_post(item) is None                 # written to the game; then the process died
    b = Rig(tmp_path)
    assert [r["order"] for r in b.gate.recovered] == [WING]
    assert "before the restart" in b.gate.may_post(item)
    assert "may or may not have reached" in b.send(WING, b.gate.begin("air")).text
    assert b.post(waiting)                               # it was only waiting: it goes, once
    assert not b.post(waiting)


def test_1381_a_take_back_stops_orders_in_every_state(tmp_path):
    a = Rig(tmp_path)
    turn = a.gate.begin("air")
    waiting, gone = a.queue(WING, turn), a.queue(
        {"name": "wing_order", "arguments": {"wing": 8, "mission": "cas"}}, turn)
    popped = a.queue({"name": "wing_order", "arguments": {"wing": 9, "mission": "cas"}}, turn)
    assert a.gate.may_post(gone) is None                 # this one is being written now
    with a.state.change() as s:
        s.set_owner("air", PERSON)
    out = a.gate.withdraw(lambda r: "air" in r["areas"], "the person took the air force back",
                          cancel=lambda ids, why: ids - {popped.id})
    assert [r["order"] for r in out["cancelled"]] == [WING]
    assert {r["order"]["arguments"]["wing"] for r in out["gone"]} == {8, 9}
    assert "run by person" in a.gate.may_post(popped)    # popped, not yet written: stopped there
    assert a.gate.may_post(waiting) is not None
    assert "person's own" in a.send(WING, turn).text     # and the turn that is still running
    assert a.sent == []


def test_1381_what_a_person_changed_by_hand_is_left_alone(tmp_path):
    a = Rig(tmp_path)
    item = a.queue(WING, a.gate.begin("air"))
    with a.state.change() as s:
        s.data["held"]["wing:7"] = {"hour": START, "until": START + 60 * 24}
    assert "changed, not by you" in a.gate.may_post(item) and not a.post(item)
    assert "wing 7 was changed" in a.send(WING, a.gate.begin("air")).text
    a.state.clock_at(START + 61 * 24)
    assert a.send(WING, a.gate.begin("air")).ok


def test_1381_a_rule_belongs_to_its_author_and_runs_on_while_someone_stands_in(tmp_path):
    a = Rig(tmp_path)
    with a.state.change() as s:
        s.data["rules"]["r1"] = {"member": "air", "areas": ["air"], "hour": START}
    assert a.send(WING, rule="r1").ok
    assert a.ledger.rows()[-1]["member"] == "air"
    with a.state.change() as s:
        s.set_acting("air", HEAD, "down")
    other = {"name": "wing_order", "arguments": {"wing": 8, "mission": "cas"}}
    assert a.send(other, rule="r1").ok
    with a.state.change() as s:
        s.set_owner("air", PERSON)
    assert a.send({**other, "arguments": {"wing": 9}}, rule="r1").channel == "refused"


def test_1381_a_gate_that_breaks_lets_nothing_through(tmp_path):
    a = Rig(tmp_path)
    a.gate._price = lambda o: 1 / 0
    assert a.send(LAW, a.gate.begin("politics")).ok       # an unknown price is the game's to refuse
    a.ledger.path = tmp_path / "no" / "such" / "folder"
    assert a.send(WING, a.gate.begin("air")).channel == "refused" and len(a.sent) == 1


# --- budget and requests -------------------------------------------------------------------------

def test_1381_a_reservation_holds_against_the_others_and_is_used_by_its_owner(tmp_path):
    a = Rig(tmp_path, pp=200)
    with a.state.change():
        row, _w = a.budget.reserve("economy", "political_power", 80, "a trade law")
        none, why = a.budget.reserve("air", "political_power", 130, "too much")
    assert row and none is None and "80 reserved by economy" in why
    out = a.send(LAW, a.gate.begin("politics"))
    assert out.channel == "refused" and "80 reserved by economy" in out.text
    a.state.clock_at(START + 61 * 24)
    with a.state.change():
        assert a.budget.expire()
    assert a.send(LAW, a.gate.begin("politics")).ok


def test_1381_the_heads_share_and_floor_bind(tmp_path):
    a = Rig(tmp_path, pp=400)
    a.stock["fuel"] = Stock(1000, START)
    with a.state.change() as s:
        s.set_setting("shares", "political_power", {"politics": 25})
        s.set_setting("floors", "fuel", {"amount": 5000, "except": ["navy"]})
    assert "share is 25 percent" in a.send(LAW, a.gate.begin("politics")).text
    assert "under the head's floor" in a.send(WING, a.gate.begin("air")).text
    fleet = {"name": "fleet_order", "arguments": {"task_force": 3, "mission": "patrol"}}
    assert a.send(fleet, a.gate.begin("navy")).ok


def test_1381_requests_are_bounded_and_always_end(tmp_path):
    a = Rig(tmp_path)
    with a.state.change():
        row, _ = a.talk.ask("army", "air", "Cover the Ardennes", turn="t1")
        assert a.talk.ask("army", "air", "Cover the Ardennes!", turn="t1")[0] is None
        a.talk.ask("army", "navy", "Bring two divisions to Oslo", turn="t1")
        a.talk.ask("army", "economy", "More infantry equipment", turn="t1")
        assert "a turn is the most" in a.talk.ask("army", "politics", "A field marshal", turn="t1")[1]
        assert a.talk.answer("navy", row["id"], "yes")[0] is None
        assert a.talk.answer("air", row["id"], "no", "no wings left")[0]
        assert a.talk.appeal("army", row["id"], "France breaks there")[0]
        assert a.talk.waiting_for(HEAD) == [row]
        a.now[0] += 601                                    # the game stands: wall time ends it
        ended = a.talk.expire()
    assert len(ended) == 3 and "the no stands" in row["words"]
    with a.state.change():
        assert a.talk.appeal("army", row["id"], "again")[0] is None
        assert "ask again after" in a.talk.ask("army", "air", "Cover the Ardennes", turn="t2")[1]


def test_1381_a_member_objects_to_a_goal_once(tmp_path):
    a = Rig(tmp_path)
    with a.state.change() as s:
        s.set_goal("navy", "Land in Norway")
        row, _ = a.talk.object("navy", "no carriers")
        assert row and a.talk.object("navy", "still none")[0] is None
        assert a.talk.answer(HEAD, row["id"], "no", "go in spring")[0]


# --- reading the game ----------------------------------------------------------------------------

def test_1381_the_price_is_read_off_the_compiled_effect():
    def ok(*lines, pp=0):
        return {"accepted": True, "pp_cost": pp, "lines": list(lines)}

    assert prices.of_result(ok("add_ideas = x add_political_power = -150", pp=150)) == {
        "political_power": 150}
    assert prices.of_result(ok("army_experience = -25 add_command_power = -10.5")) == {
        "army_experience": 25, "command_power": 10.5}
    assert prices.of_result(ok("set_variable = { llmb_adv_c = 100 } llm_bridge_pl_pay = yes")) == {
        "political_power": 100}
    assert prices.of_result(ok("add_political_power = 50")) == {}
    assert prices.of_result({"refused": True}) == {}


def test_1381_the_stock_is_read_from_the_countrys_own_block():
    save = ('date="1941.6.1.12"\ncountries={\n\tGER={\n\t\tcommand_power=55.5\n\t\tpolitics={\n'
            '\t\t\tpolitical_power=123.4\n\t\t}\n\t\texperience_status={\n\t\t\tarmy_experience=30.0\n'
            '\t\t}\n\t}\n\tSOV={\n\t\tcommand_power=9\n\t\tpolitics={\n\t\t\tpolitical_power=1\n'
            '\t\t}\n\t}\n}\n')
    got = stocks_from_save(save, "GER")
    assert got["political_power"] == Stock(123.4, hours("1941.6.1.12"))
    assert got["command_power"].value == 55.5 and got["army_experience"].value == 30
    assert "navy_experience" not in got and stocks_from_save(save, "FRA") == {}
