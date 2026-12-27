"""Static checks on the mod's live front lines (ctl, own sweep, extended div and state lines), and
that logtail reads a log holding them as it did before.

HOI4 is not run here: every new token must carry a citation of the 1.20 install's documentation,
and where the install is on this machine the cited line must be that token's own entry."""

from __future__ import annotations

import dataclasses
import re
from pathlib import Path

import pytest

from hoi4_harness.adapters.logtail import LogTailAdapter

MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge" / "common"
ON_ACTIONS = MOD / "on_actions" / "llm_bridge_on_actions.txt"
TELEMETRY = MOD / "scripted_effects" / "llm_bridge_telemetry.txt"
DIVISIONS = MOD / "scripted_effects" / "llm_bridge_divisions.txt"
LIVE = MOD / "scripted_effects" / "llm_bridge_live.txt"
TOUCHED = (ON_ACTIONS, TELEMETRY, DIVISIONS, LIVE)
INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")


def text(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig")


def code(path: Path) -> str:
    """The script without comments and with string contents blanked."""
    out = []
    for line in text(path).splitlines():
        line = re.sub(r'"[^"]*"', '""', line)
        out.append(line.split("#", 1)[0])
    return "\n".join(out)


def block(source: str, name: str) -> str:
    """The braces-balanced body of ``name = { ... }`` (first occurrence)."""
    match = re.search(rf"(?m)^\s*{re.escape(name)}\s*=\s*\{{", source)
    assert match, name
    depth, i = 0, match.end() - 1
    for j in range(i, len(source)):
        depth += {"{": 1, "}": -1}.get(source[j], 0)
        if depth == 0:
            return source[i:j + 1]
    raise AssertionError(f"{name} is not closed")


def log_fields(source: str, kind: str) -> list[list[str]]:
    return [[chunk.split("=", 1)[0] for chunk in m.group(1).split("|")]
            for m in re.finditer(rf'log = "LLMB\|v5\|{kind}\|([^"]*)"', source)]


@pytest.mark.parametrize("path", TOUCHED, ids=lambda p: p.name)
def test_braces_balanced(path):
    body = code(path)
    depth = 0
    for char in body:
        depth += {"{": 1, "}": -1}.get(char, 0)
        assert depth >= 0, f"{path.name}: a closing brace with nothing open"
    assert depth == 0, f"{path.name}: {depth} brace(s) left open"


def test_control_changed_stays_one_log():
    body = block(code(ON_ACTIONS), "on_state_control_changed")
    assert "every_" not in body and "variable" not in body
    source = block(text(ON_ACTIONS), "on_state_control_changed")
    assert log_fields(source, "ctl") == [["state", "to", "from", "owner"]]
    assert '"LLMB|v5|ctl|state=[FROM.FROM.GetID]|to=[ROOT.GetTag]|from=[FROM.GetTag]' \
           '|owner=[FROM.FROM.Owner.GetTag]"' in source
    # the old kind 26/27 lines are unchanged
    assert source.count("kind=27|detail=[FROM.FROM.GetName]") == 1
    assert source.count("kind=26|detail=[FROM.FROM.GetName]") == 1


def test_sweep_flag_set_where_ownership_is_redrawn():
    source = code(ON_ACTIONS)
    for action in ("on_startup", "on_peaceconference_ended", "on_annex", "on_civil_war_end",
                   "on_release_as_free", "on_release_as_puppet"):
        assert "set_global_flag = llmb_owner_sweep" in block(source, action), action
        assert len(re.findall(rf"(?m)^\s*{action}\s*=", source)) == 1, f"{action} defined twice"
    startup = block(source, "on_startup")
    assert startup.index("set_global_flag") < startup.index("llm_bridge_emit_state"), \
        "the flag must be set before the startup state line runs the sweep"


def test_sweep_effect_and_its_lines():
    source = text(LIVE)
    flagged = block(code(LIVE), "llm_bridge_emit_owner_sweep")
    assert "has_global_flag = llmb_owner_sweep" in flagged
    assert "clr_global_flag = llmb_owner_sweep" in flagged
    assert "llm_bridge_emit_owner_sweep_now = yes" in flagged
    assert log_fields(source, "own") == [["state", "owner", "ctl"]]
    assert log_fields(source, "ownbegin") == [["n"]]
    assert log_fields(source, "ownend") == [["n"]]
    now = block(source, "llm_bridge_emit_owner_sweep_now")
    assert now.index("ownbegin") < now.index("every_state") < now.index("ownend")
    assert "tag=" not in now                     # the map is world-wide
    # called from the state line's effect, after the state line itself
    state = block(code(TELEMETRY), "llm_bridge_emit_state")
    assert state.count("llm_bridge_emit_owner_sweep = yes") == 1


def test_verify_live_notes_never_use_the_console():
    """Review of f2831ab: the only live check for the sweep ran `effect GER ...`, a console
    command, and the harness never uses the console."""
    for path in TOUCHED:
        rows = text(path).splitlines()
        for i, row in enumerate(rows):
            if "VERIFY LIVE" not in row:
                continue
            note = [row]
            for nxt in rows[i + 1:]:
                if not nxt.strip().startswith("#"):
                    break
                note.append(nxt)
            joined = " ".join(note)
            assert not re.search(r"`(eval_)?effect\s", joined), (path.name, i + 1, joined)
        assert "effect GER llm_bridge_emit_owner_sweep" not in text(path), path.name


def test_sweep_does_not_rest_on_on_startup_alone():
    """Review of f2831ab: no log shows on_startup firing on a load (0 boot lines in the real
    game.log), so the docs claim is gone and a save never swept is swept on the first tick."""
    assert "on every load" not in text(ON_ACTIONS)
    flagged = block(code(LIVE), "llm_bridge_emit_owner_sweep")
    assert re.search(r"OR = \{\s*has_global_flag = llmb_owner_sweep\s*"
                     r"NOT = \{ has_global_flag = llmb_owner_swept \}\s*\}", flagged), flagged
    assert flagged.index("set_global_flag = llmb_owner_swept") < flagged.index(
        "llm_bridge_emit_owner_sweep_now = yes")
    # the live check names the load case
    assert "dated after the load" in text(LIVE) and "dated after the load" in text(ON_ACTIONS)


def test_state_and_div_lines_carry_exactly_these_fields():
    state = log_fields(text(TELEMETRY), "state")
    assert state == [["date", "tag", "pp", "stab", "ws", "civ", "mil", "doc", "owned", "mp", "ai", "techs",
                      "built_civ", "built_mil", "built_dock", "built_infra",
                      "fuel_k", "max_fuel_k", "convoys", "cthreat", "mp_k", "cas_k", "cp", "avail_civ",
                      "cstates", "ostates", "rslots", "surr",
                      # the top bar's tooltips (#453, parity wave 4d)
                      "ppg", "wsb", "wsc", "wsv", "mpdep_k", "dep_k",
                      # the top bar's free manpower (#517)
                      "mpf_k", "mpf_over", "mpa_k", "mpm_k",
                      # the rest of the top bar and the alert strip (#831, perception P1)
                      "fuelr", "cpg", "civp", "avail_mil", "avail_doc", "tension", "gneed_k",
                      "rs_steel", "rs_aluminium", "rs_oil", "rs_rubber", "rs_tungsten", "rs_chromium",
                      "xpa", "xpn", "xpr",
                      # the top bar's nuclear bombs (#818)
                      "nukes"]]
    div = log_fields(text(DIVISIONS), "div")
    assert div == [["tag", "state", "ctl", "own", "own_weak", "foe", "foe_weak", "owner", "core", "cont",
                    "bfoe", "bsum", "bcap"]]
    # the war line is unchanged: no new numbers about other countries (fog)
    assert log_fields(text(TELEMETRY), "war") == [["tag", "enemy", "divs", "border", "surr"]]
    # still one every_state loop in the front effect
    assert code(DIVISIONS).count("every_state ") + code(DIVISIONS).count("every_state=") == 1


def test_new_state_variables_read_their_documented_names():
    body = block(code(TELEMETRY), "llm_bridge_emit_state")
    for var, source in {"llmb_fuel_k": "fuel_k", "llmb_max_fuel_k": "max_fuel_k",
                        "llmb_convoys": "num_equipment@convoy", "llmb_cthreat": "convoy_threat",
                        "llmb_mp_k": "manpower_k", "llmb_cas_k": "casualties_k", "llmb_cp": "command_power",
                        "llmb_avail_civ": "num_of_available_civilian_factories",
                        "llmb_cstates": "num_controlled_states",
                        "llmb_ostates": "num_occupied_states"}.items():
        assert f"set_variable = {{ {var} = {source} }}" in body, var
    assert "set_variable = { llmb_mp = manpower }" in body          # the old mp field stays


#: (token, file under documentation/ or the install, line, heading level) for every new token.
CITED = [
    ("has_global_flag", "documentation/triggers_documentation.md", 4027, "## "),
    ("clr_global_flag", "documentation/effects_documentation.md", 2802, "## "),
    ("set_global_flag", "documentation/effects_documentation.md", 7087, "## "),
    ("every_state", "documentation/effects_documentation.md", 4156, "## "),
    ("set_temp_variable", "documentation/effects_documentation.md", 7822, "## "),
    ("add_to_temp_variable", "documentation/effects_documentation.md", 2328, "## "),
    ("set_variable", "documentation/effects_documentation.md", 7890, "## "),
    ("log", "documentation/effects_documentation.md", 4803, "## "),
    ("if", "documentation/effects_documentation.md", 4678, "## "),
    ("is_core_of", "documentation/triggers_documentation.md", 5439, "## "),
    ("is_fully_controlled_by", "documentation/triggers_documentation.md", 5663, "## "),
    ("NOT", "documentation/triggers_documentation.md", 6648, "## "),
    ("OR", "documentation/triggers_documentation.md", 7043, "## "),
    ("fuel_k", "dynamic_variables_documentation.md", 392, "### "),
    ("max_fuel_k", "dynamic_variables_documentation.md", 490, "### "),
    ("num_equipment", "dynamic_variables_documentation.md", 564, "### "),
    ("convoy_threat", "dynamic_variables_documentation.md", 217, "### "),
    ("manpower_k", "dynamic_variables_documentation.md", 476, "### "),
    ("casualties_k", "dynamic_variables_documentation.md", 194, "### "),
    ("command_power", "dynamic_variables_documentation.md", 201, "### "),
    ("num_of_available_civilian_factories", "dynamic_variables_documentation.md", 599, "### "),
    ("num_controlled_states", "dynamic_variables_documentation.md", 548, "### "),
    ("num_occupied_states", "dynamic_variables_documentation.md", 595, "### "),
    ("GetTag", "loc_objects_documentation.md", 253, "**"),
    ("GetID", "loc_objects_documentation.md", 645, "**"),
    ("Owner", "loc_objects_documentation.md", 640, "**"),
    ("Controller", "loc_objects_documentation.md", 632, "**"),
    ("on_startup", "common/on_actions/_documentation.md", 8, "- `"),
    ("on_peaceconference_ended", "common/on_actions/_documentation.md", 28, "- `"),
    ("on_annex", "common/on_actions/_documentation.md", 41, "- `"),
    ("on_civil_war_end", "common/on_actions/_documentation.md", 43, "- `"),
    ("on_release_as_free", "common/on_actions/_documentation.md", 47, "- `"),
    ("on_release_as_puppet", "common/on_actions/_documentation.md", 48, "- `"),
    ("on_state_control_changed", "common/on_actions/_documentation.md", 69, "- `"),
]


@pytest.mark.parametrize("token,doc,line,_", CITED, ids=[c[0] for c in CITED])
def test_every_new_token_is_cited(token, doc, line, _):
    """A comment naming the token cites its documentation entry, on that line or the two after it."""
    name = doc.rsplit("/", 1)[-1]
    for path in TOUCHED:
        comments = [row.split("#", 1)[1] if "#" in row else "" for row in text(path).splitlines()]
        for i, comment in enumerate(comments):
            if re.search(rf"(?<![\w@]){re.escape(token)}(?!\w)", comment) and any(
                    f"{name}:{line}" in c for c in comments[i:i + 3]):
                return
    pytest.fail(f"{token}: no comment cites {name}:{line}")


@pytest.mark.skipif(not INSTALL.exists(), reason="HOI4 1.20 install not on this machine")
@pytest.mark.parametrize("token,doc,line,heading", CITED, ids=[c[0] for c in CITED])
def test_citation_points_at_the_token(token, doc, line, heading):
    path = INSTALL / doc if doc.startswith(("documentation/", "common/")) else INSTALL / "documentation" / doc
    entry = path.read_text(encoding="utf-8", errors="replace").splitlines()[line - 1].strip()
    want = {"## ": f"## {token}", "### ": f"### {token}", "**": f"**{token}**",
            "- `": f"- `{token}`"}[heading]
    assert entry == want or entry.startswith(want + " ") or entry.lower() == want.lower(), (token, entry)


@pytest.mark.skipif(not INSTALL.exists(), reason="HOI4 1.20 install not on this machine")
def test_scopes_match_where_the_effects_run():
    docs = INSTALL / "documentation"
    triggers = (docs / "triggers_documentation.md").read_text(encoding="utf-8").splitlines()
    for token, line in (("is_core_of", 5439), ("is_fully_controlled_by", 5663)):
        scope, targets = triggers[line + 1], triggers[line + 2]
        assert "Supported Scopes: STATE" in scope, token        # they run inside every_state
        assert "CONTROLLER" in targets and "ROOT" in targets, token
    country = (docs / "dynamic_variables_documentation.md").read_text(encoding="utf-8").splitlines()
    start = country.index("## Dynamic variables for scope country")
    end = next(i for i in range(start + 1, len(country)) if country[i].startswith("## "))
    names = {row[4:].strip() for row in country[start:end] if row.startswith("### ")}
    assert {"fuel_k", "max_fuel_k", "num_equipment", "convoy_threat", "manpower_k", "casualties_k",
            "command_power", "num_of_available_civilian_factories", "num_controlled_states",
            "num_occupied_states"} <= names
    vanilla = (INSTALL / "common/on_actions/00_on_actions.txt").read_text(encoding="utf-8-sig").splitlines()
    assert "ROOT is new controller #FROM is old controller #FROM.FROM is state ID" in vanilla[5204]


# --- logtail and the new lines -------------------------------------------------------------------

PREFIX = "[22:35:21][1941.05.13.24]: "
BASE = [
    "LLMB|v5|state|date= 24:00, 13 May, 1941|tag=GER|pp=959.695|stab=100|ws=100|civ=406|mil=369|doc=60"
    "|owned=691|mp=3301129|ai=0|techs=132|built_civ=41|built_mil=69|built_dock=0|built_infra=10|rslots=5|surr=0",
    "LLMB|v5|army|tag=GER|divisions=555|delegated=0",
    "LLMB|v5|war|tag=GER|enemy=D04|divs=13|border=0|surr=20.683",
]
NEW = [
    "LLMB|v5|ctl|state=242|to=GER|from=SOV|owner=SOV",
    "LLMB|v5|ctl|state=[FROM.FROM.GetID]|to=GER|from=SOV|owner=[FROM.FROM.Owner.GetTag]",
    "LLMB|v5|ownbegin|n=0",
    "LLMB|v5|own|state=64|owner=GER|ctl=GER",
    "LLMB|v5|own|state=242|owner=SOV|ctl=GER",
    "LLMB|v5|ownend|n=2",
]


def _state(lines: list[str], tmp_path: Path, name: str):
    log = tmp_path / name
    log.write_text("".join(PREFIX + line + "\n" for line in lines), encoding="utf-8")
    adapter = LogTailAdapter(log, country="GER")
    state = adapter.read_state()
    return adapter, dataclasses.asdict(state)


def test_logtail_ignores_the_map_lines(tmp_path):
    _, without = _state(BASE, tmp_path, "a.log")
    adapter, with_new = _state(BASE[:1] + NEW + BASE[1:] + NEW, tmp_path, "b.log")
    assert with_new == without
    assert adapter.state_lines == 1
    # with no country filter either
    log = tmp_path / "c.log"
    log.write_text("".join(PREFIX + line + "\n" for line in BASE + NEW), encoding="utf-8")
    LogTailAdapter(log).read_state()


def test_logtail_reads_the_extended_div_line(tmp_path):
    adapter, state = _state(BASE + [
        "LLMB|v5|div|tag=GER|state=242|ctl=GER|own=12|own_weak=1|foe=4|foe_weak=0|owner=SOV|core=0|cont=1",
        "LLMB|v5|divend|tag=GER|n=1"], tmp_path, "d.log")
    # #1150: a state of ours (even partly held by another) keeps its count: the enemy there
    # stands in or next to our provinces
    assert [(f["state"], f["own"], f["foe"], f["foe_basis"]) for f in state["state_forces"]] == [
        (242, 12, 4, "exact")]


def test_fronts_known_after_a_complete_divend_run(tmp_path):
    _, before = _state(BASE, tmp_path, "e.log")
    assert "fronts" in before["unknown_fields"]
    _, partial = _state(BASE + [
        "LLMB|v5|div|tag=GER|state=1|ctl=GER|own=1|own_weak=0|foe=0|foe_weak=0",
        "LLMB|v5|divend|tag=GER|n=2"], tmp_path, "f.log")
    assert "fronts" in partial["unknown_fields"]                 # half a run says nothing
    _, after = _state(BASE + ["LLMB|v5|divend|tag=GER|n=0"], tmp_path, "g.log")
    assert "fronts" not in after["unknown_fields"]               # n=0 is a real answer
