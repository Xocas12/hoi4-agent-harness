"""#550: rehearsal 9's fact guard cut a true faction join into a garbled line and passed a false
"faction dissolved" claim (scored game, main 58afcb2, GER vs SOV; C:/dev/hoi4-rehearse/rehearsal9).

1. 1940-10-05, GER to the person. The second answer said "Our Italian and Balkan partners are
   fighting alongside us, and Hungary joined the Axis on 1 September." (game.log: faction_join
   HUN -> GER on 1940.09.01). ``_pair_claims`` read "fighting" as Italy fighting Hungary (the
   first country after the verb, across ", and"), ``_pair_contrary`` found both on our side, and
   ``drop_unsupported`` cut the middle clause: "Our Italian, and Hungary joined the Axis on 1
   September." went out.
2. 1940-11-05, GER to the person: "Britain's faction has been dissolved in the log, and the Axis
   faction shows the same change on 1 November." No check covered a faction's existence; the
   save's faction list had the Allies with ENG and eight others.

The faction lists below are world/factions.md of the run's last save (1941-10-18) less the
countries game.log shows joining after the line's date.
"""

from __future__ import annotations

from hoi4_harness import chat_facts as F
from hoi4_harness.chat import Factions

AXIS_1940_10 = ["GER", "SLO", "RKH", "ITA", "AOI", "ALB", "MNT", "ROM", "HUN"]
ALLIES_1940_10 = ["ENG", "KUW", "BRM", "MAL", "PAL", "JOR", "RAJ", "OMA", "SAF", "NZL", "CAN", "AST", "FRA",
                  "LEB", "SYR", "POL", "LUX", "HOL", "INS", "BEL", "COG"]
COMINTERN = ["SOV", "MON", "TAN"]
FACTIONS_10_05 = {"faction:axis": {"name": "axis", "members": AXIS_1940_10},
                  "faction:allies": {"name": "allies", "members": ALLIES_1940_10},
                  "faction:comintern": {"name": "comintern", "members": COMINTERN}}
FACTIONS_11_05 = {"faction:axis": {"name": "axis", "members": AXIS_1940_10 + ["CRO"]},
                  "faction:allies": {"name": "allies", "members": ALLIES_1940_10 + ["YUG"]},
                  "faction:comintern": {"name": "comintern", "members": COMINTERN}}

#: What the guard's facts had on 1940-10-05 that matters here: Italy and Hungary on our side.
FACTS_10_05 = ("- At war with 3\n"
               "  - front: FRA, HOL, BEL (since 1940-05-10)\n"
               "- Also fighting your enemies: ITA (since 1940-06-10, 4 months ago); HUN (since 1940-09-01, "
               "1 month ago)\n"
               "- [1940-09-01, 1 month ago] HUN joined your faction\n"
               "- [1939-10-22] ROM joined your faction")
FACTS_11_05 = ("- [1940-10-26, 9 days ago] CRO joined your faction\n"
               "- [1940-10-15, 3 weeks ago] YUG joined ENG's faction\n"
               "- [1940-10-26, 9 days ago] war: CRO declared war on YUG")

HUNGARY = ("An update from Berlin, 5 October 1940. We are still at war with France, the Netherlands and "
           "Belgium. Our Italian and Balkan partners are fighting alongside us, and Hungary joined the Axis "
           "on 1 September. The Soviet Union is at peace with us; it signed a non-aggression pact with "
           "Turkey on 9 September.")
GARBLED = "Our Italian, and Hungary joined the Axis on 1 September."
BRITAIN = ("An update from Berlin, 5 November 1940. Croatia joined our Axis faction on 26 October and "
           "declared war on Yugoslavia the same day. Britain's faction has been dissolved in the log, and "
           "the Axis faction shows the same change on 1 November. We are still at war with France, the "
           "Netherlands and Belgium.")

