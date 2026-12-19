"""#394: Conditional Surrender and the peace conference, what the AI can see and do.

Rehearsal 5 (12-18, GER against a person, 1939-1942): eight countries capitulated to GER and the
log holds no peace conference line (kind 34/35), because none of GER's wars ended: a capitulation
is not a peace. The AI was never told that, nor that a Conditional Surrender exists, and its
``peace_aims`` orders replaced each other.

Fixtures, both cut from that rehearsal (C:/dev/hoi4-rehearse, read only):
``r5_surrender/game_ger.txt``: GER's state, war and divend lines of four days, verbatim;
``r5_surrender/autosave_1942_7_1_cut.txt``: five of GER's ``war_relation`` blocks of the 1942.7.1
autosave, verbatim.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import baked, hooks, modgen, peace, surrender
from hoi4_harness import perception as P
from hoi4_harness.actions import catalog
from hoi4_harness.adapters.logtail import EVENT_CODES
from hoi4_harness.event_steer import _Doc
from hoi4_harness.spirits import _children

ROOT = Path(__file__).resolve().parent.parent
FIX = Path(__file__).parent / "fixtures" / "r5_surrender"
ON_ACTIONS = ROOT / "mod" / "llm_bridge" / "common" / "on_actions" / "llm_bridge_on_actions.txt"
REHEARSAL_LOG = Path("C:/dev/hoi4-rehearse/user/logs/game.log")
#: The rig's game.log is rewritten by every rehearsal; rehearsal 5's last game-date write was at
#: this wall time (rehearsal5-copy/game_date.json "ts"). A log written after it, plus an hour for
#: the session's end, is a later rehearsal's (rehearsal 6 overwrote it on 12-19, PR #401 review).
R5_LAST_WRITE = 1797603190.452661 + 3600


def _r5_log() -> bool:
    try:
        return REHEARSAL_LOG.stat().st_mtime <= R5_LAST_WRITE
    except OSError:
        return False


def _r5_lines(upto: str) -> list[str]:
    lines = (FIX / "game_ger.txt").read_text(encoding="utf-8").splitlines()
    return [ln for ln in lines if ln.split("][")[1][:10] <= upto]


def _r5_with_eve(upto: str) -> list[str]:
    """The cut, with a complete tick on 1941.05.25 that has no SOV war line (as the rehearsal's
    daily ticks had): the ledger then saw the war with SOV begin on 1941.05.26."""
    lines = _r5_lines(upto)
    eve = [ln.replace("1941.05.26", "1941.05.25").replace("26 May", "25 May")
           for ln in lines if ln.split("][")[1].startswith("1941.05.26") and "enemy=SOV" not in ln]
    at = next(i for i, ln in enumerate(lines) if ln.split("][")[1].startswith("1941.05.26"))
    return lines[:at] + eve + lines[at:]


def _ledger(upto: str, person: str | None = "SOV") -> str:
    p = P.Perception(None, "GER", interest=lambda: {"GER"})
    p.ledger.person = person
    p.feed(_r5_with_eve(upto) if upto >= "1941.05.26" else _r5_lines(upto))
    return p.war_text()


def _hook(text: str, name: str) -> str:
    """The body of one on_action block of the bridge's file."""
    m = re.search(rf"(?m)^\t{name} = \{{", text)
    assert m, name
    return peace._block(text, m.end() - 1)


# --- (1) the conference hooks ---------------------------------------------------------------------


