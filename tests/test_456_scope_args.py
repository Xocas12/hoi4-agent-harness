"""#456: with HOI4_MB_SCOPE_ARGS=1, ops 13, 14 and 24 read their state (and op 24 its province and
the province's state) from the mailbox cells as a scope: one leaf per other argument instead of one
per id. Off by default. Every post runs what the per-id leaf ran, with the id read from its cell:
checked in the fake game's VM against the per-id leaves the same compiler built."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from hoi4_harness import mb_ops
from hoi4_harness.modcontext.script import parse
from test_438_mb_ops_shrink import TraceVM, _run

INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
PLAN = {"rules": [{"id": "opening", "do": [
    {"name": "production_target", "arguments": {"equipment": "infantry_equipment_1", "factories": 45}}]}]}
SCOPED_OPS = (13, 14, mb_ops.OP_PROVINCE_BUILDING)
#: synthetic provinces and the states they are in
PROVINCE_STATE = {101: 1, 102: 1, 103: 2, 104: 64, 105: 64, 106: 219}


def _fake_body(tag, order):
    a = order["arguments"]
    name = order["name"]
    if name == "set_front_order":
        return (f'{a["state"]} = {{ set_state_flag = llmb_front_{a["order"]} }} '
                f'log = "LLMB|v5|click|f{a["state"]}{a["order"]}"', 0.0)
    if name == "queue_construction":
        return (f'{a["state"]} = {{ add_building_construction = {{ type = {a["building"]} level = 1 }} '
                f'log = "LLMB|v5|click|c{a["state"]}" }}', 0.0)
    if name == "queue_province_building":
        p, b = a["province"], a["building"]
        return (f"{PROVINCE_STATE[int(p)]} = {{ if = {{ limit = {{ free_building_slots = {{ building = {b} "
                f"province = {p} size > 0 }} }} add_building_construction = {{ type = {b} level = 1 "
                f'province = {p} }} log = "LLMB|v5|click|p{p}{len(b)}" }} }}', 0.0)
    return 'log = "x"', 0.0


def _tables(scope: bool) -> mb_ops.Tables:
    extra = {"province.buildings": ("bunker", "coastal_bunker", "naval_base")}
    if scope:
        extra[mb_ops.PROVINCE_STATE_TABLE] = tuple(f"{p}\t{s}" for p, s in PROVINCE_STATE.items())
    return mb_ops.Tables(tags=("GER", "POL"), buildings=("civilian_factory", "military_factory"),
                         states=(1, 2, 64, 219), provinces=tuple(PROVINCE_STATE), extra=extra)


def _ops(monkeypatch, scope: bool) -> list[mb_ops.LiveOp]:
    monkeypatch.setenv(mb_ops.SCOPE_ARGS_ENV, "1" if scope else "0")
    return [op for op in mb_ops.core_ops(_fake_body) if op.op in SCOPED_OPS]


def _norm(trace, ident: int | None = None, state: int | None = None, province: bool = False) -> str:
    text = repr(trace)
    text = re.sub(r"click\|[^'\"]*", "click|M", text)
    if ident is not None:
        text = text.replace("var:ROOT.llmb_mb_a0", str(ident))
        if province:
            text = text.replace("'var:llmb_mb_a3'", f"'{state}'")
        else:
            text = text.replace("'var:llmb_mb_a0'", f"'{ident}'")
    return text


def scope_walk(tag: str, text_on: str, grids_off: dict, tables_on: mb_ops.Tables, ops) -> tuple[int, list]:
    """Every (id, other arguments) the per-id dispatch had, run through the scope dispatch with
    the id in its cell (and op 24's a3 from encode's province.state table) against the per-id
    leaf, the id written back where the scope form reads its cell."""
    vm = TraceVM([mb_ops.dispatch_tags_text([tag]), text_on])
    by_op = {op.op: op for op in ops}
    checked, bad = 0, []
    for number in SCOPED_OPS:
        slots, grid = grids_off[number]
        op = by_op[number]
        for key, leaf in grid.items():
            cells = {"llmb_mb_op": number}
            cells.update({f"llmb_mb_a{s}": v for s, v in zip(slots, key, strict=True)})
            if op.repeat:
                cells[f"llmb_mb_a{mb_ops._arg_slot(op, op.repeat)}"] = 1
            province = number == mb_ops.OP_PROVINCE_BUILDING
            state = None
            if province:
                state = tables_on.province_state(key[0])
                cells["llmb_mb_a3"] = state
            got = _run(vm, tag, cells, call=f"llm_bridge_mb_ops_{tag}")
            want = _run(vm, tag, cells, nodes=parse(leaf) if leaf else [])
            checked += 1
            if _norm(got, key[0], state, province) != _norm(want):
                bad.append((op.name, key, got, want))
    return checked, bad


def _both(monkeypatch):
    off_ops = _ops(monkeypatch, False)
    grids: dict = {}
    off = mb_ops.dispatch_text("GER", off_ops, _tables(False), grids=grids)
    on_ops = _ops(monkeypatch, True)
    on = mb_ops.dispatch_text("GER", on_ops, _tables(True))
    return off_ops, off, grids, on_ops, on


def test_456_the_switch_is_off_by_default_and_off_writes_the_per_id_tree(monkeypatch):
    monkeypatch.delenv(mb_ops.SCOPE_ARGS_ENV, raising=False)
    assert not mb_ops.scope_args_on()
    ops = [op for op in mb_ops.core_ops(_fake_body) if op.op in SCOPED_OPS]
    assert not any(a.scope for op in ops for a in op.args_schema)
    assert [a.name for a in ops[-1].args_schema] == ["province", "building", "count"]
    text = mb_ops.dispatch_text("GER", ops, _tables(False))
    assert "var:" not in text and "llmb_mb_a3" not in text
    assert text.count("check_variable = { llmb_mb_a0 = 219 }") == 2        # ops 13 and 14, per id


def test_456_with_the_switch_each_op_is_one_leaf_per_other_argument(monkeypatch):
    _off_ops, off, _grids, on_ops, on = _both(monkeypatch)
    assert "check_variable = { llmb_mb_a0 = 219 }" not in on
    assert on.count("var:llmb_mb_a0 = {") == 9 + 2                  # front orders + buildings
    assert on.count("var:llmb_mb_a3 = {") == 3                      # province buildings
    assert on.count("province = var:ROOT.llmb_mb_a0") == 2 * 3
    assert on.count("if = { limit = { check_variable = { llmb_mb_a0 > 0 } }") == 9 + 2
    assert on.count("check_variable = { llmb_mb_a0 > 0 } check_variable = { llmb_mb_a3 > 0 }") == 3
    # the marker reads the country's cell (ROOT): op 24's sits inside the state's scope
    assert 'log = "LLMB|v5|click|o13|a0=[?ROOT.llmb_mb_a0]"' in on
    assert 'log = "LLMB|v5|click|o24|a0=[?ROOT.llmb_mb_a0]"' in on
    assert "[?llmb_mb_a" not in on
    assert len(on) < len(off) / 2


def test_456_every_post_runs_the_per_id_body_synthetic(monkeypatch):
    _off_ops, _off, grids, on_ops, on = _both(monkeypatch)
    checked, bad = scope_walk("GER", on, grids, _tables(True), on_ops)
    assert bad == [], bad[:2]
    assert checked == 4 * 9 + 4 * 2 + 6 * 3


def test_456_the_walk_detects_a_wrong_scope(monkeypatch):
    _off_ops, _off, grids, on_ops, on = _both(monkeypatch)
    broken = on.replace("var:llmb_mb_a3 = {", "var:llmb_mb_a0 = {", 1)
    _checked, bad = scope_walk("GER", broken, grids, _tables(True), on_ops)
    assert bad and {row[0] for row in bad} == {"province_building"}


def test_456_encode_fills_a3_and_still_refuses_ids_outside_the_table(monkeypatch):
    ops = _ops(monkeypatch, True)
    t = _tables(True)
    assert mb_ops.encode("province_building", {"province": 104, "building": "naval_base", "count": 2},
                         ops, t) == (24, [104, 3, 2, 64, 0, 0, 0, 0])
    with pytest.raises(mb_ops.OpError, match="not in the live table"):
        mb_ops.encode("province_building", {"province": 999, "building": "bunker", "count": 1}, ops, t)
    with pytest.raises(mb_ops.OpError, match="not in the live table"):
        mb_ops.encode("front_order", {"state": 65, "order": "push"}, ops, t)
    with pytest.raises(mb_ops.OpError, match="no state"):
        mb_ops.encode("province_building", {"province": 104, "building": "bunker", "count": 1}, ops,
                      _tables(False))
    # the installed op table round-trips: encode_installed fills a3 the same way
    table = mb_ops.op_table(ops)
    assert mb_ops.encode_installed("province_building", {"province": 101, "building": "bunker", "count": 1},
                                   t, table) == (24, [101, 1, 1, 1, 0, 0, 0, 0])


def test_456_a_body_that_names_its_id_elsewhere_keeps_one_leaf_per_id(monkeypatch):
    def body(tag, order):
        a = order["arguments"]
        if order["name"] == "set_front_order":
            return f'{a["state"]} = {{ set_state_flag = llmb_x }} log = "state {a["state"]}"', 0.0
        return _fake_body(tag, order)
    monkeypatch.setenv(mb_ops.SCOPE_ARGS_ENV, "1")
    ops = [op for op in mb_ops.core_ops(body) if op.op == 13]
    text = mb_ops.dispatch_text("GER", ops, _tables(True))
    assert "var:" not in text and "check_variable = { llmb_mb_a0 = 219 }" in text


def test_456_a_domain_narrower_than_the_table_keeps_one_leaf_per_id(monkeypatch):
    """encode accepts every state of the table; the scope form would run for all of them, so it
    is written only when the leaves cover the whole table."""
    ops = _ops(monkeypatch, True)
    text = mb_ops.dispatch_text("GER", [op for op in ops if op.op == 13], _tables(True), states=[1, 2])
    assert "var:" not in text and "check_variable = { llmb_mb_a0 = 2 }" in text


def test_456_op_24_keeps_one_leaf_per_id_when_its_state_is_not_the_tables(monkeypatch):
    ops = _ops(monkeypatch, True)
    t = _tables(True)
    wrong = {p: (1 if s != 1 else 2) for p, s in PROVINCE_STATE.items()}
    t.extra[mb_ops.PROVINCE_STATE_TABLE] = tuple(f"{p}\t{s}" for p, s in wrong.items())
    text = mb_ops.dispatch_text("GER", [op for op in ops if op.op == 24], t)
    assert "var:" not in text


# --- the real playset (install-gated) -----------------------------------------------------------


@pytest.fixture(scope="module", params=[("GER", "POL"), ("SOV", "GER")], ids=["GER", "SOV"])
def ger_both(request):
    if not INSTALL.exists():
        pytest.skip("needs the HOI4 install (read only)")
    from hoi4_harness import baked

    mp = pytest.MonkeyPatch()
    try:
        tag, person = request.param
        channel = baked.offline_channel(INSTALL, tag)
        baked.use_channel(tag, channel)
        out = {}
        for scope in (False, True):
            mp.setenv(mb_ops.SCOPE_ARGS_ENV, "1" if scope else "0")
            tables, domains = mb_ops.live_tables(channel.index, tag, plan=PLAN, person=person,
                                                 first=[person])
            ops = [op for op in mb_ops.all_ops(mb_ops.baked_body_fn(channel)) if op.op in SCOPED_OPS]
            grids: dict = {}
            text = mb_ops.dispatch_text(tag, ops, mb_ops.with_op_tables(tables, ops),
                                        domains={"province": domains["province"]}, subs={}, grids=grids)
            out[scope] = (ops, tables, text, grids)
        out["tag"] = tag
        return out
    finally:
        mp.undo()


def test_456_every_post_runs_the_per_id_body_ger(ger_both):
    _ops_off, _t, off, grids = ger_both[False]
    ops_on, tables_on, on, _g = ger_both[True]
    assert "var:llmb_mb_a0 = {" in on and "var:llmb_mb_a3 = {" in on
    tag = ger_both["tag"]
    checked, bad = scope_walk(tag, on, grids, tables_on, ops_on)
    assert bad == [], bad[:2]
    assert checked > 20_000
    print(f"{tag} ops 13, 14, 24: {len(off.encode()) / 1e6:.2f} MB per id, "
          f"{len(on.encode()) / 1e6:.2f} MB scoped")