#: True lines of the run that name a faction or a join: they must pass.
TRUE_LINES = [
    (FACTIONS_10_05, "Hungary joined the Axis on 1 September."),
    (FACTIONS_10_05, "Italy and Hungary are in our faction, and Romania joined in October last year."),
    (FACTIONS_11_05, "Croatia joined our Axis faction on 26 October and declared war on Yugoslavia the "
                     "same day."),
    (FACTIONS_11_05, "Germany is at war with Yugoslavia, which joined Britain's faction on 15 October."),
    (FACTIONS_11_05, "The war with Yugoslavia has widened: Italy, Albania, Montenegro, Italian East Africa, "
                     "Hungary, Romania, Slovakia and the Protectorate have all joined against it since 16 "
                     "October."),
    (FACTIONS_11_05, "Berlin to Bucharest: Hungary has now joined the war against the Soviet Union."),
    (FACTIONS_11_05, "did britain's faction dissolve?"),
    (FACTIONS_11_05, "britain's faction hasn't dissolved, whatever the log says."),
    # a front, not the faction (PR review)
    (FACTIONS_11_05, "the allies are gone from Norway."),
    (FACTIONS_11_05, "our allies are gone from Norway now."),
    (FACTIONS_11_05, "the allies collapsed at dunkirk."),
    (FACTIONS_11_05, "the axis is gone from africa."),
    (FACTIONS_11_05, "the allies ended up retreating to egypt."),
    (FACTIONS_11_05, "the axis is dead set on moscow."),
    (FACTIONS_11_05, "spain is in the axis of advance."),
    (FACTIONS_11_05, "czechoslovakia was in the allies once."),
]


def _sentences(text: str) -> set[str]:
    return {s.strip() for s in F._sentences(text)}


# --- 1: the true join is not cut, and a cut leaves whole sentences ------------------------------


def test_550_a_true_faction_join_is_not_cut():
    assert F.unsupported(HUNGARY, FACTS_10_05, "GER") == []
    assert F.drop_unsupported(HUNGARY, FACTS_10_05, "GER") == HUNGARY
    assert F.faction_claims(HUNGARY, FACTIONS_10_05, FACTS_10_05, "GER") == []


def test_550_fighting_alongside_is_not_a_fight_between_the_two():
    for line in ("Our Italian and Balkan partners are fighting alongside us, and Hungary joined the Axis.",
                 "italy's fighting beside us, hungary too.",
                 "italy is fighting with us and hungary is in now."):
        assert ("Hungary", "pair") not in F.unsupported(line, FACTS_10_05, "GER"), line
        assert ("hungary", "pair") not in F.unsupported(line, FACTS_10_05, "GER"), line
    # a fight the facts deny is still caught (rehearsal 7)
    facts = ("- [1941-07-21, 2 weeks ago] ITA handed 4 states over to BUL (BUL's own now; ITA and BUL are "
             "not at war: a handover, a deal or an award, not a battle)\n"
             "- [1941-07-18, 3 weeks ago] BUL joined your faction")
    assert ("italy", "pair") in F.unsupported("bulgaria's been fighting italy since july.", facts, "GER")


def test_550_when_the_guard_cuts_what_is_left_is_whole_sentences():
    # The Hungary sentence with a claim nothing backs in it: the sentence goes whole.
    line = HUNGARY.replace("on 1 September.", "on 1 September, and the soviets grabbed the baltics.")
    assert ("the baltics", "annex") in F.unsupported(line, FACTS_10_05, "GER")
    got = F.drop_unsupported(line, FACTS_10_05, "GER")
    assert GARBLED not in got and "Our Italian," not in got
    assert _sentences(got) <= _sentences(line)
    assert got == ("An update from Berlin, 5 October 1940. We are still at war with France, the Netherlands "
                   "and Belgium. The Soviet Union is at peace with us; it signed a non-aggression pact with "
                   "Turkey on 9 September.")
    # Rehearsal 9's own cut, had the pair still been flagged: never a part of a sentence.
    for facts in (FACTS_10_05, FACTS_10_05 + "\n- Wars between other countries: none"):
        assert _sentences(F.drop_unsupported(HUNGARY, facts, "GER")) <= _sentences(HUNGARY)


