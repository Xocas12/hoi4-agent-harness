"""#1382: a person plays a country and hands parts of it to models: what can be handed over, the
person taking it back with orders in every state, and nothing done in their name."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hoi4_harness import alerts, baked, cli, control_profile, memchannel, play_model, tools
from hoi4_harness.chat import staff_id
from hoi4_harness.micro.tactical import Posted, UnitOrder
from hoi4_harness.team import hands, seat, wire
from hoi4_harness.team import ledger as L
from hoi4_harness.team.person import SeatResponder
from hoi4_harness.team.roster import HEAD, PERSON, parse
from hoi4_harness.team.staff import Staff, listed, read
from team_world import BOMBED, START, TeamWorld, alert, directive, fleet, law, rule, wing

ME = "GER"


def answer(*rules, **more):
    return {"rules": list(rules), "summary": more.pop("summary", "done"), **more}


class SeatWorld(TeamWorld):
    """The same world with GER played by a person who delegated ``spec``."""

    def __init__(self, tmp_path, monkeypatch, scripts=None, spec="air=air,navy,politics", **kw):
        monkeypatch.setattr("test_baked_chat.Responder", SeatResponder)
        options = {"seat_refusal": seat.kind_refusal, **(kw.pop("options", None) or {})}
        super().__init__(tmp_path, monkeypatch, scripts, spec=spec, seat=PERSON, options=options, **kw)

    def start(self):
        super().start()
        self.crew.staff = Staff(self.crew, self.r.chat.log, typing=self.r.typing)
        return self.r

    def write(self, member, text):
        """The person types to one of their models."""
        self.r.chat.log.post("person", staff_id(ME, member), text)
        self.crew.tick()

    def lines(self):
        return [(m.frm.rsplit(":", 1)[-1], m.text) for m in self.r.chat.log.messages() if m.to == "person"]


@pytest.fixture
def make(tmp_path, monkeypatch):
    made = []

    def go(scripts=None, **kw):
        made.append(SeatWorld(tmp_path, monkeypatch, scripts, **kw))
        return made[-1]

    yield go
    for t in made:
        t.r.close()


def greeted(t):
    """Past everyone's first look at their areas (unscripted), and the days between turns."""
    scripts, t.scripts = t.scripts, {}
    t.tick()
    t.scripts = scripts
    t.tick(days=15)
    t.asked.clear()
    t.r.turns.clear()
    return t


# --- what can be handed over ---------------------------------------------------------------------

def test_1382_every_order_kind_is_known_to_work_or_not_in_a_persons_country():
    kinds = set(tools.kinds())
    unknown = kinds - seat.NUDGE - seat.DIRECT - set(seat.THEIRS)
    assert not unknown, f"say in seat.py whether these do anything in a person's country: {unknown}"
    assert not seat.NUDGE & seat.DIRECT
    assert "steers the game's AI" in seat.kind_refusal("set_ai_directive")
    assert seat.kind_refusal("wing_order") is None
    assert seat.kind_refusal("front_intent", {"intent": "move"}) is None
    assert "does not move this" in seat.kind_refusal("front_intent", {"intent": "hold"})


def test_1382_an_area_opens_when_its_commands_are_confirmed_and_not_before(monkeypatch):
    """The same gate the orders pass decides; no list of areas is kept beside it."""
    unproven = control_profile.UNPROVEN
    for posts, listed_as in ((False, unproven), (True, unproven), (False, ()), (True, ())):
        monkeypatch.setattr(seat, "posts", lambda domain, unproven, posts=posts: posts)
        monkeypatch.setattr(control_profile, "UNPROVEN", listed_as)
        air = seat.area("air")
        opens = posts and not listed_as
        assert air.ok is opens and (opens or "not been proven" in air.words())
    assert not seat.area("air", dll=False).ok and "command DLL" in seat.area("air", dll=False).why


