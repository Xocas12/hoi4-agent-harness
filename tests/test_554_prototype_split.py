"""#554: prefer_prototype_option has a route. 1.20 gives a prototype option no weight (#547) and the
game's AI takes an AI country's option the moment the reward rolls, so the patch splits each choice
reward R into one copy per option (``R__llmb<k>``) and gates the family by weight on the country's
pick: with no pick only R can roll, with pick k only copy k (one option, nothing for the AI to
choose), and a fire-once family stops once any of it fired.

The tests read the weights the way the game does for the forms the patch writes (a modifier with
``factor = 0`` whose triggers hold zeroes the weight) and check which member of the family can roll
for each pick. Each has a negative control: the same reading of the unpatched file, or of a patch
with its gate broken, gives a different answer.
"""

from __future__ import annotations

import inspect
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import decisions, hooks, projects_raids, scope_check
from hoi4_harness.event_steer import _Doc
from hoi4_harness.identifiers import Playset
from hoi4_harness.spirits import _children

INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
SP = INSTALL / "common" / "special_projects"

PROJECTS = """sp_test_ship = {
\tspecialization = specialization_naval
\tgeneric_prototype_rewards = {
\t\tsp_generic_plain
\t\tsp_generic_choice
\t}
\tunique_prototype_rewards = {
\t\tsp_test_ship_hull = {
\t\t\tfire_only_once = yes
\t\t\tthreshold = { min = 10 max = 50 }
\t\t\tweight = {
\t\t\t\tbase = 100
\t\t\t}
\t\t\toption = {
\t\t\t\ttoken = sp_test_ship_hull_a
\t\t\t\titeration_output = {
\t\t\t\t\tcountry_effects = { add_political_power = 1 }
\t\t\t\t}
\t\t\t}
\t\t\toption = {
\t\t\t\ttoken = sp_test_ship_hull_b
\t\t\t\tdefault = yes
\t\t\t\titeration_output = { }
\t\t\t}
\t\t\toption = {
\t\t\t\ttoken = sp_test_ship_hull_c
\t\t\t}
\t\t}
\t\tsp_test_ship_forced = {
\t\t\tforce_reward_if_available = yes
\t\t\toption = { token = sp_test_ship_forced_a }
\t\t\toption = { token = sp_test_ship_forced_b }
\t\t}
\t\tsp_test_ship_single = {
\t\t\toption = { token = sp_test_ship_single_only }
\t\t}
\t}
}
"""
GENERIC = """sp_generic_choice = {
\tfire_only_once = no
\tweight = { base = 1 modifier = { factor = 0.25 FROM = { NOT = { has_government = fascism } } } }
\toption = { token = sp_generic_choice_keep iteration_output = { } }
\toption = { token = sp_generic_choice_fire iteration_output = { } }
}
prototype_reward = {
\ttoken = sp_generic_second_form
\toption = { token = sp_generic_second_form_x }
\toption = { token = sp_generic_second_form_y }
}
"""
PLAIN = "sp_generic_plain = {\n\toption = { token = sp_generic_plain_only }\n}\n"
HULL = "sp_test_ship_hull"


@pytest.fixture
def bound(tmp_path):
    root = tmp_path / "game"
    for rel, text in {"common/special_projects/projects/test_projects.txt": PROJECTS,
                      "common/special_projects/prototype_rewards/generic_choice.txt": GENERIC,
                      "common/special_projects/prototype_rewards/generic_plain.txt": PLAIN}.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    index = SimpleNamespace(playset=Playset.from_paths(root), tags={"GER"}, states={})
    projects_raids.bind_index(index)
    yield index
    projects_raids.bind_index(None)


# --- the game's reading of the weights the patch writes ----------------------------------------------


