"""#515: an enemy landing on a held coast is reported (kind=30 fires for a state the harness
country controls but does not own), the front picture covers a controlled state with an enemy in
it, perception wakes the planner for new contact and a new front, and a plan rule can guard a
coast or a theatre with the front conditions.

Rehearsal 8: the Allies landed at Antwerp (state 977, owned by BEL, held by GER) around
1943-08-31; `grep -c "kind=30|" game.log` was 0 for the whole game."""

from __future__ import annotations

import re
from pathlib import Path

from hoi4_harness import baked, live_rules, reflex_conditions
from hoi4_harness.adapters.logtail import LogTailAdapter
from hoi4_harness.perception import URGENT, WAKE, Perception

MOD = Path(__file__).parent.parent / "mod" / "llm_bridge" / "common"
ON_ACTIONS = MOD / "on_actions" / "llm_bridge_on_actions.txt"
DIVISIONS = MOD / "scripted_effects" / "llm_bridge_divisions.txt"
HARNESS = {"GER"}


# --- a small reading of the mod's own hook: which line it logs for a given landing ---------------


def _block(text: str, hook: str) -> str:
    return text.split(f"\t{hook} = {{")[1].split("\n\t}")[0]


def _holds(limit: str, scopes: dict[str, str], at_war: bool) -> bool:
    """The limit's clauses, each ``SCOPE = { llm_bridge_is_harness = yes }`` or the same under
    ``NOT``, and ``has_war_with = ROOT`` (``at_war``: the owner and the lander are at war)."""
    clauses = re.findall(r"(\w+) = \{ (NOT = \{ )?llm_bridge_is_harness = yes", limit)
    assert clauses, limit
    if "has_war_with = ROOT" in limit and not at_war:
        return False
    return all((scopes[scope] in HARNESS) != bool(negated) for scope, negated in clauses)


def logged(hook: str, root: str, owner: str, controller: str, name: str, at_war: bool = True) -> list[str]:
    """The lines ``hook`` logs when ROOT lands in a state of ``owner`` held by ``controller``:
    the first branch (if / else_if) whose limit holds."""
    block = _block(ON_ACTIONS.read_text(encoding="utf-8"), hook)
    scopes = {"ROOT": root, "OWNER": owner, "CONTROLLER": controller}
    for limit, line in re.findall(r"limit = \{ (.*?) \}\s*\n\s*log = \"(.*?)\"", block):
        if _holds(limit, scopes, at_war):
            return [line.replace("[ROOT.GetTag]", root).replace("[THIS.Owner.GetTag]", owner)
                    .replace("[THIS.Controller.GetTag]", controller).replace("[THIS.GetName]", name)]
    return []


def test_515_kind30_fires_for_a_held_state_the_country_does_not_own(tmp_path):
    """Antwerp: ENG lands in BEL's state held by GER. The hook must log kind=30 naming GER."""
    lines = logged("on_naval_invasion", root="ENG", owner="BEL", controller="GER", name="Antwerpen")
    assert lines == ["LLMB|v5|evt|tag=ENG|other=GER|kind=30|detail=Antwerpen"]
    # and the reader keeps it for GER, as a critical enemy landing
    log = tmp_path / "game.log"
    log.write_text("[x][1943.8.31.1]: LLMB|v5|state|date=1943.8.31|tag=GER|pp=1|ai=1\n"
                   f"[x][1943.8.31.6]: {lines[0]}\n", encoding="utf-8")
    reader = LogTailAdapter(log, country="GER")
    reader.poll()
    kinds = {e.kind: e for e in reader.read_state().events}
    assert kinds["enemy_landing"].severity == "critical"


def test_515_kind30_wakes_the_planner_through_perception():
    line = logged("on_naval_invasion", root="ENG", owner="BEL", controller="GER", name="Antwerpen")[0]
    p = Perception(None, "GER")
    alerts = p.feed([f"[x][1943.08.31.06]: {line}"])
    assert [(a.kind, a.severity) for a in alerts] == [("landing", URGENT)]
    assert "Antwerpen" in alerts[0].text and p.urgent.is_set()


