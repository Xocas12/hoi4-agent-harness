"""The baked plan: an LLM country's rules compiled into the mod, no console (docs/baked-plan.md)."""

import json
import re
from types import SimpleNamespace

import pytest

from hoi4_harness import baked
from hoi4_harness.adapters.console import Refused
from hoi4_harness.chat import ChatChannel, ChatLog

TAGS = {"SOV", "GER", "POL", "FIN"}


class FakeChannel:
    """Plans like the console channel: one line per order, a law that costs 150 PP."""

    config = SimpleNamespace(effect_command="eval_effect")
    index = SimpleNamespace(tags=TAGS)

    def plan(self, call, state):
        if call.name == "set_ai_directive":
            tag, args = state.country, call.arguments
            return SimpleNamespace(lines=[f"effect {tag} llm_bridge_select_{args['target']}",
                                          f"effect {tag} llm_bridge_raise_{args['directive']}"])
        if call.name == "change_law":
            if state.political_power < 150:
                raise Refused(f"{call.arguments['law']} costs 150 political power, 0 held")
            law = call.arguments["law"]
            body = (f"if = {{ limit = {{ has_war_support > 0.5 }} add_ideas = {law} "
                    'log = "LLMB|v5|click|pabc123" }')
            return SimpleNamespace(lines=[f"eval_effect {state.country} = {{ {body} }}"])
        if call.name == "take_decision":
            raise Refused(f"there is no decision '{call.arguments['decision_id']}' in this playset")
        raise KeyError("level")


def test_triggers():
    assert baked.trigger({"at_war_with": "ger"}, TAGS) == "has_war_with = GER"
    assert baked.trigger({"war_between": ["GER", "POL"]}, TAGS) == "GER = { has_war_with = POL }"
    assert baked.trigger({"any": [{"at_war": True}, {"after": "1938.6.1"}]}, TAGS) == \
        "OR = { has_war = yes date > 1938.6.1 }"
    assert baked.trigger({"not": {"capitulated": "POL"}}, TAGS) == \
        "NOT = { country_exists = POL POL = { has_capitulated = yes } }"
    assert baked.trigger({"war_support_over": 25}, TAGS) == "has_war_support > 0.25"
    assert baked.trigger([{"pp_over": 100}, {"controls_state": "219"}], TAGS) == \
        "has_political_power > 100 controls_state = 219"
    for bad in ({"at_war_with": "XYZ"}, {"after": "soon"}, {"surrender_over": 3}, {"x": 1},
                {"a": 1, "b": 2}):
        with pytest.raises(baked.PlanError):
            baked.trigger(bad, TAGS)


