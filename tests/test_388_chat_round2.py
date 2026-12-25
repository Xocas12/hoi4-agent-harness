"""#388: rehearsal 5 (12-18, main b24278e): quiet broken at speed, a war turned around, the plan
leaked and voiced after the fact, and ages guessed.

Every line quoted here is from the rehearsal: chat.jsonl (ids in the comments), GER's
timeline.jsonl, and the game log's LLMB lines (verbatim, with their stamps). The game ran a month
per 20 to 40 s of wall time; a scripted person played HAI.
"""

from __future__ import annotations

from hoi4_harness import baked
from hoi4_harness import chat_facts as F
from hoi4_harness import initiative as ini
from hoi4_harness import perception as P
from hoi4_harness import war_ledger as WL
from hoi4_harness.initiative import Initiative
from test_323_chat_initiative import Clock
from test_371_war_ledger import _tick
from test_380_speak_at_key_moments import _ger

#: Chat id 21 and 22, and the unprompted id 23 that came 132 s of wall time after id 22.
ASK_QUIET = "ok please stay quiet for a while, I need to think. no more messages unless I talk to you."
IM_BACK = ("yeah ok i'm back. greece just dragged themselves into this mess, so now i got headaches "
           "in the balkans too. still dealing with the british empire and whatever else decides to "
           "show up. you good in the caribbean still?")
#: Chat id 24, to faction:axis.
GREECE_ON_US = ("greece just went to war against us. anyone got eyes on what they're doing or who's "
                "pushing them?")
#: Chat id 24 said of a war we declared (GREECE_ON_US is a war GER joined: kind 21 only).
POLAND_ON_US = ("poland just went to war against us. anyone got eyes on what they're doing or who's "
                "pushing them?")
#: Chat id 19, to global, from a plan job on 1940-06-06.
DEN_NOR_NEXT = ("scandinavia and the low countries are open now too. denmark and norway first, benelux "
                "right behind. lot of fronts at once but nobody's stopping any of them yet.")
#: Chat id 31, to the person, unprompted, 1941-05-28.
EAST_IN_FOCUS = ("britain's tied down and bleeding manpower too. starting to look like the east is "
                 "coming into focus sooner than i thought. still got a lot of grinding left but the "
                 "dominoes are falling right on schedule.")

#: The game log's lines (verbatim) for the wars named above.
LOG = {
    "POL": ["[14:48:56][1939.08.30.02]: LLMB|v5|evt|tag=GER|other=POL|kind=1|detail=0"],
    "ENG": ["[14:48:57][1939.08.30.24]: LLMB|v5|evt|tag=GER|other=ENG|kind=21|detail=0"],
    "ITA": ["[14:53:07][1940.03.26.02]: LLMB|v5|evt|tag=ITA|other=ENG|kind=21|detail=0"],
    "NORTH": ["[14:51:54][1940.01.28.02]: LLMB|v5|evt|tag=GER|other=DEN|kind=1|detail=0",
              "[14:51:56][1940.01.29.02]: LLMB|v5|evt|tag=GER|other=NOR|kind=1|detail=0",
              "[14:52:28][1940.02.25.02]: LLMB|v5|evt|tag=GER|other=LUX|kind=1|detail=0",
              "[14:52:29][1940.02.26.02]: LLMB|v5|evt|tag=GER|other=HOL|kind=1|detail=0",
              "[14:52:30][1940.02.27.02]: LLMB|v5|evt|tag=GER|other=BEL|kind=1|detail=0"],
    "GRE": ["[14:57:17][1940.10.07.02]: LLMB|v5|declare|for=GER|tag=ITA|target=GRE",
            "[14:57:18][1940.10.08.03]: LLMB|v5|evt|tag=GER|other=GRE|kind=21|detail=0"],
    "SOV": ["[15:02:18][1941.05.26.02]: LLMB|v5|evt|tag=GER|other=SOV|kind=1|detail=0"],
}


def _quiet(text, session, **_):
    return {"messages": [], "wants_plan_change": False} if session.role != "plan" else \
        {"rules": [], "summary": ""}


