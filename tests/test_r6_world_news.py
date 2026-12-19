"""#398. Rehearsal 6 (12-19, GER the LLM, a person as HAI, 1939-08-20 -> 1942-01-04): what GER was told
of the world, and of its own diplomacy, when the person asked about it.

tests/fixtures/r6_world/rehearsal6_game_log.txt is every ``diplo``, ``event``, ``declare``, ``evt``
and ``ctl`` line of that run's game.log, copied word for word (C:/dev/hoi4-rehearse/rehearsal6-copy). The
replay feeds it through Perception.feed as the live run did and renders the World news section
as of the day the person asked.

What GER said, and what the section held then (main f18182c):

* 1941-04-03, "is bulgaria with you?" -> "haven't heard anything". ``diplo|k=access|tag=GER|
  other=BUL|on=1`` (1940.11.04) was item 27 of 59: 14 shown, all faction joins and peace
  conferences of minors; the section's rule said to deny the rest.
* 1941-04-20, "finland guarantee?" -> "dunno". The guarantee (1941.02.19) was item 22; the NAP
  of 1940.06.20 had aged out after 180 days though it was still in force.
* 1940-09-13, the Second Vienna Award (news.15, 1940.08.12) -> "haven't seen anything": item 38.
* 1941-11-20, the SOV-JAP pact (1941.09.29) -> "haven't picked that up": item 16.
* 1941-02-19, the Greek conference: three lines, two of them "you (a winner) and GRE (a loser)",
  and none saying ITA took every state -> "we both carved up greece".
* 1940-04-19, France capitulated: kind=27 lines for FRA taking back Brittany and Var (FRA's own
  states, ``ctl ... owner=FRA``) became "FRA took Brittany, Var - your core states" -> "france
  of all countries took some of my core territory".
* 1939-09-03: "FRA and POL signed a non-aggression pact" (allies at war with GER) and "ENG's
  guarantee of POL ended" (ENG had just gone to war for POL).
"""

from __future__ import annotations

import re
from pathlib import Path

from hoi4_harness import perception as P
from hoi4_harness import world_news
from test_391_world_news import _events

LOG = Path(__file__).parent / "fixtures" / "r6_world" / "rehearsal6_game_log.txt"
_DAY = re.compile(r"^\[[^\]]*\]\[(\d{4})\.(\d{1,2})\.(\d{1,2})")


def _replay(until: str, titles: bool = False) -> P.Perception:
    """GER's perception thread fed the run's lines up to the end of ``until`` (ISO)."""
    p = P.Perception(None, "GER")
    if titles:
        p.world.events = _events("GER")
    batch, day = [], ""
    for raw in LOG.read_text(encoding="utf-8").splitlines():
        m = _DAY.match(raw)
        d = f"{int(m[1]):04d}-{int(m[2]):02d}-{int(m[3]):02d}" if m else day
        if d > until:
            break
        if d != day and batch:
            p.feed(batch)
            batch = []
        day = d
        batch.append(raw)
    if batch:
        p.feed(batch)
    return p


def _shown(p: P.Perception, today: str) -> str:
    return p.world_text(today)


# --- P3: GER's own diplomacy ---------------------------------------------------------------------

def test_r6_own_access_through_bulgaria_is_in_the_prompt_when_the_person_asks():
    text = _shown(_replay("1941-04-03"), "1941-04-03")
    assert "you got military access through BUL" in text, text


def test_r6_own_finland_guarantee_and_pact_are_in_the_prompt_when_the_person_asks():
    text = _shown(_replay("1941-04-20"), "1941-04-20")
    assert "you guaranteed FIN's independence" in text, text
    # Signed 1940-06-20, never ended: still in force ten months on.
    assert "you and FIN signed a non-aggression pact" in text, text


def test_r6_a_relation_in_force_never_ages_out_and_an_ended_one_leaves_the_block():
    p = _replay("1941-06-30")
    text = _shown(p, "1941-06-30")
    after = text.split(world_news.STANDING + "\n")[1].splitlines() if world_news.STANDING in text else []
    block = "\n".join(ln for ln in after[:next((i for i, ln in enumerate(after)
                                                 if not ln.startswith("- ")), len(after))])
    assert "you and FIN signed a non-aggression pact" in block
    # diplo|k=nap|tag=GER|other=SOV|on=0 at 1941.05.26: news now, not a standing relation.
    assert "SOV" not in block
    assert "the non-aggression pact of you and SOV ended" in text


def test_r6_the_rule_no_longer_tells_the_model_to_deny_what_it_was_counted():
    text = _shown(_replay("1941-04-03"), "1941-04-03")
    assert "more, older or less important" in text
    assert "say you haven't heard" not in text
    assert "you'd have to check" in text


# --- P4: news windows and third-party pacts ------------------------------------------------------

def test_r6_the_second_vienna_award_is_shown_a_month_later():
    text = _shown(_replay("1940-09-13", titles=True), "1940-09-13")
    assert "news: 'Second Vienna Award' (news.15)" in text, text


