"""#419 (parity audit wave 1d): raid_priority, prefer_special_project and prefer_prototype_option
reach a running game through the mailbox, over tables built from the playset, and the special
projects screen shows the scientists, the iteration and the open prototype choices."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import hooks, live_routes, mb_ops, mod_docs, projects_raids
from hoi4_harness.identifiers import IdentifierIndex, Playset
from hoi4_harness.modgen import DEFAULT_TAGS

REPO = Path(__file__).resolve().parents[1]
MOD = REPO / "mod" / "llm_bridge"
INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
KINDS = ("raid_priority", "prefer_special_project", "prefer_prototype_option")

PROJECTS = """sp_test_tank = {
\tspecialization = specialization_land
\tai_will_do = {
\t\tbase = 1
\t}
\tunique_prototype_rewards = {
\t\tsp_test_tank_choice = {
\t\t\tfire_only_once = yes
\t\t\toption = {
\t\t\t\ttoken = sp_test_tank_choice_fast
\t\t\t\tai_chance = { base = 5 }
\t\t\t}
\t\t\toption = {
\t\t\t\ttoken = sp_test_tank_choice_heavy
\t\t\t}
\t\t}
\t\tsp_test_tank_single = {
\t\t\toption = {
\t\t\t\ttoken = sp_test_tank_single_only
\t\t\t}
\t\t}
\t}
}
sp_test_rocket = {
\tspecialization = specialization_rocket
}
sp_test_done = {
\tspecialization = specialization_land
}
"""
GENERIC = """sp_generic_choice = {
\toption = { token = sp_generic_choice_keep }
\toption = { token = sp_generic_choice_fire }
}
sp_generic_single = {
\toption = { token = sp_generic_single_only }
}
"""
SINGLE_ONLY = """sp_generic_plain = {
\toption = { token = sp_generic_plain_only }
}
"""
LOC = """l_english:
 sp_test_tank:0 "Test Tank"
 sp_test_tank_choice:0 "Gearbox"
 sp_test_tank_choice_fast:0 "Fast gearbox"
 land_facility:0 "Land Facility"
