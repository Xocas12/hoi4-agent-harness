"""#438: the live op tables are smaller (no indentation, llmb_r1/llmb_r2 ok-sets, a two-argument
op whose leaves decompose written as two trees in sequence) and every post still runs exactly the
body the compiler built for it. The equivalence is checked by running the generated dispatch in
the fake game's script VM for every op and every argument combination."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from hoi4_harness import mb_ops, modgen
from hoi4_harness.fakememgame import MOD, Country, FakeMemory, ScriptVM
from hoi4_harness.modcontext.script import parse


@pytest.fixture(scope="module", autouse=True)
def _per_id_tree():
    """This file walks the per-state tree; the scope form (on by default, #456) has its own walk
    in test_456_scope_args.py."""
    mp = pytest.MonkeyPatch()
    mp.setenv(mb_ops.SCOPE_ARGS_ENV, "0")
    yield
    mp.undo()

INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
PLAN = {"rules": [{"id": "opening", "do": [
    {"name": "production_target", "arguments": {"equipment": "infantry_equipment_1", "factories": 45}}]}]}
_DISPATCH_VAR = re.compile(r"llmb_mb_(op|a\d)$")


class TraceVM(ScriptVM):
    """The fake game's VM, recording what a run executes: every effect (a call to a mod's own
    scripted effect is followed into its body) and every ``if``/``else_if``/``else`` node of a body
    (the dispatch's own branch nodes, whose limits only compare llmb_mb_op / llmb_mb_aN, are not
    recorded: they are the part that changed)."""

    def __init__(self, texts):
        super().__init__(FakeMemory(), texts)
        self.trace: list = []

    @staticmethod
    def _dispatch_node(value) -> bool:
        limit = next((v for k, _o, v in value if k == "limit"), None)
        if not limit:
            return False
        for key, _o, inner in limit:
            if key != "check_variable":
                return False
            names = [k for k, _o2, _v in inner if k]
            if len(names) != 1 or not _DISPATCH_VAR.match(names[0]):
                return False
        return True

    def _block(self, country, nodes):
        chain_done = None
        chain_dispatch = False                   # this chain is the dispatch's (its else too)
        for key, op, value in nodes:
            if key in ("if", "else_if", "else"):
                if key == "if":
                    chain_done = False
                    chain_dispatch = self._dispatch_node(value)
                if not chain_dispatch:
                    self.trace.append((key, _norm(value)))
                if chain_done:
                    continue
                limit = next((v for k, _, v in value if k == "limit"), None) if key != "else" else None
                if key == "else" or self._all(country, limit or []):
                    chain_done = True
                    self._block(country, [n for n in value if n[0] != "limit"])
                continue
            chain_done = None
            self._effect(country, key, op, value)

    def _effect(self, country, key, op, value):
        if not (op == "=" and value == "yes" and key in self.effects):
            self.trace.append((key, op, _norm(value)))
        super()._effect(country, key, op, value)


_R = {ok: (repr(parse(f"llmb_r{ok} = yes")[0]), repr(parse(f"set_variable = {{ llmb_mb_ok = {ok} }}")[0]))
      for ok in (1, 2)}


def _norm(value) -> str:
    """A node's value as text, with a nested ``llmb_rN = yes`` read as the set_variable it is."""
    text = repr(value)
    for short, long in _R.values():
        text = text.replace(short, long)
    return text


def _run(vm: TraceVM, tag: str, cells: dict[str, int], call=None, nodes=None):
    """One run from a fresh country (political power, flags and variables as at the start), so
    what an earlier run spent or set cannot steer this one."""
    country = vm.countries[tag] = Country(tag)
    for name in ("llmb_mb_op", *(f"llmb_mb_a{i}" for i in range(mb_ops.NARGS))):
        vm.set(country, name, cells.get(name, 0))
    vm.set(country, "llmb_mb_ok", 0)
    vm.trace = []
    vm.temps = {}
    if call:
        vm._call(country, call)
    else:
        vm._block(country, nodes or [])
    return vm.trace, vm.get(country, "llmb_mb_ok")