def test_r6_the_soviet_japanese_pact_is_shown_seven_weeks_later():
    text = _shown(_replay("1941-11-20"), "1941-11-20")
    assert "SOV and JAP signed a non-aggression pact" in text, text


def test_r6_a_minors_faction_move_does_not_hold_a_top_slot_for_a_year():
    text = _shown(_replay("1940-09-13"), "1940-09-13")
    shown = [ln for ln in text.splitlines() if ln.startswith("- [")]
    # LUX/HOL/INS/BEL/COG joined ENG's faction 1939-09/1940-02: rank 1 for a year on main.
    assert not any("LUX joined ENG's faction" in ln for ln in shown[:8]), shown


def test_r6_hungarys_join_is_one_line_not_three():
    text = _shown(_replay("1940-12-01"), "1940-12-01")
    hun = [ln for ln in text.splitlines() if "HUN" in ln and "faction" in ln]
    assert len(hun) == 1, hun


# --- P5: the Greek peace conference --------------------------------------------------------------

def test_r6_the_greek_conference_is_one_line_saying_italy_took_it_and_you_gained_nothing():
    text = _shown(_replay("1941-03-31"), "1941-03-31")
    conf = [ln for ln in text.splitlines() if "peace conference" in ln and "GRE" in ln]
    assert len(conf) == 1, conf
    assert "ITA annexed GRE" in conf[0] and "you gained no state" in conf[0], conf
    assert "(a winner)" not in text
    # The peace plugin's notes of the same evt lines (peace.peace_news) fold into it too.
    p = _replay("1941-03-31")
    for what in ("is about to begin", "began", "ended"):
        p.world.note("1941-02-19", f"peace conference {what}: GER (a winner) and GRE (a loser)")
    conf = [ln for ln in _shown(p, "1941-03-31").splitlines() if "peace conference" in ln]
    assert len([ln for ln in conf if "GRE" in ln]) == 1, conf


# --- P5: France "took some of my core territory" -----------------------------------------------------

def test_r6_france_taking_back_its_own_states_is_not_a_lost_core():
    p = _replay("1940-04-18")
    lines = [ln for ln in LOG.read_text(encoding="utf-8").splitlines() if "][1940.04.19." in ln]
    alerts = p.feed(lines)
    texts = [a.text for a in alerts]
    assert not any(a.kind == "core_lost" for a in alerts), texts
    assert not any("your core state" in t for t in texts), texts
    assert any(t.startswith("FRA got back 2 of its own states you held") for t in texts), texts
    assert any(t.startswith("D04 got back 9 of its own states you held") for t in texts), texts


def test_r6_a_core_state_of_ours_lost_is_still_urgent():
    p = _replay("1940-04-18")
    stamp = "[03:36:39][1940.04.19.01]: LLMB|v5|"
    alerts = p.feed([stamp + "evt|tag=FRA|other=GER|kind=27|detail=Baden",
                     stamp + "ctl|state=6|to=FRA|from=GER|owner=GER"])
    assert [a.text for a in alerts if a.kind == "core_lost"] == ["FRA took Baden - your core state"]


# --- the war's first days: allies are not signing pacts -----------------------------------------------

def test_r6_allies_at_war_with_a_common_enemy_sign_no_pact_and_a_guarantee_turns_into_war():
    text = _shown(_replay("1939-09-20"), "1939-09-20")
    assert "FRA and POL signed a non-aggression pact" not in text
    assert "ENG's guarantee of POL ended: ENG is at war on POL's side" in text, text


# --- question-targeted retrieval -------------------------------------------------------------------

def test_r6_a_question_naming_a_country_pulls_every_kept_item_about_it():
    p = _replay("1941-04-03")
    asked = p.world.asked_about("is bulgaria with you?", "1941-04-03")
    assert asked.startswith("Asked about BUL")
    assert "you got military access through BUL" in asked
    assert p.world.asked_about("how's the weather", "1941-04-03") == ""


def test_r6_the_chat_prompt_carries_the_asked_about_items(tmp_path, monkeypatch):
    """End to end: the person's question reaches the chat session with BUL's item beside the
    section, though the section itself lists only 14 items."""
    from test_391_world_news import _world

    def answer(text, session, **_):
        return {"messages": [], "wants_plan_change": False}

    w, r, p = _world(tmp_path, monkeypatch, answer)
    batch = []
    for raw in LOG.read_text(encoding="utf-8").splitlines():
        if raw[10:].startswith("[1941.04.04"):
            break
        batch.append(raw)
    p.feed(batch)
    w.log.post("person", "GER", "is bulgaria with you?")
    r.chat_turn()
    prompt = r.chat_session.prompts[-1]
    asked = prompt[prompt.index("Asked about BUL"):]
    assert "you got military access through BUL" in asked.split("\n\n")[0], asked[:600]


# --- review of #400 ------------------------------------------------------------------------------