"""
SAVE = """date="1940.1.1.1"
character_manager={
\tcharacter={
\t\tid={ id=10 type=73 }
\t\ttoken="GER_busy_scientist"
\t\tscientist={
\t\t\ttraits={ scientist_trait_fast_learner }
\t\t\tskills={ specialization_land={ level=3 } }
\t\t}
\t}
\tcharacter={
\t\tid={ id=11 type=73 }
\t\ttoken="GER_free_scientist"
\t\tscientist={
\t\t\tskills={ specialization_rocket={ level=1 } }
\t\t}
\t}
}
countries={
\tGER={
\t\tprogram_status={
\t\t\tproject_pool={
\t\t\t\tproject={
\t\t\t\t\tsp_test_tank={
\t\t\t\t\t\tprogress={
\t\t\t\t\t\t\tcurrent_state=0
\t\t\t\t\t\t\tprototype_state={
\t\t\t\t\t\t\t\tproject_progress=40
\t\t\t\t\t\t\t\titerations=2
\t\t\t\t\t\t\t\tphase_progress=36.7318
\t\t\t\t\t\t\t}
\t\t\t\t\t\t}
\t\t\t\t\t\tfire_only_once={
\t\t\t\t\t\t\tsp_test_tank_single
\t\t\t\t\t\t}
\t\t\t\t\t\thistory={
\t\t\t\t\t\t\t{
\t\t\t\t\t\t\t\toption=sp_test_tank_single_only
\t\t\t\t\t\t\t\tprototype_reward=sp_test_tank_single
\t\t\t\t\t\t\t}
\t\t\t\t\t\t}
\t\t\t\t\t\tstart=yes
\t\t\t\t\t\tcompleted=no
\t\t\t\t\t}
\t\t\t\t\tsp_test_done={
\t\t\t\t\t\tprogress={
\t\t\t\t\t\t\tcurrent_state=1
\t\t\t\t\t\t\tprototype_state={
\t\t\t\t\t\t\t\tproject_progress=100
\t\t\t\t\t\t\t\titerations=5
\t\t\t\t\t\t\t\tphase_progress=45.1
\t\t\t\t\t\t\t}
\t\t\t\t\t\t}
\t\t\t\t\t\thistory={
\t\t\t\t\t\t\t{
\t\t\t\t\t\t\t\toption=undefined
\t\t\t\t\t\t\t\tprototype_reward=undefined
\t\t\t\t\t\t\t}
\t\t\t\t\t\t}
\t\t\t\t\t\tstart=yes
\t\t\t\t\t\tcompleted=yes
\t\t\t\t\t}
\t\t\t\t}
\t\t\t}
\t\t\tprogram={
\t\t\t\tprovince=3499
\t\t\t\tproject=sp_test_tank
\t\t\t\tscientist={
\t\t\t\t\tscientist={ id=10 type=73 }
\t\t\t\t}
\t\t\t\tbuilding="land_facility"
\t\t\t\tunread_prototype_rewards=0
\t\t\t}
\t\t}
\t\tcharacters={
\t\t\tcharacter_status={
\t\t\t\tcharacter={ id=10 type=73 }
\t\t\t\tscientist=yes
\t\t\t}
\t\t\tcharacter_status={
\t\t\t\tcharacter={ id=11 type=73 }
\t\t\t\tscientist=yes
\t\t\t}
\t\t}
\t}
}
"""


@pytest.fixture
def playset(tmp_path):
    root = tmp_path / "game"
    files = {"common/special_projects/projects/test_projects.txt": PROJECTS,
             "common/special_projects/prototype_rewards/generic_choice.txt": GENERIC,
             "common/special_projects/prototype_rewards/generic_plain.txt": SINGLE_ONLY,
             "localisation/english/test_l_english.yml": LOC}
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8-sig" if rel.endswith(".yml") else "utf-8")
    return root


@pytest.fixture
def bound(playset):
    index = SimpleNamespace(playset=Playset.from_paths(playset), tags={"GER", "SOV", "ENG"}, states={})
    projects_raids.bind_index(index)
    live_routes.refresh()
    yield index
    projects_raids.bind_index(None)
    live_routes.refresh()


def _ops() -> dict[str, mb_ops.LiveOp]:
    return {op.name.split(".", 1)[1]: op for op in mb_ops.collect_domain_ops(["projects_raids"])}


def _tables(ops, targets=("ENG", "GER", "SOV")) -> mb_ops.Tables:
    tables = mb_ops.Tables(tags=tuple(targets), extra={"ai.targets": tuple(targets)})
    return mb_ops.with_op_tables(tables, ops.values())


def _op_table(ops) -> dict:
    """The op table an install writes (what order_to_op reads at post time)."""
    return mb_ops.op_table(ops.values())


def _leaf_for(op, tables, numbers) -> str:
    """The leaf the dispatch runs for a post: the body compiled for the decoded arguments."""
    args = {}
    for arg, n in zip(op.args_schema, numbers, strict=False):
        if arg.table == mb_ops.VALUE_TABLE or (n == 0 and arg.optional):
            continue
        args[arg.name] = tables.value(arg.table, n)
    return op.effect_body("GER", args)


def test_419_the_three_kinds_are_live_through_projects_raids_ops():
    live_routes.refresh()
    for kind in KINDS:
        assert live_routes.route(kind) == live_routes.Live(f"projects_raids.{kind}"), kind
        assert live_routes.is_live(kind)
    ops = _ops()
    assert set(ops) == set(KINDS)
    raid = ops["raid_priority"]
    # one leaf: the target's row and the weight both ride in their cells, never branched on
    assert [(a.name, a.table, a.carry) for a in raid.args_schema] == [
        ("target", "ai.targets", True), ("weight", mb_ops.VALUE_TABLE, False)]
    assert raid.args_schema[1].limit == projects_raids.RAID_MAX


def test_419_the_tables_come_from_the_bound_playset(bound):
    ops = _ops()
    tables = dict(ops["prefer_special_project"].tables)
    assert tables["projects_raids.prefer_special_project.project"] == (
        "sp_test_done", "sp_test_rocket", "sp_test_tank")
    options = dict(ops["prefer_prototype_option"].tables)["projects_raids.prefer_prototype_option.option"]
    # the choices only: a reward with one option is not a choice; each option bare and as
    # reward:option (#554: two rewards can share an option token)
    assert options == ("sp_generic_choice:sp_generic_choice_fire", "sp_generic_choice:sp_generic_choice_keep",
                       "sp_generic_choice_fire", "sp_generic_choice_keep",
                       "sp_test_tank_choice:sp_test_tank_choice_fast",
                       "sp_test_tank_choice:sp_test_tank_choice_heavy",
                       "sp_test_tank_choice_fast", "sp_test_tank_choice_heavy")
    assert projects_raids.option_choices(bound)["sp_test_tank_choice_fast"] == \
        ("sp_test_tank_choice", "sp_test_tank")
    # the pick file is written from the same lists, so its rows are the tables'
    picks = projects_raids.live_mod_files(bound, "GER")[projects_raids.PICK_FILE]
    assert "set_country_flag = llmb_sp_sp_test_tank " in _pick(picks, projects_raids.PICK_PREFER, 3)
    assert _pick(picks, projects_raids.PICK_OPTION, 8) == "set_variable = { llmb_po_sp_test_tank_choice = 2 }"
    assert _pick(picks, projects_raids.PICK_OPTION, 6) == "set_variable = { llmb_po_sp_test_tank_choice = 2 }"


def test_419_unbound_tables_are_the_1_20_lists():
    projects_raids.bind_index(None)
    if mb_ops_bound_elsewhere():
        pytest.skip("air_navy has an index bound in this process")
    ops = _ops()
    projects = dict(ops["prefer_special_project"].tables)["projects_raids.prefer_special_project.project"]
    assert projects == projects_raids.VANILLA_PROJECTS and "sp_nuclear_bomb" in projects
    assert "sp_nuclear_isotope_separation_choice_reward_gaseous" in projects_raids.VANILLA_OPTIONS


def mb_ops_bound_elsewhere() -> bool:
    from hoi4_harness import air_navy

    return air_navy._LIVE_INDEX[0] is not None


@pytest.mark.skipif(not INSTALL.exists(), reason="needs the HOI4 install (read only)")
def test_419_the_1_20_lists_are_the_installs():
    index = SimpleNamespace(playset=Playset.from_paths(INSTALL), tags=set(), states={})
    assert projects_raids.VANILLA_PROJECTS == tuple(sorted(projects_raids._project_defs(index)))
    assert projects_raids.VANILLA_OPTIONS == tuple(sorted(projects_raids.option_choices(index)))


GUARDED = ("if = { limit = { NOT = { is_special_project_completed = sp:sp_test_tank } "
           "NOT = { is_special_project_being_researched = sp:sp_test_tank } } "
           "set_country_flag = llmb_sp_sp_test_tank }")


@pytest.mark.parametrize("order, flag", [
    # a project already completed or running is not steered (rehearsal 8, #419)
    ({"name": "prefer_special_project", "arguments": {"project": "sp_test_tank"}},
     GUARDED),
    ({"name": "prefer_special_project", "arguments": {"project": "sp_test_tank", "clear": False}},
     GUARDED),
    ({"name": "prefer_special_project", "arguments": {"project": "sp_test_tank", "clear": True}},
     "clr_country_flag = llmb_sp_sp_test_tank"),
    # one variable per reward holds the option's position: a later pick replaces the earlier
    ({"name": "prefer_prototype_option", "arguments": {"option": "sp_test_tank_choice_heavy"}},
     "set_variable = { llmb_po_sp_test_tank_choice = 2 }"),
    ({"name": "prefer_prototype_option", "arguments": {"option": "sp_generic_choice_keep"}},
     "set_variable = { llmb_po_sp_generic_choice = 1 }"),
])
def test_419_a_post_decodes_to_the_plans_line(bound, order, flag):
    ops = _ops()
    tables = _tables(ops)
    table = _op_table(ops)
    name, args = mb_ops.order_to_op(order, table)
    op_number, numbers = mb_ops.encode(name, args, [ops[order["name"]]], tables)
    assert op_number == ops[order["name"]].op
    plan = getattr(projects_raids, order["name"])(order["arguments"], "GER", bound)
    assert plan == [flag]
    # the row rides in the cell (carried): one leaf per clear value, a single call into the pick
    # file, whose line for that row is the plan's
    op = ops[order["name"]]
    assert op.args_schema[0].carry
    call = _leaf_for(op, tables, numbers)
    assert re.fullmatch(r"llm_bridge_(sp_pick_prefer|sp_pick_clear|po_pick) = yes", call)
    picks = projects_raids.live_mod_files(bound, "GER")[projects_raids.PICK_FILE]
    # the live prefer answers the mailbox itself, inside the same guard, after the flag
    want = flag[:-2] + " set_variable = { llmb_mb_ok = 1 } }" if flag.startswith("if") else flag
    assert _pick(picks, call.split(" = ")[0], numbers[0]) == want
    assert len(mb_ops.op_tree(op, "GER", tables)) <= 12        # not one leaf per row


def _pick(text: str, effect: str, row: int) -> str:
    """What the pick file's ``effect`` runs for ``row`` (llmb_mb_a0), read from its text."""
    body = text.split(f"{effect} = {{", 1)[1].split("\n}", 1)[0]
    found = re.findall(rf"llmb_mb_a0 = {row} \}} \}} (.*) \}}$", body, re.M)
    assert len(found) == 1, (effect, row)
    return found[0]