def test_1382_an_unproven_area_opens_for_a_test_only_when_the_person_asked_for_it(monkeypatch):
    monkeypatch.setattr(seat, "posts", lambda domain, unproven: unproven)
    plain = seat.profile_for(control_profile.resolve(None, None, None, None, environ={}))
    asked = seat.profile_for(control_profile.resolve("commander,unproven=air", None, None, None, environ={}))
    assert not seat.area("air", plain).ok
    assert seat.area("air", asked).ok and seat.area("air", asked).testing
    assert not seat.area("navy", asked).ok


def test_1382_every_area_is_listed_and_one_that_cannot_be_handed_over_says_why():
    rows = {a.name: a for a in play_model.delegable()}
    assert set(rows) == set(control_profile.DOMAINS) - {"micro"}
    assert all(a.why for a in rows.values() if not a.ok)
    assert not rows["strategy"].ok and not rows["timing"].ok


def test_1382_the_start_refuses_what_cannot_be_handed_over_in_words(monkeypatch):
    monkeypatch.setattr(seat, "posts", lambda domain, unproven: domain == "air")
    monkeypatch.setattr(control_profile, "UNPROVEN", ())
    profile, said = control_profile.resolve(None, None, None, None, environ={}), []
    assert wire.delegates("air", profile, True, said.append) == "air=air"
    assert "Raids" in said[0]                               # the rest of that member's areas, said
    with pytest.raises(ValueError, match="Raids"):
        wire.delegates("air=air+raids", profile, True)
    with pytest.raises(ValueError, match="Navy: not available yet"):
        wire.delegates("navy", profile, True)
    with pytest.raises(ValueError, match="cannot be delegated"):
        wire.delegates("me=timing", profile, True)
    assert wire.delegates(None, profile, True) == ""


def test_1382_the_play_window_passes_what_was_ticked_and_drops_what_closed(monkeypatch):
    rows = [seat.Area("politics", "Laws", True), seat.Area("air", "Air force", False, "no")]
    monkeypatch.setattr(play_model, "delegable", lambda direct=True: rows)
    line = play_model.argv(play_model.Choices(me="POL", ais=["GER"], delegate=["politics", "air"]))
    args = cli.build_parser().parse_args(line)
    assert parse(args.delegate, PERSON).owners()["politics"] == "politics"
    assert parse(args.delegate, PERSON).owners()["air"] == PERSON
    assert "--delegate" not in play_model.argv(play_model.Choices(me="POL", ais=["GER"]))


def test_1382_play_ai_starts_one_more_helper_for_the_persons_country(tmp_path, monkeypatch):
    from hoi4_harness import play_session

    spawned, envs = [], []

    class Child:
        pid = 1

        def __init__(self, argv, **kw):
            spawned.append([str(a) for a in argv])
            envs.append(kw.get("env") or {})

        def poll(self):
            return None

        def terminate(self):
            pass

    monkeypatch.setattr(play_session, "HelperJob", lambda: SimpleNamespace(add=lambda child: True))
    s = play_session.Session("POL", ["GER"], game_dir=tmp_path, user_dir=tmp_path, run_root=tmp_path / "r",
                             spawn=Child, out=lambda line: None, delegate="air", clock_owner="harness")
    s.start_helpers()
    mine = next(a for a in spawned if "--delegate" in a)
    args = cli.build_parser().parse_args(mine[mine.index("baked"):])
    assert (args.tag, args.delegate, args.clock, args.player) == ("POL", "air", "player", "POL")
    assert wire.seated(args) and not any("--delegate" in a for a in spawned if a is not mine)
    assert all(e[wire.COUNTRIES_ENV] == "GER,POL" for e in envs if "HOI4_CHAT" in e)
    monkeypatch.setenv(wire.COUNTRIES_ENV, "GER,POL")
    assert wire.dll_countries(["GER"]) == {"GER", "POL"}        # both post through the one DLL


# --- nothing in the person's name ----------------------------------------------------------------

