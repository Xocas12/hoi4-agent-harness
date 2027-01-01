"""#1381: the team at work on a responder with scripted models: cooperation, arbitration, and each
part failing while the others go on."""

from __future__ import annotations

import pytest

from hoi4_harness import alerts
from hoi4_harness.agent.llm.claude_session import Reply
from hoi4_harness.team import ledger as L
from hoi4_harness.team.roster import HEAD
from team_world import BOMBED, WAR, TeamWorld, alert, directive, fleet, law, rule, wing


def answer(*rules, **more):
    return {"rules": list(rules), "summary": more.pop("summary", "done"), **more}


@pytest.fixture
def make(tmp_path, monkeypatch):
    made = []

    def go(scripts=None, **kw):
        made.append(TeamWorld(tmp_path, monkeypatch, scripts, **kw))
        return made[-1]

    yield go
    for t in made:
        t.r.close()


def greeted(t):
    """Past the head's first turn."""
    t.tick()
    t.asked.clear()
    t.r.turns.clear()
    return t


# --- who is woken and who may order --------------------------------------------------------------

def test_1381_news_of_an_area_goes_to_its_owner_and_not_to_the_head(make):
    t = greeted(make({"air": lambda text, s: answer(rule("cover", wing(7)))}))
    t.r.fast_wake([BOMBED])
    t.r.run_pending_job()
    assert t.asked == ["air"] and t.game.got == [wing(7)]
    prompt = t.r.turns[-1]["prompt"]
    assert "bombs on the Ruhr" in prompt and "What you may spend" in prompt
    row = t.crew.ledger.rows()[-1]
    assert row["member"] == "air" and row["state"] == L.POSTED and row["rule"] == "cover"


def test_1381_urgent_news_reaches_its_owner_without_the_head(make):
    t = greeted(make())
    t.r.fast_wake([alert("landing|42", "enemy landing at Emden", alerts.URGENT, "landing")])
    assert sorted(t.asked) == ["army", "navy"] and t.r._job is None


def test_1381_a_member_cannot_order_outside_its_area_and_hears_whom_to_ask(make):
    heard = []

    def air(text, session):
        out = t.host("air").call("add_rule", rule("grab", law()))
        heard.append(out.text)
        return answer(rule("mix", wing(7), law()), rule("cover", wing(8)))

    t = greeted(make({"air": air}))
    t.r.fast_wake([BOMBED])
    assert "run by politics" in heard[0] and "team do=ask" in heard[0]
    assert t.game.got == [wing(8)]                       # the rule with a foreign order is refused whole


def test_1381_a_member_cannot_replace_or_drop_anothers_rule(make):
    t = greeted(make({"air": lambda text, s: answer(rule("cover", wing(7))),
                      "navy": lambda text, s: answer(rule("cover", fleet(3)), drop=["cover"])}))
    t.r.fast_wake([BOMBED])
    t.r.fast_wake([alert("x:enemy_fleet", "a fleet off Kiel", alerts.URGENT)])
    assert t.asked == ["air", "navy"] and t.game.got == [wing(7)]
    assert [r["id"] for r in t.r.plan["rules"]] == ["cover"]
    assert t.crew.rule_author("cover")[0] == "air"


# --- working together ----------------------------------------------------------------------------

def test_1381_goal_request_answer_and_the_order_that_follows(make):
    def head(text, s):
        if "first goals" in text:
            return answer(team=[{"do": "goal", "to": "army", "text": "Take Warsaw", "priority": "high"}])
        return answer()

    def army(text, s):
        if "Take Warsaw" in text and "says yes" not in text:
            return answer(team=[{"do": "ask", "to": "air", "what": "CAS over Warsaw", "why": "to break in"}])
        return answer(summary="Warsaw is falling")

    def air(text, s):
        if "CAS over Warsaw" in text:
            q = t.crew.talk.waiting_for("air")[0]["id"]
            return answer(rule("cas", wing(7)), team=[{"do": "answer", "id": q, "answer": "yes",
                                                       "text": "wing 7 goes"}])
        return answer()

    t = make({HEAD: head, "army": army, "air": air})
    t.tick()
    assert t.asked == [HEAD, "army", "air", "army"]
    assert t.game.got == [wing(7)]
    last = t.r.turns[-1]["prompt"]
    assert "air says yes, wing 7 goes" in last and "g" in t.crew.state.goal("army")["id"]
    assert not [r for r in t.crew.state.data["requests"] if r["state"] == "open"]
    assert "Warsaw is falling" in t.crew.status_text()


