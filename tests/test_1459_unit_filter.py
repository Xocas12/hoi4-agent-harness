"""#1459, #1466: the game's AI is kept off the wings and fleets the LLM ordered, by default.

In the full game of 2027-01-01 the game's air and naval AI undid 796 settings of the four LLM
countries, the standing pass gave 716 of them again, and a third of the LLM's own wing and fleet
orders repeated one already in force. The command DLL's unit filter (#1275) stops the AI from
ordering a held unit. It was off by default, and naming it did not turn it on either: the session's
profile lost the setting (#1466). Here: the filter is on in the commander preset and can be turned
off; only the units the LLM ordered are held, and they go back to the game's AI when it lets go,
while it is offline and when the harness stops; an undo that happens anyway is told in plain words;
and an order that repeats one a save shows in force is answered, not sent."""

import json
import struct
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import airnavy_cmd as anc
from hoi4_harness import cmdchannel, deskcmd, responder
from hoi4_harness import control_profile as CP
from hoi4_harness.agent.llm.claude_session import Reply
from hoi4_harness.responder import Job
from test_1084_airnavy_route import save
from test_1275_ai_filter import TF, WING, _claim, _h
from test_baked_chat import AlwaysLive, World

INTERCEPT = {"name": "wing_order", "arguments": {"action": "mission", "wing": 28,
                                                 "mission": "interception"}}
UNDONE = ("The game's air AI changed it back: wing(s) [28] on interception (the save shows mission "
          "air superiority over region 7 at base 4). It was posted again "
          "(undo 1 of 3); the next save shows whether it holds, and giving it again yourself "
          "changes nothing")


class Game:
    """The command DLL's side: it takes every post (``refuse``: it refuses the commands)."""

    def __init__(self):
        self.sent, self.refuse = [], ""

    def class_tests_on(self):
        return True

    def post_wait(self, recipe, timeout=5.0, **_kw):
        self.sent.append(recipe)
        line = (f"LLMB|v5|dll|ack|seq={len(self.sent)}|ctor=0x0|posted=1|guard=0|filter=1|staged=0"
                "|classes=19|armed=1|held=0|blocked=0|check=wrapper|lax=1|us=0|paused=0|speed=2")
        refused = "" if recipe.flags & cmdchannel.FLAG_AI_FILTER else self.refuse
        return cmdchannel.Ack(len(self.sent), posted=not refused, refused=refused, line=line)

    def commands(self):
        return [r for r in self.sent if not r.flags & cmdchannel.FLAG_AI_FILTER]

    def lists(self):
        """The unit handles of each filter list sent, in the order sent."""
        out: dict[int, list[int]] = {}
        for r in self.sent:
            if r.name == "ai filter list":
                out.setdefault(r.args[2] >> 32, []).extend(
                    struct.unpack_from("<Q", r.blob, i)[0] for i in range(0, len(r.blob), 8))
        return list(out.values())


def make(texts=(), **kw):
    """A route of GER's with the filter on for both domains, a made-up clock, and the saves the
    game would write, one per read."""
    game, t = Game(), [0.0]
    r = deskcmd.AirNavyRoute("GER", lambda order, rule=None: SimpleNamespace(ok=True),
                             lambda: game, Path("x"), lambda: {"GER": 5}, None,
                             unproven=("air", "navy"), filtered=("air", "navy"),
                             clock=lambda: t[0], sleep=lambda s: None,
                             **{"hold_deploys": False, **kw})   # the units alone (#1473 has its own)
    reads = iter(texts)
    r._save = lambda channel: next(reads)          # noqa: SLF001 - the save the game would write
    return r, game, t


def ordered(texts=(), **kw):
    """The same, after the LLM put wing 28 on interception and a pass read the order back from
    the next save and saw it in force (#1557: the pass reads an order back, its answer does not
    wait for the save)."""
    r, game, t = make([save(), save(mission=4), *texts], keep_every_s=0, **kw)
    assert "it is read back from the next save" in r(INTERCEPT).text
    assert r.keep() == ["wing_order wing(s) [28] on interception: the save of 1941.6.1.12 shows it"]
    assert r.take_news() == [] and r.book.text() == ["wing(s) [28] on interception: holding"]
    r.book.claims[("wing", 28, "mission")].posted_hour -= 200       # an AI cycle and more ago
    return r, game, t


