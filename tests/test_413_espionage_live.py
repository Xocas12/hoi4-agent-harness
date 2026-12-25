"""#413 (parity audit 1b): spy_mission, spy_operation, agency_upgrade and decrypt_cipher go live.

Each op is one leaf that calls a scripted effect (llm_bridge_spy.txt) computing the steer's number
from the mailbox cells; the plan install writes the country's table of ai_strategy blocks
(espionage.live_strategy_file), each on while its number is in a level array. These tests run the
generated op file and the committed effects in the fake game's script VM, then read which blocks
the arrays switch on."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

import test_espionage as te
import test_t9b_spy_dlc as t9b
from hoi4_harness import baked, espionage, hooks, live_routes, mb_ops, spy_page
from hoi4_harness.fakememgame import Country, FakeMemory, ScriptVM

INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
KINDS = ("spy_mission", "spy_operation", "agency_upgrade", "decrypt_cipher")


class ArrayVM(ScriptVM):
    """The fake game's VM plus the array effects and triggers these effects use."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.arrays: dict[tuple[str, str], list[float]] = {}

    def _pair(self, value) -> tuple[str, str]:
        fields = {k: v for k, _, v in value}
        return fields["array"], fields["value"]

    def _effect(self, country, key, op, value) -> None:
        if key == "multiply_temp_variable":
            (name, _, raw), = [n for n in value if n[0]]
            self.temps[name] = self.get(country, name) * self._value(country, raw)
            return
        if key in ("add_to_array", "remove_from_array"):
            array, raw = self._pair(value)
            items = self.arrays.setdefault((country.tag, array), [])
            number = self._value(country, raw)
            if key == "add_to_array":
                items.append(number)
            elif number in items:
                items.remove(number)
            return
        super()._effect(country, key, op, value)

    def _trigger(self, country, key, op, value) -> bool:
        if key == "is_in_array":
            array, raw = self._pair(value)
            return self._value(country, raw) in self.arrays.get((country.tag, array), [])
        return super()._trigger(country, key, op, value)


def _ops():
    return [op for op in mb_ops.all_ops(lambda t, o: ("", 0.0)) if op.name.startswith("espionage.")]


def _tables(targets) -> mb_ops.Tables:
    return mb_ops.with_op_tables(mb_ops.Tables(extra={espionage.TARGET_TABLE: tuple(targets)}), _ops())


def _vm(tag: str, tables: mb_ops.Tables) -> ArrayVM:
    ops_file = mb_ops.dispatch_text(tag, _ops(), tables)
    static = spy_page.mod_texts()["common/scripted_effects/llm_bridge_spy.txt"]
    tags = mb_ops.dispatch_tags_text([tag])                  # defines llmb_r1 / llmb_r2 (#438)
    vm = ArrayVM(FakeMemory(seed=3, heap_size=4 << 20, noise_regions=0), [ops_file, static, tags])
    vm.countries[tag] = Country(tag)
    return vm


def _post(vm: ArrayVM, tag: str, tables, name: str, args: dict) -> None:
    order = mb_ops.normalise_order({"name": name, "arguments": args}, None)
    op_name, op_args = mb_ops.order_to_op(order, mb_ops.op_table(_ops()))
    op, cells = mb_ops.encode(op_name, op_args, _ops(), tables)
    country = vm.countries[tag]
    vm.set(country, "llmb_mb_op", op)
    for i, value in enumerate(cells):
        vm.set(country, f"llmb_mb_a{i}", value)
    vm.set(country, "llmb_mb_ok", 0)
    vm.run(tag, f"llm_bridge_mb_ops_{tag}")
    assert vm.get(country, "llmb_mb_ok") == mb_ops.OK_RAN, (name, args)


_BLOCK = re.compile(r"(?ms)^(llmb_\w+) = \{\n\tallowed = \{ tag = (\w+) \}\n\tenable = \{ (.*?) \}\n"
                    r"\tabort_when_not_enabled = yes\n(.*?)^\}")