def test_1381_two_members_spending_the_same_power_only_what_there_is_goes_out(make):
    """The head may buy too (it covers politics): both ask for 150 of 200 at the same time."""
    t = greeted(make({"politics": lambda text, s: answer(rule("econ", law("war_economy")))}, pp=200))
    turn = t.crew.gate.begin("politics")
    t.r.queue_plan("think")
    t.r.fast_wake([alert("cw|x:decision", "a decision waits", alerts.URGENT)])
    with t.crew.gate.acting(turn):
        out = t.r.delivery.deliver(law("civilian_economy"))
    assert t.game.names() == ["change_law"] and out.channel == "refused" and "already ordered" in out.text


def test_1381_a_reservation_that_does_not_fit_reaches_the_head(make):
    t = greeted(make(pp=200))
    assert t.crew.act("economy", {"do": "reserve", "resource": "political_power", "amount": 90,
                                  "why": "trade law"})[0]
    ok, text = t.crew.act("intelligence", {"do": "reserve", "resource": "political_power", "amount": 120,
                                           "why": "agency"})
    assert not ok and "90 reserved by economy" in text
    assert any("intelligence could not reserve" in x for x in t.crew.inbox(HEAD))


def test_1381_the_head_overrules_a_member_in_the_middle_of_its_turn(make):
    def air(text, s):
        if "Strike the docks" in text:
            return answer(rule("docks", wing(9, "port_strike")))
        assert t.crew.act(HEAD, {"do": "overrule", "to": "air", "text": "Strike the docks"})[0]
        return answer(rule("cover", wing(7)))

    t = greeted(make({"air": air}))
    t.r.fast_wake([BOMBED])
    assert t.game.got == [wing(9, "port_strike")] and t.asked == ["air", "air"]
    refused = t.journal("refused")
    assert refused[0]["code"] == "overruled" and refused[0]["member"] == "air"


def test_1381_the_head_takes_an_area_until_a_date_and_it_returns_by_itself(make):
    t = greeted(make({"navy": lambda text, s: answer(rule("sea", fleet(3)))}))
    assert t.crew.act(HEAD, {"do": "take", "area": "navy", "until": "1939-10-01"})[0]
    assert t.crew.state.owner("navy") == HEAD
    t.crew.lanes["navy"].offer("try", asked=True)
    assert t.game.got == []
    t.tick(days=31)
    assert t.crew.state.owner("navy") == "navy"
    assert any("navy is yours again" in x for x in t.crew.inbox("navy"))
    t.crew.lanes["navy"].offer("try", asked=True)
    assert t.game.got == [fleet(3)]


def test_1381_giving_an_area_to_another_member_moves_its_rules(make):
    t = greeted(make({"air": lambda text, s: answer(rule("cover", wing(7)))}))
    t.r.fast_wake([BOMBED])
    assert t.crew.act(HEAD, {"do": "give", "area": "air", "to": "navy"})[0]
    assert t.crew.rule_author("cover")[0] == "navy" and t.crew.state.owner("air") == "navy"


def test_1381_a_goal_is_objected_to_once_and_an_unanswered_request_ends_by_itself(make):
    t = greeted(make())
    t.crew.act(HEAD, {"do": "goal", "to": "navy", "text": "Land in Norway"})
    assert t.crew.act("navy", {"do": "object", "text": "no escorts"})[0]
    assert not t.crew.act("navy", {"do": "object", "text": "still none"})[0]
    t.crew.act("navy", {"do": "ask", "to": "air", "what": "cover the crossing"})
    t.tick(days=15)
    assert not [r for r in t.crew.state.data["requests"] if r["state"] == "open"]
    assert any("did not answer in time" in x for x in t.crew.inbox("navy"))