# --- #1466: the setting reaches the session --------------------------------------------------------

def test_1466_the_filter_named_for_a_session_reaches_its_profile(tmp_path):
    assert CP.resolve(control="commander,aifilter=navy", environ={}).aifilter == {"navy"}
    assert CP.resolve(environ={CP.ENV: "commander,aifilter=air"}).aifilter == {"air"}
    file = tmp_path / "control.json"
    file.write_text(json.dumps({"preset": "commander", "aifilter": ["navy"]}), encoding="utf-8")
    assert CP.resolve(control_file=file, environ={}).aifilter == {"navy"}


def test_1466_a_saved_profile_reads_back_with_its_filter_off_included(tmp_path):
    for spec, want in (("commander,aifilter=off", set()), ("commander,aifilter=navy", {"navy"}),
                       ("commander", {"air", "navy"}), ("standard", set())):
        file = CP.save(tmp_path / spec, CP.resolve(control=spec, environ={}))
        assert json.loads(file.read_text(encoding="utf-8"))["aifilter"] == sorted(want)
        assert CP.resolve(control_file=file, environ={}).aifilter == want, spec


def test_1466_a_spec_over_a_control_file_keeps_the_files_filter_unless_it_names_one(tmp_path):
    off = CP.save(tmp_path / "off", CP.resolve(control="commander,aifilter=off", environ={}))
    navy = CP.save(tmp_path / "navy", CP.resolve(control="commander,aifilter=navy", environ={}))
    assert CP.resolve(control="micro=ai", control_file=off, environ={}).aifilter == frozenset()
    assert CP.resolve(control="micro=ai", control_file=navy, environ={}).aifilter == {"navy"}
    assert CP.resolve(control="aifilter=air", control_file=off, environ={}).aifilter == {"air"}
    assert CP.resolve(control="aifilter=off", control_file=navy, environ={}).aifilter == frozenset()


# --- #1459 (a): on in the commander preset, with a setting to turn it off ------------------------

def test_1459_the_commander_preset_holds_air_and_navy_unless_told_not_to():
    assert CP.parse(None).aifilter == {"air", "navy"}                    # what play-ai runs
    assert CP.resolve(environ={}).aifilter == {"air", "navy"}
    assert CP.parse("commander,air=steer").aifilter == {"navy"}          # only what is at command
    assert CP.parse("commander,aifilter=navy").aifilter == {"navy"}      # a domain named: that one
    for off in ("commander,aifilter=off", "commander,aifilter=none", "aifilter=off"):
        assert CP.parse(off).aifilter == frozenset(), off
    for other in ("advisor", "general", "standard", "standard,navy=command,air=command"):
        assert CP.parse(other).aifilter == frozenset(), other             # as before
    with pytest.raises(CP.ControlError, match="aifilter=off goes alone"):
        CP.parse("commander,aifilter=off,aifilter=navy")
    with pytest.raises(CP.ControlError, match="aifilter= takes air, navy or off"):
        CP.parse("commander,aifilter=focus")


def test_1459_the_profiles_own_words_read_back_and_a_control_file_can_say_off():
    for spec in (None, "commander,aifilter=off", "commander,aifilter=air", "commander,navy=steer",
                 "standard,navy=command,aifilter=navy"):
        p = CP.parse(spec)
        assert CP.parse(p.text()).aifilter == p.aifilter, spec
    assert "aifilter" not in CP.parse(None).text()
    assert CP.parse("commander,aifilter=off").text().endswith(",aifilter=off")
    for value in ("off", False, []):
        assert CP.from_mapping({"preset": "commander", "aifilter": value}).aifilter == frozenset()
    for absent in ({"preset": "commander"}, {"preset": "commander", "aifilter": None}):
        assert CP.from_mapping(absent).aifilter == {"air", "navy"}
    assert CP.from_mapping({"preset": "commander", "aifilter": ["air"]}).aifilter == {"air"}


@pytest.mark.parametrize("spec, held", [(None, {"air", "navy"}), ("commander,aifilter=off", set()),
                                        ("commander,aifilter=navy", {"navy"})])