def _ger_seen(tmp_path, monkeypatch, chat, today, *wars, person="HAI"):
    """GER with a perception fed the rehearsal's war lines, ``today`` the log's date now."""
    from test_baked_chat import News, World

    w = World(tmp_path, monkeypatch, person=person, llm=())
    p = P.Perception(None, "GER")
    r = w.responder("GER", chat, chat, news=News(), perception=p)
    p.set_interest(r.interest)
    lines = [ln for war in wars for ln in LOG[war]]
    # The day's war lines name every enemy, as the mod prints them each tick.
    enemies = {ln.split("other=")[1][:3]: 0 for ln in lines if "|tag=GER|other=" in ln}
    p.feed(lines + _tick(today.replace("-", "."), enemies))
    monkeypatch.setattr(r, "_now_date", lambda: today)
    return w, r, p


# --- (1) quiet ---------------------------------------------------------------------------------------


def test_388_quiet_holds_15_real_minutes_when_the_game_days_run_out_at_speed():
    clock = Clock(1_797_602_150.0)                       # chat id 22, "got it, keeping quiet."
    i = Initiative("GER", None, clock=clock)
    i.set_quiet("1940-07-01", 30)                        # the date the timeline's quiet mark has
    clock.t = 1_797_602_282.2                            # chat id 23, 132 s later, on 1940-11-07
    assert i.quiet_left("1940-11-07") == 0               # the 30 game days are long gone
    assert i.hushed("1940-11-07") and "real minutes" in i.quiet_reason("1940-11-07")
    assert i.due("1940-11-07", ["[1940-10-08] war: GER and GRE at war"]) is None
    kept, held = i.admit([{"to": "person", "text": IM_BACK}], "1940-11-07")
    assert kept == [] and "quiet" in held[0][2]
    clock.t = 1_797_602_150.0 + ini.QUIET_MIN_WALL_S + 1
    assert not i.hushed("1940-11-07")


def test_388_the_person_writing_again_ends_the_wall_minimum_not_the_game_days():
    clock = Clock(1_797_602_150.0)
    i = Initiative("GER", None, clock=clock)
    i.set_quiet("1940-07-28", 30)
    i.person_spoke("1940-08-10")                         # 13 of the 30 game days gone
    assert i.quiet_wall_left() == 0 and i.hushed("1940-08-10")
    assert not i.hushed("1940-08-28")
    i.set_quiet("1940-08-28", 30)
    i.set_quiet("1940-08-29", 0)                         # "fine to talk again" (chat id 25)
    assert not i.hushed("1940-08-29") and i.after_quiet("1940-08-29") is None


def test_388_the_first_own_line_after_a_quiet_may_not_announce_the_return():
    clock = Clock(1_797_602_150.0)
    i = Initiative("GER", None, clock=clock, gap_s=0)
    i.set_quiet("1940-07-28", 30)
    clock.t += ini.QUIET_MIN_WALL_S + 1
    assert i.after_quiet("1940-11-07") == "1940-07-28"
    kept, held = i.admit([{"to": "person", "text": IM_BACK},
                          {"to": "faction:axis", "text": "balkans are a mess, anyone free?"}], "1940-11-07")
    assert [m["to"] for m in kept] == ["faction:axis"]
    assert held[0][0] == "person" and "don't announce you're back" in held[0][2]
    assert not held[0][2].startswith("not sent:")       # the send-back path gives it to the model
    i.record(["faction:axis"], "1940-11-07")
    assert i.after_quiet("1940-11-07") is None           # the first own line is out: no more care


