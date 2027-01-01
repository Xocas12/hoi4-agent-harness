"""mb_ops: the number tables, encoding a post, and the generated dispatch."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

import pytest

from hoi4_harness import mb_ops, mod_docs
from hoi4_harness.modcontext.script import parse

INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"


def nonce(text: str) -> str:
    # ran_body sets ok=1 right before each click marker (inside the order's own guard); a marker
    # inside another scope sets the country's cell through ``<TAG> = { ... }`` (op 14's state, #518)
    for ok in (f"set_variable = {{ llmb_mb_ok = {mb_ops.OK_RAN} }}",
               mb_ops.ok_call(mb_ops.OK_RAN)):                               # the op files' form (#438)
        text = re.sub(r"\b[A-Z][A-Z0-9]{2} = \{ " + re.escape(ok) + r" \} log", "log", text)
        text = text.replace(f"{ok} log", "log")
    return re.sub(r"\|click\|\w+", "|click|N", text)


_CONSTRUCTION = re.compile(r"add_building_construction = \{[^{}]*\}")


def op_leaf(order: dict, script: str) -> str:
    """The leaf op 14 writes for a baked body with the switch on (#456/#499): the compiler's body,
    word for word, plus a click marker right after each construction, inside the state scope and
    the slot guard. Written here from the rule, not through mb_ops._mark_construction (#518)."""
    if order["name"] != "queue_construction" or not mb_ops.scope_args_on():
        return script
    return _CONSTRUCTION.sub(lambda m: f'{m.group(0)} log = "LLMB|v5|click|N"', script)


def tables() -> mb_ops.Tables:
    return mb_ops.Tables(tags=("ENG", "GER", "SOV"), technologies=tuple(f"t{i}" for i in range(37)),
                         laws=("war_economy", "total_mobilisation"), equipment=("infantry_equipment",),
                         buildings=("civilian_factory", "military_factory"),
                         diplomacy=("guarantee", "leave_faction"), states=(1, 2, 64, 219))


def fake_body(tag, order):
    args = order["arguments"]
    return f'log = "{tag} {order["name"]} {json.dumps(args, sort_keys=True)}"', (
        150.0 if order["name"] == "change_law" else 0.0)


def test_numbers_round_trip_and_refuse_strangers():
    t = tables()
    assert t.number("tags", "sov") == 3 and t.value("tags", 3) == "SOV"
    assert t.number("state", "64") == 64
    with pytest.raises(mb_ops.OpError):
        t.number("state", 65)
    with pytest.raises(mb_ops.OpError):
        t.number("technologies", "nope")
    with pytest.raises(mb_ops.OpError):
        t.value("laws", 3)
    assert mb_ops.Tables.from_json(t.to_json()) == t


def test_encode_a_post():
    ops = mb_ops.core_ops(fake_body)
    t = tables()
    got = mb_ops.encode("research", {"technology": "t5", "level": "first"}, ops, t)
    assert got == (10, [6, 1, 0, 0, 0, 0, 0, 0])
    assert mb_ops.encode("construction", {"state": 219, "building": "military_factory", "count": 3}, ops, t) \
        == (14, [219, 2, 3, 0, 0, 0, 0, 0])
    assert mb_ops.encode("echo", {"values": [4, 5]}, ops, t) == (1, [4, 5, 0, 0, 0, 0, 0, 0])
    for bad in (("research", {"technology": "t5"}), ("research", {"technology": "t5", "level": "x"}),
                ("research", {"technology": "t5", "level": "first", "extra": 1}),
                ("construction", {"state": 219, "building": "military_factory", "count": 21}),
                ("warp_drive", {})):
        with pytest.raises(mb_ops.OpError):
            mb_ops.encode(*bad, ops, t)


def test_tree_is_balanced_and_complete():
    leaves = [(i, f"x = {i}") for i in range(1, 554)]
    lines = mb_ops.tree("v", leaves)
    text = "\n".join(lines)
    assert text.count("check_variable = { v = ") == 553
    depth, deepest = 0, 0
    for line in lines:
        depth += line.count("{") - line.count("}")
        deepest = max(deepest, depth)
    assert deepest <= 2 * math.ceil(math.log2(553 / 4)) + 3
    assert parse(text)


def test_every_leaf_is_the_compiled_order_body():
    ops = mb_ops.core_ops(fake_body)
    t = tables()
    text = mb_ops.dispatch_text("SOV", ops, t)
    for op in ops:
        if not 10 <= op.op <= 15:       # the v1 kinds; the #349 ops: tests/test_349_*.py
            continue
        branch = [a for a in op.args_schema if a.name != op.repeat]
        combos = 1
        for arg in branch:
            combos *= len(t.states) if arg.table == "state" else len(t.table(arg.table))
        assert text.count(f'"SOV {op.order} ') == combos, op.name
    # the law costs 150 political power: guarded, ok=2 otherwise
    assert "if = { limit = { has_political_power > 150 }" in text
    assert "llmb_r2 = yes" in text                     # set_variable = { llmb_mb_ok = 2 } (#438)
    # construction loops its count instead of a leaf per count
    assert "for_loop_effect = { end = llmb_mb_a2 value = llmb_mb_i" in text
    assert re.search(r'"SOV queue_construction \{"building": "civilian_factory", "count": 1, '
                     r'"state": "219"\}"', text)


def test_domain_ops_with_a_json_schema_are_translated_not_crashed_on(monkeypatch, tmp_path):
    """Tracks 8/9 give LIVE_OPS a JSON schema (a dict). The install used to splat each key into
    Arg(*key) and die with a TypeError, so --live-channel lost the core ops too."""
    import sys
    import types

    mod = types.ModuleType("hoi4_harness._t5_json")
    mod.LIVE_OPS = [
        mb_ops.LiveOp(name="posture", args_schema={
            "type": "object", "required": ["state", "order"],
            "properties": {"state": {"type": "integer"},
                           "order": {"type": "string", "enum": ["hold", "push"]}}},
            effect_body=lambda tag, a: f'log = "{a["state"]}-{a["order"]}"'),
        mb_ops.LiveOp(name="recruit", args_schema={"count": {"type": "integer", "minimum": 0,
                                                             "maximum": 3}},
                      effect_body=lambda tag, a: f'log = "n{a["count"]}"'),
        mb_ops.LiveOp(name="say", args_schema={"text": {"type": "string"}},
                      effect_body=lambda tag, a: "log = \"x\""),
    ]
    monkeypatch.setitem(sys.modules, "hoi4_harness._t5_json", mod)
    got = {o.name: o for o in mb_ops.collect_domain_ops(("_t5_json",))}
    assert set(got) == {"_t5_json.posture", "_t5_json.recruit"}       # free text stays plan-only
    posture = got["_t5_json.posture"]
    assert [(a.name, a.table) for a in posture.args_schema] == [
        ("state", "state"), ("order", "_t5_json.posture.order")]
    assert got["_t5_json.recruit"].args_schema == (mb_ops.Arg("count", "count", 3),)
    t = tables()
    t.states = (5, 6)
    ops = mb_ops.all_ops(fake_body, modules=("_t5_json",))
    written = mb_ops.install(tmp_path, ["SOV"], t, ops)
    text = (tmp_path / mb_ops.ops_file("SOV")).read_text(encoding="utf-8")
    assert 'log = "6-push"' in text and 'log = "n3"' in text
    installed, op_table = mb_ops.load_installed(tmp_path)
    assert installed.extra["_t5_json.posture.order"] == ("hold", "push")
    op, numbers = mb_ops.encode_installed("_t5_json.posture", {"state": 6, "order": "push"},
                                          installed, op_table)
    assert op == posture.op and numbers[:2] == [6, 2]
    assert written


def test_the_real_domain_modules_install_without_raising(tmp_path):
    ops = mb_ops.all_ops(fake_body)
    names = {o.name for o in ops}
    assert "espionage.agency_branch" in names and "air_navy.an_naval_mission_priority" in names
    # set_front_order again: core op 13 carries it (both doubled the script to 24 MB a country)
    assert "front_orders.front_order" not in names and "front_order" in names
    t = tables()
    t.states = (5,)
    mb_ops.install(tmp_path, ["SOV"], t, ops)
    assert (tmp_path / mb_ops.ops_file("SOV")).exists()


def test_dispatch_text_is_documented_script():
    ops = mb_ops.core_ops(fake_body)
    sov = mb_ops.dispatch_text("SOV", ops, tables())
    extra = [("common/scripted_effects/llm_bridge_mb_ops_SOV.txt", sov),
             (mb_ops.DISPATCH_TAGS_FILE, mb_ops.dispatch_tags_text(["SOV", "GER"]))]
    checker = mod_docs.check(MOD, extra=extra)
    # GER's table was not written: the check names exactly that missing effect
    assert [k for _, k, _ in checker.missing] == ["llm_bridge_mb_ops_GER"]
    extra[1] = (mb_ops.DISPATCH_TAGS_FILE, mb_ops.dispatch_tags_text(["SOV"]))
    assert mod_docs.check(MOD, extra=extra).missing == []


def test_oversized_ops_stop_the_install_instead_of_being_left_out():
    # #1356: an op over the leaf budget used to be left out with a comment in the file (SOV's op
    # 24 vanished that way); the install now stops and names it
    t = tables()
    t.states = tuple(range(1, 5001))
    ops = mb_ops.core_ops(fake_body)
    with pytest.raises(mb_ops.LeafBudgetError, match="front_order"):
        mb_ops.dispatch_text("SOV", ops, t)


def test_domain_ops_are_collected_tolerantly(monkeypatch):
    import sys
    import types

    good = types.ModuleType("hoi4_harness._t5_good")
    good.LIVE_OPS = [mb_ops.LiveOp("strike", (mb_ops.Arg("target", "tags"),),
                                   effect_body=lambda tag, a: f"log = \"{a['target']}\"")]
    bad = types.ModuleType("hoi4_harness._t5_bad")
    bad.LIVE_OPS = [object()]
    monkeypatch.setitem(sys.modules, "hoi4_harness._t5_good", good)
    monkeypatch.setitem(sys.modules, "hoi4_harness._t5_bad", bad)
    got = mb_ops.collect_domain_ops(("_t5_good", "_t5_bad", "_t5_missing"))
    assert [(o.name, o.op) for o in got] == [("_t5_good.strike", 100)]
    ops = mb_ops.all_ops(fake_body, modules=("_t5_good",))
    assert {o.op for o in ops} >= {1, 2, 10, 11, 12, 13, 14, 15, 100}
    text = mb_ops.dispatch_text("GER", ops, tables())
    assert 'log = "SOV"' in text and "check_variable = { llmb_mb_op = 100 }" in text


def test_install_and_uninstall(tmp_path):
    ops = mb_ops.core_ops(fake_body)
    written = mb_ops.install(tmp_path, ["SOV", "GER"], tables(), ops, states={"SOV": [64], "GER": [1, 2]})
    names = {p.name for p in written}
    # #349: each country also gets its shared state-scoped bodies and its own number tables
    assert names == {"llm_bridge_mb_ops_SOV.txt", "llm_bridge_mb_ops_GER.txt",
                     "llm_bridge_mb_sub_SOV.txt", "llm_bridge_mb_sub_GER.txt",
                     "llm_bridge_mb_dispatch_tags.txt", "llmb_mb_tables.json",
                     "llmb_mb_tables_SOV.json", "llmb_mb_tables_GER.json"}
    sov = (tmp_path / mb_ops.ops_file("SOV")).read_text(encoding="utf-8")
    assert '"state": "64"' in sov and '"state": "219"' not in sov
    saved = json.loads((tmp_path / mb_ops.TABLES_FILE).read_text(encoding="utf-8"))
    assert saved["ops"]["research"]["op"] == 10 and saved["tags"] == ["ENG", "GER", "SOV"]
    mb_ops.uninstall(tmp_path)
    assert not (tmp_path / mb_ops.ops_file("SOV")).exists()
    stub = (tmp_path / mb_ops.DISPATCH_TAGS_FILE).read_text(encoding="utf-8")
    assert "llm_bridge_mb_dispatch_tags = {\n}" in stub


def test_meta_effect_with_a_variable_parameter_parses():
    """Probe (PLAN Track 5 decision 4): the repo's reader accepts meta_effect with a parameter
    filled from a variable (effects_documentation.md:4834). The game's acceptance is the night's
    op-1 test; dispatch does not use it."""
    text = ('llm_bridge_mb_meta_probe = {\n\tmeta_effect = {\n\t\ttext = { log = "LLMB|v5|meta|a0=[A0]" }\n'
            '\t\tA0 = "[?llmb_mb_a0]"\n\t}\n}\n')
    nodes = parse(text)
    meta = nodes[0][2][0]
    assert meta[0] == "meta_effect" and [k for k, _, _ in meta[2]] == ["text", "A0"]
    assert mod_docs.check(MOD, extra=[("common/scripted_effects/probe.txt", text)]).missing == []


@pytest.mark.skipif(not INSTALL.exists(), reason="HOI4 1.20 install not on this machine")
@pytest.mark.parametrize("switch", ["1", "0"], ids=["scope-args-on", "scope-args-off"])
def test_real_install_leaf_bodies_equal_the_baked_compile(monkeypatch, switch):
    """Against the real playset: every leaf of a generated SOV table is exactly what the baked
    compiler gives for that order (Track 3's effect_body), and the file is documented script.
    With scope arguments on (the default since #504) op 14's leaf is that body plus its click
    marker inside the state scope (#456); with them off it is the body alone (#518)."""
    from hoi4_harness import baked
    from hoi4_harness.fakememgame import load_errors

    monkeypatch.setenv(mb_ops.SCOPE_ARGS_ENV, switch)
    channel = baked.offline_channel(INSTALL, "SOV")
    body_fn = mb_ops.baked_body_fn(channel)
    t = mb_ops.Tables.from_index(channel.index)
    assert len(t.technologies) > 400 and len(t.laws) > 20 and len(t.states) > 900
    ops = mb_ops.core_ops(body_fn)
    text = mb_ops.dispatch_text("SOV", ops, t, states=[64, 219, 195])
    research = {"technology": t.technologies[3], "level": "first"}
    for order in ({"name": "steer_research", "arguments": research},
                  {"name": "change_law", "arguments": {"law": "war_economy"}},
                  {"name": "set_front_order", "arguments": {"state": "219", "order": "hold"}},
                  {"name": "queue_construction",
                   "arguments": {"state": "195", "building": "civilian_factory", "count": 1}}):
        script, _ = body_fn("SOV", order)
        for row in op_leaf(order, script).splitlines():
            # the click marker's nonce is drawn per compile; everything else is identical
            assert nonce(row.strip()) in nonce(text), (order["name"], row[:80])
    # every click marker of the real bodies sits inside the order's own guard, with ok=1 set
    # right before it, through the country when the marker is in a state's scope; the leaf
    # starts at ok=2 (#F4: refused orders acked ok=1 before)
    markers = len(re.findall(r'log = "LLMB\|v5\|click\|', text))
    acked = len(re.findall(r'(?:\bSOV = \{ llmb_r1 = yes \}|(?<!\{ )llmb_r1 = yes) log = "LLMB\|v5\|click\|',
                           text))
    assert markers and acked == markers
    # op 14's ok=1 is set on the country from inside the state scope, not on the state (#349)
    scoped = 'SOV = { llmb_r1 = yes } log = "LLMB|v5|click|o14s195"'
    assert (scoped in text) == (switch == "1")
    assert ('|click|o14s195"' in text) == (switch == "1")
    assert load_errors(parse(text)) == []
    checker = mod_docs.check(MOD, extra=[("common/scripted_effects/llm_bridge_mb_ops_SOV.txt", text)],
                             also_defined=mod_docs.playset_defined(INSTALL))
    assert checker.missing == [], checker.missing[:5]


def _construction_body(tag, order):
    """A body shaped like the baked compile of queue_construction: the state scope, the slot
    guard, the construction (baked.effect_body for 1.20)."""
    if order["name"] != "queue_construction":
        return fake_body(tag, order)
    a = order["arguments"]
    return (f'{a["state"]} = {{ if = {{ limit = {{ is_owned_by = {tag} free_building_slots = {{ '
            f'building = {a["building"]} size > 0 }} }} add_building_construction = {{ '
            f'type = {a["building"]} level = 1 instant_build = no }} }} }}'), 0.0


@pytest.mark.parametrize("switch", ["1", "0"], ids=["scope-args-on", "scope-args-off"])
def test_518_op_14_leaf_is_the_baked_body_plus_its_marker(monkeypatch, switch):
    """#518: the comparison the real-install test makes, on a body shaped like the compiler's.
    With scope arguments on (#504) and a partial state table (one leaf per id), op 14's leaf is
    the baked body, its construction unchanged, plus the click marker and the country's ok=1
    inside the state scope; with them off, the body alone. The file loads clean in the fake VM."""
    from hoi4_harness.fakememgame import load_errors

    monkeypatch.setenv(mb_ops.SCOPE_ARGS_ENV, switch)
    ops = mb_ops.core_ops(_construction_body)
    text = mb_ops.dispatch_text("SOV", ops, tables(), states=[64, 219])
    order = {"name": "queue_construction",
             "arguments": {"state": "64", "building": "civilian_factory", "count": 1}}
    script, _ = _construction_body("SOV", order)
    assert nonce(op_leaf(order, script)) in nonce(text)
    construction = re.search(r"add_building_construction = \{[^{}]*\}", script).group(0)
    marked = f'{construction} SOV = {{ llmb_r1 = yes }} log = "LLMB|v5|click|o14s64"'
    assert (marked in text) == (switch == "1")
    assert load_errors(parse(text)) == []
