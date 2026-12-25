"""#548: the #456 live probe found op 24's click line with ``|click|o24|``, but op 24 keeps one
leaf per province and its marker is the nonce the compiler gave that leaf (``qc84614498a`` in
rehearsal 9). The probe now reads the marker of the leaf a post reaches from the installed op
file (``mb_ops.leaf_markers``) and looks for that line (``mb_ops.click_line``).

The game.log fixture is rehearsal 9's probe game.log (lines 8780-9218, local under
C:/dev/hoi4-rehearse/rehearsal9/probe), and op 24's leaf body for province 3522 is the one the
installed ``llm_bridge_mb_ops_GER.txt`` had, word for word."""

from __future__ import annotations

from pathlib import Path

import pytest

from hoi4_harness import mb_ops

LOG = Path(__file__).parent / "fixtures" / "r9_probe" / "game_log_456.txt"
#: rehearsal 9's installed leaf for province 3522, fortification (game name bunker), count 1
REAL_LEAF = ('64 = { if = { limit = { is_owned_by = GER free_building_slots = { building = bunker '
             'province = 3522 size > 0 include_constructions = yes } } add_building_construction = '
             '{ type = bunker level = 1 province = 3522 instant_build = no } GER = { llmb_r1 = yes } '
             'log = "LLMB|v5|click|qc84614498a" } }')
GAME = {"fortification": "bunker", "coastal_fortification": "coastal_bunker"}
PROVINCES = (3520, 3521, 3522, 3523, 3524)


def _body(tag, order):
    a = order["arguments"]
    name = order["name"]
    if name == "set_front_order":
        return (f'{a["state"]} = {{ set_state_flag = llmb_front_{a["order"]} }} '
                f'log = "LLMB|v5|click|f{a["state"]}{a["order"]}"', 0.0)
    if name == "queue_construction":
        b = a["building"]
        return (f'{a["state"]} = {{ if = {{ limit = {{ is_owned_by = {tag} free_building_slots = {{ '
                f'building = {b} size > 0 }} }} add_building_construction = {{ type = {b} level = 1 '
                f'instant_build = no }} }} }}', 0.0)
    if name == "queue_province_building":
        p, b = int(a["province"]), GAME[a["building"]]
        if (p, b) == (3522, "bunker"):
            return REAL_LEAF, 0.0
        return (f"64 = {{ if = {{ limit = {{ free_building_slots = {{ building = {b} province = {p} "
                f"size > 0 }} }} add_building_construction = {{ type = {b} level = 1 province = {p} }} "
                f'log = "LLMB|v5|click|qx{p}{len(b)}" }} }}', 0.0)
    return 'log = "x"', 0.0


@pytest.fixture
def install(monkeypatch):
    """GER's op file and tables for ops 13, 14 and 24, as install_live writes them (switch on)."""
    monkeypatch.delenv(mb_ops.SCOPE_ARGS_ENV, raising=False)
    tables = mb_ops.Tables(tags=("GER", "POL"), buildings=("infrastructure", "civilian_factory"),
                           states=(62, 64, 219), provinces=PROVINCES,
                           extra={"province.buildings": tuple(GAME)})
    ops = [op for op in mb_ops.core_ops(_body) if op.op in (13, 14, mb_ops.OP_PROVINCE_BUILDING)]
    text = mb_ops.dispatch_text("GER", ops, tables)
    return text, tables, ops


def _markers(install, name: str, args: dict) -> list[str]:
    text, tables, ops = install
    name = next(op.name for op in ops if op.order == name)
    op, values = mb_ops.encode(name, args, ops, tables)
    return mb_ops.leaf_markers(text, "GER", op, values)


def _lines(drop: str | None = None) -> list[str]:
    lines = LOG.read_text(encoding="utf-8").splitlines()
    return [line for line in lines if not (drop and line.endswith(f"|click|{drop}"))]


def test_548_op_24_marker_is_the_leafs_nonce_read_from_the_op_file(install):
    got = _markers(install, "queue_province_building",
                   {"province": 3522, "building": "fortification", "count": 1})
    assert got == ["qc84614498a"]
    other = _markers(install, "queue_province_building",
                     {"province": 3523, "building": "coastal_fortification", "count": 1})
    assert other == ["qx352314"]