def test_419_the_raid_post_carries_the_weight_and_the_ladder_runs_the_plans_strategy(bound):
    ops = _ops()
    raid = ops["raid_priority"]
    tables = _tables(ops)
    order = {"name": "raid_priority", "arguments": {"target": "SOV", "weight": 300}}
    table = _op_table(ops)
    name, args = mb_ops.order_to_op(mb_ops.normalise_order(order, None), table)
    _op, numbers = mb_ops.encode(name, args, [raid], tables)
    assert numbers[:2] == [tables.number("ai.targets", "SOV"), 300]
    leaf = _leaf_for(raid, tables, numbers)
    assert leaf == "llm_bridge_raid_pick = yes"                # one call for every target
    assert len(mb_ops.op_tree(raid, "GER", tables)) <= 3
    # the pick file is built from the same target rows as the table: row -> the target's ladder,
    # never the raiding country's own
    assert projects_raids.raid_targets(bound) == tables.table("ai.targets")
    picks = projects_raids.live_mod_files(bound, "GER")[projects_raids.PICK_FILE]
    assert _pick(picks, projects_raids.PICK_RAID, numbers[0]) == \
        "if = { limit = { NOT = { tag = SOV } } llm_bridge_raid_ladder_SOV = yes }"
    ladder = projects_raids.mod_texts()[projects_raids.RAID_LADDER_FILE]
    body = ladder.split("llm_bridge_raid_ladder_SOV = {", 1)[1].split("\n}", 1)[0]
    assert body.lstrip().startswith("if = { limit = { country_exists = SOV }\n"
                                    "\tset_variable = { llmb_raid_w = llmb_mb_a1 }")
    # Entries of one type and id are summed by the game, so the live ladder adds only the change:
    # after each post the sum of what it added is the value that post asks for, the same value the
    # plan compiles for that weight.
    applied, cur = [], 0
    for weight in (300, 300, 100, 0, 12, 13, 112, 113, 600, 137):
        added, cur = _ladder_run(ladder, "SOV", weight, cur)
        applied += added
        plan = projects_raids.raid_priority({"target": "SOV", "weight": weight}, "GER", None)[0]
        want = int(re.search(r"value = (-?\d+) \}", plan).group(1))
        assert sum(applied) == want == cur, (weight, applied)
    assert _ladder_run(ladder, "SOV", 300, 200)[0] == []          # the same weight again adds nothing
    with pytest.raises(hooks.OrderError, match="whole number"):
        projects_raids.raid_priority({"target": "SOV", "weight": 137.5}, "GER", None)
    # the older plan argument means the same strategy
    assert "value = 200 }" in projects_raids.raid_priority({"target": "SOV", "value": 200}, "GER", None)[0]
    assert "value = 200 }" in projects_raids.raid_priority({"target": "SOV", "weight": 300}, "GER", None)[0]
    for bad in ({"target": "SOV", "weight": 601}, {"target": "SOV", "weight": -1},
                {"target": "SOV", "weight": "lots"}, {"target": "GER", "weight": 100}):
        with pytest.raises(hooks.OrderError):
            projects_raids.raid_priority(bad, "GER", None)
    with pytest.raises(mb_ops.OpError):
        mb_ops.encode(name, {"target": "SOV", "weight": 700}, [raid], tables)
    # a tag the ladder does not have gets no pick line
    assert "tag = XYZ" not in projects_raids.pick_text((), {}, ("SOV", "XYZ"))