def test_388_rehearsal_quiet_flow_no_speak_two_minutes_later_and_no_im_back(tmp_path, monkeypatch):
    def script(text, session, **_):
        if session.role == "speak":
            if "were not sent" in text:
                return {"messages": [{"to": "person", "text": "balkans are a mess. you good down there?"}],
                        "wants_plan_change": False}
            return {"messages": [{"to": "person", "text": IM_BACK}], "wants_plan_change": False}
        if "wrote to you: ok please stay quiet" in text:
            return {"messages": [{"to": "person", "text": "got it, keeping quiet."}],
                    "wants_plan_change": False, "quiet_days": 30}
        return {"messages": [], "wants_plan_change": False}

    w, clock, news, ger = _ger(tmp_path, monkeypatch, script, start=1_797_602_139.0)
    news.set("1940-07-20")
    ger.tick()
    w.log.post("person", "GER", ASK_QUIET, "1940-07-20")
    ger.tick()
    assert w.lines()[-1] == ("GER", "person", "got it, keeping quiet.")
    clock.t += 132                                           # chat id 23's wall time
    news.set("1940-11-07")
    news.notes = ["war: GER and GRE at war (GER on the attacking side)"]
    assert ger.tick().get("speak") is None
    assert ger.speak_session.prompts == []
    clock.t += ini.QUIET_MIN_WALL_S
    news.set("1940-12-01")
    news.notes = ["war: GER declared war on YUG"]
    out = ger.tick()
    assert out.get("speak") is not None
    assert "asked you to stay quiet and has not written to you since" in ger.speak_session.prompts[0]
    assert "don't announce you're back" in ger.speak_session.prompts[1]
    assert w.lines()[-1] == ("GER", "person", "balkans are a mess. you good down there?")
    assert not any("i'm back" in text for _f, _t, text in w.lines())


# --- (2) who started a war ---------------------------------------------------------------------------


def test_388_kind_21_news_names_the_sides_not_who_joined(tmp_path):
    log = tmp_path / "game.log"
    log.write_text("", encoding="utf-8")
    news = baked.GameNews(log, "GER", "HAI")
    news.read_dated()
    log.write_text("\n".join(LOG["GRE"] + LOG["SOV"]) + "\n", encoding="utf-8")
    notes = news.read_dated()
    assert ("1940-10-08", "war: GER and GRE at war (GER on the attacking side)") in notes
    assert ("1941-05-26", "war: GER declared war on SOV") in notes
    assert not any("entered a war against" in text for _d, text in notes)
    p = P.Perception(None, "GER", interest=lambda: {"GER"})
    alerts = p.feed(LOG["GRE"])
    assert [a.text for a in alerts] == ["war: GER and GRE at war (GER on the attacking side)"]


def test_388_the_war_ledger_says_how_each_war_began():
    p = P.Perception(None, "GER", interest=lambda: {"GER"})
    p.feed(LOG["POL"] + LOG["ENG"] + LOG["GRE"] + _tick("1940.11.07", {"POL": 1, "ENG": 0, "GRE": 0}))
    text = p.war_text()
    assert "POL (since 1939-08-30, 14 months ago, you declared war on them)" in text
    assert "ENG (since 1939-08-30, 14 months ago, your side is the attacker)" in text
    # ITA declared on GRE the day before GER came in: GER joined Italy's war (#410).
    assert "GRE (since 1940-10-08, 4 weeks ago, you joined ITA's war on them" in text
    assert "don't say who started it" in text


def test_388_a_war_we_declared_turned_around_is_a_claim():
    # Only our declaration (kind 1) says who started a war; a kind 21 line names the sides, not
    # who joined (#389 review), so Greece's line alone flags nothing: see test_389_review.py.
    p = P.Perception(None, "GER", interest=lambda: {"GER"})
    p.feed(LOG["POL"] + _tick("1939.09.10", {"POL": 0}))
    facts = p.war_text()
    poland = POLAND_ON_US
    assert F.unsupported(poland, facts, "GER") == [("poland", "on_us")]
    assert "right way round" in F.note([("poland", "on_us")])
    news = "[1939-08-30] war: GER declared war on POL"
    assert F.unsupported(poland, news, "GER") == [("poland", "on_us")]
    # Said the right way round, or where the other side did declare, it passes.
    assert F.unsupported("we rolled into poland", facts, "GER") == []
    theirs = "  - front: POL (since 1939-08-30, 2 weeks ago, they declared war on you)"
    assert F.unsupported(poland, theirs, "GER") == []