def test_1459_the_session_builds_its_route_with_the_profiles_filter(tmp_path, monkeypatch, spec,
                                                                   held):
    from hoi4_harness import cli, country_index, live_routes
    from hoi4_harness.baked import Delivery

    link = SimpleNamespace(channel=lambda: None, dll=Path("x.dll"))
    monkeypatch.setattr(cli, "_command_link", lambda args, run_dir, user, say: link)
    monkeypatch.setattr(country_index, "for_session", lambda *a, **k: lambda: {"GER": 5})
    monkeypatch.setattr(live_routes, "carry_by_command", lambda names: None)
    monkeypatch.setattr(deskcmd, "AI_FILTERS", {})
    monkeypatch.setattr(anc, "ROUTED", set())
    monkeypatch.setattr(anc, "BOOKS", {})
    resolved = CP.resolve(control=spec, environ={})
    profile = SimpleNamespace(route_words=lambda: ["air", "navy"], unknown_routes=(),
                              aifilter=resolved.aifilter)
    said, delivery = [], Delivery("GER", None, enabled=False, queue=False)
    args = SimpleNamespace(command_route="", game_dir=str(tmp_path), _profile=profile)
    cli._command_routes(args, "GER", delivery, None, tmp_path, tmp_path, said.append)
    route = delivery.command_routes["wing_order"]
    assert route.filtered == held
    assert (deskcmd.AI_FILTERS.get("GER") is route) is bool(held)
    assert any("aifilter=off turns it off" in line for line in said) is bool(held)


# --- #1459 (b): only what the LLM ordered is held -------------------------------------------------

def test_1459_only_the_units_the_llm_ordered_are_held():
    r, game, _t = make([save(), save(mission=4)])
    assert r.keep_filter() == "" and game.sent == []          # nothing ordered: nothing is sent
    r(INTERCEPT)
    # the save has a task force of GER's too (7156, fleet 7157): never ordered, never named
    assert r.held_units() == [("wing", 28)]
    # #1622: the list went out in the order's own call, before its command: nothing new now
    assert game.lists() == [[_h(WING, 28)]]
    assert r.keep_filter() == ""
    held = " ".join(anc.filter_text(r))
    assert "wing 28" in held and "7156" not in held


# --- #1459 (c): the units go back -----------------------------------------------------------------

def test_1459_a_unit_the_llm_lets_go_is_the_games_ais_again():
    r, game, t = make([save(), save(mission=4), save(mission=4)])
    r(INTERCEPT)
    _claim(r, "task_force", 7156)
    r.keep_filter()
    assert game.lists()[-1] == [_h(TF, 7156), _h(TF, 7157), _h(WING, 28)]
    got = r({"name": "wing_order", "arguments": {"action": "release", "wings": [28]}})
    assert got.ok and "handed back to the game's AI" in got.text
    t[0] += 1
    assert "wing" not in r.keep_filter() and game.lists()[-1] == [_h(TF, 7156), _h(TF, 7157)]


def test_1459_while_the_llm_is_offline_its_units_are_the_games_ais_and_then_its_own_again():
    r, game, t = ordered([save(mission=1)])
    r.keep_filter()
    assert game.lists()[-1] == [_h(WING, 28)]
    posted = len(game.commands())
    assert "offline (usage limit)" in r.llm("usage limit") and r.llm("usage limit") == ""
    t[0] += 1
    said = r.keep_filter()
    assert "the LLM is offline (usage limit)" in said and game.lists()[-1] == []
    assert anc.filter_text(r)[0].endswith("none yet")
    # the AI changes the wing's mission meanwhile: the standing pass stands down, nothing is read
    assert r.keep() == [] and len(game.commands()) == posted
    assert "is back" in r.llm("") and r.llm("") == ""
    t[0] += 1
    r.keep_filter()
    assert game.lists()[-1] == [_h(WING, 28)]
    # the pass after it: what the AI changed is given again at once and is not counted an undo
    lines = r.keep()
    assert lines == ["The game's AI while you were offline changed it back: wing(s) [28] on "
                     "interception. It was posted again; the next save shows whether it holds, and "
                     "giving it again yourself changes nothing"]
    assert len(game.commands()) == posted + 1
    assert r.book.claims[("wing", 28, "mission")].undone == 0
    assert r.book.text() == ["wing(s) [28] on interception: undone by the game's AI while you were "
                             "offline, posted again; the next save shows whether it holds, and "
                             "giving it again yourself changes nothing"]