def _on(vm: ArrayVM, tag: str, strategy_file: str) -> dict[str, list[str]]:
    """block name -> its ai_strategy lines, for every block whose array test the VM's arrays pass
    (the block's own until-condition is the game's to judge, so it is not evaluated here)."""
    out = {}
    for name, owner, enable, body in _BLOCK.findall(strategy_file):
        assert owner == tag
        tests = re.findall(r"is_in_array = \{ array = (\w+) value = (\d+) \}", enable)
        if not tests:
            continue
        if any(float(n) in vm.arrays.get((tag, a), []) for a, n in tests):
            out[name] = re.findall(r"ai_strategy = \{ (.*?) \}", body)
    return out


def test_413_the_four_kinds_are_live():
    live_routes.refresh()
    for kind in KINDS:
        assert live_routes.route(kind) == live_routes.Live(f"espionage.{kind}"), kind
    assert set(live_routes.hidden(KINDS)) == set()


def test_413_each_op_is_one_leaf_whatever_the_target():
    tables = _tables(["ENG", "FRA", "GER", "POL", "SOV"])
    for op in _ops():
        if op.name.split(".")[1] in KINDS:
            text = "\n".join(mb_ops.op_tree(op, "GER", tables))
            assert text.count("llm_bridge_esp_") == 1, (op.name, text)
            assert "llmb_mb_a" not in text, op.name      # nothing branched on a cell
    tables_op = next(op for op in _ops() if op.name == f"espionage.{espionage.TABLES_OP}")
    assert mb_ops.op_tree(tables_op, "GER", tables) == []


def test_413_a_posted_mission_switches_on_exactly_its_block(index):
    tag = "SOV"
    targets = espionage.live_targets(index)
    tables = _tables(targets)
    vm = _vm(tag, tables)
    text = espionage.live_strategy_file(index, tag)
    _post(vm, tag, tables, "spy_mission", {"mission": "build_intel_network", "target": "ger"})
    assert _on(vm, tag, text) == {"llmb_SOV_esl_m_build_intel_network_GER_more": [
        "type = operative_mission mission = build_intel_network value = 500 mission_target = GER"]}
    # a level change moves it, stop turns it off
    _post(vm, tag, tables, "spy_mission", {"mission": "build_intel_network", "target": "GER",
                                           "level": "much_more"})
    assert list(_on(vm, tag, text)) == ["llmb_SOV_esl_m_build_intel_network_GER_much_more"]
    _post(vm, tag, tables, "spy_mission", {"mission": "build_intel_network", "target": "GER",
                                           "level": "stop"})
    assert _on(vm, tag, text) == {}
    # counter-intelligence at home: no target given is the country itself
    _post(vm, tag, tables, "spy_mission", {"mission": "counter_intelligence"})
    assert list(_on(vm, tag, text)) == ["llmb_SOV_esl_m_counter_intelligence_SOV_more"]


def test_413_an_operation_also_builds_its_network_and_keeps_equipment(index):
    tag = "SOV"
    tables = _tables(espionage.live_targets(index))
    vm = _vm(tag, tables)
    text = espionage.live_strategy_file(index, tag)
    _post(vm, tag, tables, "spy_operation", {"operation": "operation_coup_government",
                                             "target": "POL", "level": "much_more"})
    on = _on(vm, tag, text)
    assert on["llmb_SOV_esl_o_operation_coup_government_POL_much_more"] == [
        "type = operative_operation operation = operation_coup_government value = 1200 "
        "operation_target = POL"]
    assert on["llmb_SOV_esl_m_build_intel_network_POL_much_more"] == [
        "type = operative_mission mission = build_intel_network value = 1000 mission_target = POL"]
    assert len(on) == 2
    equipment = re.search(r"(?ms)^llmb_SOV_esl_operation_equipment = \{.*?^\}", text).group(0)
    assert "type = operation_equipment_priority value = 100" in equipment
    assert "any_of = { array = llmb_esp_much_more value = llmb_esp_x check_variable = " \
           "{ llmb_esp_x > 199999 } check_variable = { llmb_esp_x < 300000 } }" in equipment
    # stopping the operation leaves the network the order started (stopped with spy_mission)
    _post(vm, tag, tables, "spy_operation", {"operation": "operation_coup_government",
                                             "target": "POL", "level": "stop"})
    assert list(_on(vm, tag, text)) == ["llmb_SOV_esl_m_build_intel_network_POL_much_more"]