def test_compile_rules_cost_and_refusals():
    plan = {"rules": [
        {"id": "open", "when": {"always": True}, "why": "opening",
         "do": [{"name": "set_ai_directive", "arguments": {"directive": "protect", "target": "FIN"}}]},
        {"id": "mob", "when": {"after": "1937.1.1"},
         "do": [{"name": "change_law", "arguments": {"law": "partial_economic_mobilisation"}}]},
        {"id": "bad", "when": {"at_war_with": "XYZ"},
         "do": [{"name": "set_ai_directive", "arguments": {"directive": "invade", "target": "POL"}}]},
        {"id": "nodec", "do": [{"name": "take_decision", "arguments": {"decision_id": "nope"}}]},
        {"id": "open", "do": [ALLY_FIN]},
        {"id": "live", "do": [{"name": "move_division", "arguments": {}}]},
    ]}
    compiled = baked.compile_plan(plan, "SOV", FakeChannel())
    assert compiled.rules == ["open", "mob"]
    text = compiled.files[baked.effects_file('SOV')]
    d = baked._digest
    open_order, mob_order = plan["rules"][0]["do"][0], plan["rules"][1]["do"][0]
    o1, m1 = f"llmb_plan_open_o{d(open_order)}", f"llmb_plan_mob_o{d(mob_order)}"
    opened, mob = f"llmb_plan_open_{d([[open_order], None])}", f"llmb_plan_mob_{d([[mob_order], None])}"
    # #349: and the plan_off flag op 26 sets to drop a launch-plan rule in a running game
    assert (f"limit = {{ NOT = {{ has_country_flag = {opened} }} "
            f"NOT = {{ has_country_flag = llmb_plan_off_{baked.plan_version(plan['rules'][0])} }} "
            "always = yes }") in text
    # An order with no guard is done once run.
    assert (f"if = {{ limit = {{ NOT = {{ has_country_flag = {o1} }} }} llm_bridge_select_FIN = yes "
            f"llm_bridge_raise_protect = yes set_country_flag = {o1} }}") in text
    # The law waits for its price, and its done-flag is set inside the game's own guard, so a
    # week the guard fails it is tried again.
    assert (f"if = {{ limit = {{ NOT = {{ has_country_flag = {m1} }} has_political_power > 149.99 }} "
            "if = { limit = { has_war_support > 0.5 } add_ideas = partial_economic_mobilisation "
            f'set_country_flag = {m1} log = "LLMB|v5|click|pabc123" }} }}') in text
    assert (f'if = {{ limit = {{ has_country_flag = {m1} }} set_country_flag = {mob} '
            'log = "LLMB|v5|plan|tag=[ROOT.GetTag]|rule=mob|done" }') in text
    assert (f'if = {{ limit = {{ NOT = {{ has_country_flag = {mob}_on }} }} set_country_flag = '
            f'{mob}_on log = "LLMB|v5|plan|tag=[ROOT.GetTag]|rule=mob" }}') in text
    refused = "\n".join(compiled.refused)
    for rid in ("bad", "nodec", "live"):
        assert f"rule {rid}:" in refused
    assert "each used once" in refused
    hooks = compiled.files[baked.on_actions_file('SOV')]
    assert "SOV = { llm_bridge_mark_harness = yes }" in hooks
    # The rules run hourly from the hourly plan hook (install), not weekly from on_actions.
    assert "if = { limit = { tag = SOV } llm_bridge_plan_watch_SOV = yes }" in hooks
    assert "llm_bridge_plan_rules_SOV = yes" not in hooks
    assert text.count("{") == text.count("}") and hooks.count("{") == hooks.count("}")


@pytest.fixture
def no_plugin_files(monkeypatch):
    """The plan's own files only: a feature module's files (hooks.MOD_FILES) are its own tests'."""
    from hoi4_harness import hooks

    monkeypatch.setattr(hooks, "MOD_FILES", [])
    monkeypatch.setattr(hooks, "_loaded", True)


def test_install_and_uninstall(tmp_path, no_plugin_files):
    compiled = baked.compile_plan({"rules": [{"id": "a", "do": [ALLY_FIN]}]}, "SOV", FakeChannel())
    written = baked.install(compiled, tmp_path)
    from hoi4_harness import modgen

    assert {p.relative_to(tmp_path).as_posix() for p in written} == {
        baked.effects_file('SOV'), baked.on_actions_file('SOV'), modgen.HOURLY_PLAN_PATH}
    hourly = (tmp_path / modgen.HOURLY_PLAN_PATH).read_text(encoding="utf-8")
    assert "if = { limit = { tag = SOV } llm_bridge_plan_rules_SOV = yes }" in hourly
    assert len(baked.uninstall(tmp_path)) == 2 and not (tmp_path / baked.effects_file('SOV')).exists()
    assert (tmp_path / modgen.HOURLY_PLAN_PATH).read_text(encoding="utf-8") == modgen.hourly_plan_stub()


ALLY_FIN = {"name": "set_ai_directive", "arguments": {"directive": "ally", "target": "FIN"}}
#: The answer to make_plan's goal-setting call (#467) when a test is about the plan after it.
GOALS = {"analysis": "", "goals": [], "path": {}}


class Client:
    """A model that answers with canned JSON, recording what it was asked."""

    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def complete(self, system, messages, tools=None, max_tokens=None):
        self.asked.append(messages[-1].text)
        return SimpleNamespace(text=json.dumps(self.answers.pop(0)))


def test_make_plan_retries_what_was_refused():
    bad = {"rules": [{"id": "a", "when": {"at_war_with": "XYZ"},
                      "do": [ALLY_FIN]}]}
    good = {"rules": [{"id": "a", "when": {"at_war_with": "GER"},
                       "do": [ALLY_FIN]}]}
    client = Client(GOALS, bad, good)
    plan, compiled = baked.make_plan(client, FakeChannel(), "SOV", "GER")
    assert compiled.rules == ["a"] and not compiled.refused and plan == good
    assert "XYZ" in client.asked[2]