def walk(tag: str, text: str, grids: dict, ops) -> tuple[int, list]:
    """Every combination in each op's grid, and each branching argument one past either end of
    its range: the dispatch's run against the leaf's own. Returns (posts checked, mismatches)."""
    vm = TraceVM([mb_ops.dispatch_tags_text([tag]), text])
    by_op = {op.op: op for op in ops}
    checked, bad = 0, []
    for number, (slots, grid) in sorted(grids.items()):
        op = by_op[number]
        fixed = {}
        if op.repeat:
            fixed[f"llmb_mb_a{mb_ops._arg_slot(op, op.repeat)}"] = 1
        posts = [(key, grid[key]) for key in grid]
        if grid:
            first = next(iter(grid))
            for j, _slot in enumerate(slots):
                seen = sorted({key[j] for key in grid})
                for outside in (seen[0] - 1, seen[-1] + 1):
                    key = (*first[:j], outside, *first[j + 1:])
                    if key not in grid:
                        posts.append((key, None))
        for key, leaf in posts:
            cells = {"llmb_mb_op": number, **fixed}
            cells.update({f"llmb_mb_a{slot}": value for slot, value in zip(slots, key, strict=True)})
            got = _run(vm, tag, cells, call=f"llm_bridge_mb_ops_{tag}")
            want = _run(vm, tag, cells, nodes=parse(leaf) if leaf else [])
            checked += 1
            if got != want:
                bad.append((op.name, key, got, want))
    return checked, bad


# --- a synthetic op set: every leaf shape the dispatch writes -----------------------------------


def _tables() -> mb_ops.Tables:
    return mb_ops.Tables(tags=("ENG", "GER", "SOV", "FIN"), technologies=tuple(f"t{i}" for i in range(9)),
                         laws=("war_economy", "total_mobilisation"), equipment=("infantry_equipment",),
                         buildings=("civilian_factory", "military_factory"),
                         diplomacy=("guarantee", "leave_faction", "improve_relations"),
                         states=(1, 2, 64, 219, 220, 221),
                         extra={"x.kinds": tuple(f"k{i}" for i in range(7)),
                                "x.levels": ("lo", "mid", "hi")})


def _fake_body(tag, order):
    args = order["arguments"]
    name = order["name"]
    if name == "set_front_order":      # state-scoped, the same inner body for every state (a sub)
        flag = f'llmb_front_{args["order"]}_on_this_state_padding_to_sixty'
        return (f'{args["state"]} = {{ set_state_flag = {flag} }}'
                f' log = "LLMB|v5|click|f{args["order"]}"', 0.0)
    if name == "queue_construction":   # the marker inside the state's scope: ok through GER = { }
        return (f'{args["state"]} = {{ llmb_build_{args["building"]} = yes '
                f'log = "LLMB|v5|click|c{args["state"]}" }}', 0.0)
    if name == "diplomacy_act" and args["action"] == "leave_faction" and args["target"] == "FIN":
        raise ValueError("refused")
    if name == "set_ai_directive":     # head(target) + tail(directive), as the real compiler writes
        return f"llm_bridge_select_{args['target']} = yes\nllm_bridge_raise_{args['directive']} = yes", 0.0
    if name == "diplomacy_act":        # the target inside the order's own guard: does not decompose
        target = args["target"]
        return (f"if = {{ limit = {{ country_exists = {target} }} {args['action']} = {target} "
                f'log = "LLMB|v5|click|d{args["action"]}{args["target"]}" }}', 0.0)
    said = ",".join(f"{k}={v}" for k, v in sorted(args.items()))
    return f'log = "{tag} {name} {said}"', 150.0 if name == "change_law" else 0.0