def test_515_landings_on_owned_states_and_own_landings_still_log():
    assert logged("on_naval_invasion", "ENG", "GER", "GER", "Kent")[0].endswith(
        "other=GER|kind=30|detail=Kent")
    # a state GER owns that someone else holds: still GER's landing to hear of
    assert "kind=30" in logged("on_naval_invasion", "ENG", "GER", "SOV", "X")[0]
    # an ally landing to take back a state GER owns and an enemy holds: not an enemy landing
    assert logged("on_naval_invasion", "ITA", "GER", "SOV", "X", at_war=False) == []
    # GER landing in Norway stays kind=31 (it fired 11 times in rehearsal 8)
    assert "kind=31" in logged("on_naval_invasion", "GER", "NOR", "NOR", "Telemark")[0]
    # two other countries: nothing
    assert logged("on_naval_invasion", "ENG", "ITA", "ITA", "Sicily") == []


def test_515_a_paradrop_on_a_held_state_logs_kind32_for_the_holder():
    assert logged("on_paradrop", root="USA", owner="HOL", controller="GER", name="Zeeland") == [
        "LLMB|v5|evt|tag=USA|other=GER|kind=32|detail=Zeeland"]


def test_515_the_front_picture_lists_a_held_state_with_an_enemy_in_it():
    text = DIVISIONS.read_text(encoding="utf-8")
    limit = text.split("every_state = {")[1].split("set_temp_variable")[0]
    assert re.search(r"AND = \{\s*is_controlled_by = ROOT\s*any_state_division = \{ OWNER = "
                     r"\{ has_war_with = ROOT \} \}\s*\}", limit), limit


# --- perception: new contact and a new front ---------------------------------------------------


def div(day: str, state: int, ctl: str, own: int, foe: int) -> str:
    return (f"[x][{day}.24]: LLMB|v5|div|tag=GER|state={state}|ctl={ctl}|own={own}|own_weak=0|"
            f"foe={foe}|foe_weak=0|owner={ctl}|core=0|cont=0")


def end(day: str, n: int) -> str:
    return f"[x][{day}.24]: LLMB|v5|divend|tag=GER|n={n}"


def test_515_enemy_divisions_behind_the_line_wake_the_planner_now():
    p = Perception(None, "GER")
    # 1943-08-30: the eastern front only; the first picture sets the baseline, no alert
    first = p.feed([div("1943.08.30", 200, "GER", 10, 0), div("1943.08.30", 201, "SOV", 0, 8),
                    end("1943.08.30", 2)])
    assert [a for a in first if a.kind in ("enemy_contact", "front_opened")] == []
    # 1943-08-31: an enemy division in Antwerp (977), which was on no front
    got = p.feed([div("1943.08.31", 200, "GER", 10, 0), div("1943.08.31", 201, "SOV", 0, 8),
                  div("1943.08.31", 977, "GER", 0, 2), end("1943.08.31", 3)])
    contact = [a for a in got if a.kind == "enemy_contact"]
    assert len(contact) == 1 and contact[0].severity == URGENT and "977" in contact[0].text
    assert "2 seen" in contact[0].text and p.urgent.is_set()
    # 1943-09-01: BEL now holds 977: a front opened against a country that had none
    got = p.feed([div("1943.09.01", 200, "GER", 10, 0), div("1943.09.01", 201, "SOV", 0, 8),
                  div("1943.09.01", 977, "BEL", 0, 3), div("1943.09.01", 6, "GER", 4, 2),
                  end("1943.09.01", 4)])
    opened = [a for a in got if a.kind == "front_opened"]
    assert len(opened) == 1 and opened[0].severity == WAKE and "BEL" in opened[0].text
    assert any(a.kind == "enemy_contact" and "6" in a.text for a in got)


def test_515_an_enemy_count_across_the_line_is_not_contact_and_no_repeat_within_30_days():
    p = Perception(None, "GER")
    p.feed([div("1943.08.30", 200, "GER", 10, 0), end("1943.08.30", 1)])
    # more SOV divisions across the line in a state SOV holds: not ours, no contact alert
    got = p.feed([div("1943.08.31", 200, "GER", 10, 0), div("1943.08.31", 201, "SOV", 0, 30),
                  end("1943.08.31", 2)])
    assert [a.kind for a in got] == ["front_opened"]
    # a state on the edge of the picture comes and goes: one alert per 30 days
    p.feed([div("1943.09.01", 848, "GER", 0, 1), end("1943.09.01", 1)])
    p.feed([end("1943.09.02", 0)])
    again = p.feed([div("1943.09.08", 848, "GER", 0, 1), end("1943.09.08", 1)])
    assert [a for a in again if a.kind == "enemy_contact"] == []


