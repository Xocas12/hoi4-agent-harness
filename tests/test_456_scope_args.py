"""#456: with HOI4_MB_SCOPE_ARGS=1, ops 13 and 14 read their state from the mailbox cell as a scope:
one leaf per other argument instead of one per id. On by default (0 turns it off). Op 24 keeps one leaf per
province with the switch on too: rehearsal 8 showed 1.20 takes no variable for ``province =``
(error.log "Malformed token: var:ROOT.llmb_mb_a0"), and the fake VM now rejects that form the same
way. Every post runs what the per-id leaf ran, with the id read from its cell: checked in the fake
game's VM against the per-id leaves the same compiler built."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from hoi4_harness import mb_ops
from hoi4_harness.fakememgame import Country, FakeMemory, ScriptVM, load_errors
from hoi4_harness.modcontext.script import parse
from test_438_mb_ops_shrink import TraceVM, _run

INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
PLAN = {"rules": [{"id": "opening", "do": [
    {"name": "production_target", "arguments": {"equipment": "infantry_equipment_1", "factories": 45}}]}]}
SCOPED_OPS = (13, 14)
ALL_OPS = (13, 14, mb_ops.OP_PROVINCE_BUILDING)
#: synthetic provinces and the states they are in
PROVINCE_STATE = {101: 1, 102: 1, 103: 2, 104: 64, 105: 64, 106: 219}


def _fake_body(tag, order):
    """Bodies of the shapes the baked compiler writes (console._plan_construction and
    _plan_province_building with guards on): op 14's has no marker of its own."""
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
        p, b = a["province"], a["building"]
        return (f"{PROVINCE_STATE[int(p)]} = {{ if = {{ limit = {{ free_building_slots = {{ building = {b} "
                f"province = {p} size > 0 }} }} add_building_construction = {{ type = {b} level = 1 "
                f'province = {p} }} log = "LLMB|v5|click|p{p}{len(b)}" }} }}', 0.0)
    return 'log = "x"', 0.0


def _tables() -> mb_ops.Tables:
    extra = {"province.buildings": ("fortification", "coastal_fortification", "naval_base")}
    return mb_ops.Tables(tags=("GER", "POL"), buildings=("civilian_factory", "military_factory"),
                         states=(1, 2, 64, 219), provinces=tuple(PROVINCE_STATE), extra=extra)


def _ops(monkeypatch, scope: bool, numbers=ALL_OPS) -> list[mb_ops.LiveOp]:
    monkeypatch.setenv(mb_ops.SCOPE_ARGS_ENV, "1" if scope else "0")
    return [op for op in mb_ops.core_ops(_fake_body) if op.op in numbers]


def _norm(trace, ident: int | None = None) -> str:
    text = repr(trace)
    text = re.sub(r"click\|[^'\"]*", "click|M", text)
    if ident is not None:
        text = text.replace("'var:llmb_mb_a0'", f"'{ident}'")
    return text


def scope_walk(tag: str, text_on: str, grids_off: dict, ops) -> tuple[int, list]:
    """Every (id, other arguments) the per-id dispatch had, run through the scope dispatch with
    the id in its cell against the per-id leaf, the id written back where the scope form reads
    its cell."""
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
            got = _run(vm, tag, cells, call=f"llm_bridge_mb_ops_{tag}")
            want = _run(vm, tag, cells, nodes=parse(leaf) if leaf else [])
            checked += 1
            if _norm(got, key[0]) != _norm(want):
                bad.append((op.name, key, got, want))
    return checked, bad


def _both(monkeypatch):
    """The per-id file (switch off), and with the switch on the scope file and the per-id leaves
    it was built from (``grids``: op 14's carry the marker only with the switch on)."""
    off = mb_ops.dispatch_text("GER", _ops(monkeypatch, False), _tables())
    on_ops = _ops(monkeypatch, True)
    grids: dict = {}
    on = mb_ops.dispatch_text("GER", on_ops, _tables(), grids=grids)
    return off, grids, on_ops, on


def test_456_the_switch_is_on_by_default(monkeypatch):
    monkeypatch.delenv(mb_ops.SCOPE_ARGS_ENV, raising=False)
    assert mb_ops.scope_args_on()
    monkeypatch.setenv(mb_ops.SCOPE_ARGS_ENV, "1")
    assert mb_ops.scope_args_on()
    monkeypatch.setenv(mb_ops.SCOPE_ARGS_ENV, "0")
    assert not mb_ops.scope_args_on()