def test_chat_replies_and_rewrites_the_plan(tmp_path):
    log = ChatLog(tmp_path / "chat.jsonl")
    chat = ChatChannel(log, "SOV", seen_path=tmp_path / "seen.json")
    mod = tmp_path / "mod"
    plan = {"rules": []}
    client = Client({"reply": "We have no quarrel with Germany.", "rules": [
        {"id": "watch", "when": {"war_between": ["GER", "POL"]},
         "do": [{"name": "set_ai_directive", "arguments": {"directive": "prepare_war", "target": "GER"}}]}]})
    assert baked.chat_once(client, FakeChannel(), chat, "SOV", "GER", plan, mod)[1] is None
    log.post("person", "SOV", "Stay out of Poland and we are friends")
    plan, reply = baked.chat_once(client, FakeChannel(), chat, "SOV", "GER", plan, mod,
                                  run_dir=tmp_path / "run")
    assert reply == "We have no quarrel with Germany."
    assert [m.text for m in log.visible_to("person") if m.frm == "SOV"] == [reply]
    assert plan["rules"][0]["id"] == "watch"
    assert "llmb_plan_watch" in (mod / baked.effects_file('SOV')).read_text(encoding="utf-8")
    assert baked.load(tmp_path / "run")["rules"][0]["id"] == "watch"
    assert "Stay out of Poland" in client.asked[0]
    assert baked.chat_once(client, FakeChannel(), chat, "SOV", "GER", plan, mod)[1] is None


def test_latest_state(tmp_path):
    log = tmp_path / "game.log"
    log.write_text("[1][1936.01.01]: LLMB|v5|state|date=x|tag=GER|pp=1\n"
                   "[1][1936.01.02]: LLMB|v5|state|date=y|tag=SOV|pp=7\n", encoding="utf-8")
    assert baked.latest_state(log, "SOV") == "v5|state|date=y|tag=SOV|pp=7"
    assert baked.latest_state(log, "POL") is None


TREE = """# braces in a comment { do not count
focus_tree = {
	id = sov_tree
	country = { factor = 0 modifier = { add = 10 tag = SOV } }
	focus = {
		id = SOV_a
		ai_will_do = { factor = 1 }
	}
	focus = {
		id = SOV_b
		text = "a { quoted brace"
	}
}
"""


def test_focus_patch_weights_answer_to_the_flags():
    from hoi4_harness import focus_steer

    out, count = focus_steer.patch(TREE, {"SOV_b": 0})
    assert count == 2 and out.count("{") - out.count("}") == TREE.count("{") - TREE.count("}")
    a = out[out.index("id = SOV_a"):out.index("id = SOV_b")]
    assert ("ai_will_do = { factor = 1  modifier = { factor = 0.05 has_country_flag = llmb_focus_plan "
            "NOT = { has_country_flag = llmb_focus_SOV_a } }") in a
    assert "add = " not in a                                   # not on the path
    b = out[out.index("id = SOV_b"):]
    assert "ai_will_do = { base = 1 modifier" in b             # a focus with no weight gets one
    assert "modifier = { add = 1010 has_country_flag = llmb_focus_SOV_b }" in b
    assert focus_steer.tree_ids(TREE) == ["sov_tree"]


def test_focus_order_and_repeating_rules():
    channel = FakeChannel()
    channel.index = SimpleNamespace(tags=TAGS, focuses_for=lambda tag: {"SOV_a": None, "SOV_b": None})
    plan = {"rules": [
        {"id": "path", "do": [{"name": "set_focus_path", "arguments": {"focuses": ["SOV_a", "SOV_b"]}}]},
        {"id": "late", "when": {"at_war": True},
         "do": [{"name": "set_focus_path", "arguments": {"focuses": ["SOV_b"]}}]},
        {"id": "bad", "do": [{"name": "set_focus_path", "arguments": {"focuses": ["SOV_zzz"]}}]},
        {"id": "again", "every_weeks": 4, "do": [ALLY_FIN]},
        {"id": "never", "every_weeks": 0, "do": [ALLY_FIN]},
    ]}
    compiled = baked.compile_plan(plan, "SOV", channel)
    assert compiled.rules == ["path", "late", "again"]
    text = compiled.files[baked.effects_file('SOV')]
    assert ("set_country_flag = llmb_focus_SOV_a set_country_flag = llmb_focus_SOV_b "
            "set_country_flag = llmb_focus_plan") in text
    # A later path clears the focuses it drops.
    assert "clr_country_flag = llmb_focus_SOV_a set_country_flag = llmb_focus_SOV_b" in text
    d = baked._digest
    assert f"set_country_flag = {{ flag = llmb_plan_again_{d([[ALLY_FIN], 4])} value = 1 days = 28 }}" in text
    assert f"set_country_flag = {{ flag = llmb_plan_again_o{d(ALLY_FIN)} value = 1 days = 27 }}" in text
    refused = "\n".join(compiled.refused)
    assert "SOV_zzz" in refused and "every_weeks" in refused