def test_394_c1_the_before_hook_logs_harness_conferences_with_tags_and_date_only():
    text = ON_ACTIONS.read_text(encoding="utf-8")
    before = _hook(text, "on_before_peace_conference_start")
    assert "limit = { OR = { llm_bridge_is_harness = yes FROM = { llm_bridge_is_harness = yes } } }" in before
    assert 'log = "LLMB|v5|evt|tag=[ROOT.GetTag]|other=[FROM.GetTag]|kind=39|detail=before"' in before
    assert EVENT_CODES["39"] == ("peace_conference_before", "notable")
    line = "[1][1942.02.14.01]: LLMB|v5|evt|tag=GER|other=POL|kind=39|detail=before"
    assert peace.peace_news(line, "GER") == ("peace conference is about to begin: GER (a winner) and "
                                             "POL (a loser)")
    # No pc_* trigger in any conference hook: the old weekly `peace` line crashed the game (11-22).
    for name in ("on_before_peace_conference_start", "on_peaceconference_started",
                 "on_peaceconference_ended"):
        assert not re.search(r"\bpc_\w+", _hook(text, name)), name


def test_394_c1_every_conference_in_the_world_is_counted_and_printed_weekly():
    text = ON_ACTIONS.read_text(encoding="utf-8")
    for name, var in (("on_before_peace_conference_start", "llmb_pc_before"),
                      ("on_peaceconference_started", "llmb_pc_started"),
                      ("on_peaceconference_ended", "llmb_pc_ended")):
        body = _hook(text, name)
        counter = f"add_to_variable = {{ global.{var} = 1 }}"
        assert counter in body, name
        # Unfiltered: the counter is outside the harness-only if.
        assert body.index(counter) < body.index("if = {"), name
    weekly = _hook(text, "on_weekly")
    # Any one counter opens the line (review of #395): a before hook that never fires must not
    # hide the started/ended counts.
    m = re.search(r"if = \{\s*limit = \{\s*OR = \{([^}]*\}[^}]*\}[^}]*\}[^}]*)\}\s*\}\s*log = "
                  r'"LLMB\|v5\|pcn', weekly)
    assert m, weekly
    for var in ("llmb_pc_before", "llmb_pc_started", "llmb_pc_ended"):
        assert f"check_variable = {{ global.{var} > 0 }}" in m.group(1), var
    assert ('log = "LLMB|v5|pcn|tag=[THIS.GetTag]|before=[?global.llmb_pc_before]|'
            'started=[?global.llmb_pc_started]|ended=[?global.llmb_pc_ended]"') in weekly


def test_394_c1_why_rehearsal_5_had_no_conference_line_is_written_down():
    text = ON_ACTIONS.read_text(encoding="utf-8")
    assert "a capitulation\n\t# is not a peace" in text
    assert "Rehearsal 5" in text and "none of GER's wars ended" in text


@pytest.mark.skipif(not _r5_log(), reason="the rig's game.log is not rehearsal 5's (absent, or "
                    "rewritten by a later rehearsal)")
def test_394_c1_rehearsal_5_capitulations_but_no_conference_line():
    log = REHEARSAL_LOG.read_bytes()
    caps = re.findall(rb"LLMB\|v5\|evt\|tag=([A-Z]{3})\|kind=2\|", log)
    assert {b"POL", b"FRA", b"BEL", b"HOL", b"NOR", b"YUG", b"GRE"} <= set(caps)
    assert not re.search(rb"\|kind=3[45]\|", log)


# --- (2) peace aims accumulate, clear drops them ----------------------------------------------------


@pytest.fixture
def plugged(monkeypatch):
    monkeypatch.setattr(hooks, "_loaded", True)
    monkeypatch.setattr(hooks, "ORDERS", {peace.ORDER: hooks.PlanOrder(peace.ORDER, "", {},
                                                                       peace.peace_aims)})
    monkeypatch.setattr(hooks, "MOD_FILES", [peace.peace_files])
    index = SimpleNamespace(tags={"GER", "POL", "SOV", "FRA"}, states={})
    return SimpleNamespace(index=index, config=SimpleNamespace(effect_command="eval_effect"))


def _n(args, index) -> int:
    return peace.number(peace.aims(args, "GER", index))