def test_1382_the_harness_does_not_speak_plan_or_touch_the_clock_for_the_person(make):
    t = make()
    t.tick()
    assert set(t.asked) <= {"air", "navy", "politics", HEAD}            # no planner, chat or speak turn
    t.r.chat.log.post("SOV", "global", "GER, what do you want?")
    t.r.chat.log.post("SOV", ME, "answer me")
    t.r.tick()
    assert t.r.chat_turn() is None and not t.r._may_speak(reserved=True)
    assert all(m.frm != ME for m in t.r.chat.log.messages())
    assert t.r.clock_hold is None and t.r._job is None


def test_1382_a_model_cannot_write_to_another_country_for_the_person(make):
    def air(text, s):
        t.host("air").call("say", {"to": "SOV", "text": "surrender", "id": "x"})
        return answer(messages=[{"to": "SOV", "text": "surrender"}])

    t = greeted(make({"air": air}))
    t.r.fast_wake([BOMBED])
    assert t.asked == ["air"] and not t.lines() and not t.game.got


def test_1382_an_order_that_only_steers_the_ai_is_refused_not_pretended(make):
    t = greeted(make({"politics": lambda text, s: answer(rule("x", directive()), rule("y", law()))}))
    t.r.fast_wake([alert("cw|x:decision", "a decision waits", alerts.URGENT)])
    assert t.game.names() == ["change_law"]


def test_1382_news_of_what_the_person_runs_wakes_nobody(make):
    t = greeted(make(spec="navy"))
    t.r.fast_wake([BOMBED])
    assert t.asked == []


# --- the chat ------------------------------------------------------------------------------------

def test_1382_the_person_writes_to_one_of_them_and_it_answers(make):
    def air(text, s):
        assert "are we short of fighters" in text
        return answer(messages=[{"to": "person", "text": "Yes, two hundred."}])

    t = greeted(make({"air": air}))
    t.write("air", "are we short of fighters?")
    assert t.asked == ["air"] and t.lines() == [("air", "Yes, two hundred.")]
    folder = t.r.chat.log.path.parent
    assert ("staff:GER:air", "Air force", "") in listed(folder, ME)
    assert ("staff:GER:head", "Chief of staff", "") in listed(folder, ME)


def test_1382_no_country_reads_what_the_person_writes_to_their_own(make):
    from hoi4_harness.chat import can_read

    t = greeted(make())
    t.write("air", "SOV is next")
    line = t.r.chat.log.messages()[-1]
    sent = next(m for m in t.r.chat.log.messages() if m.text == "SOV is next")
    assert not can_read(sent, "SOV") and not can_read(line, "SOV")
    with pytest.raises(ValueError):
        t.r.chat.log.post("SOV", staff_id(ME, "air"), "what are you up to?")


@pytest.mark.parametrize("text, want", [
    ("take back air", ("take", ["air"], "")), ("I'll take the navy myself", ("take", ["navy"], "")),
    ("take it back", ("take", ["."], "")), ("take everything back", ("take", ["*"], "")),
    ("give you the navy", ("give", ["navy"], "")), ("take Paris", None), ("give me a report", None),
    ("what do you think?", None), ("leave it to air", ("leave", ["air"], "")),
])
def test_1382_taking_back_is_read_by_code_and_plain_talk_is_not(text, want):
    assert read(text, parse("air=air,navy", PERSON)) == want


def test_1382_take_back_works_while_every_model_is_out_of_reach(make):
    t = greeted(make())
    t.crew.may_call = lambda: False
    t.write("air", "take it back")
    assert t.crew.state.owner("air") == PERSON and "yours again" in t.lines()[-1][1]


# --- taking an area back, in every state its orders can be in ------------------------------------