def test_uninstall_keeps_focus_files_that_are_not_ours(tmp_path):
    ours = tmp_path / "common" / "national_focus" / "soviet.txt"
    theirs = tmp_path / "common" / "national_focus" / "other_mod.txt"
    ours.parent.mkdir(parents=True)
    ours.write_text(baked.focus_header("SOV") + "focus_tree = {}", encoding="utf-8")
    theirs.write_text("focus_tree = {}", encoding="utf-8")
    assert ours in baked.uninstall(tmp_path) and theirs.exists() and not ours.exists()


def test_instructions_and_sheet_reach_the_prompt():
    prompt = baked.system_prompt("SOV", "GER", "Be aggressive toward Japan.", "FOCUSES: x")
    assert "Instructions from the person, given before the game:\nBe aggressive toward Japan." in prompt
    assert prompt.endswith("Reference (ids from this game's files):\nFOCUSES: x")
    assert "Instructions" not in baked.system_prompt("SOV", "GER")
    assert "in character" not in prompt and "bluff" not in prompt


def test_game_news_and_speaking_first(tmp_path):
    log = tmp_path / "game.log"
    log.write_text("[1][1936.01.01.12]: old line\n", encoding="utf-8")
    news = baked.GameNews(log, "SOV", "GER")
    assert news.read() == []                       # what was there before is not news
    with log.open("a", encoding="utf-8") as handle:
        handle.write("[2][1936.02.04.01]: LLMB|v5|plan|tag=SOV|rule=opening\n"
                     "[2][1936.02.04.01]: LLMB|v5|plan|tag=SOV|rule=opening|done\n"
                     "[2][1936.02.05.01]: LLMB|v5|focus|tag=SOV|id=SOV_a\n"
                     "[2][1936.02.09.01]: LLMB|v5|focus|tag=SOV|id=SOV_b\n"
                     "[2][1936.03.01.01]: LLMB|v5|evt|tag=GER|other=POL|kind=1|detail=0\n"
                     "[2][1936.03.01.01]: LLMB|v5|evt|tag=GER|other=POL|kind=22|detail=0\n"
                     "[2][1936.03.01.01]: LLMB|v5|evt|tag=D05|other=EST|kind=23|detail=0\n")
    notes = news.read()
    assert notes == ["your plan's rule 'opening' started", "your country moved on to the focus SOV_b",
                     "war: GER declared war on POL", "D05 annexed EST"]
    assert news.date == "1936-03-01" and news.month == (1936, 3)
    assert not baked.time_to_speak(notes, (1936, 3), (1936, 1), 30)          # too soon
    assert baked.time_to_speak(notes, (1936, 3), (1936, 3), 300)             # a war: at once
    assert not baked.time_to_speak(["x"], (1936, 3), (1936, 3), 300)         # same month
    assert baked.time_to_speak(["x"], (1936, 4), (1936, 3), 300)
    assert baked.time_to_speak([], (1936, 6), (1936, 3), 300)                # a quiet stretch
    assert not baked.time_to_speak([], (1936, 5), (1936, 3), 300)

    chat = ChatChannel(ChatLog(tmp_path / "chat.jsonl"), "SOV", seen_path=tmp_path / "seen.json")
    quiet = Client({"message": ""})
    assert baked.speak_up(quiet, chat, "SOV", "GER", {}, notes, None, news.date) is None
    talk = Client({"message": "Poland? Interesting move."})
    assert baked.speak_up(talk, chat, "SOV", "GER", {}, notes, None, news.date) == \
        "Poland? Interesting move."
    sent = [m for m in chat.log.visible_to("person") if m.frm == "SOV"]
    assert sent[-1].text == "Poland? Interesting move." and sent[-1].date == "1936-03-01"
    assert "war: GER declared war on POL" in talk.asked[0]


