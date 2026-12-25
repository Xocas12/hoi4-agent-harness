"""#410. Rehearsal 7 (12-24, main 6f63bb5, GER the LLM, a person as HAI, 1939-08-21 -> 1942-01-10).

Every chat line quoted here is copied word for word from that run's chat.jsonl (ids in the
comments; C:/dev/hoi4-rehearse/rehearsal7-copy). tests/fixtures/r7_world/rehearsal7_game_log.txt is
every ``diplo``, ``event``, ``declare``, ``evt`` and ``ctl`` line of its game.log, word for word.

1. Two questions never answered: the chat turn timed out, the quick turn timed out, "trying again
   in 20 s", and the retry answered the newer question only; meanwhile a speak turn's line went
   out unprompted (#11/#12, #27/#28; #57 got an unrelated own line #58 first).
2. GER said Bulgaria "taken four states off italy" (#43) and "been fighting italy" (#48): the log
   shows ITA handing BUL four of BUL's own states, two allies of GER.
3. "finland went to the soviets" (#14), "nothing says romania lost land" (#16), "i jumped greece"
   (#8), "no pact or faction between them" for ENG and SOV (#46).
4. "rng" (#32) and "sikkim" (#52) for RNG and SIK.
5. "on my news" in most replies, ISO dates (#24, #54), "you lot" to the one person (#58).
6. "faction:axis: no faction by that id" (the welcome to Hungary); the mailbox channel's 237 s
   re-locate after one failed name check, the cells unmoved.
"""

from __future__ import annotations

import re
from pathlib import Path

from hoi4_harness import chat_facts as F
from hoi4_harness import chat_voice as V
from hoi4_harness import event_steer, tiers, war_ledger, world_news
from hoi4_harness import perception as P
from hoi4_harness import responder as R
from hoi4_harness.agent.llm.claude_session import Reply
from test_380_speak_at_key_moments import _ger

LOG = Path(__file__).parent / "fixtures" / "r7_world" / "rehearsal7_game_log.txt"
_DAY = re.compile(r"^\[[^\]]*\]\[(\d{4})\.(\d{1,2})\.(\d{1,2})")

#: Chat id 11 and 13, the person.
ITALY_Q = "whats italy up to lately?"
FINLAND_Q = "what happened to finland and the soviets?"
#: Chat id 12, GER unprompted, 46 s after id 11.
QUICK_CHECK = ("did a quick check on who's at war with who. greece is getting piled on by half the "
               "continent now, so i'm mostly watching the convoys and the supply mess up north")
#: Chat id 14, the retry's answer (to id 13 only).
FINLAND_A = ("finland went to the soviets in july, they got the peace conference after the winter war. no "
             "idea what they're doing now, i'd have to check")
#: Chat id 27 and 28 (global, unprompted).
YUGO_Q = "what happened with yugoslavia?"
YUGO_GLOBAL = ("yugoslavia's off the board and croatia's in my faction now. anyone still sitting next to "
               "greece should think about which side they're on.")
#: Chat id 43 (GER unprompted), 47 (the person), 48 (GER).
BUL_OWN = ("bulgaria joined my side on the 18th and they've already taken four states off italy. not "
           "what i expected but i'll take it")
BUL_Q = "did bulgaria really fight italy?"
BUL_A = ("yeah, on my news bulgaria's been fighting italy since they came over to my side in july, and "
         "they had four states off them by the 5th. haven't seen italy hit back at bulgaria yet")
#: Chat id 8.
GREECE_A = ("yeah a few things. norway folded early sept, i took the whole country. iceland joined "
            "england so i'm at war with them too, and i jumped greece around 8 oct. england's still "
            "sinking my convoys and i've lost a lot of ships and planes, so it's not been pretty. "
            "welcome back")
#: Chat id 24, 54, 58.
STALIN_PACT = "nope, that one ended back in december (1940-12-07). no pact with stalin on my news since then."
TURKEY = ("not that i've seen. my news has turkey's non-aggression pact with stalin ending on 1941-09-15 "
          "and nothing about turkey declaring on him since")
