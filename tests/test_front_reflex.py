"""Track 8 reflex: the mod's on_action and hourly effect, read back and checked against the 1.20
documentation, and the frefl lines read from a log."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from hoi4_harness import front_reflex as FR
from hoi4_harness.modcontext.script import parse

MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"
INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")


def test_the_committed_files_are_what_the_generator_writes():
    assert FR.drift(MOD) == []
    for rel, text in FR.generated_files():
        assert text.count("{") == text.count("}"), rel
        assert parse(text), rel
        assert FR.HOURLY in text or "on_state_control_changed" in text


def test_the_hourly_effect_is_one_flag_check_unless_a_state_was_lost():
    tree = parse(FR.hourly_effect())
    (name, _, body), = [n for n in tree if n[0]]
    assert name == "llm_bridge_front_hourly"
    (if_key, _, if_body), = body
    assert if_key == "if"
    assert if_body[0] == ("limit", "=", [("has_country_flag", "=", "llmb_front_pending")])
    text = FR.hourly_effect()
    assert text.count("every_state =") == 1 and "every_state_division" not in text
    assert 'log = "LLMB|v5|frefl|tag=[ROOT.GetTag]|rule=lost|state=[THIS.GetID]"' in text


def test_the_on_action_marks_only_a_harness_countrys_loss_to_an_enemy():
    text = FR.on_actions()
    assert "FROM = { llm_bridge_is_harness = yes has_war_with = ROOT }" in text
    assert "FROM.FROM = { set_state_flag = { flag = llmb_front_lost value = 1 days = 3 } }" in text
    assert "FROM = { set_country_flag = llmb_front_pending }" in text
    assert "every_" not in text                       # fires for every flip in the world: no loops


#: (token, file, line, heading) for every trigger/effect the reflex uses.
CITED = [
    ("on_state_control_changed", "common/on_actions/_documentation.md", 69, "- `"),
    ("has_war_with", "documentation/triggers_documentation.md", 5100, "## "),
    ("set_state_flag", "documentation/effects_documentation.md", 7718, "## "),
    ("set_country_flag", "documentation/effects_documentation.md", 6732, "## "),
    ("clr_state_flag", "documentation/effects_documentation.md", 2833, "## "),
    ("clr_country_flag", "documentation/effects_documentation.md", 2793, "## "),
    ("has_country_flag", "documentation/triggers_documentation.md", 3660, "## "),
    ("has_state_flag", "documentation/triggers_documentation.md", 4863, "## "),
    ("every_state", "documentation/effects_documentation.md", 4156, "## "),
    ("any_neighbor_state", "documentation/triggers_documentation.md", 1502, "## "),
    ("is_controlled_by", "documentation/triggers_documentation.md", 5430, "## "),
    ("every_neighbor_state", "documentation/effects_documentation.md", 3998, "## "),
    ("any_state_division", "documentation/triggers_documentation.md", 1689, "## "),
    ("NOT", "documentation/triggers_documentation.md", 6648, "## "),
    ("log", "documentation/effects_documentation.md", 4803, "## "),
    ("if", "documentation/effects_documentation.md", 4678, "## "),
]


@pytest.mark.parametrize("token,doc,line,_", CITED, ids=[c[0] for c in CITED])
def test_every_token_is_cited_in_a_comment(token, doc, line, _):
    text = "\n".join(t for _, t in FR.generated_files())
    name = doc.rsplit("/", 1)[-1]
    assert re.search(rf"#.*(?<![\w@]){re.escape(token)}(?!\w).*{re.escape(name)}:{line}", text), token


@pytest.mark.skipif(not INSTALL.exists(), reason="HOI4 1.20 install not on this machine")
@pytest.mark.parametrize("token,doc,line,heading", CITED, ids=[c[0] for c in CITED])
def test_each_citation_points_at_its_token(token, doc, line, heading):
    entry = (INSTALL / doc).read_text(encoding="utf-8", errors="replace").splitlines()[line - 1].strip()
    want = {"## ": f"## {token}", "- `": f"- `{token}`"}[heading]
    assert entry.lower() == want.lower() or entry.startswith(want + " "), (token, entry)


@pytest.mark.skipif(not INSTALL.exists(), reason="HOI4 1.20 install not on this machine")
def test_scopes_fit_where_the_reflex_uses_them():
    trig = (INSTALL / "documentation/triggers_documentation.md").read_text(encoding="utf-8").splitlines()
    eff = (INSTALL / "documentation/effects_documentation.md").read_text(encoding="utf-8").splitlines()
    for line in (1502, 5430, 1689, 4863):                   # state-scope triggers
        assert "Supported Scopes: STATE" in trig[line + 1], line
    assert "ROOT" in trig[5430 + 2]                          # is_controlled_by = ROOT
    for line in (7718, 2833, 3998):                          # state-scope effects
        assert "Supported Scopes: STATE" in eff[line + 1], line
    vanilla = (INSTALL / "common/on_actions/00_on_actions.txt").read_text(encoding="utf-8",
                                                                         errors="replace").splitlines()
    assert "#FROM.FROM is state ID" in vanilla[5205 - 1]
    chi = (INSTALL / "common/decisions/CHI_decisions.txt").read_text(encoding="utf-8",
                                                                     errors="replace").splitlines()
    assert re.search(r"set_state_flag = \{ flag = \w+ value = 1\s+days = 31 \}", chi[129 - 1])


def test_frefl_lines_are_read_with_their_game_hour():
    lines = ["[12:00:00][1941.06.22.5]: LLMB|v5|ctl|state=5|to=GER|from=SOV|owner=SOV",
             "[12:00:01][1941.06.22.6]: LLMB|v5|frefl|tag=SOV|rule=lost|state=5",
             "[12:00:01][1941.06.22.6]: LLMB|v5|frefl|tag=SOV|rule=retake|state=5",
             "[12:00:01][1941.06.22.6]: LLMB|v5|frefl|tag=GER|rule=lost|state=[THIS.GetID]"]
    got = FR.reflex_lines(lines, "SOV")
    assert [(g["rule"], g["state"]) for g in got] == [("lost", 5), ("retake", 5)]
    assert FR.game_hours(got[0]["stamp"]) - FR.game_hours(FR.stamp_of(lines[0])) == 1
    assert FR.reflex_lines(lines, "GER") == []           # an unexpanded token is not a state


# --- the on_action walked through, country by country ---------------------------------------------


def _run_on_action(root: dict, frm: dict, state_flags: set[str]) -> tuple[set[str], set[str]]:
    """Execute the generated on_state_control_changed effect for one flip: ROOT the new controller,
    FROM the old one, FROM.FROM the state. A country is {"tag", "harness", "war": set of tags}.
    Returns the state's flags and FROM's country flags afterwards. Only the tokens the reflex uses
    are understood; anything else fails the test."""
    scopes = {"ROOT": root, "FROM": frm}
    country_flags: set[str] = set()
    flags = set(state_flags)

    def holds(scope, limit):
        for key, _, value in limit:
            if key in scopes:
                if not holds(scopes[key], value):
                    return False
            elif key == "llm_bridge_is_harness":
                if scope["harness"] != (value == "yes"):
                    return False
            elif key == "has_war_with":
                if scopes[value]["tag"] not in scope["war"]:
                    return False
            else:
                raise AssertionError(f"trigger not modelled: {key}")
        return True

    def state_holds(limit):
        for key, _, value in limit:
            if key == "NOT":
                if state_holds(value):
                    return False
            elif key == "has_state_flag":
                if value not in flags:
                    return False
            else:
                raise AssertionError(f"state trigger not modelled: {key}")
        return True

    def run(target, body):
        for key, _, value in body:
            if target == "state" and key == "if":
                if state_holds(next(v for k, _, v in value if k == "limit")):
                    run("state", [n for n in value if n[0] != "limit"])
            elif target == "state" and key == "set_state_flag":
                flags.add(dict((k, v) for k, _, v in value)["flag"] if isinstance(value, list) else value)
            elif target == "state" and key == "clr_state_flag":
                flags.discard(value)
            elif target == "FROM" and key == "set_country_flag":
                country_flags.add(value)
            else:
                raise AssertionError(f"effect not modelled: {target} {key}")

    tree = parse(FR.on_actions())
    ((_, _, on_actions),) = [n for n in tree if n[0] == "on_actions"]
    ((_, _, event),) = on_actions
    ((_, _, effect),) = event
    for key, _, body in effect:
        assert key == "if"
        limit = next(v for k, _, v in body if k == "limit")
        if not holds(root, limit):
            continue
        for k, _, v in body:
            if k == "FROM.FROM":
                run("state", v)
            elif k == "FROM":
                run("FROM", v)
            elif k != "limit":
                raise AssertionError(f"scope not modelled: {k}")
    return flags, country_flags


def test_a_loss_between_two_llm_countries_still_marks_the_state():
    # SOV (harness) loses a state to GER (harness): the reflex must still see it.
    sov = {"tag": "SOV", "harness": True, "war": {"GER"}}
    ger = {"tag": "GER", "harness": True, "war": {"SOV"}}
    flags, pending = _run_on_action(ger, sov, set())
    assert FR.LOST_FLAG in flags and FR.PENDING_FLAG in pending


def test_a_retake_ends_the_old_reflex_and_marks_the_new_loser():
    sov = {"tag": "SOV", "harness": True, "war": {"GER"}}
    ger = {"tag": "GER", "harness": True, "war": {"SOV"}}
    ai_ger = {**ger, "harness": False}
    # SOV takes back a state it lost to an AI GER: lost and retake are cleared, nothing new set.
    flags, pending = _run_on_action(sov, ai_ger, {FR.LOST_FLAG, FR.RETAKE_FLAG})
    assert flags == set() and pending == set()
    # SOV takes it back from an LLM GER: SOV's retake is over, GER's loss is marked fresh.
    flags, pending = _run_on_action(sov, ger, {FR.RETAKE_FLAG})
    assert flags == {FR.LOST_FLAG} and pending == {FR.PENDING_FLAG}
    # An AI country losing to an AI country, or to an ally's transfer: nothing.
    ai_sov = {**sov, "harness": False}
    assert _run_on_action(ai_ger, ai_sov, set()) == (set(), set())
    assert _run_on_action({**sov, "war": set()}, {**sov, "tag": "UKR", "war": set()}, set()) == (set(), set())