@pytest.mark.skipif(not INSTALL.exists(), reason="needs the HOI4 install (read only)")
def test_419_the_raid_rows_are_the_installs_ai_targets_table():
    from hoi4_harness import baked

    channel = baked.offline_channel(INSTALL, "GER")
    tables, _domains = mb_ops.live_tables(channel.index, "GER")
    assert projects_raids.raid_targets(channel.index) == tables.table("ai.targets")


def _ladder_run(ladder: str, target: str, weight: int, cur: int) -> tuple[list[int], int]:
    """Run the target's ladder from its text: (the strategy values it adds, the new
    llmb_raid_cur_<T>). check_variable ``<`` is strict, ``=`` exact."""
    body = ladder.split(f"llm_bridge_raid_ladder_{target} = {{", 1)[1].split("\n}", 1)[0]
    lines = body.strip().splitlines()
    r = None
    for line in lines:
        m = re.search(r"llmb_raid_w < (\d+)", line)
        if "llmb_raid_r = " in line and "set_temp_variable" in line and r is None and \
                (m is None or weight < int(m.group(1))):
            r = int(re.search(r"llmb_raid_r = (-?\d+)", line).group(1))
    assert r is not None
    assert f"subtract_from_temp_variable = {{ llmb_raid_d = llmb_raid_cur_{target} }}" in body
    assert body.rstrip().endswith(f"set_variable = {{ llmb_raid_cur_{target} = llmb_raid_r }}\n\t}}")
    d = r - cur
    added = [int(v) for v, sv in re.findall(r"llmb_raid_d = (-?\d+) \} \} add_ai_strategy = \{ type = "
                                            rf"raid_target_country id = {target} value = (-?\d+)", body)
             if int(v) == d and int(sv) == d]
    return added, r