YOU_LOT = ("moscow's still not mine as far as i can see. i'm still grinding stalin down a few states at a "
           "time, romania's grabbing some too. nothing from you lot on my news, you good?")
#: Chat id 10, 18, 50: three replies in a row that open the same way.
OPENERS = ["not that i've seen. all i've got on turkey is soviet and turkey signing a non-aggression "
           "pact in september and england guaranteeing them back in july. no axis join on my news",
           "not that i've seen. nothing in my news about spain declaring on england, and spain isn't on "
           "my war list. if it happened it didn't reach me",
           "not that i've seen. the only china thing on my news is a capitulation back in august 1940, "
           "and i don't see japan and china in a finished state since. i'd have to check the rest"]
#: The welcome to Hungary refused at start-up (chat_refused.jsonl).
WELCOME = ("welcome aboard hun. glad to have you in the group. keep your borders quiet for now and we'll "
           "talk about what comes next")


#: The titles and texts (localisation/english, 1.20, abridged) of the Romanian news windows.
NEWS = {
    "news.15": ("Second Vienna Award", "German arbitration has given Transylvania to Hungarian rule; "
                "[ROM.GetNameDef] has to accept the award."),
    "news.21": ("Treaty of Craiova", "[ROM.GetNameDefCap] hands Southern Dobruja to [BUL.GetNameDef]."),
}


def _events():
    ev = event_steer.Events(None, "GER")
    ev._catalog = {i: event_steer.Event(i, "news_event", "x.txt", f"{i}.t", f"{i}.d", False, True, "",
                                        [event_steer.Option(1, None, "")]) for i in NEWS}
    ev._loc = {**{f"{i}.t": t for i, (t, _d) in NEWS.items()}, **{f"{i}.d": d for i, (_t, d) in NEWS.items()}}
    return ev


def _replay(until: str) -> P.Perception:
    """GER's perception thread fed the run's lines up to the end of ``until`` (ISO)."""
    p = P.Perception(None, "GER")
    p.world.events = _events()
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


def _sent(w, frm="GER"):
    """What ``frm`` said, without the one "still thinking" notice of a retried line (#423)."""
    return [(to, text) for f, to, text in w.lines() if f == frm and text != R.THINKING_LINE]


# --- 1: every question gets an answer, and no own line goes ahead of one ----------------------------


def _italy_then_finland(state):
    """The rehearsal's turns: the chat session always times out; the quick session times out the
    first time, then answers Finland only; asked again for Italy, it answers Italy."""
    def script(text, session, **_):
        if session.role == "chat":
            return Reply(timed_out=True, elapsed_s=33.0)
        if session.role == "speak":
            return {"messages": [{"to": "person", "text": QUICK_CHECK}], "wants_plan_change": False}
        state["quick"] = state.get("quick", 0) + 1
        if state["quick"] == 1:
            return Reply(timed_out=True, elapsed_s=20.0)
        if "You already answered their other lines" in text:
            return {"messages": [{"to": "person", "text": "italy's been chewing on greece since october, "
                                  "not much else from them"}]}
        return {"messages": [{"to": "person", "text": FINLAND_A}]}
    return script


def test_410_two_owed_questions_both_get_an_answer_and_the_speak_line_is_held(tmp_path, monkeypatch):
    state = {}
    w, clock, news, ger = _ger(tmp_path, monkeypatch, _italy_then_finland(state), start=1_798_139_285.0)
    news.set("1940-11-05")
    ger.tick()
    w.log.post("person", "GER", ITALY_Q, "1940-11-05")
    ger.chat_turn()                                          # chat and quick both time out
    assert _sent(w) == []
    # The speak turn that began two seconds before the question sends while it is owed (#12).
    out = ger.speak_turn(["it has been a while: a diplomacy check"])
    assert out is not None and out.sent == []
    assert QUICK_CHECK not in [t for _to, t in _sent(w)]
    w.log.post("person", "GER", FINLAND_Q, "1940-11-25")
    clock.t += 21
    ger.chat_turn()
    said = [t for to, t in _sent(w) if to == "person"]
    assert FINLAND_A in said
    assert any("italy" in t for t in said), said
    prompt = ger.quick_session.prompts[1]
    assert ITALY_Q in prompt and FINLAND_Q in prompt and "none may be skipped" in prompt