def _synthetic_ops() -> list[mb_ops.LiveOp]:
    ops = [op for op in mb_ops.core_ops(_fake_body)
           if op.op in (10, 11, 13, 14, 15, mb_ops.OP_DIRECTIVE, mb_ops.OP_COND)]
    ops = [mb_ops.replace(op, args_schema=(mb_ops.Arg("directive", "x.kinds"), mb_ops.Arg("target", "tags")))
           if op.op == mb_ops.OP_DIRECTIVE else op for op in ops]
    ops = [op for op in ops if op.op != mb_ops.OP_COND]
    ops += [
        # an optional argument (0 = none) on the head side
        mb_ops.LiveOp("posture", (mb_ops.Arg("level", "x.levels"), mb_ops.Arg("who", "tags", optional=True)),
                      lambda tag, a: f"llmb_set_{a.get('who', 'none')} = yes\nllmb_level_{a['level']} = yes",
                      op=200),
        # a carried argument: one leaf per branching value, the marker prints the cell
        mb_ops.LiveOp("mission", (mb_ops.Arg("kind", "x.kinds"), mb_ops.Arg("level", "x.levels", carry=True)),
                      lambda tag, a: f'llmb_m_{a["kind"]} = yes log = "LLMB|v5|click|m|level={a["level"]}"',
                      op=201),
        # raw: the body sets ok itself
        mb_ops.LiveOp("cond", (mb_ops.Arg("kind", "x.kinds"),),
                      lambda tag, a: (f"if = {{ limit = {{ has_country_flag = {a['kind']} }} "
                                      "set_variable = { llmb_mb_ok = 1 } }\n"
                                      "else = { set_variable = { llmb_mb_ok = 2 } }"), op=202, raw=True),
        # a value argument the leaf copies, next to a branching one
        mb_ops.LiveOp("target", (mb_ops.Arg("kind", "x.kinds"), mb_ops.Arg("n", "value", 300)),
                      lambda tag, a: f"set_variable = {{ llmb_t_{a['kind']} = llmb_mb_a1 }}", op=203),
        # a tail that opens with else: never split there
        mb_ops.LiveOp("chain", (mb_ops.Arg("a", "x.levels"), mb_ops.Arg("b", "x.kinds")),
                      lambda tag, a: (f"if = {{ limit = {{ has_country_flag = {a['b']} }} llmb_x = yes }}\n"
                                      f"else = {{ llmb_{a['a']} = yes }}"), op=204),
    ]
    return ops


@pytest.fixture(scope="module")
def synthetic():
    ops = _synthetic_ops()
    tables = mb_ops.with_op_tables(_tables(), ops)
    subs: dict[str, str] = {}
    grids: dict | None = {}
    try:
        text = mb_ops.dispatch_text("GER", ops, tables, subs=subs, grids=grids)
    except TypeError:                # before #438 (the negative control): no leaf grids to walk
        grids = None
        text = mb_ops.dispatch_text("GER", ops, tables, subs=subs)
    return ops, tables, text, mb_ops.sub_text("GER", subs), grids


def test_438_no_generated_line_starts_with_whitespace(synthetic):
    _ops, _tables_, text, sub, _grids = synthetic
    for name, body in (("ops", text), ("sub", sub)):
        indented = [line for line in body.splitlines() if line[:1].isspace()]
        assert indented == [], (name, indented[:3])
    assert "llm_bridge_mb_s_GER_1" in sub          # the state-scoped body was factored out


def test_438_ok_is_set_through_llmb_r1_and_llmb_r2(synthetic):
    _ops, _tables_, text, sub, _grids = synthetic
    for body in (text, sub):
        assert "set_variable = { llmb_mb_ok = 1 }" not in body
        assert "set_variable = { llmb_mb_ok = 2 }" not in body
    assert "llmb_r1 = yes" in text and "llmb_r2 = yes" in text
    # defined once, in the tag dispatch file every install rewrites with the op files (and in its
    # committed stub, which the fake game loads), setting the ack's own variable
    written = mb_ops.dispatch_tags_text(["GER", "SOV"])
    stub = (MOD / mb_ops.DISPATCH_TAGS_FILE).read_text(encoding="utf-8")
    mailbox = (MOD / modgen.MAILBOX_PATH).read_text(encoding="utf-8")
    vm = ScriptVM(FakeMemory(), [written])
    ger = vm.countries["GER"] = Country("GER")
    for ok in (1, 2):
        assert written.count(f"llmb_r{ok} = {{") == 1 and stub.count(f"llmb_r{ok} = {{") == 1
        assert f"llmb_r{ok} = {{" not in mailbox
        vm.run("GER", f"llmb_r{ok}")
        assert vm.get(ger, "llmb_mb_ok") == ok
    assert vm.unknown == []


def test_438_a_head_tail_op_is_two_trees_in_sequence(synthetic):
    ops, tables, text, _sub, grids = synthetic
    directive = next(op for op in ops if op.op == mb_ops.OP_DIRECTIVE)
    lines = mb_ops.op_tree(directive, "GER", tables)
    n, m = len(tables.table("x.kinds")), len(tables.table("tags"))
    assert sum("llm_bridge_select_" in line for line in lines) == m          # n + m leaves
    assert sum("llm_bridge_raise_" in line for line in lines) == n           # not n x m
    assert lines[0] == ("if = { limit = { check_variable = { llmb_mb_a0 > 0 } check_variable = "
                        f"{{ llmb_mb_a0 < {n + 1} }} check_variable = {{ llmb_mb_a1 > 0 }} "
                        f"check_variable = {{ llmb_mb_a1 < {m + 1} }} }}")
    # the optional argument's 0 leaf is in the guard's range too
    posture = next(op for op in ops if op.name == "posture")
    head = mb_ops.op_tree(posture, "GER", tables)[0]
    assert "llmb_mb_a1 > -1" in head
    # diplomacy (target inside the guard), a refused combination, and an else-led tail stay nested
    for name in ("diplomacy", "chain"):
        op = next(o for o in ops if o.name == name)
        first = mb_ops.op_tree(op, "GER", tables)[0]
        assert "llmb_mb_a0 > " not in first, name