def test_394_c2_two_rules_aims_are_both_in_force(plugged):
    a, b = {"take_states": [10]}, {"puppet": ["POL"]}
    plan = {"rules": [{"id": "east", "do": [{"name": "peace_aims", "arguments": a}]},
                      {"id": "west", "do": [{"name": "peace_aims", "arguments": b}]}]}
    compiled = baked.compile_plan(plan, "GER", plugged)
    na, nb = _n(a, plugged.index), _n(b, plugged.index)
    effects = compiled.files[baked.effects_file("GER")]
    assert f"set_country_flag = {peace.FLAG}_{na}" in effects
    assert f"set_country_flag = {peace.FLAG}_{nb}" in effects
    desires = compiled.files["common/peace_conference/ai_peace/llmb_GER_peace.txt"]
    # Each set is gated on its own flag, not on one flag's value: both can hold at once.
    assert f"tag = GER has_country_flag = {peace.FLAG}_{na} FROM = {{ tag = GER }}" in desires
    assert f"tag = GER has_country_flag = {peace.FLAG}_{nb} FROM = {{ tag = POL }}" in desires
    assert "value =" not in desires
    _Doc(desires)                                     # balanced braces


def test_394_c2_clear_drops_every_aim_and_with_aims_replaces_them(plugged):
    a, b = {"take_states": [10]}, {"puppet": ["POL"]}
    assert peace.peace_aims({"clear": True}, "GER", plugged.index) == ["llmb_GER_peace_clear = yes"]
    assert peace.peace_aims({"clear": True, **b}, "GER", plugged.index) == [
        "llmb_GER_peace_clear = yes", f"set_country_flag = {peace.FLAG}_{_n(b, plugged.index)}"]
    # The same aims with and without clear are one set (one flag, one set of desires).
    assert _n({"clear": True, **b}, plugged.index) == _n(b, plugged.index)
    with pytest.raises(hooks.OrderError, match="clear is true or false"):
        peace.peace_aims({"clear": "yes", **a}, "GER", plugged.index)
    plan = {"rules": [{"id": "a", "do": [{"name": "peace_aims", "arguments": a}]},
                      {"id": "b", "do": [{"name": "peace_aims", "arguments": b}]},
                      {"id": "reset", "do": [{"name": "peace_aims", "arguments": {"clear": True}}]}]}
    compiled = baked.compile_plan(plan, "GER", plugged)
    effect = compiled.files["common/scripted_effects/llmb_GER_peace_clear.txt"]
    doc = _Doc(effect)
    assert [name for name, _a, _b in _children(doc, 0, len(effect))] == ["llmb_GER_peace_clear"]
    for args in (a, b):
        assert f"clr_country_flag = {peace.FLAG}_{_n(args, plugged.index)}" in effect
    assert f"clr_country_flag = {peace.FLAG}\n" in effect      # the one flag of before #394
    assert "llmb_GER_peace_clear = yes" in compiled.files[baked.effects_file("GER")]
    # A plan that only clears still defines the effect, and writes no desires.
    only = baked.compile_plan({"rules": [plan["rules"][2]]}, "GER", plugged)
    assert "common/scripted_effects/llmb_GER_peace_clear.txt" in only.files
    assert "common/peace_conference/ai_peace/llmb_GER_peace.txt" not in only.files


def test_394_c2_only_spares_what_another_set_in_force_wants(plugged):
    a = {"take_states": [10], "only": True}
    b = {"take_states": [11], "puppet": ["POL"]}
    text = peace.mod_file("GER", [peace.aims(a, "GER", plugged.index),
                                  peace.aims(b, "GER", plugged.index)])
    nb = _n(b, plugged.index)
    assert (f"NOT = {{ OR = {{ AND = {{ FROM = {{ tag = GER }} FROM.FROM.FROM = {{ state = 10 }} }} "
            f"AND = {{ has_country_flag = {peace.FLAG}_{nb} AND = {{ FROM = {{ tag = GER }} "
            f"FROM.FROM.FROM = {{ state = 11 }} }} }} }} }}") in text
    assert (f"NOT = {{ AND = {{ has_country_flag = {peace.FLAG}_{nb} FROM = {{ tag = POL }} }} }}"
            in text)
    _Doc(text)