def test_1382_take_back_in_the_middle_of_a_turn_lets_nothing_out(make):
    def air(text, s):
        t.crew.take_back(["air"])
        assert "person" in t.host("air").call("add_rule", rule("late", wing(8))).text
        return answer(rule("cover", wing(7)))

    t = greeted(make({"air": air}))
    t.r.fast_wake([BOMBED])
    assert t.game.got == [] and not t.r.plan["rules"]


def test_1382_take_back_ends_standing_rules_and_pending_work(make):
    t = greeted(make({"air": lambda text, s: answer(rule("cover", wing(7), when={"at_war_with": "USA"}))}))
    t.r.fast_wake([BOMBED])
    assert [r["id"] for r in t.r.plan["rules"]] == ["cover"]
    t.crew.lanes["air"].offer("more news")
    t.write(HEAD, "take back the air force")
    assert not t.r.plan["rules"] and t.crew.lanes["air"].closed
    assert t.r.live_rules is None or not t.r.live_rules.held("cover")
    t.asked.clear()
    t.r.fast_wake([BOMBED])
    t.tick(days=200)
    assert "air" not in t.asked


def test_1382_a_queued_order_is_dropped_and_a_sent_one_is_named(make, monkeypatch):
    t = greeted(make())
    crew, go = t.crew, baked.Delivered
    monkeypatch.setattr(t.r.delivery, "queue", SimpleNamespace(cancel=lambda ids, why: list(ids)),
                        raising=False)
    with crew.gate.acting(crew.gate.begin("air")):
        t.r.delivery.command_routes["wing_order"] = lambda o, r=None: go("queued", True, item="i1")
        t.r.delivery.deliver(wing(7))
        queued = crew.ledger.rows()[-1]["id"]
        t.r.delivery.command_routes["wing_order"] = lambda o, r=None: go("live", False, pending=True)
        t.r.delivery.deliver(wing(8))
        sent = crew.ledger.rows()[-1]["id"]
    assert crew.ledger.get(queued)["state"] == L.QUEUED
    t.write("air", "I'll take it back")
    said = t.lines()[-1][1]
    assert crew.ledger.get(queued)["state"] == L.CANCELLED and "1 order not sent yet was dropped" in said
    assert sent in said and "cannot be recalled" in said
    item = SimpleNamespace(id="i1", kind="order")
    assert crew.gate.may_post(item)                       # and if the queue still asks: no


def test_1382_air_claims_and_front_moves_end_with_the_area(make, monkeypatch):
    import threading

    from hoi4_harness import airnavy_cmd

    t = greeted(make(spec="air,navy,army=fronts+micro"))
    book = SimpleNamespace(claims={("wing", 1): 1, ("task_force", 2): 1}, lock=threading.Lock())
    monkeypatch.setitem(airnavy_cmd.BOOKS, ME, SimpleNamespace(book=book))
    t.crew.take_back(["air"])
    assert list(book.claims) == [("task_force", 2)]
    assert t.r.standing_tick() is None                    # and nothing is ordered a second time
    post = t.crew._unit_post(lambda unit: Posted(True))
    assert post(UnitOrder("77:41", 3452, "move")).ok
    t.crew.take_back(["fronts", "micro"])
    assert not post(UnitOrder("78:41", 3452, "move")).ok


def test_1382_given_back_an_area_starts_with_a_look_and_no_old_orders(make):
    t = greeted(make({"air": lambda text, s: answer(rule("cover", wing(7)))}))
    old = t.crew.gate.begin("air")
    t.write("air", "take it back")
    t.asked.clear()
    t.write(HEAD, "give air")
    assert t.asked == ["air"] and t.game.got == [wing(7)]
    with t.crew.gate.acting(old):                         # a turn from before the take-back
        assert t.r.delivery.deliver(wing(9)).channel == "refused"
    assert "Air force runs Air force now" in " ".join(x for _w, x in t.lines())


def test_1382_an_area_that_cannot_be_run_cannot_be_given_while_playing(make):
    t = greeted(make(options={"areas_refused": {"research": "its commands have not been proven"}}))
    t.write(HEAD, "give research")
    assert "not available" in t.lines()[-1][1] and t.crew.state.owner("research") == PERSON