def test_1459_the_responder_tells_the_route_when_the_llm_goes_offline_and_comes_back(monkeypatch):
    r, game, _t = ordered()
    r.keep_filter()
    assert game.lists()[-1] == [_h(WING, 28)]
    monkeypatch.setitem(anc.BOOKS, "GER", r)
    said, sent = [], []
    me = SimpleNamespace(tag="GER", _log=said.append, clock_hold=None, urgent_hold=None,
                         _llm_hold=None, ai_filter_tick=lambda: sent.append(r.keep_filter()))
    me._units_to_ai = lambda state, row: responder.Responder._units_to_ai(me, state, row)
    responder.Responder._llm_changed(me, "offline", {"kind": "usage limit"})
    assert r.away == "usage limit" and game.lists()[-1] == []
    assert "its wings and fleets are the game's AI's until it is back" in said[0]
    responder.Responder._llm_changed(me, "online", {"kind": "usage limit"})
    assert r.away == "" and len(sent) == 2 and "the LLM is back" in said[1]
    # a country with no air and navy route has nothing to give back
    monkeypatch.delitem(anc.BOOKS, "GER")
    responder.Responder._llm_changed(me, "offline", {"kind": "outage"})
    assert len(said) == 2 and r.away == ""


def test_1459_the_harness_stopping_gives_every_unit_back():
    r, game, _t = ordered()
    r.keep_filter()
    assert r.release_filter() == "the game's AI has the fleets and wings back"
    assert game.sent[-1].name == "ai filter release"
    assert game.sent[-1].args == (cmdchannel.AF_RELEASE | 5 << 16,)


def test_1459_a_list_over_the_dlls_limit_holds_what_fits_and_says_so():
    r, game, _t = make()
    for ident in range(1, cmdchannel.AF_MAX + 4):
        _claim(r, "wing", ident)
    said = r.keep_filter()
    assert len(game.lists()[-1]) == cmdchannel.AF_MAX
    assert f"3 more than the DLL's {cmdchannel.AF_MAX} are not held" in said


# --- #1459 (d): an undo is told in plain words ---------------------------------------------------

def test_1459_the_llm_is_told_in_plain_words_when_the_ai_undoes_an_order():
    r, game, _t = ordered([save(mission=1)])
    posted = len(game.commands())
    assert r.keep() == [UNDONE] and len(game.commands()) == posted + 1
    assert r.book.text() == ["wing(s) [28] on interception: undone by the game's air AI 1 "
                             "time(s), posted again; the next save shows whether it holds, and "
                             "giving it again yourself changes nothing"]
    assert r.take_news() == [UNDONE] and r.take_news() == []


def test_1459_an_order_that_could_not_be_given_again_says_so_and_what_to_do():
    r, game, _t = ordered([save(mission=1)])
    game.refuse = "the wing is in combat"
    assert r.keep() == ["The game's air AI changed it back: wing(s) [28] on interception (the "
                        "save shows mission air superiority over region 7 at base 4). It could "
                        "not be posted again (undo 1 of 3): the wing is in combat. Give the "
                        "order again if you still want it"]


def test_1459_an_order_dropped_after_three_undos_is_told_too():
    r, _game, _t = ordered([save(mission=1)] * 3)
    claim = r.book.claims[("wing", 28, "mission")]
    for _ in range(2):
        assert len(r.keep()) == 1
        claim.posted_hour -= 200
    r.take_news()
    assert r.keep() == [] and r.book.claims == {}
    news = r.take_news()
    assert len(news) == 1 and news[0].startswith("Your order does not hold: wing(s) [28] on")
    assert "moved wing 28 back 3 times" in news[0]


def test_1459_the_standing_pass_puts_its_news_into_the_llms_next_prompt(monkeypatch):
    r, _game, _t = ordered([save(mission=1)])
    monkeypatch.setitem(anc.BOOKS, "GER", r)
    said, told = [], []
    me = SimpleNamespace(tag="GER", _log=said.append, plan_news=[], _standing_note=told.append)
    responder.Responder.standing_tick(me).join(10)
    assert me.plan_news == [f"standing orders: {UNDONE}"] and told == [UNDONE]
    assert said == [f"responder GER: standing orders: {UNDONE}"]