# --- parts failing -------------------------------------------------------------------------------

@pytest.mark.parametrize("how", ["raises", "error", "rubbish"])
def test_1381_a_member_that_fails_is_retried_covered_and_given_its_area_back(make, how):
    broken = [True]

    def air(text, s):
        if not broken[0]:
            return answer(rule("cover", wing(7)))
        if how == "raises":
            raise OSError("the process died")
        return Reply(is_error=True, error="boom") if how == "error" else Reply(text="I would say, well")

    t = greeted(make({"air": air, HEAD: lambda text, s: answer(rule("stand_in", wing(5)))}))
    t.r.fast_wake([BOMBED])
    assert t.crew.lanes["air"].fails == 1 and t.crew.state.owner("air") == "air"
    assert "stopped answering and is being started again" in t.told()[-1]
    t.tick(seconds=31)                                   # the retry, which fails too
    assert t.crew.state.owner("air") == HEAD and "covering" in t.told()[-1]
    assert t.game.got == [wing(5)]                       # the head ran the area meanwhile
    t.r.fast_wake([alert("x:enemy_fleet", "a fleet off Kiel", alerts.URGENT)])
    assert "navy" in t.asked                             # the others go on
    broken[0] = False
    t.tick(seconds=61)
    assert t.crew.state.owner("air") == "air" and t.game.got == [wing(5), wing(7)]
    assert t.told()[-1].endswith("The air force is back.")
    assert t.crew.rule_author("stand_in")[0] == "air"
    assert len([x for x in t.told() if "air force" in x]) == 3     # not a line per try


def test_1381_a_restart_while_the_head_covers_still_gives_the_area_back(make):
    t = greeted(make({"air": lambda text, s: Reply(is_error=True, error="boom")}))
    t.r.fast_wake([BOMBED])
    t.tick(seconds=31)
    assert t.crew.state.owner("air") == HEAD
    t.scripts["air"] = lambda text, s: answer(rule("cover", wing(7)))
    t.restart()
    t.tick()
    assert t.crew.state.owner("air") == "air" and t.game.got == [wing(7)]


def test_1381_a_hanging_member_is_replaced_and_its_late_answer_is_thrown_away(make):
    import threading

    hang, held = threading.Event(), []

    def air(text, s):
        if not held:
            held.append(s)
            hang.wait(20)
            return answer(rule("late", wing(1)))
        return answer(rule("cover", wing(7)))

    t = greeted(make({"air": air}))
    t.crew.threaded = True
    t.r.fast_wake([BOMBED])
    while not held:
        pass
    old = t.crew.lanes["air"]._thread
    t.crew.threaded = False
    t.tick(seconds=60)
    assert t.crew.lanes["air"].running                   # inside its deadline
    t.tick(seconds=61)
    assert t.crew.lanes["air"].fails == 1 and held[0].closed
    t.r.fast_wake([alert("x:enemy_fleet", "a fleet off Kiel", alerts.URGENT)])
    assert t.asked[-1] == "navy"
    t.tick(seconds=31)
    assert t.game.got == [wing(7)]
    hang.set()
    old.join(10)
    assert t.game.got == [wing(7)] and "late" not in {r["id"] for r in t.r.plan["rules"]}