def test_1382_a_restart_keeps_what_the_person_took_back_and_repeats_no_line(make):
    t = greeted(make())
    t.write("air", "take it back")
    said = len(t.lines())
    t.restart()
    t.tick()
    assert t.crew.state.owner("air") == PERSON and len(t.lines()) == said
    assert "air" not in t.asked


def test_1382_a_new_session_says_what_is_still_theirs(make):
    from hoi4_harness.team.staff import forget

    t = greeted(make())
    t.write("air", "take it back")
    forget(t.r.chat.log.path.parent)                      # play-ai starts again with --delegate air
    t.restart()
    t.tick()
    assert "You took Air force back earlier" in t.lines()[-1][1] and t.crew.state.owner("air") == PERSON


def test_1382_a_model_that_fails_is_not_shown_as_writing(make):
    shown = []

    def dead(text, s):
        raise RuntimeError("gone")

    t = greeted(make({"air": dead}))
    t.crew.staff.typing = SimpleNamespace(set=lambda who, to: shown.append(who),
                                          clear=lambda who: shown.remove(who))
    t.write("air", "are you there?")
    assert t.asked == ["air"] and shown == []


def test_1382_every_model_knows_what_the_person_said_before_the_game(make):
    from hoi4_harness.team import prompts

    t = make(instructions="No war before 1941.")
    assert all("No war before 1941." in prompts.member_text(t.crew, n) for n in ("air", HEAD))


def test_1382_an_earlier_save_does_not_give_an_area_away_again(make):
    t = greeted(make())
    t.tick(days=30)
    t.write("air", "take it back")
    t.tick(days=-20)
    assert t.crew.state.owner("air") == PERSON


# --- the person's own hand -----------------------------------------------------------------------

def pictures(t, *things, days=60):
    pics = [hands.Picture(START + 24 * i, dict(x), read={"wing", "fleet", "law"})
            for i, x in enumerate(things, 1)]
    return hands.Hands(t.crew, days=days, read=lambda *a: pics.pop(0),
                       laws=lambda: {"war_economy": ["war_economy", "civilian_economy"]})


def test_1382_what_the_person_changed_in_a_models_area_stays_as_they_set_it(make):
    t = greeted(make({"air": lambda text, s: answer(rule("c", wing(7)), rule("o", wing(8)))}))
    look = pictures(t, {"wing:7": "cas", "wing:8": "cas"}, {"wing:7": "off", "wing:8": "cas"})
    look("")
    look("")
    assert any("changed, not by you" in x and "wing 7" in x for x in t.crew.inbox("air"))
    t.hour += 48
    t.r.fast_wake([BOMBED])
    assert wing(7) not in t.game.got and wing(8) in t.game.got
    t.write("air", "leave it to air")
    assert not t.crew.state.data["held"]


def test_1382_what_the_model_ordered_itself_is_not_taken_for_the_persons(make):
    t = greeted(make())
    look = pictures(t, {"wing:7": "off"}, {"wing:7": "cas"})
    look("")
    with t.crew.gate.acting(t.crew.gate.begin("air")):
        assert t.r.delivery.deliver(wing(7)).ok
    look("")
    assert not t.crew.state.data["held"]


def test_1382_a_law_the_person_chose_holds_its_whole_group(make):
    t = greeted(make({"politics": lambda text, s: answer(rule("e", law("civilian_economy")))}))
    look = pictures(t, {"law:civilian_economy": True}, {"law:war_economy": True})
    look("")
    look("")
    t.r.fast_wake([alert("cw|x:decision", "a decision waits", alerts.URGENT)])
    assert t.asked == ["politics"] and not t.game.got


# --- a part that fails ---------------------------------------------------------------------------