def test_548_scope_form_markers_carry_the_cells_value(install):
    assert _markers(install, "set_front_order", {"state": "64", "order": "hold"}) == ["o13|a0=64"]
    assert _markers(install, "queue_construction",
                    {"state": "62", "building": "infrastructure", "count": 1}) == ["o14|a0=62"]


def test_548_click_line_present_in_the_recorded_log_passes(install):
    markers = _markers(install, "queue_province_building",
                       {"province": 3522, "building": "fortification", "count": 1})
    line = mb_ops.click_line(_lines(), markers)
    assert line == "[13:35:56][1939.10.15.08]: LLMB|v5|click|qc84614498a"
    # the old filter finds nothing in the same log: what made rehearsal 9's probe fail
    assert not [x for x in _lines() if "|click|o24|" in x]


def test_548_click_line_absent_from_the_recorded_log_fails(install):
    markers = _markers(install, "queue_province_building",
                       {"province": 3522, "building": "fortification", "count": 1})
    assert mb_ops.click_line(_lines(drop="qc84614498a"), markers) is None
    # another province's click is not taken for this one
    other = _markers(install, "queue_province_building",
                     {"province": 3523, "building": "fortification", "count": 1})
    assert mb_ops.click_line(_lines(), other) is None


def test_548_ops_13_and_14_clicks_are_found_the_same_way(install):
    front = _markers(install, "set_front_order", {"state": "64", "order": "hold"})
    assert mb_ops.click_line(_lines(), front).endswith("|click|o13|a0=64")
    build = _markers(install, "queue_construction",
                     {"state": "62", "building": "infrastructure", "count": 1})
    assert mb_ops.click_line(_lines(), build).endswith("|click|o14|a0=62")
    # a state other than the posted one is not a match
    wrong = _markers(install, "queue_construction",
                     {"state": "64", "building": "infrastructure", "count": 1})
    assert mb_ops.click_line(_lines(), wrong) is None


def test_548_a_post_that_reaches_no_leaf_has_no_markers(install):
    text, _tables, _ops = install
    assert mb_ops.leaf_markers(text, "GER", 99, [0] * mb_ops.NARGS) == []
    assert mb_ops.leaf_markers(text, "SOV", 24, [3522, 1, 1, 0, 0, 0, 0, 0]) == []


def _probe_module():
    """tests/live/test_456_scope_probe.py itself (its tests skip without the rig; its helpers run)."""
    import importlib.util

    path = Path(__file__).parent / "live" / "test_456_scope_probe.py"
    spec = importlib.util.spec_from_file_location("probe_456_for_548", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("present", [True, False])
def test_548_the_live_probes_own_post_check_over_the_recorded_log(install, monkeypatch, tmp_path, present):
    """The probe's ``_post`` with the game replaced by rehearsal 9's recorded game.log: the click
    lines the post printed are fed to the channel as memchannel's reader would."""
    from types import SimpleNamespace

    probe = _probe_module()
    text, tables, ops = install
    channel = SimpleNamespace(clicks=["[13:30:00][1939.10.01.00]: LLMB|v5|click|qc84614498a"])
    rig = {"session": SimpleNamespace(channels={"GER": channel}), "tag": "GER",
           "tables": mb_ops.with_op_tables(tables, ops), "op_table": mb_ops.op_table(ops), "ops": text,
           "error_log": tmp_path / "error.log"}
    recorded = [x for x in _lines(None if present else "qc84614498a") if "LLMB|v5|click|" in x]

    def run_stage(_session, stage, tag, order):
        channel.clicks.extend(recorded)
        return {"stage": stage, "tag": tag, "passed": True}

    monkeypatch.setattr(probe.memchannel, "run_stage", run_stage)
    report = probe._post(rig, {"name": "queue_province_building",
                               "arguments": {"province": 3522, "building": "fortification", "count": 1}},
                         mb_ops.OP_PROVINCE_BUILDING, 3522)
    assert report["markers"] == ["qc84614498a"]
    if present:
        assert report["click"] == ["[13:35:56][1939.10.15.08]: LLMB|v5|click|qc84614498a"]
    else:
        # the same nonce printed before the post (the stale line in the channel) does not count
        assert report["click"] is None
