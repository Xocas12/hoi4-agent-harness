"""Track 5's mod side: the hourly chain, the mailbox files, the stubs an install overwrites,
intel bands, pc lines and the condition triggers. Generated text must parse, stay in the repo
as generated, and say only what the 1.20 documentation knows (test_mod_docs.py)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from hoi4_harness import modgen, modlines, reflex_conditions
from hoi4_harness.modcontext.script import parse

MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"
ON_ACTIONS = MOD / "common" / "on_actions" / "llm_bridge_on_actions.txt"
TELEMETRY = MOD / "common" / "scripted_effects" / "llm_bridge_telemetry.txt"


def body(text: str, name: str) -> list:
    for key, _, value in parse(text):
        if key == name:
            return value
    raise AssertionError(f"{name} not defined")


def flat(nodes) -> list[str]:
    out = []
    for key, _, value in nodes:
        out.append(key)
        if isinstance(value, list):
            out += flat(value)
    return out


def balanced(text: str) -> bool:
    code = re.sub(r'"[^"]*"', '""', "\n".join(line.split("#", 1)[0] for line in text.splitlines()))
    depth = 0
    for char in code:
        depth += {"{": 1, "}": -1}.get(char, 0)
        if depth < 0:
            return False
    return depth == 0


def test_committed_generated_files_and_stubs_are_current():
    assert modgen.drift(MOD) == []
    for item in modgen.stubs():
        assert (MOD / item.path).read_text(encoding="utf-8").replace("\r\n", "\n") == item.text, item.path


@pytest.mark.parametrize("path", [modgen.HOURLY_PATH, modgen.HOUR_EVENTS_PATH, modgen.MAILBOX_PATH,
                                  reflex_conditions.SCRIPTED_TRIGGERS_PATH,
                                  *[s.path for s in modgen.stubs()]])
def test_generated_text_parses_and_braces_balance(path):
    text = (MOD / path).read_text(encoding="utf-8")
    assert balanced(text)
    assert parse(text)


def test_hourly_tick_calls_the_plan_hook_and_the_mailbox():
    tick = flat(body((MOD / modgen.HOURLY_PATH).read_text(encoding="utf-8"), "llm_bridge_hour_tick"))
    assert tick[:2] == ["llm_bridge_hourly_plan", "llm_bridge_mb_tick"]


def test_hourly_hooks_are_called_only_when_a_file_defines_them(tmp_path):
    effects = tmp_path / "common" / "scripted_effects"
    effects.mkdir(parents=True)
    assert modgen.defined_hooks(tmp_path) == ()
    (effects / "llm_bridge_front_reflex.txt").write_text("llm_bridge_front_hourly = {\n}\n", encoding="utf-8")
    (effects / "llm_bridge_spy_x.txt").write_text("llm_bridge_spy_hourly = { }\n", encoding="utf-8")
    (effects / "other.txt").write_text("# llm_bridge_navy_hourly = { }\n", encoding="utf-8")
    assert modgen.defined_hooks(tmp_path) == ("front", "spy")
    files = {g.path: g.text for g in modgen.generate(mod_root=tmp_path)}
    tick = flat(body(files[modgen.HOURLY_PATH], "llm_bridge_hour_tick"))
    assert tick == ["llm_bridge_hourly_plan", "llm_bridge_mb_tick", "llm_bridge_front_hourly",
                    "llm_bridge_spy_hourly"]


def test_the_chain_asks_one_hour_more_and_restarts_from_the_daily_watchdog():
    text = (MOD / modgen.HOURLY_PATH).read_text(encoding="utf-8")
    assert f"country_event = {{ id = llmb_hour.1 hours = {1 + modgen.EVENT_HOUR_EARLY} }}" in text
    events = (MOD / modgen.HOUR_EVENTS_PATH).read_text(encoding="utf-8")
    assert "add_namespace = llmb_hour" in events and "immediate = { llm_bridge_hour_fire = yes }" in events
    on = ON_ACTIONS.read_text(encoding="utf-8")
    startup = on.split("on_startup = {", 1)[1].split("on_daily = {", 1)[0]
    assert "llm_bridge_mb_startup = yes" in startup and "llm_bridge_hour_start = yes" in startup
    daily = on.split("on_daily = {", 1)[1].split("on_weekly = {", 1)[0]
    assert "llm_bridge_hour_watchdog = yes" in daily


def test_mailbox_registers_are_created_at_startup_and_never_cleared():
    text = (MOD / modgen.MAILBOX_PATH).read_text(encoding="utf-8")
    startup = body(text, "llm_bridge_mb_startup")
    created = [v[0][0] for k, _, v in startup if k == "set_variable"]
    assert set(modgen.MB_REGISTERS) <= set(created)
    assert "clear_variable" not in text
    # discovery values: register i = base + 13 i, logged with k each hour
    step = (MOD / modgen.MAILBOX_PATH).read_text(encoding="utf-8").split("llm_bridge_mb_disc_step = {")[1]
    for i, reg in enumerate(modgen.MB_REGISTERS[1:], start=1):
        assert f"add_to_variable = {{ {reg} = {modgen.DISC_STRIDE * i} }}" in step
    assert '|mb|disc|tag=[THIS.GetTag]|slot=[?llmb_mb_slot]|k=[?llmb_mb_k]|b=[?llmb_mb_beacon]"' in text
    ack = re.search(r'log = "(LLMB\|v5\|mb\|ack\|[^"]+)"', text).group(1)
    line = "[1][1941.05.01.3]: " + ack.replace("[THIS.GetTag]", "SOV").replace("[?llmb_mb_seq]", "4") \
        .replace("[?llmb_mb_op]", "1").replace("[?llmb_mb_ok]", "1")
    line = re.sub(r"\[\?llmb_mb_a(\d)\]", lambda m: m.group(1), line)
    got = modlines.parse_mb(line)
    assert got.kind == "ack" and got.int("seq") == 4 and got.int("a7") == 7 and got.hour == 3


def test_mailbox_switch_is_off_in_the_repo_and_on_only_when_written(tmp_path):
    assert "llmb_mb_on = 0" in (MOD / modgen.MAILBOX_CONFIG_PATH).read_text(encoding="utf-8")
    path = modgen.write_live_config(tmp_path, True)
    assert "llmb_mb_on = 1" in path.read_text(encoding="utf-8")
    modgen.write_live_config(tmp_path, False)
    assert "llmb_mb_on = 0" in path.read_text(encoding="utf-8")


def test_every_slot_tag_gets_its_own_slot():
    text = (MOD / modgen.MAILBOX_SLOTS_PATH).read_text(encoding="utf-8")
    slots = dict(re.findall(r"tag = (\w+) \} set_variable = \{ llmb_mb_slot = (\d+) \}", text))
    assert len(slots) == len(modgen.MB_SLOT_TAGS) == len(set(slots.values()))
    assert all(int(slots[t]) == modgen.mb_slot(t) for t in modgen.MB_SLOT_TAGS)
    assert modgen.mb_slot("XXX") == 0


# --- intel bands --------------------------------------------------------------------------------


def test_intelb_line_replaces_the_broken_intel_line():
    text = TELEMETRY.read_text(encoding="utf-8")
    code = "\n".join(line.split("#", 1)[0] for line in text.splitlines())
    assert "civilian_intel@" not in code and "|intel|" not in code
    for field in ("civilian_intel", "army_intel", "navy_intel", "airforce_intel"):
        thresholds = [float(x) for x in re.findall(rf"target = PREV {field} > ([0-9.]+)", code)]
        assert thresholds == list(modlines.INTELB_THRESHOLDS), field
    assert '|intelb|tag=[ROOT.GetTag]|of=[THIS.GetTag]|civ=[?llmb_ib_civ]' in code


def test_intel_bands_are_monotonic_and_floors_never_exceed_the_level():
    levels = [i / 1000 for i in range(1001)]
    bands = [modlines.band_of(x) for x in levels]
    assert bands == sorted(bands) and bands[0] == 0 and bands[-1] == len(modlines.INTELB_THRESHOLDS)
    for level, band in zip(levels, bands, strict=True):
        low, high = modlines.band_bounds(band)
        assert low <= level <= high
        assert modlines.floor(band) <= level
    with pytest.raises(ValueError):
        modlines.band_bounds(len(modlines.INTELB_THRESHOLDS) + 1)


def test_parse_intelb_reads_bands_and_drops_unexpanded_tokens():
    line = "[16:29:28][1941.05.14.01]: LLMB|v5|intelb|tag=GER|of=SOV|civ=3|army=4|navy=1|air=0"
    got = modlines.parse_intelb(line)
    assert got.tag == "GER" and got.of == "SOV" and got.bands == {"civ": 3, "army": 4, "navy": 1, "air": 0}
    # band 4 is (0.4, 0.5] since 0.4 became an edge (the rail status gate)
    assert got.floors() == {"civilian_intel": 0.3, "army_intel": 0.4, "navy_intel": 0.05,
                            "airforce_intel": 0.0}
    assert modlines.parse_intelb(line.replace("army=4", "army=[?llmb_ib_army]")) is None
    assert modlines.parse_intelb(line.replace("army=4", "army=9")) is None
    ledger = modlines.intelb_ledger([line, line.replace("of=SOV", "of=ENG"),
                                     line.replace("civ=3", "civ=5")], tag="GER")
    assert set(ledger) == {"SOV", "ENG"} and ledger["SOV"].bands["civ"] == 5


# --- pc lines --------------------------------------------------------------------------------------


class _Playset:
    def __init__(self, root: Path):
        self.root = root

    def layered(self, folder, pattern="*.txt"):
        return sorted((self.root / folder).glob(pattern))


class _Index:
    def __init__(self, playset):
        self.playset = playset


def test_pc_bits_follow_the_history_file_order_mapmodes_reads(tmp_path):
    from hoi4_harness import mapmodes

    states = tmp_path / "history" / "states"
    states.mkdir(parents=True)
    provinces = " ".join(str(p) for p in [900, 12, 450, *range(1000, 1015)])   # 18: two chunks
    (states / "64-Test.txt").write_text(
        f"state = {{ id = 64 name = \"STATE_64\" provinces = {{ {provinces} }} "
        "history = { owner = POL } }\n", encoding="utf-8")
    item = modgen.generate_pc(_Index(_Playset(tmp_path)))
    text = item.text
    assert balanced(text) and "state = 64" in text
    branch = text.split("state = 64", 1)[1]
    order = re.findall(r"controls_province = (\d+) \} \} "
                       r"add_to_temp_variable = \{ llmb_pc(\d) = (\d+)", branch)
    assert [p for p, _, _ in order][:3] == ["900", "12", "450"]
    # say ROOT holds provinces 12 and 1014 (positions 1 and 17)
    chunks = [0, 0]
    for prov, chunk, bit in order:
        if prov in ("12", "1014"):
            chunks[int(chunk)] += int(bit)
    log = re.search(r'log = "([^"]+)"', branch).group(1)
    line = log.replace("[ROOT.GetTag]", "GER").replace("[THIS.GetID]", "64") \
        .replace("[?llmb_pc0]", str(chunks[0])).replace("[?llmb_pc1]", str(chunks[1]))
    state, tag, bits = mapmodes.parse_pc_line(line)
    assert (state, tag) == (64, "GER")
    assert [i for i, b in enumerate(bits) if b] == [1, 17]


def test_emit_tick_calls_the_pc_effect_and_the_stub_defines_it():
    cadence = (MOD / "common" / "scripted_effects" / "llm_bridge_cadence.txt").read_text(encoding="utf-8")
    assert "llm_bridge_emit_pc" in flat(body(cadence, "llm_bridge_emit_tick"))
    assert body((MOD / modgen.PC_PATH).read_text(encoding="utf-8"), "llm_bridge_emit_pc") == []


# --- reflex conditions ----------------------------------------------------------------------


CASES = {
    "state_controller": ({"state": 64, "tag": "GER"}, "64 = { is_controlled_by = GER }"),
    "state_lost": (64, "64 = { is_owned_by = ROOT NOT = { is_controlled_by = ROOT } }"),
    "state_contested": (64, "64 = { NOT = { is_fully_controlled_by = CONTROLLER } }"),
    "enemy_in_state": (64, "64 = { is_controlled_by = ROOT any_state_division = "
                           "{ OWNER = { has_war_with = ROOT } } }"),
    "own_divisions_in_state_under": ({"state": 64, "n": 3}, "divisions_in_state = { state = 64 size < 3 }"),
    "own_divisions_in_state_over": ({"state": 64, "n": 3}, "divisions_in_state = { state = 64 size > 3 }"),
    "enemy_strength_ratio_over": (0.75, "enemies_strength_ratio > 0.75"),
    "enemy_strength_ratio_under": (0.5, "enemies_strength_ratio < 0.5"),
    "strength_ratio_over": ({"tag": "GER", "ratio": 1.5}, "strength_ratio = { tag = GER ratio > 1.5 }"),
    "strength_ratio_under": ({"tag": "GER", "ratio": 1}, "strength_ratio = { tag = GER ratio < 1 }"),
    "core_enemy_held": (True, "llmb_cond_core_enemy_held = yes"),
    "enemy_in_own_territory": (True, "llmb_cond_enemy_in_own_territory = yes"),
    "front_unguarded": (True, "llmb_cond_front_unguarded = yes"),
    "coast_unguarded": (True, "llmb_cond_coast_unguarded = yes"),          # #577
    "front_with": ("GER", "has_war_with = GER any_controlled_state = { any_neighbor_state = "
                          "{ is_controlled_by = GER } }"),
}


def test_every_condition_has_a_case():
    assert set(CASES) == set(reflex_conditions.CONDITIONS)


@pytest.mark.parametrize("key", sorted(CASES))
def test_condition_compiles(key):
    value, want = CASES[key]
    assert reflex_conditions.trigger(key, value, tags={"GER", "SOV"}) == want
    assert parse(want)


@pytest.mark.parametrize("key,value", [
    ("state_controller", {"state": "x", "tag": "GER"}), ("state_controller", {"state": 1, "tag": "QQQ"}),
    ("state_lost", -3), ("own_divisions_in_state_under", {"state": 1}),
    ("enemy_strength_ratio_over", "lots"), ("core_enemy_held", "yes"), ("nope", 1)])
def test_bad_conditions_are_refused(key, value):
    with pytest.raises(reflex_conditions.ConditionError):
        reflex_conditions.trigger(key, value, tags={"GER", "SOV"})


def test_scripted_conditions_are_defined_in_the_mod():
    text = (MOD / reflex_conditions.SCRIPTED_TRIGGERS_PATH).read_text(encoding="utf-8")
    defined = {k for k, _, v in parse(text) if isinstance(v, list)}
    assert set(reflex_conditions.SCRIPTED.values()) == defined


def test_no_condition_counts_enemy_divisions_in_enemy_land():
    """Fog: enemy divisions are only looked at inside land the country controls."""
    text = (MOD / reflex_conditions.SCRIPTED_TRIGGERS_PATH).read_text(encoding="utf-8")
    for key, (value, _) in CASES.items():
        out = reflex_conditions.trigger(key, value, tags={"GER"})
        if "has_war_with = ROOT }" in out and "any_state_division" in out:
            assert "is_controlled_by = ROOT" in out, key
    enemy_units = body(text, "llmb_cond_enemy_in_own_territory")
    assert enemy_units[0][0] == "any_controlled_state"


def test_every_intel_gate_level_is_a_band_edge():
    """A gate level between two band edges is hidden by floor() although the game shows it
    (0.4, CIVILIAN_MIN_INTEL_TO_SHOW_RAIL_STAUS, was). Range widths are not gates."""
    defines = "\n".join([
        "NIntel = {",
        "\tCIVILIAN_MIN_INTEL_TO_SHOW_RAIL_STAUS = 0.4, -- rail",
        "\tNAVAL_DOMINANCE_INTEL_LOW = 0.4,",
        "\tINTEL_TO_SHOW_TECH_COUNT = { 0.5, 0.3, 0.3, 0.3 },",
        "\tCIVILIAN_PRODUCTION_RANGE_INTEL_MIN = 0.1,",
        "\tCIVILIAN_PRODUCTION_INTEL_RANGE_AT_LOWEST_INTEL = 0.65,",
        "\tDYNAMIC_INTEL_SOURCE_EVENT_MULT_DECAY = 0.985,",
        "}",
    ])
    gates = modlines.intel_gate_values(defines)
    assert set(gates) == {0.4, 0.5, 0.3, 0.1}
    assert all(level in modlines.INTELB_THRESHOLDS for level in gates)
    level = 0.45                                       # the game shows the rail status here
    assert modlines.floor(modlines.band_of(level)) >= 0.4