def test_456_off_writes_the_per_id_tree(monkeypatch):
    monkeypatch.setenv(mb_ops.SCOPE_ARGS_ENV, "0")
    ops = [op for op in mb_ops.core_ops(_fake_body) if op.op in ALL_OPS]
    assert not any(a.scope for op in ops for a in op.args_schema)
    text = mb_ops.dispatch_text("GER", ops, _tables())
    assert "var:" not in text and "llmb_mb_a3" not in text
    assert text.count("check_variable = { llmb_mb_a0 = 219 }") == 2        # ops 13 and 14, per id


def test_456_with_the_switch_ops_13_and_14_are_one_leaf_per_other_argument(monkeypatch):
    off, _grids, _on_ops, on = _both(monkeypatch)
    assert on.count("var:llmb_mb_a0 = {") == 12 + 2                 # front orders + buildings
    assert on.count("if = { limit = { check_variable = { llmb_mb_a0 > 0 } }") == 12 + 2
    assert 'log = "LLMB|v5|click|o13|a0=[?ROOT.llmb_mb_a0]"' in on
    assert 'log = "LLMB|v5|click|o14|a0=[?ROOT.llmb_mb_a0]"' in on
    assert "[?llmb_mb_a" not in on
    assert len(on) < len(off)


def test_456_op_24_keeps_one_leaf_per_province_with_the_switch_on(monkeypatch):
    """Rehearsal 8: ``province = var:ROOT.llmb_mb_a0`` was "Malformed token" in error.log."""
    ops = _ops(monkeypatch, True, (mb_ops.OP_PROVINCE_BUILDING,))
    assert [a.name for a in ops[0].args_schema] == ["province", "building", "count"]
    assert not any(a.scope for a in ops[0].args_schema)
    text = mb_ops.dispatch_text("GER", ops, _tables())
    assert "var:" not in text and "llmb_mb_a3" not in text
    assert all(f"check_variable = {{ llmb_mb_a0 = {p} }}" in text for p in PROVINCE_STATE)
    assert re.findall(r"province = (\S+)", text) and all(
        v.isdigit() for v in re.findall(r"province = (\S+)", text))
    vm = ScriptVM(FakeMemory(seed=1, heap_size=1 << 20, noise_regions=0),
                  [mb_ops.dispatch_tags_text(["GER"]), text])
    assert vm.errors == []


def test_456_the_fake_vm_rejects_a_variable_province_as_the_game_did():
    """The form rehearsal 8 wrote (mb_ops_GER.txt line 29692) and the two error.log lines it gave."""
    rejected = ("var:llmb_mb_a3 = { if = { limit = { is_owned_by = GER free_building_slots = { building = "
                "bunker province = var:ROOT.llmb_mb_a0 size > 0 include_constructions = yes } } "
                "add_building_construction = { type = bunker level = 1 province = var:ROOT.llmb_mb_a0 "
                "instant_build = no } } }")
    errors = load_errors(parse(f"x = {{ {rejected} }}"))
    assert "Malformed token: var:ROOT.llmb_mb_a0" in errors
    assert "Province id is required for building type: bunker" in errors
    vm = ScriptVM(FakeMemory(seed=1, heap_size=1 << 20, noise_regions=0), [f"x = {{ {rejected} }}"])
    assert vm.errors
    # the literal form and a state scope from a variable load clean (op 13 ran live with one)
    assert load_errors(parse("x = { 64 = { add_building_construction = { type = bunker level = 1 "
                             "province = 9580 } } var:llmb_mb_a0 = { set_state_flag = f } }")) == []


def test_456_a_leaf_naming_a_province_is_never_put_in_the_scope_form(monkeypatch):
    """Even an op whose argument is marked scope keeps one leaf per id when its body names a
    province: the scope form would put a variable in ``province =``."""
    from dataclasses import replace

    op = _ops(monkeypatch, True, (mb_ops.OP_PROVINCE_BUILDING,))[0]
    marked = replace(op, args_schema=(replace(op.args_schema[0], scope=True), *op.args_schema[1:]))
    text = mb_ops.dispatch_text("GER", [marked], _tables())
    assert "var:" not in text and load_errors(parse(text)) == []