def test_413_decrypt_activate_and_upgrade_end_when_the_game_says_done(index):
    tag = "SOV"
    tables = _tables(espionage.live_targets(index))
    vm = _vm(tag, tables)
    text = espionage.live_strategy_file(index, tag)
    _post(vm, tag, tables, "decrypt_cipher", {"target": "GER"})
    _post(vm, tag, tables, "decrypt_cipher", {"target": "FRA", "activate": True})
    _post(vm, tag, tables, "agency_upgrade", {"upgrade": "upgrade_crypto_strength"})
    on = _on(vm, tag, text)
    assert on == {
        "llmb_SOV_esl_d_GER_more": ["type = decrypt_target id = GER value = 200"],
        "llmb_SOV_esl_a_FRA_more": ["type = decrypt_target id = FRA value = 200",
                                    "type = activate_crypto id = FRA value = 200"],
        "llmb_SOV_esl_u_upgrade_crypto_strength_more": [
            "type = intelligence_agency_branch_desire_factor id = branch_crypto value = 1000",
            "type = agency_ai_base_num_factories_factor value = -25",
            "type = agency_ai_per_upgrade_factories_factor value = -10"]}
    for name, until in (("d_GER_more", "NOT = { is_fully_decrypted = GER }"),
                        ("a_FRA_more", "NOT = { is_active_decryption_bonuses_enabled = FRA }"),
                        ("u_upgrade_crypto_strength_more",
                         "NOT = { has_done_agency_upgrade = upgrade_crypto_strength }")):
        block = re.search(rf"(?ms)^llmb_SOV_esl_{name} = \{{.*?^\}}", text).group(0)
        assert until in block, name


def test_413_the_table_holds_only_what_the_game_lets_the_country_do(index):
    text = espionage.live_strategy_file(index, "SOV")
    # missions the AI never runs (empty scorer) and self-only ones against another country: none
    assert "mission = quiet_network" not in text and "mission = boost_ideology" not in text
    assert "mission = root_out_resistance value = 500 mission_target = GER" not in text
    assert "mission = root_out_resistance value = 500 mission_target = SOV" in text
    # no operation, decryption or network against itself
    assert "operation_target = SOV" not in text and "id = SOV" not in text
    assert "mission = build_intel_network value = 500 mission_target = SOV" not in text


def test_413_operations_another_country_owns_are_left_out():
    op = espionage.Operation("FRA_coup_in_syria", 30, 50, 1, "", "", "", "", None,
                             allowed="original_tag = FRA")
    assert espionage.operation_allowed(op, "FRA") and not espionage.operation_allowed(op, "GER")
    raid = espionage.Operation("heavy_water_raid", 30, 50, 1, "", "", "", "", None,
                               allowed="NOT = { original_tag = GER }")
    assert espionage.operation_allowed(raid, "ENG") and not espionage.operation_allowed(raid, "GER")
    unknown = espionage.Operation("x", 1, 1, 1, "", "", "", "", None, allowed="has_dlc = \"La Resistance\"")
    assert espionage.operation_allowed(unknown, "GER")