def test_438_every_post_runs_the_body_the_compiler_built_synthetic(synthetic):
    ops, _tables_, text, _sub, grids = synthetic
    assert grids is not None, "dispatch_text gives no leaf grids"
    checked, bad = walk("GER", text, grids, ops)
    assert bad == [], bad[:3]
    assert checked > 200
    assert {op.op for op in ops if op.op >= 10} == set(grids)


def test_438_the_walk_detects_a_wrong_body(synthetic):
    """The equivalence check can fail: one leaf's body changed in the text is found."""
    ops, _tables_, text, _sub, grids = synthetic
    assert grids is not None, "dispatch_text gives no leaf grids"
    broken = text.replace("llm_bridge_raise_k3 = yes", "llm_bridge_raise_k4 = yes", 1)
    assert broken != text
    _checked, bad = walk("GER", broken, grids, ops)
    assert bad and all(row[0] == "ai_directive" for row in bad)
    # a guard one value too wide lets a post past the end of the directives run the select
    n = len(_tables().extra["x.kinds"])
    after = " check_variable = { llmb_mb_a1 > 0 }"
    wide = text.replace(f"check_variable = {{ llmb_mb_a0 < {n + 1} }}{after}",
                        f"check_variable = {{ llmb_mb_a0 < {n + 2} }}{after}", 1)
    assert wide != text
    _checked, bad = walk("GER", wide, grids, ops)
    assert [row[:2] for row in bad] == [("ai_directive", (n + 1, 1))]
    gone = text.replace("llmb_r2 = yes", "", 1)
    _checked, bad = walk("GER", gone, grids, ops)
    assert bad


# --- the real playset (install-gated) -----------------------------------------------------------

SIX = ("GER", "SOV", "USA", "FRA", "ENG", "CHI")


@pytest.fixture(scope="module")
def ger_real():
    if not INSTALL.exists():
        pytest.skip("needs the HOI4 install (read only)")
    from hoi4_harness import baked

    channel = baked.offline_channel(INSTALL, "GER")
    baked.use_channel("GER", channel)
    tables, domains = mb_ops.live_tables(channel.index, "GER", plan=PLAN, person="POL", first=["POL"])
    ops = mb_ops.all_ops(mb_ops.baked_body_fn(channel))
    subs: dict[str, str] = {}
    grids: dict | None = {}
    # #1356: the per-state form for every state and every building of the screen is over
    # MAX_LEAVES (the scope form, the default, is one leaf per building); walked for part of them
    kwargs = {"domains": {"province": domains["province"]}, "subs": subs,
              "states": tuple(range(1, 401))}
    try:
        text = mb_ops.dispatch_text("GER", ops, mb_ops.with_op_tables(tables, ops), grids=grids, **kwargs)
    except TypeError:                # before #438 (the negative control)
        grids = None
        text = mb_ops.dispatch_text("GER", ops, mb_ops.with_op_tables(tables, ops), **kwargs)
    return ops, text, grids


def test_438_every_post_runs_the_body_the_compiler_built_ger(ger_real):
    ops, text, grids = ger_real
    assert grids is not None, "dispatch_text gives no leaf grids"
    checked, bad = walk("GER", text, grids, ops)
    assert bad == [], bad[:3]
    assert checked > 40_000
    directive = text.split("check_variable = { llmb_mb_op = 17 }", 1)
    assert len(directive) == 2


def test_438_ger_tables_are_unindented_and_use_the_short_ok(ger_real):
    _ops, text, _grids = ger_real
    assert not any(line[:1].isspace() for line in text.splitlines())
    assert "set_variable = { llmb_mb_ok = 1 }" not in text
    assert "set_variable = { llmb_mb_ok = 2 }" not in text