def test_410_two_failed_tries_answer_each_owed_line_honestly(tmp_path, monkeypatch):
    """#27: chat and quick timed out, the retry did too; no answer ever came, and a global line
    went out instead (#28)."""
    def script(text, session, **_):
        if session.role == "speak":
            return {"messages": [{"to": "global", "text": YUGO_GLOBAL}], "wants_plan_change": False}
        return Reply(timed_out=True, elapsed_s=33.0)

    w, clock, news, ger = _ger(tmp_path, monkeypatch, script, start=1_798_139_634.0)
    news.set("1941-03-24")
    ger.tick()
    w.log.post("person", "GER", YUGO_Q, "1941-03-24")
    ger.chat_turn()
    assert ger.speak_turn(["a diplomacy check"]).sent == []
    assert YUGO_GLOBAL not in [t for _to, t in _sent(w)]
    clock.t += 21
    ger.chat_turn()
    said = [t for to, t in _sent(w) if to == "person"]
    assert len(said) == 1 and "yugoslavia" in said[0], said
    assert ger.chat.wakes(policy=ger.policy) == []           # answered: nothing owed any more


def test_410_missed_names_the_question_the_answer_left_out(tmp_path, monkeypatch):
    w, clock, news, ger = _ger(tmp_path, monkeypatch, lambda *a, **k: {"messages": []})
    a = w.log.post("person", "GER", ITALY_Q, "1940-11-05")
    b = w.log.post("person", "GER", FINLAND_Q, "1940-11-25")
    reply = w.log.post("GER", "person", FINLAND_A, "1940-12-14", reply_to=b.id)

    class S:
        message = reply

    assert [m.text for m in ger._missed([a, b], [S])] == [ITALY_Q]
    assert ger._missed([b], [S]) == []


def test_410_an_own_line_waits_while_the_person_is_owed_an_answer(tmp_path, monkeypatch):
    """#57 "so is it december there, japan do anything crazy?" got #58, an own line, first. The
    key event the speak turn was for waits for the next one; a reply still goes out."""
    def script(text, session, **_):
        return {"messages": [{"to": "person", "text": YOU_LOT}], "wants_plan_change": False}

    w, clock, news, ger = _ger(tmp_path, monkeypatch, script)
    news.set("1941-12-10")
    ger.tick()
    w.log.post("person", "GER", "so is it december there, japan do anything crazy?", "1941-12-10")
    key = ("war", "1941-12-10")
    out = ger.speak_turn(["key event"], reserved=[key])
    assert out.held and out.sent == [] and key in ger._returned_key
    assert YOU_LOT not in [t for _to, t in _sent(w)]
    sent, _ = ger._send_own([{"to": "person", "text": "yeah it's december here, 11th."}], ["person"],
                            reply_ids={"person": w.log.messages()[-1].id})
    assert [s.message.to for s in sent] == ["person"]


def test_410_a_reply_to_another_country_is_not_held_by_the_persons_line(tmp_path, monkeypatch):
    """PR #411 review: the hold is for own lines only; a chat turn's answer to ITA goes out."""
    w, clock, news, ger = _ger(tmp_path, monkeypatch, lambda *a, **k: {"messages": []})
    news.set("1941-12-10")
    ger.tick()
    w.log.post("person", "GER", "so is it december there, japan do anything crazy?", "1941-12-10")
    sent, _ = ger._send_own([{"to": "ITA", "text": "holding the line east, you?"}], ["ITA"],
                            reply_ids={"ITA": 1})
    assert [s.message.to for s in sent] == ["ITA"]