def test_550_a_join_the_list_does_not_have_is_checked_against_the_log():
    no_hun = {k: {**v, "members": [t for t in v["members"] if t != "HUN"]} for k, v in FACTIONS_10_05.items()}
    # the save was read before the join: the log's join line backs it
    assert F.faction_claims("Hungary joined the Axis on 1 September.", no_hun, FACTS_10_05, "GER") == []
    # neither the list nor the log: a claim
    got = F.faction_claims("Hungary joined the Axis on 1 September.", no_hun, "", "GER")
    assert [(w, k) for w, k, _y in got] == [("Hungary", "member")]
    got = F.faction_claims("Sweden joined the Axis last week.", FACTIONS_10_05, FACTS_10_05, "GER")
    assert [(w, k) for w, k, _y in got] == [("Sweden", "member")]
    assert "in no faction" in got[0][2]
    got = F.faction_claims("the soviets are in the allies now.", FACTIONS_10_05, "", "GER")
    assert [(w, k) for w, k, _y in got] == [("soviets", "member")]
    assert "comintern" in got[0][2]
    got = F.faction_claims("Romania left the Axis.", FACTIONS_10_05, "", "GER")
    assert [(w, k) for w, k, _y in got] == [("Romania", "left")]


# --- 2: a faction said dissolved that the list still has -----------------------------------------


def test_550_a_faction_said_dissolved_is_checked_against_the_faction_list():
    got = F.faction_claims(BRITAIN, FACTIONS_11_05, FACTS_11_05, "GER")
    assert [(w, k) for w, k, _y in got] == [("Britain's faction", "dissolved")]
    assert "ENG" in got[0][2]
    assert F.drop_factions(BRITAIN, FACTIONS_11_05, FACTS_11_05, "GER") == (
        "An update from Berlin, 5 November 1940. Croatia joined our Axis faction on 26 October and declared "
        "war on Yugoslavia the same day. We are still at war with France, the Netherlands and Belgium.")
    for line in ("the allies are gone.", "the comintern broke up last week.",
                 "the faction of the UK no longer exists."):
        assert [k for _w, k, _y in F.faction_claims(line, FACTIONS_11_05, "", "GER")] == ["dissolved"], line


def test_550_a_faction_that_is_gone_may_be_said_gone():
    no_allies = {k: v for k, v in FACTIONS_11_05.items() if k != "faction:allies"}
    assert F.faction_claims(BRITAIN, no_allies, FACTS_11_05, "GER") == []
    # the log says it went, newer than the save
    facts = FACTS_11_05 + "\n- [1940-11-01] ENG's faction dissolved"
    assert F.faction_claims(BRITAIN, FACTIONS_11_05, facts, "GER") == []
    # no list read: nothing is checked
    assert F.faction_claims(BRITAIN, {}, FACTS_11_05, "GER") == []


def test_550_true_lines_of_the_run_pass():
    for factions, line in TRUE_LINES:
        assert F.faction_claims(line, factions, FACTS_11_05, "GER") == [], line


# --- the responder: the Britain line is not sent ------------------------------------------------


#: The Britain sentence in a line whose other sentence the responder test's facts (test_371's, GER
#: at war with France) back.
BRITAIN_SHORT = "Britain's faction has been dissolved in the log. We are still at war with France."


def _responder(tmp_path, monkeypatch, chat, factions):
    from test_371_chat_fact_guard import _world

    w, r, _p = _world(tmp_path, monkeypatch, chat)
    r.factions = Factions(tmp_path / "factions.json", since=0)
    r.factions.write(factions)
    return w, r


def test_550_the_britain_line_goes_back_once_and_is_not_sent(tmp_path, monkeypatch):
    seen = []

    def chat(text, session, **_):
        seen.append(text)
        if "were not sent" in text:
            assert "Britain's faction" in text and "still exists" in text
            return {"messages": [{"to": "person", "text": "Britain's faction is still standing."}],
                    "wants_plan_change": False}
        return {"messages": [{"to": "person", "text": BRITAIN_SHORT}], "wants_plan_change": False}

    w, r = _responder(tmp_path, monkeypatch, chat, FACTIONS_11_05)
    w.log.post("person", "GER", "whats new")
    result = r.chat_turn()
    assert len(seen) == 2
    assert [s.message.text for s in result.sent] == ["Britain's faction is still standing."]


def test_550_a_second_dissolved_answer_loses_that_sentence(tmp_path, monkeypatch):
    def chat(text, session, **_):
        return {"messages": [{"to": "person", "text": BRITAIN_SHORT}], "wants_plan_change": False}

    w, r = _responder(tmp_path, monkeypatch, chat, FACTIONS_11_05)
    w.log.post("person", "GER", "whats new")
    result = r.chat_turn()
    assert [s.message.text for s in result.sent] == ["We are still at war with France."]