@pytest.mark.parametrize("how", ["raises", "error", "rubbish"])
def test_1381_a_dead_head_does_not_stop_the_members_and_comes_back(make, how):
    broken = [True]

    def head(text, s):
        if not broken[0]:
            return answer(team=[{"do": "goal", "to": "air", "text": "Cover the Ruhr"}])
        if how == "raises":
            raise OSError("the process died")
        return Reply(is_error=True, error="boom") if how == "error" else Reply(text="hm")

    t = make({HEAD: head, "air": lambda text, s: answer(rule("cover", wing(7)))})
    with_raise = pytest.raises(OSError) if how == "raises" else None
    if with_raise:
        with with_raise:
            t.tick()
        with pytest.raises(OSError):
            t.tick(seconds=31)
    else:
        t.tick()
        t.tick(seconds=31)
    assert "The others go on with the last goals" in t.told()[-1]
    t.r.fast_wake([BOMBED])
    assert t.game.got == [wing(7)]
    t.r.fast_wake([WAR])                                 # the head's: the deputy hears it too
    assert "army" in t.asked
    t.r._take_job()
    broken[0] = False
    t.tick(seconds=61)
    assert t.crew.state.goal("air")["text"] == "Cover the Ruhr" and "is back" in " ".join(t.told())


def test_1381_a_hanging_head_is_given_up_and_replaced(make):
    import threading

    hang, first = threading.Event(), []

    def head(text, s):
        if not first:
            first.append(s)
            hang.wait(20)
            return answer(rule("late", directive()))
        return answer(rule("new", directive("SWE")))

    t = make({HEAD: head})
    t.r.threaded = True
    t.crew.tick()
    while not first:
        pass
    old = t.r._job_thread
    t.r.threaded = False
    t.now[0] += t.r.plan_deadline_s + 61
    t.crew.tick()
    assert t.r.plan_session is not first[0]
    t.now[0] += 31
    t.crew.tick()
    t.r.run_pending_job()
    hang.set()
    old.join(10)
    assert [o["arguments"]["target"] for o in t.game.got] == ["SWE"]


def test_1381_while_every_model_is_out_nobody_is_blamed_and_work_waits(make):
    t = greeted(make({"air": lambda text, s: answer(rule("cover", wing(7)))}))
    t.r.llm_health.state, t.r.llm_health.next_probe = "offline", float("inf")
    t.r.fast_wake([BOMBED])
    t.tick(seconds=1000)
    assert t.asked == [] and t.crew.lanes["air"].fails == 0 and t.crew.lanes["air"].job
    t.r.llm_health.state = "online"
    t.tick()
    assert t.game.got == [wing(7)]


# --- restarts, earlier saves -----------------------------------------------------------------------

def test_1381_a_restart_in_the_middle_of_a_turn_takes_the_work_up_again(make):
    class Died(BaseException):
        pass

    def air(text, s):
        if "harness stopped" in text:
            return answer(rule("cover", wing(7)))
        raise Died

    t = greeted(make({"air": air}))
    t.crew.act(HEAD, {"do": "goal", "to": "navy", "text": "Hold the Baltic"})
    with pytest.raises(Died):
        t.r.fast_wake([BOMBED])
    t.restart()
    t.tick()
    assert t.game.got == [wing(7)] and t.crew.state.goal("navy")["text"] == "Hold the Baltic"
    assert "first goals" not in " ".join(x["prompt"] for x in t.r.turns)


def test_1381_an_order_in_flight_at_the_crash_is_not_sent_again_and_the_member_is_told(make):
    class Died(BaseException):
        pass

    t = greeted(make({"air": lambda text, s: answer(rule("cover", wing(7)))}))

    def die(order):
        t.crew.gate._mark = lambda *a, **k: None         # nothing more reaches the disk
        raise Died

    t.game.answer = die
    with pytest.raises(Died):
        t.r.fast_wake([BOMBED])
    from hoi4_harness import memchannel

    t.game.answer = lambda order: memchannel.Ack(1, 101, (), 1, 0.3, 1)
    t.restart()
    assert "may or may not have gone out" in " ".join(t.told())
    t.tick()
    prompt = next(x["prompt"] for x in t.r.turns if x["role"] == "team_air")
    assert "look at the next save before you repeat it" in prompt
    assert t.game.got == [wing(7)]