def test_413_plan_only_arguments_send_the_order_to_the_plan_not_the_game_without_them(index):
    tables = _tables(espionage.live_targets(index))
    table = mb_ops.op_table(_ops())
    for name, args in (("spy_mission", {"mission": "build_intel_network", "target": "GER", "states": [64]}),
                       ("spy_operation", {"operation": "operation_coup_government", "target": "GER",
                                          "times": 2}),
                       ("spy_operation", {"operation": "operation_coup_government", "target": "GER",
                                          "regions": [3]})):
        op_name, op_args = mb_ops.order_to_op({"name": name, "arguments": args}, table)
        assert set(args) <= set(op_args), "an argument was dropped on the way"
        with pytest.raises(mb_ops.OpError, match=espionage.PLAN_ONLY_TABLE):
            mb_ops.encode(op_name, op_args, _ops(), tables)
    # without them it encodes
    op_name, op_args = mb_ops.order_to_op({"name": "spy_mission", "arguments": {
        "mission": "build_intel_network", "target": "GER"}}, table)
    mb_ops.encode(op_name, op_args, _ops(), tables)
    # and the plan (also recompiled mid-game with the channel on) keeps them
    live_routes.set_channel(True)
    try:
        lines, _ = te._order(index, "spy_mission", {"mission": "build_intel_network", "target": "GER",
                                                    "states": [64]})
        assert lines
    finally:
        live_routes.set_channel(False)


def test_413_an_operation_keeps_a_network_steer_at_its_own_level(index):
    tag = "SOV"
    tables = _tables(espionage.live_targets(index))
    vm = _vm(tag, tables)
    text = espionage.live_strategy_file(index, tag)
    _post(vm, tag, tables, "spy_mission", {"mission": "build_intel_network", "target": "POL",
                                           "level": "much_more"})
    _post(vm, tag, tables, "spy_operation", {"operation": "operation_coup_government", "target": "POL"})
    assert sorted(_on(vm, tag, text)) == ["llmb_SOV_esl_m_build_intel_network_POL_much_more",
                                          "llmb_SOV_esl_o_operation_coup_government_POL_more"]


def test_413_a_scope_word_is_never_read_as_a_tag():
    op = espionage.Operation("x", 1, 1, 1, "", "", "", "", None, allowed="tag = ROOT",
                             visible_full="FROM = { original_tag = PREV }")
    assert espionage.operation_allowed(op, "GER")
    assert espionage.operation_targets(op, ["ENG", "POL"]) == ["ENG", "POL"]


def test_413_every_plan_install_writes_the_live_table_and_it_is_owned(tmp_path, index):
    files = espionage.mod_files(index, "SOV", {"rules": []}, [])
    assert set(files) == {espionage.live_file_for("SOV")}
    path = tmp_path / "mod" / espionage.live_file_for("SOV")
    path.parent.mkdir(parents=True)
    path.write_text(files[espionage.live_file_for("SOV")], encoding="utf-8")
    assert [p.name for p in hooks.owned_files(tmp_path / "mod", "SOV")] == ["llmb_SOV_espionage_live.txt"]
    # without a playset (a plan compiled offline with no index) there is nothing to write
    assert espionage.mod_files(None, "SOV", {"rules": []}, []) == {}


def test_413_the_spy_page_and_view_offer_the_orders_live(index, ctx):
    view = espionage.view(ctx, None)
    assert "live while the game runs" in view["orders"]
    page = live_routes.filter_levers("\n".join(["## Levers", *spy_page.LEVERS]))
    for kind in KINDS:
        assert f"- {kind}" in page, kind


@pytest.fixture
def index(tmp_path):
    return te._index(tmp_path)


@pytest.fixture
def ctx(tmp_path, index):
    save = tmp_path / "autosave.hoi4"
    save.write_text(te.SAVE, encoding="utf-8")
    espionage._CACHE.clear()
    return hooks.ViewContext(index, "GER", "SOV", save, None)


# --- against the 1.20 install (read only) ----------------------------------------------------