def test_1382_one_model_failing_is_told_and_the_others_go_on(make):
    def dead(text, s):
        raise RuntimeError("gone")

    t = greeted(make({"air": dead, "navy": lambda text, s: answer(rule("patrol", fleet(3)))}))
    for _ in range(6):
        t.r.fast_wake([BOMBED])
        t.tick(seconds=2000)
    assert t.crew.lanes["air"].down and "not answering" in " ".join(t.told())
    assert any(status == "not answering" for _i, _l, status in listed(t.r.chat.log.path.parent, ME))
    t.r.fast_wake([alert("x:enemy_fleet", "a fleet", alerts.URGENT)])
    assert fleet(3) in t.game.got
    t.write("air", "take it back")
    assert t.crew.state.owner("air") == PERSON


# --- the wiring ----------------------------------------------------------------------------------

def test_1382_the_seat_takes_no_hold_and_asks_the_desk_only_for_what_was_handed_over(make, monkeypatch):
    from hoi4_harness import deskcmd

    t = make(spec="politics")
    for book in (deskcmd.RAID_HOLDS, deskcmd.REQUEST_HOLDS, deskcmd.AI_FILTERS):
        monkeypatch.setitem(book, ME, lambda: "held")
    went = []

    class Route:
        def usable(self):
            return True

        def __call__(self, order, rule=None):
            went.append(order)
            return baked.Delivered("live", True)

    args = SimpleNamespace(delegate="politics")
    settings = wire.desk_settings(args, {"focus": "llm", "production": "llm"})
    assert set(settings.values()) == {"game_ai"}
    desk = SimpleNamespace(settings=settings, routes={"focus": Route(), "production": t.r.delivery.deliver})
    wire.attach(t.r, desk)
    assert desk.settings == {"focus": "llm", "production": "game_ai"}
    assert not any(ME in b for b in (deskcmd.RAID_HOLDS, deskcmd.REQUEST_HOLDS, deskcmd.AI_FILTERS))
    assert desk.routes["focus"]({"name": "pick_focus", "arguments": {"focus": "x"}}).ok and went
    t.crew.take_back(["focus"])
    assert desk.settings["focus"] == "game_ai"
    assert not desk.routes["focus"]({"name": "pick_focus", "arguments": {"focus": "y"}}).ok


def test_1382_the_seats_routes_do_not_steer_the_ai_beside_the_command():
    sent = []
    delivery = SimpleNamespace(deliver_mod=lambda o, r=None: sent.append(o) or "sent")
    wire.no_steering(SimpleNamespace(delegate=None), delivery)
    assert delivery.deliver_mod(directive()) == "sent"
    wire.no_steering(SimpleNamespace(delegate="air"), delivery)
    assert not delivery.deliver_mod(directive()).ok and len(sent) == 1
    assert delivery.deliver_mod(law()) == "sent"


def test_1382_the_seat_never_owns_the_clock_and_keeps_the_sessions_unproven_words():
    profile = control_profile.resolve("commander,unproven=air", None, None, None, environ={})
    args = SimpleNamespace(delegate="air", clock="harness")
    mine = wire.take_seat(args, profile)
    assert args.clock == "player" and "air-unproven" in mine.route_words()
    assert mine.levels["timing"] == control_profile.AI and not mine.aifilter
    assert profile.levels["timing"] != mine.levels["timing"] or profile is not mine


def test_1382_ack_is_not_done(make):
    """The model is told "the game took it" until a save shows it."""
    t = greeted(make({"air": lambda text, s: answer(rule("cover", wing(7)))}))
    t.game.answer = lambda order: memchannel.Ack(1, 101, (), 1, 0.3, 1)
    t.r.fast_wake([BOMBED])
    row = t.crew.ledger.rows()[-1]
    assert row["order"] == wing(7) and row["state"] == L.POSTED != L.SHOWN
    from hoi4_harness.team.gate import STATE_WORDS
    assert "not seen in a save yet" in STATE_WORDS[row["state"]]