def test_410_missed_ignores_lines_that_name_no_country(tmp_path, monkeypatch):
    """PR #411 review: "hey" beside a question, and "us" for the Americans."""
    w, clock, news, ger = _ger(tmp_path, monkeypatch, lambda *a, **k: {"messages": []})
    a = w.log.post("person", "GER", "hey", "1941-01-01")
    b = w.log.post("person", "GER", "how's the war going?", "1941-01-01")
    c = w.log.post("person", "GER", "whats up with the brits?", "1941-01-01")
    d = w.log.post("person", "GER", "and the americans?", "1941-01-01")
    reply = w.log.post("GER", "person", "england's quiet, us still neutral", "1941-01-02", reply_to=d.id)

    class S:
        message = reply

    assert ger._missed([a, b, c, d], [S]) == []


# --- 2: a handover between allies is not a war ------------------------------------------------------


def test_410_ita_handing_bul_its_states_reads_as_a_handover_not_taking():
    p = _replay("1941-08-05")
    text = p.world_text("1941-08-05")
    assert "ITA handed 4 states over to BUL" in text, text
    assert "no war between them in the log" in text
    assert not re.search(r"BUL took \d+ states? from ITA", text)


def test_410_the_perception_alert_for_a_handover_says_handed():
    p = _replay("1941-07-20")                                 # BUL and ITA both fight our enemies
    p.set_interest(lambda: {"GER", "BUL", "ITA"})
    stamp = "[20:19:30][1941.07.21.01]: "
    alerts = p.feed([stamp + f"LLMB|v5|ctl|state={s}|to=BUL|from=ITA|owner=BUL"
                     for s in (106, 184, 731, 803)])
    texts = [a.text for a in alerts]
    assert any(t.startswith("ITA handed 4 states over to BUL") for t in texts), texts
    assert not any("BUL took" in t for t in texts)


def test_410_a_move_between_countries_not_known_on_one_side_is_worded_neutrally():
    """PR #411 review: JAP and CHI, at war since before the log, must not read "not at war"."""
    p = P.Perception(None, "GER")
    p.set_interest(lambda: {"GER", "JAP", "CHI"})
    alerts = p.feed(["[20:00:00][1940.06.11.01]: LLMB|v5|ctl|state=600|to=CHI|from=JAP|owner=CHI"])
    texts = [a.text for a in alerts]
    assert any(t.startswith("1 state went from JAP to CHI") for t in texts), texts
    assert not any("not at war" in t or "took" in t for t in texts)


def test_410_the_fact_guard_stops_taken_states_off_and_fighting_without_a_war():
    facts = ("- [1941-07-21, 2 weeks ago] ITA handed 4 states over to BUL (BUL's own now; ITA and BUL are "
             "not at war: a handover, a deal or an award, not a battle)\n"
             "- [1941-07-18, 3 weeks ago] BUL joined your faction\n"
             "- Also fighting your enemies: BUL (since 1941-07-19, 2 weeks ago)")
    assert ("italy", "pair") in F.unsupported(BUL_OWN, facts, "GER")
    assert ("italy", "pair") in F.unsupported(BUL_A, facts, "GER")
    assert "taken four states off italy" not in F.drop_unsupported(BUL_OWN, facts, "GER")
    assert F.agreed_premise(BUL_A, BUL_Q, facts, "GER")
    # A war that is shown still passes.
    war = facts + "\n- Wars between other countries: BUL declared war on ITA (began 1941-07-20)"
    assert F.unsupported(BUL_A, war, "GER") == []
    assert F.unsupported("finland's at war with stalin now as well, and so am i since the 26th",
                         "- Wars between other countries: FIN declared war on SOV (began 1941-05-26)",
                         "GER") == []


def test_410_the_map_section_does_not_say_took_for_a_move_elsewhere():
    lines = tiers.map_lines({106: ("ITA", "BUL")}, "GER", {106: "Thrace"})
    assert lines == ["Elsewhere: 1 state(s) went from ITA to BUL: Thrace(106)"]