def test_419_the_committed_ladder_is_the_generators_output_and_covers_every_default_tag():
    for rel, text in projects_raids.mod_texts().items():
        committed = (MOD / rel).read_text(encoding="utf-8").replace("\r\n", "\n")
        assert committed == text, rel
    ladder = projects_raids.mod_texts()[projects_raids.RAID_LADDER_FILE]
    assert set(re.findall(r"^llm_bridge_raid_ladder_([A-Z0-9]{3}) = \{", ladder, re.M)) == set(DEFAULT_TAGS)


def test_419_the_generated_script_is_documented_1_20_script(bound):
    ops = _ops()
    tables = _tables(ops)
    leaves = []
    for op in ops.values():
        leaves += mb_ops.op_tree(op, "GER", tables)
    body = "zz_419_leaves = {\n" + "\n".join(leaves) + "\n}\n"
    extra = [("common/scripted_effects/zz_419_leaves.txt", body)]
    files = projects_raids.live_mod_files(bound, "GER")
    assert projects_raids.PICK_FILE in files
    extra += sorted(files.items())
    checker = mod_docs.check(MOD, extra=extra)
    assert checker.missing == [], checker.missing[:5]
    assert "llm_bridge_raid_pick = yes" in extra[0][1]
    # no leaf shows the player anything or touches the console
    for word in ("country_event", "news_event", "popup", "custom_effect_tooltip", "console"):
        assert word not in extra[0][1]