def test_394_c2_the_order_says_capitulation_is_not_peace():
    hooks.load()
    text = hooks.ORDERS[peace.ORDER].description
    assert "Aims add up" in text and "clear: true drops every aim" in text
    assert "a country that capitulates is out of the fighting but its war goes on" in text
    assert "Aims count only when a whole war ends in a peace conference" in text
    assert "clear" in hooks.ORDERS[peace.ORDER].parameters["properties"]
    head = peace.peace_line(hooks.ViewContext(None, "GER", "SOV", None, SimpleNamespace(
        relations={("war_relation", "GER", "POL"): "1939.9.1"})))[0]
    assert "A capitulation is not a peace" in head and "Conditional Surrender" in head


# --- (3) the surrender view -------------------------------------------------------------------------


def test_394_c3_the_state_of_the_war_says_who_could_offer_a_surrender_in_the_games_words():
    early = _ledger("1939.09.03")
    assert surrender.TITLE in early
    # GER's own progress was 0.025 (of 100) that day. The cut's first line is already a war line:
    # the log never showed these wars begin, so their length is not known (review of #395).
    assert ("you offering one: not known yet (surrender progress under 5%; war length not known: "
            "the war began before this log showed it") in early
    assert "raging" not in early
    assert "SOV" not in early                         # not at war with the person yet
    june41 = _ledger("1941.06.30")
    # The wars began on different days (ENG, POL, BRM before the log; SOV on 1941.05.26): a line each.
    assert ('you offering one in the war with SOV (since 1941-05-26): not now: "We have no Surrender '
            'Progress."') in june41
    assert ('you offering one in the war with BRM, ENG, POL (start not in this log): not now: "We '
            'have no Surrender Progress." (surrender progress 0%)') in june41
    assert ('SOV (the person) offering one to you: not now: "War has only been raging for 1 of the 3 '
            'months needed for surrendering" (surrender progress under 5%)') in june41
    june42 = _ledger("1942.06.30")
    assert ("SOV (the person) offering one to you: not ruled out by progress or length (surrender "
            "progress about 60%, the war 13 months old); still needs the war score and the war "
            "leaders right") in june42
    # Before the closing rule, after the wars.
    assert june42.index("Conditional Surrender") < june42.index("Anyone not named here")
    assert june42.index("- front: SOV") < june42.index("Conditional Surrender")


def test_394_c3_no_person_line_without_a_person_and_nothing_at_peace():
    assert "the person" not in _ledger("1942.06.30", person=None)
    assert surrender.ledger_lines("GER", own=0.0, enemies={}, since={}, today="1942-06-30",
                                  fighting=[]) == []


def test_394_c3_view_peace_checks_each_war_from_the_save(tmp_path):
    index = SimpleNamespace(tags={"GER", "SOV", "ENG", "POL", "FRA", "USA"}, states={})
    save = tmp_path / "autosave.hoi4"
    save.write_text((FIX / "autosave_1942_7_1_cut.txt").read_text(encoding="utf-8"), encoding="utf-8")
    view = peace.peace_view(hooks.ViewContext(index, "GER", "SOV", save), None)
    cs = view["conditional_surrender"]
    wars = {w["against"]: w for w in cs["wars"]}
    assert set(wars) == {"ENG", "FRA", "POL", "SOV", "USA"}
    assert (wars["ENG"]["began"], wars["ENG"]["months"]) == ("1939.8.30", 34)
    assert (wars["SOV"]["began"], wars["SOV"]["months"]) == ("1941.5.26", 13)
    # Each war its own length: USA's month-old war is too young, ENG's is not (review of #395).
    too_short = "War has only been raging for 0 of the 3 months needed for surrendering"
    assert too_short in wars["USA"]["you_offering"]
    assert not any("raging" in r for r in wars["ENG"]["you_offering"])
    sov = wars["SOV"]
    you, them = sov["raw_war_score"]["you"], sov["raw_war_score"]["them"]
    assert sov["their_share_inferred"] == round(them / (you + them), 3)
    assert any(r.startswith("War score in favor for the other side must be at least 50%, currently ")
               and r.endswith("(inferred from this pair's raw tallies)") for r in sov["you_offering"])
    # SOV holds 28% of that pair's score, so GER more than half: nothing the save shows stops SOV,
    # and the list is empty, not padded with the strongest-opponent rule (review of #395).
    assert sov["SOV_offering_to_you"] == []
    raw = cs["raw_war_score"]
    assert raw["note"].startswith("raw: the save's tallies") and raw["your_side"] > raw["their_side"] > 0
    # The leader rules are not checked, never refusals; the guess names the top scorers.
    assert "Highest raw war score on your side: GER; on theirs: SOV" in cs["not_checked"][0]
    for w in cs["wars"]:
        for key, reasons in w.items():
            if key.endswith("offering") or key.endswith("offering_to_you"):
                assert not any("war leader" in r or "strongest opponent" in r for r in reasons), key