# --- 3: world news worded right -----------------------------------------------------------------


def test_410_finland_ceded_states_and_was_not_annexed():
    text = _replay("1940-11-25").world_text("1940-11-25")
    line = next(t for t in text.splitlines() if "peace conference over FIN" in t)
    assert "winner SOV" in line and "FIN ceded 2 states to SOV" in line
    assert "FIN was not annexed: it is still its own country" in line


def test_410_romanias_losses_are_in_the_news_when_the_person_asks():
    p = _replay("1940-12-16")
    asked = p.world.asked_about("who got romania's land? heard something about vienna", "1940-12-16")
    assert "'Second Vienna Award' (news.15)" in asked, asked
    assert "'Treaty of Craiova' (news.21)" in asked or "ROM handed 1 state over to BUL" in asked
    assert "ROM handed 3 states over to SOV" in asked
    assert "ROM handed 1 state over to HUN" in asked


def test_410_news_windows_stay_a_year():
    assert world_news.NEWS_KEEP_DAYS >= 365
    assert world_news.KEEP_DAYS[world_news.R_NEWS] <= 60          # others' lend-lease stays churn


def test_410_greece_is_a_war_gers_side_joined_after_italy_declared():
    war = _replay("1940-10-26").war_text()
    assert "GRE (since 1940-10-08" in war
    assert "you joined ITA's war on them" in war, war
    facts = war
    claims = F.unsupported(GREECE_A, facts, "GER")
    assert ("greece", "joined") in claims, claims
    assert "jumped greece" not in F.drop_unsupported(GREECE_A, facts, "GER")


def test_410_eng_and_sov_on_one_side_is_shown_not_muted():
    text = _replay("1941-08-20").world_text("1941-08-20")
    assert "ENG and SOV are on the same side now" in text, text
    # Minor pairs of the same burst stay muted (SOV-KUW, ENG-MON).
    assert "SOV and KUW" not in text and "ENG and MON" not in text


def test_410_a_front_never_declared_in_the_log_is_not_a_handover():
    feed = world_news.WorldNews("GER")
    s = "[20:00:00][1940.06.11.01]: "
    feed.line(s + "LLMB|v5|ctl|state=600|to=CHI|from=JAP|owner=CHI")
    assert any(k.startswith("xfer|JAP|CHI|") for k in feed.items)
    feed.line("[20:00:00][1940.06.20.01]: LLMB|v5|ctl|state=601|to=JAP|from=CHI|owner=CHI")
    assert not any(k.startswith("xfer|") for k in feed.items)


# --- 4: country names, not tags -------------------------------------------------------------------


def test_410_tags_are_shown_with_the_games_names():
    raw = {"RNG_fascism": "Reorganized National Government of the Republic of China",
           "RNG_neutrality": "Reformed Government of the Republic of China",
           "SIK": "Sinkiang", "ROM": "Romania", "SOV_communism": "Soviet Union", "SOV": "Russia"}
    names = world_news.tag_names(raw, {"SOV": "communism", "RNG": "fascism"})
    assert names["SIK"] == "Sinkiang" and names["SOV"] == "Soviet Union"
    assert names["RNG"] == "Reorganized National Government of the Republic of China"
    # No party known: the ideology forms in order, fascism first (RNG has no plain name).
    assert world_news.tag_names(raw)["RNG"].startswith("Reorganized National Government")
    text = ("- [1941-06-02, 2 months ago] ROM and RNG signed a non-aggression pact\n"
            "- [1941-06-09, 8 weeks ago] SIK joined SOV's faction\n"
            "- RNG again; you guaranteed D04's independence")
    out = world_news.label_tags(text, names, "GER")
    assert "Romania (ROM) and Reorganized National Government of the Republic of China (RNG)" in out
    assert "Sinkiang (SIK) joined Soviet Union (SOV)'s faction" in out
    assert "- RNG again" in out                               # the first mention only
    assert "D04 (a country formed during this game)" in out