def test_two_ai_countries_have_their_own_files(tmp_path, no_plugin_files):
    (tmp_path / "common" / "scripted_effects").mkdir(parents=True)
    legacy = tmp_path / baked.LEGACY_FILES[0]
    legacy.write_text("llm_bridge_plan_rules = { }", encoding="utf-8")
    sov = baked.compile_plan({"rules": [{"id": "a", "do": [ALLY_FIN]}]}, "SOV", FakeChannel())
    pol = baked.compile_plan({"rules": [{"id": "a", "do": [ALLY_FIN]}]}, "POL", FakeChannel())
    baked.install(sov, tmp_path)
    baked.install(pol, tmp_path)
    assert not legacy.exists()
    for tag in ("SOV", "POL"):
        assert f"llm_bridge_plan_rules_{tag} = {{" in (tmp_path / baked.effects_file(tag)).read_text()
        from hoi4_harness import modgen

        assert f"tag = {tag} }} llm_bridge_plan_rules_{tag} = yes" in \
            (tmp_path / modgen.HOURLY_PLAN_PATH).read_text()
    # A focus tree one AI steers is not taken over by another.
    tree = tmp_path / "common" / "national_focus" / "generic.txt"
    tree.parent.mkdir(parents=True)
    tree.write_text(baked.focus_header("SOV") + "x", encoding="utf-8")
    other = baked.Compiled({"common/national_focus/generic.txt": baked.focus_header("POL") + "y",
                            baked.effects_file("POL"): "", baked.on_actions_file("POL"): ""})
    baked.install(other, tmp_path, "POL")
    assert tree.read_text(encoding="utf-8").endswith("x") and "steered by SOV" in other.refused[0]
    assert {p.name for p in baked.uninstall(tmp_path, "POL")} == {"llm_bridge_plan_POL.txt"}
    assert {p.name for p in baked.uninstall(tmp_path)} == {"llm_bridge_plan_SOV.txt", "generic.txt"}


def test_revised_rule_does_not_inherit_old_progress():
    """A saved game marked v1's ``opening`` rule done; v2 kept the id and put a new order first,
    and that order never ran (12-16 live run). Flags follow content, not the rule id and position."""
    law = {"name": "change_law", "arguments": {"law": "partial_economic_mobilisation"}}
    v1 = {"rules": [{"id": "opening", "do": [ALLY_FIN]}]}
    v2 = {"rules": [{"id": "opening", "do": [law, ALLY_FIN]}]}
    t1 = baked.compile_plan(v1, "SOV", FakeChannel()).files[baked.effects_file("SOV")]
    t2 = baked.compile_plan(v2, "SOV", FakeChannel()).files[baked.effects_file("SOV")]

    def flags(text):
        return set(re.findall(r"set_country_flag = (llmb_plan_\w+)", text))

    f1, f2 = flags(t1), flags(t2)
    # The unchanged order keeps its done-flag; the rule and the new order get fresh ones.
    assert f"llmb_plan_opening_o{baked._digest(ALLY_FIN)}" in f1 & f2
    assert f1 & f2 == {f"llmb_plan_opening_o{baked._digest(ALLY_FIN)}"}
    # The same plan compiled again names the same flags (a save keeps its progress).
    again = baked.compile_plan(v2, "SOV", FakeChannel()).files[baked.effects_file("SOV")]
    assert flags(again) == f2
    # The same order twice in a rule gets two flags.
    twice = {"rules": [{"id": "twice", "do": [ALLY_FIN, ALLY_FIN]}]}
    t3 = baked.compile_plan(twice, "SOV", FakeChannel()).files[baked.effects_file("SOV")]
    assert len({f for f in flags(t3) if "_o" in f and not f.endswith("_on")}) == 2


def test_a_chat_revision_gets_one_go_at_what_was_refused(tmp_path):
    """Live 12-16 a revision lost an order and the model was never told."""
    log = ChatLog(tmp_path / "chat.jsonl")
    chat = ChatChannel(log, "SOV", seen_path=tmp_path / "seen.json")
    log.post("person", "SOV", "will you trade?")
    bad = {"reply": "Sure.", "rules": [
        {"id": "t", "do": [{"name": "take_decision", "arguments": {"decision_id": "nope"}}]},
        {"id": "u", "do": [ALLY_FIN]}]}
    good = {"rules": [{"id": "t", "do": [ALLY_FIN]}], "summary": "fixed"}
    client = Client(bad, good)
    plan, reply = baked.chat_once(client, FakeChannel(), chat, "SOV", "GER", {"rules": []},
                                  tmp_path / "mod", run_dir=tmp_path / "run")
    assert reply == "Sure." and plan["rules"] == good["rules"] + bad["rules"][1:]
    assert "could not be compiled" in client.asked[1] and "nope" in client.asked[1]