@pytest.fixture(scope="module")
def install():
    if not (INSTALL / "common" / "operations").is_dir():
        pytest.skip("needs the HOI4 install (read only)")
    channel = baked.offline_channel(INSTALL, "GER")
    return channel.index


def test_413_the_static_tables_are_the_installs(install):
    cat = espionage.catalog(install)
    assert espionage.LIVE_OPERATIONS == tuple(sorted(cat.operations))
    assert espionage.LIVE_UPGRADES == tuple(sorted(cat.upgrades))
    assert espionage.LIVE_MISSIONS == tuple(sorted(m for m, k in cat.missions.items()
                                                   if k and m in cat.strategy_missions))
    assert {u: cat.upgrades[u].branch for u in espionage.LIVE_UPGRADES} == espionage._UPGRADE_BRANCH


def test_413_numbers_match_the_installs_live_target_table(install):
    tables, _ = mb_ops.live_tables(install, "GER")
    assert tables.extra[espionage.TARGET_TABLE] == espionage.live_targets(install)
    tables = mb_ops.with_op_tables(tables, _ops())
    vm = _vm("GER", tables)
    text = espionage.live_strategy_file(install, "GER")
    _post(vm, "GER", tables, "spy_operation", {"operation": "operation_steal_tech_army",
                                               "target": "ENG"})
    _post(vm, "GER", tables, "decrypt_cipher", {"target": "SOV", "level": "much_more"})
    assert _on(vm, "GER", text) == {
        "llmb_GER_esl_o_operation_steal_tech_army_ENG_more": [
            "type = operative_operation operation = operation_steal_tech_army value = 900 "
            "operation_target = ENG"],
        "llmb_GER_esl_m_build_intel_network_ENG_more": [
            "type = operative_mission mission = build_intel_network value = 500 mission_target = ENG"],
        "llmb_GER_esl_d_SOV_much_more": ["type = decrypt_target id = SOV value = 1000"]}
    assert not vm.unknown, vm.unknown


def test_413_the_live_table_is_documented_script_of_bounded_size(install):
    docs = "\n".join(p.read_text(encoding="utf-8", errors="replace")
                     for p in (INSTALL / "documentation").glob("*.md"))
    docs += (INSTALL / "common" / "ai_strategy" / "_documentation.md").read_text(encoding="utf-8")
    sizes = {}
    for tag in ("GER", "FRA", "SOV"):
        text = espionage.live_strategy_file(install, tag)
        sizes[tag] = len(text.encode("utf-8"))
        missing = [w for w in sorted(t9b._keywords(text))
                   if not re.search(rf"(?:^#+ |`|\b){re.escape(w)}\b", docs, re.M)]
        assert missing == [], (tag, missing)
        names = re.findall(r"(?m)^(\w+) = \{", text)
        assert len(names) == len(set(names)), tag
        assert "FRA_coup_in_syria" not in text or tag == "FRA"
    print("live espionage tables:", {t: f"{s / 1e6:.2f} MB" for t, s in sizes.items()})
    # About 1.8-2.2 MB a country (vanilla common/ai_strategy is 0.7 MB), written only for the
    # countries a model plays; every other country drops the blocks at load (allowed = tag).
    assert max(sizes.values()) < 3_000_000


def test_413_an_operation_the_country_cannot_run_or_aim_is_refused(install):
    def order(tag, args):
        return baked._order(SimpleNamespace(index=install), tag, {"name": "spy_operation", "arguments": args})

    with pytest.raises(ValueError, match="not an operation GER can run"):
        order("GER", {"operation": "FRA_coup_in_syria", "target": "ENG"})
    with pytest.raises(ValueError, match="cannot target GER"):
        order("FRA", {"operation": "FRA_instigate_workers_revolution_britain", "target": "GER"})
    assert order("FRA", {"operation": "FRA_instigate_workers_revolution_britain", "target": "ENG"})[0]
    assert order("GER", {"operation": "operation_steal_tech_army", "target": "ENG"})[0]