def test_394_review_a_separate_war_names_no_stranger_and_no_alphabetical_leader():
    # The reviewer's case: YUG fights its own war with GER; ENG and ITA fight GER and ENG elsewhere.
    facts = peace.SaveFacts(date="1941.5.1", wars=[peace.War("GER", "ENG", "1939.9.3"),
                                                   peace.War("GER", "YUG", "1941.4.6"),
                                                   peace.War("ITA", "ENG", "1940.6.10")])
    view = surrender.war_view(facts, "YUG", person="GER")
    assert [w["against"] for w in view["wars"]] == ["GER"]
    ger = view["wars"][0]
    assert ger["you_offering"] == ["War has only been raging for 0 of the 3 months needed for surrendering"]
    assert ger["GER_offering_to_you"] == ger["you_offering"]
    text = repr(view["wars"])
    assert "ENG" not in text and "ITA" not in text
    # No tallies yet: nobody is guessed to lead, rather than the first tag of the alphabet.
    assert "your side: nobody yet; on theirs: nobody yet" in view["not_checked"][0]
    assert surrender._top({"ENG": 0.0, "YUG": 0.0}) == ""
    assert surrender._top({"ENG": 5.0, "YUG": 5.0}) == ""
    assert surrender._top({"ENG": 5.0, "YUG": 6.0}) == "YUG"
    # GER: the old war with ENG is old enough, the new one with YUG is not, each on its own.
    ger_view = {w["against"]: w for w in surrender.war_view(facts, "GER")["wars"]}
    assert ger_view["ENG"]["months"] == 19 and ger_view["ENG"]["you_offering"] == []
    assert ger_view["YUG"]["you_offering"] == [
        "War has only been raging for 0 of the 3 months needed for surrendering"]


def _feed(ledger, lines):
    for kind, fields, day in lines:
        ledger.line(kind, fields, day)