def test_419_the_patch_gates_each_project_and_splits_choices_not_options(bound):
    # #547: 1.20 rejects an option weight ("Unexpected token: ai_chance", 144 times in rehearsals
    # 8 and 9), so no option is weighted; the project gate is on ROOT, the country (FROM is the
    # project in ai_will_do). #554: a choice reward is split into one copy per option, and only
    # the reward file that holds a choice is written.
    files = projects_raids.project_files(bound, "GER")
    text = files["common/special_projects/projects/test_projects.txt"]
    assert "ai_chance = { base = 5 }" in text                        # the playset's own text stays
    assert text.count("ai_chance") == 2                              # R and the copy of its option 1
    assert "ROOT = { has_country_flag = llmb_sp_sp_test_rocket }" in text
    assert "FROM = { has_country_flag" not in text
    assert "sp_test_tank_choice__llmb2" in text and "sp_test_tank_single__llmb" not in text
    assert [k for k in files if k.startswith("common/special_projects/prototype_rewards/")] == [
        "common/special_projects/prototype_rewards/generic_choice.txt"]
    # the plan installs the same files for either kind
    plan = {"rules": [{"do": [{"name": "prefer_prototype_option",
                               "arguments": {"option": "sp_test_tank_choice_fast"}}]}]}
    assert projects_raids.special_project_files(bound, "GER", plan, []) == files
    live = projects_raids.live_mod_files(bound, "GER")
    assert {k: v for k, v in live.items() if k != projects_raids.PICK_FILE} == files


def test_419_prefer_prototype_option_refuses_what_is_not_a_choice(bound):
    for option in ("sp_test_tank_single_only", "sp_nope"):
        with pytest.raises(hooks.OrderError, match="no prototype reward choice"):
            projects_raids.prefer_prototype_option({"option": option}, "GER", bound)
    with pytest.raises(hooks.OrderError, match="not a prototype option id"):
        projects_raids.prefer_prototype_option({"option": "bad id"}, "GER", bound)
    # no clear: a clear the live op would drop must not turn into a pick
    with pytest.raises(hooks.OrderError, match="there is no clear"):
        projects_raids.prefer_prototype_option({"option": "sp_test_tank_choice_fast", "clear": True},
                                               "GER", bound)
    assert "clear" not in hooks.ORDERS["prefer_prototype_option"].parameters["properties"]


def test_419_the_projects_screen_shows_scientists_iteration_and_open_choices(playset):
    index = IdentifierIndex(playset=Playset.from_paths(playset))
    ctx = hooks.ViewContext(index, "GER", "SOV", None, None, _text=SAVE)
    out = projects_raids.special_projects_view(ctx, None)
    by_name = {s["works_on"]: s for s in out["scientists"]}
    assert set(by_name) == {"Land Facility: Test Tank", "free"}
    assert by_name["Land Facility: Test Tank"]["skills"] == {"land": 3}
    assert by_name["free"]["skills"] == {"rocket": 1}
    row = out["in_progress"][0]
    assert row["iteration_progress_pct"] == 36.7 and row["last_option_taken"] == "sp_test_tank_single_only"
    assert "reward_choice_waiting" not in row
    # the single-option reward is done (fire_only_once); the choice is open, with its names
    assert row["prototype_choices"] == [{
        "reward": "sp_test_tank_choice", "name": "Gearbox",
        "options": [{"option": "sp_test_tank_choice_fast", "name": "Fast gearbox"},
                    {"option": "sp_test_tank_choice_heavy", "name": "sp_test_tank_choice_heavy"}]}]
    assert set(out["orders"]) >= {"prefer_special_project", "prefer_prototype_option"}
    assert out["orders"]["prefer_prototype_option"].startswith("exact once the reward rolls")  # #554
    one = projects_raids.special_projects_view(ctx, "sp_test_tank")
    assert one["prototype_choices"][0]["reward"] == "sp_test_tank_choice" and "choices" not in one


def test_419_a_completed_project_never_reads_as_a_choice_waiting():
    done = {"start": "yes", "completed": "yes",
            "progress": {"prototype_state": {"project_progress": "100", "phase_progress": "45"}},
            "history": [{"option": "a", "prototype_reward": "r"},
                        {"option": "undefined", "prototype_reward": "undefined"}]}
    out = projects_raids._progress(done)
    assert "reward_choice_waiting" not in out and "iteration_progress_pct" not in out
    running = {**done, "completed": "no"}
    assert projects_raids._progress(running)["reward_choice_waiting"] is True