def _holds(trigger: str, variables: dict[str, int], flags: set[str], strict: bool = True) -> bool:
    """The triggers of one modifier, for the forms the patch and the fixtures use."""
    trigger = " ".join(trigger.split())
    m = re.fullmatch(r"FROM = \{ check_variable = \{ (\w+) > 0 \} \}", trigger)
    if m:
        return variables.get(m.group(1), 0) > 0
    m = re.fullmatch(r"NOT = \{ FROM = \{ check_variable = \{ (\w+) = (\d+) \} \} \}", trigger)
    if m:
        return variables.get(m.group(1), 0) != int(m.group(2))
    m = re.fullmatch(r"FROM = \{ check_variable = \{ (\w+) = (\d+) \} \}", trigger)
    if m:
        return variables.get(m.group(1), 0) == int(m.group(2))
    m = re.fullmatch(r"has_project_flag = (\w+)", trigger)
    if m:
        return m.group(1) in flags
    if "has_government" in trigger:
        return False                       # a fascist country: the 0.25 does not apply
    if strict:
        raise AssertionError(f"unread trigger {trigger!r}")
    return False                           # the install's own conditions: taken as not holding


def _rewards(text: str) -> dict[str, tuple[float, list[str], str]]:
    """``{reward token: (weight, [option tokens], text)}`` of every reward block in a file: the
    project's unique rewards, or the generic file's top-level ones."""
    doc = _Doc(text, strict=True)
    blocks = []
    for ident, a, b in _children(doc, -1, len(text)):
        uniques = doc.blocks(a + 1, b, "unique_prototype_rewards")
        if uniques:
            for ua, ub in uniques:
                blocks += list(_children(doc, ua, ub))
        else:
            blocks.append((ident, a, b))
    out = {}
    for ident, a, b in blocks:
        token = doc.value(a + 1, b, "token") if ident == "prototype_reward" else ident
        options = [doc.value(oa + 1, ob, "token") for oa, ob in doc.blocks(a + 1, b, "option")]
        out[token] = (a, b, options)
    return {k: (a, opts, text[a:b + 1]) for k, (a, b, opts) in out.items()}


def _weight(body: str, variables: dict[str, int], flags: set[str], strict: bool = True) -> float:
    doc = _Doc(body, strict=True)
    weight = doc.blocks(1, len(body) - 1, "weight")
    if not weight:
        return 1.0
    wa, wb = weight[0]
    value = float(doc.value(wa + 1, wb, "base") or 1)
    for ma, mb in doc.blocks(wa + 1, wb, "modifier"):
        inner = body[ma + 1:mb]
        factor = doc.value(ma + 1, mb, "factor")
        add = doc.value(ma + 1, mb, "add")
        trigger = re.sub(r"\b(factor|add)\s*=\s*[\d.]+", "", inner)
        if _holds(trigger, variables, flags, strict):
            value = value * float(factor) if factor is not None else value + float(add)
    return value


def can_roll(text: str, reward: str, variables=None, flags=(), strict=True) -> dict[str, list[str]]:
    """``{member: [its options]}`` of ``reward``'s family whose weight is above 0."""
    variables, flags = variables or {}, set(flags)
    out = {}
    for token, (_a, options, body) in _rewards(text).items():
        if projects_raids.base_reward(token) == reward and _weight(body, variables, flags, strict) > 0:
            out[token] = options
    return out


def _fired_flag_set_by(text: str, reward: str) -> set[str]:
    """The family members every one of whose options sets the family's fired flag."""
    out = set()
    flag = f"FROM = {{ set_project_flag = {projects_raids.FIRED_FLAG}{reward} }}"
    for token, (_a, options, body) in _rewards(text).items():
        if projects_raids.base_reward(token) == reward and body.count(flag) == len(options):
            out.add(token)
    return out


# --- the split -------------------------------------------------------------------------------------


def test_554_the_pick_decides_which_member_of_the_family_can_roll():
    patched = projects_raids.project_patch(PROJECTS)
    var = projects_raids.option_variable(HULL)
    # no pick: the game's own reward, its three options for the AI to choose from
    assert can_roll(patched, HULL) == {HULL: ["sp_test_ship_hull_a", "sp_test_ship_hull_b",
                                             "sp_test_ship_hull_c"]}
    # pick k: copy k alone, carrying option k only
    for k, option in enumerate(["sp_test_ship_hull_a", "sp_test_ship_hull_b", "sp_test_ship_hull_c"], 1):
        assert can_roll(patched, HULL, {var: k}) == {f"{HULL}__llmb{k}": [option]}
    # negative control: unpatched, the pick changes nothing and the AI still chooses
    assert can_roll(PROJECTS, HULL, {var: 2}) == {HULL: ["sp_test_ship_hull_a", "sp_test_ship_hull_b",
                                                        "sp_test_ship_hull_c"]}


