"""#547: the special-project patch that ``hooks:projects_raids`` writes was rejected by 1.20 in
rehearsals 8 and 9 (C:/dev/hoi4-rehearse/rehearsal9/scored/error.log):

- "Unexpected token: ai_chance" 144 times at load: the option weights of prefer_prototype_option.
  An option takes token, default, narrative and iteration_output only
  (prototype_rewards/documentation.md); no 1.20 file weights an option.
- "has_country_flag: Invalid Scope, supported: Country, provided: Special Project" in play
  (68 lines in rehearsal 9, 161 in 8): ``FROM = { has_country_flag = llmb_sp_<project> }`` in
  ai_will_do. FROM is the project there; every ai_will_do of the install names the country ROOT.

The patch now writes ``ROOT = { has_country_flag = ... }`` and no option weight, and
``scope_check.check_special_projects`` holds a project file to both rules.
"""

from __future__ import annotations

import inspect
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import hooks, live_routes, projects_raids, scope_check
from hoi4_harness.identifiers import Playset

INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
SP = INSTALL / "common" / "special_projects"

#: Two projects in the shape of 1.20's own (naval_projects.txt, rocket_projects.txt): an
#: ai_will_do with a ROOT modifier, one with none, and a unique reward that is a choice.
PROJECTS = """sp_test_sub = {
\tspecialization = specialization_naval
\tai_will_do = {
\t\tbase = 1
\t\tmodifier = {
\t\t\tfactor = 3
\t\t\tROOT = { tag = GER }
\t\t}
\t}
\tunique_prototype_rewards = {
\t\tsp_test_sub_hull = {
\t\t\toption = {
\t\t\t\ttoken = sp_test_sub_hull_long
\t\t\t\tdefault = yes
\t\t\t\titeration_output = { }
\t\t\t}
\t\t\toption = {
\t\t\t\ttoken = sp_test_sub_hull_deep
\t\t\t\titeration_output = { }
\t\t\t}
\t\t}
\t}
}
sp_test_plain = {
\tspecialization = specialization_land
}
"""
GENERIC = """sp_generic_choice = {
\toption = { token = sp_generic_choice_keep iteration_output = { } }
\toption = { token = sp_generic_choice_fire iteration_output = { } }
}
"""
#: What rehearsal 9's patched files held, as the game read them.
OLD_AI_WILL_DO = ("sp_x = {\n\tai_will_do = { base = 1 modifier = { add = 1000 FROM = { has_country_flag = "
                  "llmb_sp_sp_x } } }\n}\n")
OLD_OPTION = ("sp_x = {\n\tunique_prototype_rewards = {\n\t\tr = {\n\t\t\toption = {\n\t\t\t\ttoken = a\n"
              "\t\t\tai_chance = { base = 1 modifier = { add = 1000 FROM = { check_variable = "
              "{ llmb_po_r = 1 } } } }\n"
              "\t\t\t}\n\t\t\toption = { token = b }\n\t\t}\n\t}\n}\n")


@pytest.fixture
def bound(tmp_path):
    root = tmp_path / "game"
    for rel, text in {"common/special_projects/projects/test_projects.txt": PROJECTS,
                      "common/special_projects/prototype_rewards/generic_choice.txt": GENERIC}.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    index = SimpleNamespace(playset=Playset.from_paths(root), tags={"GER", "SOV"}, states={})
    projects_raids.bind_index(index)
    live_routes.refresh()
    yield index
    projects_raids.bind_index(None)
    live_routes.refresh()


def test_547_the_checker_reports_rehearsal_9s_two_forms():
    found = scope_check.check_special_projects(OLD_AI_WILL_DO)
    assert [(f.kind, f.name, f.scope) for f in found] == [("trigger", "has_country_flag", "SPECIAL_PROJECT")]
    found = scope_check.check_special_projects(OLD_OPTION)
    assert [(f.kind, f.name, f.scope) for f in found] == [("key", "ai_chance", "option")]
    # the forms the install uses pass
    ok = PROJECTS.replace("ROOT = { tag = GER }", "ROOT = { has_country_flag = llmb_sp_sp_test_sub }")
    assert scope_check.check_special_projects(ok) == []
    assert scope_check.check_special_projects(GENERIC) == []


def test_547_the_generated_files_use_the_keys_and_scopes_the_game_takes(bound):
    files = projects_raids.project_files(bound, "GER")
    # the generic choice reward's file is split since #554
    assert set(files) == {"common/special_projects/projects/test_projects.txt",
                          "common/special_projects/prototype_rewards/generic_choice.txt"}
    for patched in files.values():
        assert scope_check.check_special_projects(patched) == []
    text = files["common/special_projects/projects/test_projects.txt"]
    assert "ai_chance" not in text and "FROM = { has_country_flag" not in text
    assert text.count("ROOT = { has_country_flag = llmb_sp_sp_test_sub }") == 1
    assert ("ai_will_do = { base = 1 modifier = { add = 1000 ROOT = { has_country_flag = "
            "llmb_sp_sp_test_plain }") in text
    # the same files whichever order the plan has, and in the live channel's set
    plan = {"rules": [{"do": [{"name": "prefer_prototype_option",
                               "arguments": {"option": "sp_test_sub_hull_deep"}}]}]}
    assert projects_raids.special_project_files(bound, "GER", plan, []) == files
    live = projects_raids.live_mod_files(bound, "GER")
    assert {k: v for k, v in live.items() if k != projects_raids.PICK_FILE} == files


def test_547_the_generator_names_the_scope_and_the_option_order_says_what_it_does():
    assert projects_raids.PROJECT_SCOPE == "ROOT"
    source = inspect.getsource(projects_raids)
    assert "The scope is ROOT, the country (#547)" in source
    # #554 gave the order a route; it no longer says it steers nothing
    assert "NOT STEERED" not in hooks.ORDERS["prefer_prototype_option"].description
    assert projects_raids.PROJECT_ORDERS["prefer_prototype_option"].startswith("exact once")


@pytest.mark.skipif(not SP.exists(), reason="HOI4 1.20 install not present")
def test_547_against_the_install_docs_vanilla_and_the_patch_agree():
    assert scope_check.option_keys_from_docs(INSTALL) == scope_check.OPTION_KEYS
    files = (sorted((SP / "projects").glob("*_projects.txt"))
             + sorted((SP / "prototype_rewards").glob("*.txt")))
    assert len(files) >= 10
    roots = 0
    for path in files:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        assert scope_check.check_special_projects(text) == [], path.name   # vanilla passes
        assert "ai_chance" not in text
        roots += text.count("ROOT = {")
        if path.parent.name == "projects":
            patched = projects_raids.project_patch(text)
            assert scope_check.check_special_projects(patched) == [], path.name
            assert patched.count(f"ROOT = {{ has_country_flag = {projects_raids.PROJECT_FLAG}") \
                == patched.count("ai_will_do = {")
    assert roots >= 10            # vanilla's ai_will_do name the country ROOT