def test_456_every_post_runs_the_per_id_body_synthetic(monkeypatch):
    _off, grids, on_ops, on = _both(monkeypatch)
    checked, bad = scope_walk("GER", on, grids, on_ops)
    assert bad == [], bad[:2]
    assert checked == 4 * 12 + 4 * 2


def test_456_the_walk_detects_a_wrong_scope(monkeypatch):
    _off, grids, on_ops, on = _both(monkeypatch)
    broken = on.replace("var:llmb_mb_a0 = {", "var:llmb_mb_a1 = {", 1)
    _checked, bad = scope_walk("GER", broken, grids, on_ops)
    assert bad


def test_456_encode_still_refuses_ids_outside_the_table(monkeypatch):
    ops = _ops(monkeypatch, True)
    t = _tables()
    assert mb_ops.encode("province_building", {"province": 104, "building": "naval_base", "count": 2},
                         ops, t) == (24, [104, 3, 2, 0, 0, 0, 0, 0])
    with pytest.raises(mb_ops.OpError, match="not in the live table"):
        mb_ops.encode("province_building", {"province": 999, "building": "fortification", "count": 1},
                      ops, t)
    with pytest.raises(mb_ops.OpError, match="not in the live table"):
        mb_ops.encode("front_order", {"state": 65, "order": "push"}, ops, t)


def test_456_a_body_that_names_its_id_elsewhere_keeps_one_leaf_per_id(monkeypatch):
    def body(tag, order):
        a = order["arguments"]
        if order["name"] == "set_front_order":
            return f'{a["state"]} = {{ set_state_flag = llmb_x }} log = "state {a["state"]}"', 0.0
        return _fake_body(tag, order)
    monkeypatch.setenv(mb_ops.SCOPE_ARGS_ENV, "1")
    ops = [op for op in mb_ops.core_ops(body) if op.op == 13]
    text = mb_ops.dispatch_text("GER", ops, _tables())
    assert "var:" not in text and "check_variable = { llmb_mb_a0 = 219 }" in text


def test_456_a_domain_narrower_than_the_table_keeps_one_leaf_per_id(monkeypatch):
    """encode accepts every state of the table; the scope form would run for all of them, so it
    is written only when the leaves cover the whole table."""
    ops = _ops(monkeypatch, True, (13,))
    text = mb_ops.dispatch_text("GER", ops, _tables(), states=[1, 2])
    assert "var:" not in text and "check_variable = { llmb_mb_a0 = 2 }" in text


# --- op 14's ack: ok=1 only when a level was queued -----------------------------------------------


class StateVM(ScriptVM):
    """The fake VM plus the state scopes op 14 runs in: ``<id> = { }`` and ``var:llmb_mb_aN = { }``
    (the id read from the country's cell), ``<TAG> = { }``, ``is_owned_by`` and
    ``free_building_slots`` (a state has a free slot when it is in ``free``), and
    ``add_building_construction`` (recorded in ``queued``)."""

    def __init__(self, texts, free: set[int]):
        super().__init__(FakeMemory(seed=5, heap_size=1 << 20, noise_regions=0), texts)
        self.free = free
        self.queued: list[tuple[int, str]] = []
        self.root: Country | None = None

    def run(self, tag: str, effect: str) -> None:
        self.root = self.countries[tag]
        super().run(tag, effect)

    def _state(self, key: str) -> Country | None:
        if key.isdigit():
            return Country(f"#{key}")
        if key.startswith("var:"):
            return Country(f"#{int(self.get(self.root, key[4:]))}")
        return None

    def _effect(self, scope, key, op, value) -> None:
        if isinstance(value, list) and key and self._state(key) is not None:
            self._block(self._state(key), value)
            return
        if isinstance(value, list) and key in self.countries:
            self._block(self.countries[key], value)
            return
        if key == "add_building_construction":
            fields = {k: v for k, _o, v in value}
            self.queued.append((int(scope.tag[1:]), fields["type"]))
            return
        super()._effect(scope, key, op, value)

    def _trigger(self, scope, key, op, value) -> bool:
        if key == "is_owned_by":
            return True
        if key == "free_building_slots":
            return scope.tag.startswith("#") and int(scope.tag[1:]) in self.free
        return super()._trigger(scope, key, op, value)

    def _expand(self, scope, text: str) -> str:
        return super()._expand(self.root, text.replace("[?ROOT.", "[?"))