def test_394_review_a_save_loaded_mid_war_does_not_say_the_war_is_new():
    from hoi4_harness.war_ledger import WarLedger

    # The reviewer's case: the 1942 autosave of rehearsal 5 loaded, the ledger's first lines.
    led = WarLedger("GER")
    led.person = "ENG"
    _feed(led, [("state", {"tag": "GER", "surr": "12"}, "1942-07-01"),
                ("war", {"tag": "GER", "enemy": "ENG", "border": "0", "surr": "30"}, "1942-07-01"),
                ("divend", {"tag": "GER"}, "1942-07-01")])
    text = led.text()
    assert "raging" not in text
    assert "you offering one: not known yet (surrender progress about 10%; war length not known" in text
    assert "ENG (the person) offering one to you: not known yet (surrender progress about 30%; war " \
           "length not known" in text
    # A later save loaded (the day jumps forward): a war first seen then did not begin then.
    _feed(led, [("state", {"tag": "GER", "surr": "12"}, "1942-09-01"),
                ("war", {"tag": "GER", "enemy": "ENG", "border": "0", "surr": "30"}, "1942-09-01"),
                ("war", {"tag": "GER", "enemy": "USA", "border": "0", "surr": "0"}, "1942-09-01"),
                ("divend", {"tag": "GER"}, "1942-09-01")])
    assert "USA" not in led.began
    # Watched day by day, a new war's start is the day it appeared, and its length counts from it.
    _feed(led, [("state", {"tag": "GER", "surr": "12"}, "1942-09-02"),
                ("war", {"tag": "GER", "enemy": "ENG", "border": "0", "surr": "30"}, "1942-09-02"),
                ("war", {"tag": "GER", "enemy": "USA", "border": "0", "surr": "0"}, "1942-09-02"),
                ("war", {"tag": "GER", "enemy": "BRA", "border": "0", "surr": "0"}, "1942-09-02"),
                ("divend", {"tag": "GER"}, "1942-09-02")])
    assert led.began == {"BRA": "1942-09-02"}
    assert ("you offering one in the war with BRA (since 1942-09-02): not now: \"War has only been "
            "raging for 0 of the 3 months") in led.text()
    # A declaration names the day too; a reload before it forgets it.
    _feed(led, [("evt", {"tag": "GER", "other": "MEX", "kind": "1"}, "1942-09-03")])
    assert led.began["MEX"] == "1942-09-03"
    _feed(led, [("state", {"tag": "GER", "surr": "12"}, "1942-09-01")])
    assert "MEX" not in led.began and "BRA" not in led.began


def test_394_review_the_system_text_says_the_ratio_as_the_game_does():
    assert "favours the other side by at least 50%" not in surrender.SYSTEM_TEXT
    assert "the other side holds at least half of the war score" in surrender.SYSTEM_TEXT
    assert 'War score in favor for the other side must be at least 50%' in surrender.SYSTEM_TEXT


def test_394_review_aims_that_clash_between_orders_are_reported(plugged):
    left, wanted = {"leave_states": [42]}, {"take_states": [42, 43]}
    plan = {"rules": [{"id": "a", "do": [{"name": "peace_aims", "arguments": left}]},
                      {"id": "b", "do": [{"name": "peace_aims", "arguments": wanted}]}]}
    compiled = baked.compile_plan(plan, "GER", plugged)
    notes = [r for r in compiled.refused if "left alone by another" in r]
    assert len(notes) == 1
    assert notes[0].startswith("peace_aims: state 42 wanted by one order and left alone by another")
    assert "the leave (-10000) outweighs the want (5000)" in notes[0] and "clear: true" in notes[0]
    # Given with clear: true, the new aims drop the leave when they run: no clash.
    plan["rules"][1]["do"][0]["arguments"] = {"take_states": [42], "clear": True}
    assert not [r for r in baked.compile_plan(plan, "GER", plugged).refused if "left alone" in r]


def test_394_review_the_order_says_a_leave_outlasts_a_later_want():
    hooks.load()
    text = hooks.ORDERS[peace.ORDER].description
    assert "A state one order leaves alone stays left alone while that order is in force" in text


def test_394_c3_the_rules_are_the_games_defines():
    assert surrender.rules(None) == (0.5, 3)
    game = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
    if not game.exists():
        pytest.skip("no HoI4 install")
    from hoi4_harness.identifiers import Playset

    assert surrender.rules(SimpleNamespace(playset=Playset.from_paths(game))) == (0.5, 3)
    loc = (game / "localisation" / "english" / "diplomacy_l_english.yml").read_text(encoding="utf-8-sig")
    assert f'DIPLOMACY_PEACE_PROPOSAL_MUST_BE_LOSING: "{surrender.MUST_BE_LOSING}"' in loc
    assert f'"{surrender.YOU_NOT_WAR_LEADER}"' in loc
    assert ('"War has only been raging for $DURATION|Y$ of the $LIMIT|Y$ months needed for '
            'surrendering"') in loc