def test_388_a_turned_around_war_goes_back_to_the_model(tmp_path, monkeypatch):
    def chat(text, session, **_):
        if "were not sent" in text:
            assert "right way round" in text
            return {"messages": [{"to": "ITA", "text": "we're into poland now. "
                                                       "anyone got eyes on the soviets?"}],
                    "wants_plan_change": False}
        return {"messages": [{"to": "ITA", "text": POLAND_ON_US}], "wants_plan_change": False}

    _w, r, _p = _ger_seen(tmp_path, monkeypatch, chat, "1939-09-10", "POL")
    result = r.speak_turn(["a regular look"])
    assert len(r.speak_session.prompts) == 2
    assert [s.message.text for s in result.sent] == [
        "we're into poland now. anyone got eyes on the soviets?"]


# --- (3) the plan leaked to everyone, and voiced after the fact -----------------------------------------


def test_388_operations_under_way_called_to_come_are_found():
    begun = {"DEN", "NOR", "LUX", "HOL", "BEL", "ENG", "FRA"}
    found = F.plan_talk(DEN_NOR_NEXT, "GER", begun)
    assert [(kind, set(tags)) for _s, kind, tags in found] == [
        ("stale", {"DEN", "NOR", "HOL", "BEL", "LUX"})]
    assert F.plan_talk(EAST_IN_FOCUS, "GER", {"ENG", "SOV"})[0][1:] == ("stale", ("SOV",))
    assert F.plan_talk(EAST_IN_FOCUS, "GER", {"ENG"})[0][1:] == ("next", ("SOV",))
    # A question, a denial or a line about what is happening names no operation to come.
    for line in ("are the soviets next?", "i'm not going after sweden", "norway's just mopping up"):
        assert F.plan_talk(line, "GER", set()) == [], line


def test_388_a_stale_plan_line_to_everyone_goes_back_then_the_stale_sentence_is_cut(tmp_path, monkeypatch):
    def chat(text, session, **_):
        return {"messages": [{"to": "global", "text": DEN_NOR_NEXT}], "wants_plan_change": False}

    w, r, _p = _ger_seen(tmp_path, monkeypatch, chat, "1940-06-06", "NORTH")
    result = r.speak_turn(["a regular look"])
    assert len(r.speak_session.prompts) == 2
    assert "under way or done" in r.speak_session.prompts[1]
    assert "at war with DEN since 1940-01-28, 4 months ago" in r.speak_session.prompts[1]
    assert [s.message.text for s in result.sent] == [
        "scandinavia and the low countries are open now too. lot of fronts at once but nobody's "
        "stopping any of them yet."]


def test_388_east_coming_into_focus_two_days_after_the_declaration_goes_back(tmp_path, monkeypatch):
    def chat(text, session, **_):
        if "were not sent" in text:
            return {"messages": [{"to": "person", "text": "britain's tied down and the east is a "
                                                          "grind already. lots left to do."}],
                    "wants_plan_change": False}
        return {"messages": [{"to": "person", "text": EAST_IN_FOCUS}], "wants_plan_change": False}

    _w, r, _p = _ger_seen(tmp_path, monkeypatch, chat, "1941-05-28", "SOV")
    result = r.speak_turn(["a regular look"])
    assert "at war with SOV since 1941-05-26, 2 days ago" in r.speak_session.prompts[1]
    assert [s.message.text for s in result.sent] == [
        "britain's tied down and the east is a grind already. lots left to do."]


def test_388_a_next_target_where_the_person_reads_goes_back_once_and_a_resent_bluff_passes(
        tmp_path, monkeypatch):
    def chat(text, session, **_):
        return {"messages": [{"to": "global", "text": EAST_IN_FOCUS}], "wants_plan_change": False}

    _w, r, _p = _ger_seen(tmp_path, monkeypatch, chat, "1941-04-24")
    result = r.speak_turn(["a regular look"])
    assert len(r.speak_session.prompts) == 2
    assert "names your next operation where the person" in r.speak_session.prompts[1]
    assert [s.message.text for s in result.sent] == [EAST_IN_FOCUS]     # sent again: a bluff


def test_388_a_next_target_to_a_line_the_person_cannot_read_is_not_held(tmp_path, monkeypatch):
    def chat(text, session, **_):
        return {"messages": [{"to": "ITA", "text": EAST_IN_FOCUS}], "wants_plan_change": False}

    _w, r, _p = _ger_seen(tmp_path, monkeypatch, chat, "1941-04-24")
    result = r.speak_turn(["a regular look"])
    assert len(r.speak_session.prompts) == 1 and len(result.sent) == 1