def test_compiled_plan_runs_the_volunteer_watch_weekly_and_prompts_as_the_country():
    compiled = baked.compile_plan({"rules": [{"id": "a", "do": [ALLY_FIN]}]}, "SOV", FakeChannel(),
                                  ("GER",))
    on_actions = compiled.files[baked.on_actions_file("SOV")]
    assert "tag = SOV } llm_bridge_plan_watch_SOV = yes" in on_actions
    assert "on_weekly" in on_actions and "llm_bridge_plan_rules_SOV" not in on_actions
    effects = compiled.files[baked.effects_file("SOV")]
    assert "llm_bridge_plan_watch_SOV = {" in effects and "tag = GER count > 0" in effects
    prompt = baked.system_prompt("SOV", "GER")
    # #467: it is the country, in full control; no player persona.
    assert "You are SOV in Hearts of Iron IV 1.20" in prompt and "full control" in prompt
    assert "not the country's" not in prompt and "at the keyboard" not in prompt
    assert "talk as a player" not in prompt


def test_a_plan_for_a_game_in_progress_can_look_first():
    good = {"rules": [{"id": "a", "do": [ALLY_FIN]}]}
    client = Client(GOALS, {"look": [{"view": "public", "id": "GER"}]}, good)
    plan, compiled = baked.make_plan(client, FakeChannel(), "SOV", "GER", request="Write it.",
                                     world="THE WORLD", lookup=lambda v, i: {"facts": ["GER fact"]})
    assert plan == good and compiled.rules == ["a"]
    assert "THE WORLD" in client.asked[1] and "GER fact" in client.asked[2]


def test_diplomacy_directives_use_the_vanilla_ai_strategy_shape():
    from hoi4_harness import modgen

    text = {f.path: f.text for f in modgen.generate(("GER",))}["common/ai_strategy/llm_bridge_targets.txt"]
    assert ('type = diplo_action_desire id = "GER" target = military_access value = 300' in text)
    assert ('type = diplo_action_acceptance id = "GER" target = call_allies value = -1000' in text)
    assert "llmb_accept_requests_GER = {" in text and "non_aggression" not in text


def test_effect_orders_compile_behind_the_games_own_conditions():
    from hoi4_harness import baked_effects as E

    plan = {"rules": [{"id": "e", "do": [
        {"name": "trade_embargo", "arguments": {"target": "GER"}},
        {"name": "recall_volunteers", "arguments": {"target": "D04"}},
        {"name": "release_subject", "arguments": {"target": "FIN"}},
        {"name": "trade_embargo", "arguments": {"target": "SOV"}}]}]}
    compiled = baked.compile_plan(plan, "SOV", FakeChannel())
    text = compiled.files[baked.effects_file("SOV")]
    # #459: the embargo is the screen's click (100 political power, 30 generated tension)
    assert ("GER = { NOT = { is_embargoed_by = SOV } NOT = { has_added_tension_amount < 30 } "
            "SOV = { has_political_power > 99.99 } } } GER = { SOV = { add_political_power = -100 "
            "send_embargo = PREV } }") in text
    assert ("D04 = { has_volunteers_amount_from = { tag = SOV count > 0 } } } "
            "recall_volunteers_from = D04") in text
    # #459: no 1.20 button frees a subject
    assert "end_puppet" not in text
    assert any("release_subject" in r and "no 1.20 button frees a subject" in r for r in compiled.refused)
    # The done-flag is set inside the condition, before the marker: a refused week is retried.
    assert re.search(r"recall_volunteers_from = D04 set_country_flag = llmb_plan_e_o\w+ "
                     r"log = \"LLMB\|v5\|click\|e", text)
    assert any("your own country" in r for r in compiled.refused)
    assert "trade_embargo" in baked.system_prompt("SOV", "GER")
    with pytest.raises(E.OrderError):
        E.compile_order("set_doctrine", {"doctrine": "nope"}, "SOV", None)