def test_554_a_copy_keeps_the_rewards_roll_and_only_its_option():
    patched = projects_raids.project_patch(PROJECTS)
    rewards = _rewards(patched)
    _a, _o, two = rewards[f"{HULL}__llmb2"]
    assert "threshold = { min = 10 max = 50 }" in two and "fire_only_once = yes" in two
    assert "base = 100" in two                                     # R's weight, not a new one
    assert f"narrative = {{ name = {HULL} desc = {HULL}_desc }}" in two
    assert "default = yes" in two and "sp_test_ship_hull_a" not in two
    _a, _o, one = rewards[f"{HULL}__llmb1"]
    assert "add_political_power = 1" in one                        # the option's output is kept
    # the game reads the patched file whole, and the copies use the scopes it takes
    _Doc(patched, strict=True)
    assert scope_check.check_special_projects(patched) == []


def test_554_a_fire_once_family_stops_after_any_of_it_fired():
    patched = projects_raids.project_patch(PROJECTS)
    var = projects_raids.option_variable(HULL)
    fired = {projects_raids.FIRED_FLAG + HULL}
    family = {HULL, *(f"{HULL}__llmb{k}" for k in (1, 2, 3))}
    assert _fired_flag_set_by(patched, HULL) == family             # each option sets the flag
    for pick in (0, 1, 3):
        assert can_roll(patched, HULL, {var: pick}, fired) == {}
    # negative control: a patch without the guard lets copy 2 roll after R fired
    unguarded = patched.replace(f"modifier = {{ factor = 0 has_project_flag = "
                                f"{projects_raids.FIRED_FLAG}{HULL} }}", "")
    assert can_roll(unguarded, HULL, {var: 2}, fired) == {f"{HULL}__llmb2": ["sp_test_ship_hull_b"]}


def test_554_a_broken_gate_is_caught():
    # negative control for the reading itself: a copy gated without its NOT rolls for every pick
    # but its own, which the first test would report
    patched = projects_raids.project_patch(PROJECTS)
    broken = patched.replace("NOT = { FROM = { check_variable", "AND = { FROM = { check_variable")
    with pytest.raises(AssertionError):
        assert can_roll(broken, HULL, {projects_raids.option_variable(HULL): 2}) == {
            f"{HULL}__llmb2": ["sp_test_ship_hull_b"]}


def test_554_forced_single_and_unreadable_rewards_are_not_split():
    patched = projects_raids.project_patch(PROJECTS)
    assert "sp_test_ship_forced__llmb" not in patched and "sp_test_ship_single__llmb" not in patched
    doc = _Doc(PROJECTS, strict=True)
    (_ident, a, b), = _children(doc, -1, len(PROJECTS))
    assert set(projects_raids._choices(doc, a, b)) == {HULL}
    long_token = "x" * 81
    text = PROJECTS.replace("sp_test_ship_hull_c", long_token)
    assert f"{HULL}__llmb" not in projects_raids.project_patch(text)


def test_554_generic_rewards_are_split_in_both_forms_and_listed_in_the_projects(bound):
    files = projects_raids.project_files(bound, "GER")
    rewards = files["common/special_projects/prototype_rewards/generic_choice.txt"]
    assert "common/special_projects/prototype_rewards/generic_plain.txt" not in files
    var = projects_raids.option_variable("sp_generic_choice")
    assert can_roll(rewards, "sp_generic_choice", {var: 2}) == {
        "sp_generic_choice__llmb2": ["sp_generic_choice_fire"]}
    assert can_roll(rewards, "sp_generic_choice") == {
        "sp_generic_choice": ["sp_generic_choice_keep", "sp_generic_choice_fire"]}
    second = projects_raids.option_variable("sp_generic_second_form")
    assert can_roll(rewards, "sp_generic_second_form", {second: 1}) == {
        "sp_generic_second_form__llmb1": ["sp_generic_second_form_x"]}
    assert "prototype_reward = {" in rewards and "token = sp_generic_second_form__llmb1" in rewards
    assert projects_raids.FIRED_FLAG not in rewards                # not fire-once: no guard
    assert scope_check.check_special_projects(rewards) == []
    project = files["common/special_projects/projects/test_projects.txt"]
    listed = re.search(r"generic_prototype_rewards = \{([^}]*)\}", project).group(1).split()
    assert listed == ["sp_generic_plain", "sp_generic_choice", "sp_generic_choice__llmb1",
                      "sp_generic_choice__llmb2"]