def test_1459_the_planning_prompt_says_what_the_ai_undid_until_a_turn_has_finished(tmp_path,
                                                                                    monkeypatch):
    w = World(tmp_path, monkeypatch)
    turn = {"n": 0}

    def plan(text, session, **_):
        turn["n"] += 1
        return Reply(timed_out=True) if turn["n"] == 1 else {"rules": [], "summary": "x",
                                                             "messages": []}

    sov = w.responder("SOV", plan=plan, live=AlwaysLive())
    sov._standing_note(UNDONE)
    for reason in ("one", "two", "three"):
        sov.plan_job(Job(reasons=[reason]))
    first, second, third = sov.plan_session.prompts
    line = "Your wing and fleet orders since your last planning turn: " + UNDONE
    assert line in first and line in second and UNDONE not in third
    # the newest lines only, and the prompt says how many it leaves out
    for n in range(sov.STANDING_NEWS_MAX + 3):
        sov._standing_note(f"line {n}")
    sov.plan_job(Job(reasons=["four"]))
    fourth = sov.plan_session.prompts[3]
    assert "(3 earlier ones left out): line 3; line 4;" in fourth and "line 2;" not in fourth
    sov.plan_job(Job(reasons=["five"]))
    assert "since your last planning turn" not in sov.plan_session.prompts[4]
    sov.close()


# --- #1459 (e): a repeat of an order in force ----------------------------------------------------

def test_1459_a_repeat_of_an_order_a_save_shows_in_force_is_answered_and_not_sent():
    r, game, _t = make([save(), save(mission=4)])
    assert "posted as the air screen's own command" in r(INTERCEPT).text
    posted = len(game.sent)
    again = r(INTERCEPT)                    # one read, and the save has no more to give
    assert again.ok and again.channel == "live" and not again.pending
    assert again.text == ("wing_order wing(s) [28] on interception: already in force (it is your "
                          "standing order and a save read just now shows it), so nothing was sent")
    assert len(game.sent) == posted


def test_1459_a_repeat_is_sent_when_the_save_does_not_show_it_in_force():
    # the AI changed the mission back and no pass has given it again: the save read for the
    # repeat is the one that shows it, so the order goes out
    r, game, _t = make([save(), save(mission=1)])
    r(INTERCEPT)
    posted = len(game.commands())
    again = r(INTERCEPT)
    assert "posted as the air screen's own command" in again.text
    assert len(game.commands()) == posted + 1


def test_1459_an_order_that_differs_or_has_no_standing_order_is_sent():
    r, game, _t = make([save(), save(mission=4), save(mission=4, period=0)])
    r(INTERCEPT)
    other = {"name": "wing_order", "arguments": {"action": "mission", "wing": 28,
                                                 "mission": "air_superiority"}}
    posted = len(game.commands())
    assert "posted as the air screen's own command" in r(other).text       # another mission
    assert len(game.commands()) == posted + 1
    # period 0 is in the save already, but the LLM never ordered it: it is sent, and claimed
    day = {"name": "wing_order", "arguments": {"action": "period", "wing": 28, "period": "day"}}
    assert "posted as the air screen's own command" in r(day).text
    assert len(game.commands()) == posted + 2 and ("wing", 28, "period") in r.book.claims


def test_1459_a_fleets_area_is_in_force_only_when_it_is_the_whole_area():
    w = anc.world(save(regions="50 51", tf_mission=1), "GER")    # on patrol (#1585: not reserve)
    plan = anc.plan_fleet({"action": "set_regions", "task_force": 7156, "region": 50}, w)
    assert anc.shows(w, "task_force", 7156, plan.check) and not anc.in_force(w, plan, 7156)
    assert anc.in_force(anc.world(save(regions="50", tf_mission=1), "GER"), plan, 7156)
    book = anc.Standing()
    book.claim(plan, w.hour)
    assert book.repeats(plan)
    other = anc.plan_fleet({"action": "set_regions", "task_force": 7156, "region": 51}, w)
    assert not book.repeats(other)