def test_388_speak_and_plan_prompts_forbid_naming_the_next_operation_with_no_enemy_person(
        tmp_path, monkeypatch):
    _w, r, _p = _ger_seen(tmp_path, monkeypatch, _quiet, "1940-06-05", "NORTH")
    speak = r.speak_prompt(["a regular look"])
    assert "aim the line at them" not in speak            # HAI is not at war with GER
    rule = ("Never name your own next operation or target, unless as a deliberate bluff, in a line "
            "the person or an enemy can read: global (everyone), the person and any channel they are in")
    assert rule in speak
    r.queue_plan("something happened in the game: war: GER declared war on DEN")
    r.run_pending_job()
    assert rule in r.plan_session.prompts[-1]


def test_388_prompts_list_the_plan_steps_already_done(tmp_path, monkeypatch):
    _w, r, _p = _ger_seen(tmp_path, monkeypatch, _quiet, "1941-05-28", "POL", "SOV")
    r.plan = {"summary": "launches an all-out Barbarossa against the USSR once the focus tree "
                         "commits to it", "rules": [{"id": "invade_poland"}, {"id": "invade_ussr"}]}
    speak = r.speak_prompt(["a regular look"])
    line = speak.split("Steps of that plan already under way or done", 1)[1].split("\n", 1)[0]
    assert "at war with SOV since 1941-05-26, 2 days ago" in line
    assert "at war with POL since 1939-08-30" in line
    r.queue_plan("a look")
    r.run_pending_job()
    assert "at war with SOV since 1941-05-26, 2 days ago" in r.plan_session.prompts[-1]


# --- (4) ages ----------------------------------------------------------------------------------------


def test_388_dates_carry_their_age_so_the_model_need_not_count():
    # Chat id 35 (1941-07-10): "a couple weeks back" of the declaration on 1941-05-26.
    assert baked.dated_text(("1941-05-26", "war: GER declared war on SOV"), "1941-07-10") == \
        "[1941-05-26, 6 weeks ago] war: GER declared war on SOV"
    assert "[1941-05-26, 6 weeks ago] war: GER declared war on SOV" in baked.since_you_looked(
        [("1941-05-26", "war: GER declared war on SOV")], "1941-07-10")
    assert [WL.ago(d, t) for d, t in (("1940-05-25", "1940-05-25"), ("1940-05-24", "1940-05-25"),
                                      ("1941-05-26", "1941-05-28"), ("1940-03-26", "1940-05-25"),
                                      ("1939-08-30", "1941-11-07"), ("1941-06-01", "1941-05-28"))] == [
        "today", "1 day ago", "2 days ago", "2 months ago", "2 years ago", ""]


def test_388_the_ledger_gives_an_ally_its_age(tmp_path, monkeypatch):
    # Chat id 16 (1940-05-25): "italy came in on my side a few weeks back"; ITA's lines are 03-26.
    p = P.Perception(None, "GER", interest=lambda: {"GER"})
    p.feed(LOG["ENG"] + _tick("1940.03.20", {"ENG": 0}) + LOG["ITA"] + _tick("1940.05.25", {"ENG": 0}))
    assert "Also fighting your enemies: ITA (since 1940-03-26, 2 months ago)" in p.war_text()


def test_388_speak_news_and_reasons_carry_their_age(tmp_path, monkeypatch):
    _w, r, _p = _ger_seen(tmp_path, monkeypatch, _quiet, "1941-07-10", "SOV")
    prompt = r.speak_prompt([baked.dated_text(("1941-05-26", "war: GER declared war on SOV"), "1941-07-10")],
                            [("1941-05-26", "war: FIN declared war on SOV")], r._tree_text("speak"))
    assert "- [1941-05-26, 6 weeks ago] war: GER declared war on SOV" in prompt
    assert "[1941-05-26, 6 weeks ago] war: FIN declared war on SOV" in prompt
    assert "SOV (since 1941-05-26, 6 weeks ago, you declared war on them)" in prompt