def test_394_c3_chat_and_plan_prompts_carry_the_rules_and_the_surrender_lines(tmp_path, monkeypatch):
    from test_baked_chat import News, World

    def quiet(text, session, **_):
        return {"messages": [], "wants_plan_change": False} if session.role != "plan" else \
            {"rules": [], "summary": ""}

    w = World(tmp_path, monkeypatch, person="SOV", llm=())
    p = P.Perception(None, "GER")
    p.ledger.person = "SOV"
    r = w.responder("GER", quiet, news=News(), perception=p)
    p.set_interest(r.interest)
    p.feed(_r5_with_eve("1942.06.30"))
    for role in ("chat", "plan", "speak", "quick"):
        text = r.system_text(role)
        assert "Conditional Surrender" in text and "the war has gone on for at least 3 months" in text
        assert "The game's AI decides, for you too, whether to offer one and whether to accept one" in text
        assert "a country that capitulates is out of the fighting, but its war goes on" in text
        assert "offer_conditional_surrender" not in text          # the switch is off
    w.log.post("person", "GER", "ready to give up yet?")
    r.chat_turn()
    prompt = r.chat_session.prompts[-1]
    assert "SOV (the person) offering one to you: not ruled out by progress or length" in prompt


# --- (5) the held directives ------------------------------------------------------------------------


def test_394_c5_the_surrender_directives_are_off_by_default():
    assert os.environ.get("HOI4_SURRENDER_DIRECTIVES", "") in ("", "0", "false", "no", "off")
    for name in catalog.SURRENDER_DIRECTIVES:
        assert name not in catalog.AI_DIRECTIVES
    enum = catalog.get("set_ai_directive").parameters["properties"]["directive"]["enum"]
    assert not set(catalog.SURRENDER_DIRECTIVES) & set(enum)
    generated = "\n".join(f.text for f in modgen.generate(("ENG",)))
    assert "peace_proposal" not in generated and "offer_conditional_surrender" not in generated
    assert "offer_conditional_surrender" not in surrender.system_text()


def test_394_c5_generated_blocks_when_switched_on(monkeypatch):
    monkeypatch.setattr(modgen, "AI_DIRECTIVES", catalog.AI_DIRECTIVES + catalog.SURRENDER_DIRECTIVES)
    files = {f.path: f.text for f in modgen.generate(("ENG", "GER"))}
    text = files["common/ai_strategy/llm_bridge_targets.txt"]
    for name, body in (
            ("offer_conditional_surrender",
             'type = diplo_action_desire id = "ENG" target = peace_proposal value = 100'),
            ("accept_surrender",
             'type = diplo_action_acceptance id = "ENG" target = peace_proposal value = 100'),
            ("refuse_surrender",
             'type = diplo_action_acceptance id = "ENG" target = peace_proposal value = -100')):
        flag = f"llmb_{name}_ENG"
        block = text.split(f"{flag} = {{", 1)[1].split("\n}", 1)[0]
        assert f"enable = {{ has_country_flag = {flag} }}" in block
        assert f"ai_strategy = {{ {body} }}" in block
        assert f"{flag}_strong" not in text            # no +/-10000 Expert AI boost
    assert "1000" not in "".join(ln for ln in text.splitlines() if "peace_proposal" in ln)
    assert "llmb_offer_conditional_surrender_ENG" in files["common/scripted_effects/llm_bridge_targets.txt"]
    assert "unproven" not in surrender.system_text(False)
    assert "untested in a live game" in surrender.system_text(True)


def test_394_c5_the_switch_offers_them_to_the_model():
    code = ("from hoi4_harness.actions import catalog as c; "
            "e = c.get('set_ai_directive').parameters['properties']['directive']['enum']; "
            "print(all(x in e for x in c.SURRENDER_DIRECTIVES))")
    env = dict(os.environ, HOI4_SURRENDER_DIRECTIVES="1", PYTHONPATH=str(ROOT / "src"))
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True,
                         timeout=120)
    assert out.stdout.strip() == "True", out.stderr