def test_515_a_run_cut_short_is_not_a_picture():
    p = Perception(None, "GER")
    p.feed([div("1943.08.30", 200, "GER", 10, 0), end("1943.08.30", 1)])
    # divend says 3 lines, 2 came: no picture, no alert
    got = p.feed([div("1943.08.31", 977, "GER", 0, 2), div("1943.08.31", 200, "GER", 1, 0),
                  end("1943.08.31", 3)])
    assert [a for a in got if a.kind == "enemy_contact"] == []


# --- plan rules: coast and theatre guards with the existing vocabulary --------------------------


def test_515_the_plan_vocabulary_has_the_front_conditions_and_compiles_them():
    for key in ("enemy_in_state", "enemy_in_own_territory", "state_lost", "front_unguarded",
                "own_divisions_in_state_under"):
        assert key in baked.CONDITIONS
    assert baked.trigger({"enemy_in_state": 977}) == reflex_conditions.trigger("enemy_in_state", 977)
    assert "llmb_cond_enemy_in_own_territory = yes" in baked.trigger({"enemy_in_own_territory": True})
    guard = {"all": [{"at_war_with": "ENG"},
                     {"own_divisions_in_state_under": {"state": 977, "n": 2}}]}
    assert "divisions_in_state = { state = 977 size < 2 }" in baked.trigger(guard)
    assert "launch plan only" in baked.CONDITIONS["state_lost"]
    assert "launch plan only" not in baked.CONDITIONS["enemy_in_state"]


def test_515_a_live_rule_on_enemy_in_state_fires_from_the_front_picture(tmp_path):
    fired: list[str] = []
    rules = live_rules.LiveRules("GER", tmp_path, fire=lambda r: fired.append(r["id"]),
                                 probe=lambda item, rid: None)
    p = Perception(None, "GER")
    p.listeners.append(rules.on_batch)
    coast = {"id": "coast", "when": {"enemy_in_state": 977},
             "do": [{"name": "set_ai_posture", "arguments": {"posture": "defensive"}}]}
    anywhere = {"id": "anywhere", "when": {"enemy_in_own_territory": True}, "do": coast["do"]}
    assert rules.check(coast) is None and rules.check(anywhere) is None
    assert rules.check({"id": "x", "when": {"state_lost": 977}, "do": coast["do"]})   # launch only
    rules.add(coast)
    rules.add(anywhere)
    p.feed([div("1943.08.30", 200, "GER", 10, 0), end("1943.08.30", 1)])
    assert rules.tick() == []
    p.feed([div("1943.08.31", 200, "GER", 10, 0), div("1943.08.31", 977, "GER", 0, 2),
            end("1943.08.31", 2)])
    assert sorted(rules.tick()) == ["anywhere", "coast"]


def test_515_a_country_that_flickers_on_the_line_is_not_a_new_front_but_one_back_after_months_is():
    p = Perception(None, "GER")
    p.feed([div("1940.03.01", 200, "GER", 10, 0), end("1940.03.01", 1)])
    first = p.feed([div("1940.03.17", 200, "GER", 10, 0), div("1940.03.17", 301, "NOR", 0, 1),
                    end("1940.03.17", 2)])
    assert [a.kind for a in first] == ["front_opened"]
    p.feed([div("1940.04.20", 200, "GER", 10, 0), end("1940.04.20", 1)])        # NOR's state empty
    again = p.feed([div("1940.06.03", 200, "GER", 10, 0), div("1940.06.03", 301, "NOR", 0, 1),
                    end("1940.06.03", 2)])
    assert [a.kind for a in again] == []
    p.feed([div("1940.07.01", 200, "GER", 10, 0), end("1940.07.01", 1)])
    back = p.feed([div("1940.12.01", 200, "GER", 10, 0), div("1940.12.01", 301, "NOR", 0, 1),
                   end("1940.12.01", 2)])
    assert [a.kind for a in back] == ["front_opened"] and "last 90 days" in back[0].text