@pytest.mark.parametrize("scope", [True, False], ids=["scope", "per-id-fallback"])
@pytest.mark.parametrize("free", [True, False], ids=["free-slot", "no-slot"])
def test_456_op_14_acks_ok_1_only_when_a_level_was_queued(monkeypatch, scope, free):
    """Rehearsal 8: op 14 set ok=1 before entering the state's scope, so its ack proved nothing.
    With the switch on the marker sits after add_building_construction, inside the scope and the
    slot guard: in the scope form, and in the per-state tree the op falls back to when the scope
    form does not fit (here a domain narrower than the table)."""
    ops = _ops(monkeypatch, True, (14,))
    text = mb_ops.dispatch_text("GER", ops, _tables(), states=None if scope else [1, 2, 64])
    assert ("var:llmb_mb_a0 = {" in text) == scope
    vm = StateVM([mb_ops.dispatch_tags_text(["GER"]), text], free={64} if free else set())
    assert vm.errors == []
    vm.countries["GER"] = country = Country("GER")
    op, cells = mb_ops.encode("construction", {"state": 64, "building": "military_factory", "count": 2},
                              ops, _tables())
    vm.set(country, "llmb_mb_op", op)
    for i, value in enumerate(cells):
        vm.set(country, f"llmb_mb_a{i}", value)
    vm.run("GER", "llm_bridge_mb_ops_GER")
    clicks = [line for line in vm.log if "|click|" in line]
    if free:
        assert vm.get(country, "llmb_mb_ok") == mb_ops.OK_RAN
        assert vm.queued == [(64, "military_factory")] * 2
        assert len(clicks) == 2
        if scope:
            assert all(line.endswith("click|o14|a0=64") for line in clicks), clicks
    else:
        assert vm.get(country, "llmb_mb_ok") == mb_ops.OK_GUARD
        assert vm.queued == [] and clicks == []


def test_456_op_14_is_unmarked_with_the_switch_off(monkeypatch):
    """Off, the per-state tree shares its bodies as scripted effects; a marked body is not
    shared, and SOV's file grew from 11.76 to 14.04 MB with markers (over the 12 MB budget)."""
    text = mb_ops.dispatch_text("GER", _ops(monkeypatch, False, (14,)), _tables(), subs={})
    assert "|click|" not in text


def test_456_op_14_keeps_a_marker_the_body_already_has():
    body = '64 = { add_building_construction = { type = x level = 1 } log = "LLMB|v5|click|abc" }'
    assert mb_ops._mark_construction(body, {"state": 64}) == body


# --- the real playset (install-gated) -----------------------------------------------------------


#: The states the per-state form is built for here (#1356: all of them is over MAX_LEAVES).
PER_ID_STATES = tuple(range(1, 401))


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
            ops = [op for op in mb_ops.all_ops(mb_ops.baked_body_fn(channel)) if op.op in ALL_OPS]
            grids: dict = {}
            # #1356: one leaf per state and building is over MAX_LEAVES since queue_construction
            # takes every building of the screen, so the per-state form is walked for part of the
            # states (the scope form covers all of them in one leaf per building)
            states = None if scope else PER_ID_STATES
            text = mb_ops.dispatch_text(tag, ops, mb_ops.with_op_tables(tables, ops), states=states,
                                        domains={"province": domains["province"]}, subs={}, grids=grids)
            out[scope] = (ops, tables, text, grids)
        out["tag"] = tag
        return out
    finally:
        mp.undo()


def test_456_every_post_runs_the_per_id_body_ger(ger_both):
    _ops_off, _t, off, _g = ger_both[False]
    ops_on, _tables_on, on, grids = ger_both[True]
    assert "var:llmb_mb_a0 = {" in on and "var:llmb_mb_a3" not in on
    assert 'click|o14|a0=[?ROOT.llmb_mb_a0]"' in on
    assert load_errors(parse(on)) == [] and load_errors(parse(off)) == []
    tag = ger_both["tag"]
    checked, bad = scope_walk(tag, on, grids, ops_on)
    assert bad == [], bad[:2]
    assert checked > 5_000
    print(f"{tag} ops 13, 14, 24: {len(off.encode()) / 1e6:.2f} MB per id, "
          f"{len(on.encode()) / 1e6:.2f} MB with 13 and 14 scoped")