def test_doctrines_are_charged_what_the_game_files_say(tmp_path):
    from hoi4_harness import baked_effects as E

    root = tmp_path / "common" / "doctrines"
    (root / "grand_doctrines").mkdir(parents=True)
    (root / "subdoctrines" / "land").mkdir(parents=True)
    (root / "grand_doctrines" / "land.txt").write_text(
        "mobile_warfare = {\n folder = land\n available = { always = yes }\n"
        " xp_cost = 100\n xp_type = army\n tracks = { infantry armor }\n}\n")
    (root / "subdoctrines" / "land" / "armor.txt").write_text(
        "armored_spearhead = {\n track = armor\n xp_cost = 75\n xp_type = army\n"
        " available = { has_tech = gwtank }\n}\n")

    class Playset:
        game_dir = tmp_path

        def layered(self, folder):
            return sorted((tmp_path / folder).glob("*.txt"))

    index = SimpleNamespace(playset=Playset(), tags=None)
    grand = E.compile_order("set_doctrine", {"doctrine": "mobile_warfare"}, "SOV", index)[0]
    assert ("NOT = { has_doctrine = mobile_warfare } has_army_experience > 99.99 } "
            "set_grand_doctrine = mobile_warfare army_experience = -100") in grand
    sub = E.compile_order("set_doctrine", {"doctrine": "armored_spearhead"}, "SOV", index)[0]
    assert "has_tech = gwtank" in sub and "set_sub_doctrine = armored_spearhead army_experience = -75" in sub
    assert any("mobile_warfare (100 army xp)" in line for line in E.reference_lines(index))


def test_an_answer_without_json_is_asked_again_at_once():
    # live 12-16: a prose answer cost the person a whole extra round of waiting
    from types import SimpleNamespace as NS

    answers = iter(["Sure, here is my reply in words.", '{"reply": "ok"}'])
    seen = []

    def complete(system, msgs):
        seen.append(msgs[0].text)
        return NS(text=next(answers))

    assert baked.ask(NS(complete=complete), "SOV", "GER", "hello") == {"reply": "ok"}
    assert len(seen) == 2 and "It had no JSON object" in seen[1]


def test_a_chat_revision_changes_only_the_rules_it_names(tmp_path):
    """Live 12-16 a chat answer sent 9 changed rules and the other 22 of the plan were lost."""
    log = ChatLog(tmp_path / "chat.jsonl")
    chat = ChatChannel(log, "SOV", seen_path=tmp_path / "seen.json")
    log.post("person", "SOV", "the Baltics are mine")
    plan = {"rules": [{"id": "a", "do": [ALLY_FIN]}, {"id": "b", "do": [ALLY_FIN]},
                      {"id": "c", "do": [ALLY_FIN]}], "summary": "old"}
    changed_b = {"id": "b", "when": {"at_war_with": "GER"}, "do": [ALLY_FIN]}
    client = Client({"reply": "No.", "rules": [changed_b, {"id": "d", "do": [ALLY_FIN]}],
                     "drop": ["c"]})
    plan, reply = baked.chat_once(client, FakeChannel(), chat, "SOV", "GER", plan, tmp_path / "mod",
                                  run_dir=tmp_path / "run")
    assert reply == "No."
    assert [r["id"] for r in plan["rules"]] == ["a", "b", "d"] and plan["rules"][1] == changed_b
    assert plan["summary"] == "old"
    assert "every other rule stays" in client.asked[0]


def test_an_answer_without_a_reply_is_asked_for_one_not_sent_as_dots(tmp_path):
    log = ChatLog(tmp_path / "chat.jsonl")
    chat = ChatChannel(log, "SOV", seen_path=tmp_path / "seen.json")
    log.post("person", "SOV", "hello?")
    client = Client({"summary": "nothing"}, {"reply": "Hello."})
    _, reply = baked.chat_once(client, FakeChannel(), chat, "SOV", "GER", {"rules": []}, None)
    assert reply == "Hello."
    assert [m.text for m in log.visible_to("person") if m.frm == "SOV"] == ["Hello."]


def test_merge_rules():
    rules = [{"id": "a"}, {"id": "b"}]
    assert baked.merge_rules(rules, [{"id": "b", "x": 1}, {"id": "c"}], ["a"]) == [
        {"id": "b", "x": 1}, {"id": "c"}]
    assert baked.merge_rules(rules, [], None) == rules