#: news.15's description as the game's localisation has it (events_l_english.yml).
NEWS_15_D = ("A treaty has been signed at Vienna following German arbitration that will see Northern "
             "Transylvania restored to Hungarian rule.\\n\\nThe territory had previously been awarded to "
             "[ROM.GetNameDef] upon the conclusion of World War I, leading to a bitter dispute.")


def _with_desc(p: P.Perception) -> None:
    from hoi4_harness import event_steer

    ev = p.world.events
    old = ev._catalog["news.15"]
    ev._catalog["news.15"] = event_steer.Event(old.id, old.kind, old.file, old.title, "news.15.d",
                                               old.hidden, old.triggered_only, old.trigger, old.options)
    ev._loc["news.15.d"] = NEWS_15_D


def _replay_desc(until: str) -> P.Perception:
    p = P.Perception(None, "GER")
    p.world.events = __import__("test_391_world_news")._events("GER")
    _with_desc(p)
    batch, day = [], ""
    for raw in LOG.read_text(encoding="utf-8").splitlines():
        m = _DAY.match(raw)
        d = f"{int(m[1]):04d}-{int(m[2]):02d}-{int(m[3]):02d}" if m else day
        if d > until:
            break
        if d != day and batch:
            p.feed(batch)
            batch = []
        day = d
        batch.append(raw)
    if batch:
        p.feed(batch)
    return p


def test_r6_asked_about_hungary_and_romania_finds_the_vienna_award_by_its_text():
    p = _replay_desc("1940-09-13")
    asked = p.world.asked_about("did hungary and romania do something about transylvania? saw some news",
                                "1940-09-13")
    assert "'Second Vienna Award' (news.15)" in asked, asked
    assert "nothing in the World news names it" not in asked, asked
    assert asked.count("Second Vienna Award") == 1, asked


def test_r6_asked_about_never_says_nothing_names_it_while_a_news_window_names_no_one():
    """No description (no install): the window names nobody, so it is offered, not denied."""
    p = _replay("1940-09-13", titles=True)
    asked = p.world.asked_about("anything about hungary?", "1940-09-13")
    assert "nothing in the World news names it" not in asked, asked
    assert "don't say whose they are" in asked and "Second Vienna Award" in asked, asked


def test_r6_asked_about_lists_an_item_naming_two_asked_countries_once():
    p = _replay("1941-11-20")
    asked = p.world.asked_about("did the soviets and japan sign something?", "1941-11-20")
    assert asked.count("SOV and JAP signed a non-aggression pact") == 1, asked


def test_r6_a_core_line_split_from_its_ctl_by_a_poll_is_not_a_lost_core():
    p = _replay("1940-04-18")
    stamp = "[03:36:39][1940.04.19.01]: LLMB|v5|"
    first = p.feed([stamp + "evt|tag=FRA|other=GER|kind=27|detail=Brittany"])
    second = p.feed([stamp + "ctl|state=14|to=FRA|from=GER|owner=FRA"])
    alerts = first + second
    assert not any(a.kind == "core_lost" for a in alerts), [a.text for a in alerts]
    assert any(a.text.startswith("FRA got back a state of its own") for a in alerts)


def test_r6_a_core_line_with_no_ctl_after_it_is_read_once_its_hold_is_over():
    p = _replay("1940-04-18")
    stamp = "[03:36:39][1940.04.19.01]: LLMB|v5|"
    assert p.feed([stamp + "evt|tag=FRA|other=GER|kind=27|detail=Baden"]) == []
    assert p.feed([]) == []                          # still within the hold
    p._clock = lambda: 1e12
    alerts = p.feed([])
    assert [a.text for a in alerts if a.kind == "core_lost"] == ["FRA took Baden - your core state"]


def _norway(annex: bool) -> str:
    p = P.Perception(None, "GER")
    s = "[1][{}]: LLMB|v5|"
    p.feed([s.format("1940.04.01.01") + "declare|tag=GER|other=NOR"])
    p.feed([s.format("1940.04.10.01") + "ctl|state=110|to=GER|from=NOR|owner=NOR",
            s.format("1940.04.10.01") + "ctl|state=111|to=GER|from=NOR|owner=NOR"])
    day = s.format("1940.05.20.01")
    lines = [day + "evt|tag=GER|other=NOR|kind=34|detail=0"]
    if annex:
        lines.append(day + "evt|tag=GER|other=NOR|kind=23|detail=0")
    lines.append(day + "evt|tag=GER|other=NOR|kind=35|detail=0")
    p.feed(lines)
    return p.world_text("1940-05-21")


def test_r6_a_conference_never_says_you_gained_no_state_for_states_you_already_held():
    annexed = _norway(annex=True)
    assert "you annexed NOR" in annexed, annexed
    assert "gained no state" not in annexed, annexed
    kept = _norway(annex=False)
    assert "peace conference over NOR" in kept, kept
    assert "gained no state" not in kept, kept
    assert "you held 2 of NOR's states going in" in kept, kept