def test_1381_an_earlier_save_brings_back_the_goals_of_its_date(make):
    t = greeted(make({"air": lambda text, s: answer(rule("cover", wing(7)))}))
    t.crew.act(HEAD, {"do": "goal", "to": "air", "text": "early"})
    t.tick(days=40)
    t.crew.act(HEAD, {"do": "goal", "to": "air", "text": "late"})
    t.asked.clear()
    t.tick(days=-30)
    assert t.crew.state.goal("air")["text"] == "early" and "An earlier save was loaded" in " ".join(t.told())
    assert HEAD in t.asked
    t.r.fast_wake([BOMBED])
    assert t.game.got[-1] == wing(7)


# --- pacing, the trace, the default ---------------------------------------------------------------

def test_1381_ordinary_news_gathers_and_the_month_has_a_ceiling(make):
    t = greeted(make(options={"turns_per_month": 2}))
    t.r.fast_wake([BOMBED])
    assert t.asked == ["air"]
    t.r.fast_wake([alert("bomb|7", "bombs on Hamburg", kind="bombed")])
    t.tick(days=5)
    assert t.asked == ["air"] and t.crew.lanes["air"].job
    t.tick(days=10)
    assert t.asked == ["air", "air"]
    t.r.fast_wake([alert("x:enemy_fleet", "a fleet")])
    t.tick()
    assert "navy" not in t.asked                          # two ordinary turns this month already
    t.r.fast_wake([alert("x:ship_sunk", "ships lost", alerts.URGENT)])
    assert t.asked[-1] == "navy"


def test_1381_a_member_with_nothing_does_not_run_until_one_quiet_look(make):
    t = greeted(make())
    t.tick(days=89)
    assert t.asked == []
    t.tick(days=2)
    assert sorted(set(t.asked)) == sorted(t.crew.roster.names())


def test_1381_every_order_can_be_traced_to_its_author_goal_and_end(make):
    t = greeted(make({"air": lambda text, s: answer(rule("cover", wing(7)))}))
    t.crew.act(HEAD, {"do": "goal", "to": "air", "text": "Cover the Ruhr"})
    row = t.crew.ledger.rows()[-1]
    states = [x["state"] for x in t.crew.ledger.story(row["id"])]
    assert states == [L.POSTING, L.POSTED] and row["goal"] == t.crew.state.goal("air")["id"]
    told = [x for x in t.journal("order") if x["id"] == row["id"]]
    assert told[0]["member"] == "air" and told[0]["goal"] == row["goal"]


def test_1381_the_urgent_lane_acts_as_the_owner_and_the_owner_follows_up(make, tmp_path):
    from test_481_clock_hold import FakeGame
    from test_647_urgent_hold import paced

    hold = paced(FakeGame(), tmp_path)
    t = greeted(make({"urgent": lambda text, s: answer(rule("scramble", wing(7)), rule("no", law())),
                      "air": lambda text, s: answer()}, urgent_hold=hold))
    t.r.fast_wake([alert("bomb|6", "bombs on the Ruhr", alerts.URGENT, "bombed")])
    t.r.urgent.run_pending()
    assert t.game.got == [wing(7)] and t.crew.ledger.rows()[-1]["member"] == "air"
    assert t.asked == ["urgent", "urgent", "air"] and "Your urgent turn" in t.r.turns[-1]["prompt"]


def test_1381_without_a_team_the_responder_is_what_it_was(tmp_path, monkeypatch):
    """The default: no team files, no gate, the same schema, prompts and sessions."""
    from hoi4_harness import tools
    from test_baked_chat import AlwaysLive, World

    seen = {}
    w = World(tmp_path, monkeypatch, person=None, llm=())
    r = w.responder("SOV", live=AlwaysLive())
    seen.update(dict(r._sessions()))
    assert r.crew is None and r.delivery.gate is None and set(seen) == {"chat", "plan", "speak", "quick"}
    assert r._plan_schema is tools.PLAN_SCHEMA and r.plan_host.team is None
    assert "team" not in r.plan_session.system
    r.fast_wake([BOMBED])
    r.run_pending_job()
    assert len(r.plan_session.prompts) == 1 and "Your team" not in r.plan_session.prompts[0]
    r.close()
    assert not list(tmp_path.rglob("team*"))