def test_410_the_chat_prompt_names_the_countries(tmp_path, monkeypatch):
    w, clock, news, ger = _ger(tmp_path, monkeypatch, lambda *a, **k: {"messages": []})
    ger._names_cache = (None, {"SIK": "Sinkiang", "SOV": "Soviet Union"})
    ger.world_news.line("[20:17:30][1941.06.09.01]: LLMB|v5|diplo|k=faction_join|tag=SIK|other=SOV|on=1")
    text = ger._tree_text("chat")
    assert "Sinkiang (SIK)" in text and world_news.NAMES_RULE in text, text


# --- 5: a person's phrasing ----------------------------------------------------------------------


def test_410_no_iso_dates_no_on_my_news_no_you_lot():
    assert V.humanize(STALIN_PACT, "1941-02-24") == ("nope, that one ended back in december. no pact with "
                                                     "stalin since then.")
    out = V.humanize(TURKEY, "1941-10-13")
    assert "1941-09-15" not in out and "mid september" in out and "my news" not in out
    out = V.humanize(YOU_LOT, "1941-12-11")
    assert "you lot" not in out and "my news" not in out and out.endswith("nothing from you, you good?")
    assert V.humanize(YOU_LOT, "1941-12-11", to_one=False).count("you lot") == 1
    assert not re.search(r"\b1[89]\d\d-\d\d-\d\d\b", V.humanize("since 1940-07-08 and (1941-01-02)",
                                                                  "1941-05-01"))


def test_410_the_same_stock_opener_is_not_used_reply_after_reply():
    first = V.vary_opener(V.humanize(OPENERS[0]), [])
    assert first.startswith("not that i've seen")
    second = V.vary_opener(V.humanize(OPENERS[1]), [first])
    assert not second.startswith("not that i've seen")
    third = V.vary_opener(V.humanize(OPENERS[2]), [first, second])
    assert not third.startswith("not that i've seen")   # once in the last four lines is enough
    assert third.split(".")[0] != second.split(".")[0]


def test_410_a_reply_goes_out_in_a_persons_phrasing(tmp_path, monkeypatch):
    def chat(text, session, **_):
        return {"messages": [{"to": "person", "text": STALIN_PACT}], "wants_plan_change": False}

    w, clock, news, ger = _ger(tmp_path, monkeypatch, chat)
    news.set("1941-02-09")
    ger.tick()
    w.log.post("person", "GER", "you and stalin still got that non aggression thing?", "1941-02-09")
    ger.chat_turn()
    said = [t for to, t in _sent(w) if to == "person"]
    assert said and "1940-12-07" not in said[-1] and "my news" not in said[-1], said


# --- 6: minor ----------------------------------------------------------------------------------


def test_410_a_welcome_to_an_unknown_faction_channel_goes_to_the_faction_the_log_shows(tmp_path, monkeypatch):
    w, clock, news, ger = _ger(tmp_path, monkeypatch, lambda *a, **k: {"messages": []})
    ger.world_news.line("[19:48:00][1939.08.18.01]: LLMB|v5|diplo|k=faction_join|tag=HUN|other=GER|on=1")
    sent, refused = ger._send([{"to": "faction:axis", "text": WELCOME}], "1939-08-28")
    assert [s.message.to for s in sent] == ["faction:axis"] and refused == []
    assert sorted(w.log.messages()[-1].members) == ["GER", "HUN"]


def test_410_a_failed_name_check_reverifies_the_cells_before_a_full_locate():
    from hoi4_harness import memchannel as M

    src = Path(M.__file__).read_text(encoding="utf-8")
    body = src[src.index("    def _get(self, name: str)"):src.index("    def _put(")]
    assert "reverify=True" in body


def test_410_the_ledger_knows_two_allies_are_not_at_war():
    ledger = _replay("1941-07-21").ledger
    assert ledger.pair_at_war("ITA", "BUL") is False
    assert ledger.pair_at_war("FIN", "SOV") is True
    assert war_ledger.JOIN_DAYS >= 1
