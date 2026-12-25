"""#416, rehearsal 8: set_occupation_law harsh_quotas_occupation acked ok=1 with its click, and the
1942 saves show the effect ran: GER's occupation_status has default_law="harsh_quotas_occupation".
But every occupied state (66 of them: SOV, FRA, POL, ...) kept military_governor_occupation, the
law GER's AI had set on each state, and a state override wins over the default. So the order did
what it said and nothing a person would see changed.

Now the default is set with set_occupation_law_where_available, which clears every country and
state override below it (effects_documentation.md, 1.20), and the law's row is stored in the
occupier's ``llmb_occ``, which each law's patched ai_will_do reads, so the AI's later per-state
picks lean to the ordered law."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import baked, mod_docs, policy_effects
from hoi4_harness import politics_live as P
from hoi4_harness.identifiers import Playset

INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"
needs_game = pytest.mark.skipif(not INSTALL.exists(), reason="needs the HOI4 install (read only)")

LAW = {"id": "harsh_quotas_occupation", "visible": [], "available": []}


def test_416_the_default_clears_the_overrides_and_stores_the_row():
    plan = policy_effects.plan_occupation_law(LAW, "GER", row=11)
    assert plan.executable
    assert "set_occupation_law_where_available = harsh_quotas_occupation" in plan.line
    assert "set_variable = { llmb_occ = 11 }" in plan.line
    assert re.search(r"(?<!_)set_occupation_law = ", plan.line) is None
    # inside the guard, before the click marker: the ack still means it ran
    assert plan.line.index("where_available") < plan.line.index("LLMB|v5|click")


def test_416_an_override_for_a_country_or_a_state_is_still_that_override_only():
    one = policy_effects.plan_occupation_law(LAW, "GER", "POL", row=11)
    assert "POL = { set_occupation_law = harsh_quotas_occupation }" in one.line
    assert "where_available" not in one.line and "llmb_occ" not in one.line
    state = policy_effects.plan_occupation_law(LAW, "GER", state="64", row=11)
    assert "64 = { set_occupation_law = harsh_quotas_occupation }" in state.line
    assert "llmb_occ" not in state.line


LAWS_TEXT = """a_law = {
	icon = 1
	ai_will_do = {
		base = 100
	}
}
b_law = {
	icon = 2
}
c_law = {
	ai_will_do = { base = 0 modifier = { add = 5 always = yes } }
}
"""


def test_416_each_law_with_an_ai_weight_leans_to_its_own_row():
    laws = ("a_law", "b_law", "c_law")
    out = P.occupation_patch(LAWS_TEXT, laws)
    term = "modifier = {{ add = 100000 FROM = {{ check_variable = {{ llmb_occ = {} }} }} }}"
    assert term.format(1) in out.split("b_law")[0]
    assert term.format(3) in out.split("c_law")[1]
    # a law without ai_will_do is left alone (the game's default weight is not documented)
    assert "llmb_occ" not in out.split("b_law")[1].split("c_law")[0]
    assert out.count("llmb_occ") == 2


def test_416_the_vanilla_rows_are_the_live_tables_rows(tmp_path):
    root = tmp_path / "game" / "common" / "occupation_laws"
    root.mkdir(parents=True)
    (root / "laws.txt").write_text(LAWS_TEXT, encoding="utf-8")
    playset = Playset.from_paths(tmp_path / "game")
    ctx = SimpleNamespace(occupation_laws=lambda: {k: {} for k in ("c_law", "a_law", "b_law")})
    index = SimpleNamespace(playset=playset, mod_context=lambda: ctx)
    files = P.occupation_files(index)
    assert list(files) == ["common/occupation_laws/laws.txt"]
    text = files["common/occupation_laws/laws.txt"]
    assert text.startswith("# PATCHED by hoi4-harness (hooks:politics_live) tag=ALL\n")
    # rows are the sorted ids, as the plan's row (surface.plan_occupation_law) and the live table
    assert "llmb_occ = 3" in text.split("c_law")[1]


@pytest.fixture(scope="module")
def index():
    if not INSTALL.exists():
        pytest.skip("needs the HOI4 install (read only)")
    channel = baked.offline_channel(INSTALL, "GER")
    return channel


@needs_game
def test_416_the_installs_laws_are_patched_with_documented_script(index):
    files = P.occupation_files(index.index)
    assert set(files) == {"common/occupation_laws/occupation_laws.txt"}
    text = files["common/occupation_laws/occupation_laws.txt"]
    laws = sorted(index.index.mod_context().occupation_laws())
    row = laws.index("harsh_quotas_occupation") + 1
    harsh = text.split("\nharsh_quotas_occupation = {", 1)[1].split("\nbrutally_oppressive_occupation", 1)[0]
    assert f"FROM = {{ check_variable = {{ llmb_occ = {row} }} }}" in harsh
    checker = mod_docs.check(MOD, extra=list(files.items()))
    assert checker.missing == [], checker.missing[:5]
    docs = (INSTALL / "documentation" / "effects_documentation.md").read_text(encoding="utf-8")
    assert "\n## set_occupation_law_where_available\n" in docs


@needs_game
def test_416_the_compiled_default_carries_the_install_row(index):
    ctx = index.index.mod_context()
    plan = ctx.plan_occupation_law("harsh_quotas_occupation", "GER")
    row = sorted(ctx.occupation_laws()).index("harsh_quotas_occupation") + 1
    assert f"set_variable = {{ llmb_occ = {row} }}" in plan.line
    assert "set_occupation_law_where_available = harsh_quotas_occupation" in plan.line


@needs_game
def test_416_the_live_install_writes_the_patched_laws(index, tmp_path):
    written = baked._write_live_files(tmp_path, "GER", index.index, None)
    path = tmp_path / "common/occupation_laws/occupation_laws.txt"
    assert path in written
    assert "llmb_occ" in path.read_text(encoding="utf-8")


def test_416_a_plan_that_sets_a_law_gets_the_files_and_others_do_not(monkeypatch):
    monkeypatch.setattr(P, "occupation_files", lambda index: {"x": "y"})
    from hoi4_harness import hooks

    hooks.load()
    hook = next(f for f in hooks.MOD_FILES if f.__name__ == "occupation_law_files")
    plan = {"rules": [{"do": [{"name": "set_occupation_law", "arguments": {"law": "a"}}]}]}
    assert hook(object(), "GER", plan, []) == {"x": "y"}
    assert hook(object(), "GER", {"rules": []}, []) == {}


@needs_game
def test_416_the_shared_law_file_is_rewritten_by_a_later_live_install(index, tmp_path):
    from hoi4_harness import hooks

    path = tmp_path / "common/occupation_laws/occupation_laws.txt"
    path.parent.mkdir(parents=True)
    path.write_text(hooks.patched_header("politics_live", "ALL") + "stale = { }\n", encoding="utf-8")
    baked._write_live_files(tmp_path, "SOV", index.index, None)
    assert "stale = { }" not in path.read_text(encoding="utf-8")
    # another country's own patch is still left alone
    other = tmp_path / "common/military_industrial_organization/policies/_general_policies.txt"
    other.parent.mkdir(parents=True, exist_ok=True)
    other.write_text(hooks.patched_header("mio", "GER") + "kept\n", encoding="utf-8")
    baked._write_live_files(tmp_path, "SOV", index.index, None)
    assert other.read_text(encoding="utf-8").endswith("kept\n")