def test_554_the_order_sets_the_position_the_copy_is_gated_on(bound):
    files = projects_raids.project_files(bound, "GER")
    members = {}
    for text in files.values():
        members.update({token: options for token, (_a, options, _b) in _rewards(text).items()})
    seen = 0
    for option, (reward, _project) in projects_raids.option_choices(bound).items():
        line = projects_raids.prefer_prototype_option({"option": option}, "GER", bound)
        k = int(re.fullmatch(rf"set_variable = \{{ {projects_raids.option_variable(reward)} = (\d+) \}}",
                             line[0]).group(1))
        assert members[f"{reward}__llmb{k}"] == [option]
        seen += 1
    assert seen == 7                                     # 3 hull + 2 generic + 2 second form
    # and the live pick file gives the same positions
    pick = projects_raids.pick_text(*projects_raids._live_lists(bound))
    assert f"set_variable = {{ {projects_raids.option_variable(HULL)} = 3 }}" in pick
    with pytest.raises(hooks.OrderError, match="no prototype reward choice"):
        projects_raids.prefer_prototype_option({"option": "sp_test_ship_forced_a"}, "GER", bound)


def test_554_the_view_reads_a_copy_as_its_reward():
    project = {"start": "yes", "completed": "no",
               "progress": {"prototype_state": {"project_progress": "40", "phase_progress": "10"}},
               "history": [{"option": "sp_test_ship_hull_b", "prototype_reward": f"{HULL}__llmb2"}]}
    out = projects_raids._progress(project)
    assert out["rewards_rolled"] == [HULL] and out["last_option_taken"] == "sp_test_ship_hull_b"
    assert projects_raids.base_reward(f"{HULL}__llmb12") == HULL
    assert projects_raids.base_reward(HULL) == HULL


def test_554_the_desk_and_the_tool_say_what_happens():
    source = inspect.getsource(decisions.Desk._ask_prototypes)
    assert "recorded, not enforced" not in source
    assert "as if you clicked it" in source and "already rolled is not changed" in source
    description = hooks.ORDERS["prefer_prototype_option"].description
    assert "NOT STEERED" not in description and "as if you clicked it" in description
    assert "complete_prototype_reward_option grants" in projects_raids.REFUSED["choose_prototype_reward"]
    generator = inspect.getsource(projects_raids)
    assert "the split (#554)" in generator and "prototype_reward_option" in generator


@pytest.mark.skipif(not SP.exists(), reason="HOI4 1.20 install not present")
def test_554_against_the_install_every_choice_is_split_and_reads_clean():
    generic: dict[str, list[str]] = {}
    for path in sorted((SP / "prototype_rewards").glob("*.txt")):
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        patched, copies = projects_raids.reward_patch(text)
        generic.update(copies)
        _Doc(patched, strict=True)
        assert scope_check.check_special_projects(patched) == [], path.name
    assert set(generic) == {"sp_nuclear_major_political_interference_generic_reward"}
    split = 0
    for path in sorted((SP / "projects").glob("*_projects.txt")):
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        patched = projects_raids.project_patch(text, generic)
        _Doc(patched, strict=True)
        assert scope_check.check_special_projects(patched) == [], path.name
        doc = _Doc(text, strict=False)
        for _ident, a, b in _children(doc, -1, len(text)):
            for reward, options in projects_raids._choices(doc, a, b).items():
                # a reward whose own weight is 0 here (base 0, raised by a project flag) stays 0
                own = bool(can_roll(text, reward, strict=False))
                for k, option in enumerate(options, 1):
                    assert can_roll(patched, reward, {projects_raids.option_variable(reward): k},
                                    strict=False) == ({f"{reward}__llmb{k}": [option]} if own else {}), reward
                    split += 1
    assert split >= 100
