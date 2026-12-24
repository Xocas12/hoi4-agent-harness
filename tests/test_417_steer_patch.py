"""#417 (parity 2a): the variable-gated patch generator. Every focus, event option, decision,
continuous focus, ability and scripted diplomatic action of the playset gets a weight gate on a
country variable; the copies are the originals plus the gates and nothing else; one live op sets
the variable."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import baked, event_steer, mb_ops, mod_docs
from hoi4_harness import steer_patch as sp
from hoi4_harness.fakememgame import Country, FakeMemory, ScriptVM
from hoi4_harness.modcontext import script as S

INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"

_MISSING = re.compile(r" (?:ai_will_do = \{ base = 1|ai_chance = \{ factor = 1)("
                      + sp.GATE_RE.pattern + r") \} ")


def strip(text: str) -> str:
    """The patched text with the header, every added block and every gate removed. Written from
    the gate's documented shape (docs/steer-patch.md), not from patch_text's insert list."""
    assert text.startswith(sp.HEADER + "\n")
    text = text[len(sp.HEADER) + 1:]
    text = _MISSING.sub("", text)
    return re.sub("(?:" + sp.GATE_RE.pattern + ") ", "", text)


def fake_body(tag, order):
    return f'log = "{tag} {order["name"]}"', 0.0


@pytest.fixture(scope="module")
def ger(tmp_path_factory):
    if not INSTALL.exists():
        pytest.skip("needs the HOI4 install (read only)")
    index = baked.offline_channel(INSTALL, "GER").index
    refused: list[str] = []
    files = sp.generate_files(index, ["GER"], refused=refused)
    return SimpleNamespace(index=index, catalog=sp.build(index), files=files, refused=refused,
                           mod=tmp_path_factory.mktemp("mod"))


# --- clause 1: the catalog of the real install -------------------------------------------------


def test_417_the_catalog_of_the_install_has_every_kind_and_gates_every_steerable_entry(ger):
    catalog = ger.catalog
    counts = {k: len(catalog.for_kind(k)) for k in sp.KINDS}
    print("1.20 entries:", counts)
    assert counts["focus"] > 10000 and counts["event"] > 10000 and counts["decision"] > 3000
    assert counts["continuous"] >= 10 and counts["ability"] >= 10
    assert counts["diplo"] == 0                 # vanilla defines none (the file is a comment)
    for kind in sp.KINDS:
        rows = [i.row for i in catalog.for_kind(kind)]
        assert rows == list(range(1, len(rows) + 1)), kind
    # known entries, named the way the model and the other PRs name them
    focus = sp.lookup(ger.index, "focus", "GER_currency_reforms")
    assert focus and focus.steerable and focus.parent == "german_focus"
    assert focus.file == "common/national_focus/germany.txt"
    assert focus.variable == f"llmb_w_focus_{focus.row}"
    option = sp.lookup(ger.index, "event", "germany.4#1")
    assert option and option.parent == "germany.4"
    assert sp.lookup(ger.index, "continuous", "continuous_naval_production").steerable
    assert sp.lookup(ger.index, "ability", "force_attack").steerable
    # a decision with no ai_will_do is listed, refused, and never gated
    refused = [i for i in catalog.for_kind("decision") if not i.steerable]
    assert refused and all("no ai_will_do" in i.why for i in refused)
    # every steerable entry of every copied file is gated, each refused one is not
    for rel, text in ger.files.items():
        if rel == sp.DISPATCH_FILE:
            continue
        mine = [i for i in catalog.items if i.file == rel]
        for item in mine:
            assert (f"{item.variable} = 1 }}" in text) == item.steerable, (rel, item.id)
    assert ger.refused == []


def test_417_the_per_country_table(ger):
    rows = sp.tag_rows(ger.index, "GER")
    kinds = {k: sum(1 for i in rows if i.kind == k) for k in sp.KINDS}
    print("GER table:", kinds)
    ids = {(i.kind, i.id) for i in rows}
    assert ("focus", "GER_currency_reforms") in ids
    assert ("focus", "SOV_collectivization") not in ids        # another country's tree
    assert all(i.steerable for i in rows)
    assert kinds["focus"] == len(ger.index.trees_for("GER")[0].focuses)
    decisions = {d.id for d in ger.index.mod_context().decision_for("GER")}
    assert {i.id for i in rows if i.kind == "decision"} == decisions & {
        i.id for i in ger.catalog.for_kind("decision") if i.steerable}
    # a GER event is in, a SOV-only event is out, a generic one is in
    assert ("event", "germany.4#1") in ids
    sov_only = [e for e, tags in sp._event_scan(ger.index, ger.catalog).items() if tags == {"SOV"}]
    assert sov_only and not any(("event", f"{e}#1") in ids for e in sov_only)
    # the files copied for GER are exactly the files of its rows (and the dispatch)
    assert set(ger.files) - {sp.DISPATCH_FILE} == {i.file for i in rows}


# --- clause 2: round trip and fidelity ---------------------------------------------------------


def test_417_every_copy_is_the_original_plus_the_gates_byte_for_byte(ger):
    checked = 0
    for rel, patched in ger.files.items():
        if rel == sp.DISPATCH_FILE:
            continue
        kind = next(k for k in sp.KINDS if rel.startswith(sp.KIND_SPECS[k].folder + "/"))
        original = sp.read_text(sp.source_files(ger.index, kind)[rel])
        assert strip(patched) == original, rel
        body = patched[len(sp.HEADER) + 1:]
        S.parse(body)                                       # the game-style reader takes it
        event_steer._Doc(body)                              # strict: braces balance
        before, after = sp.scan(kind, original, rel), sp.scan(kind, body, rel)
        assert [(i.id, i.steerable) for i in before] == [(i.id, i.steerable) for i in after], rel
        # one gate per weight block of a steerable entry
        gates = len(sp.GATE_RE.findall(body))
        doc = event_steer._Doc(original)
        want = sum(len(sp._verdict(kind, doc, e)[1]) for e in sp._entries(kind, doc))
        assert gates == want, rel
        checked += 1
    assert checked == len(ger.files) - 1 > 100


def test_417_patch_text_composes_over_event_steers_patch(ger):
    rel = "events/Germany.txt" if "events/Germany.txt" in ger.files else next(
        r for r in ger.files if r.startswith("events/"))
    original = sp.read_text(sp.source_files(ger.index, "event")[rel])
    logged, _ = event_steer.patch(original, {})
    rows = {i.id: i.row for i in ger.catalog.items if i.file == rel and i.kind == "event"}
    both, count = sp.patch_text("event", logged, rows)
    alone, count_alone = sp.patch_text("event", original, rows)
    assert count == count_alone > 0
    # every option now has one ai_chance with the gate (event_steer does not add one)
    assert both.count("llmb_w_event_") == alone.count("llmb_w_event_")
    assert re.sub("(?:" + sp.GATE_RE.pattern + ") ", "", _MISSING.sub("", both)) == logged


# --- the scopes and the missing blocks ---------------------------------------------------------

SAMPLE = {
    "ability": "ability = {\n\tx_attack = {\n\t\ttype = army_leader\n"
               "\t\tai_will_do = {\n\t\t\tfactor = -1\n\t\t}\n\t}\n"
               "\tx_hold = { type = army_leader }\n}\n",
    "diplo": "scripted_diplomatic_actions = {\n\tx_pact = {\n\t\tai_desire = { base = -1 }\n\t}\n}\n",
    "decision": "cat_a = {\n\tdec_one = { ai_will_do = { factor = 2 } }\n\tdec_two = { cost = 5 }\n}\n",
    "focus": "focus_tree = {\n\tid = t\n\tfocus = { id = f_one }\n"
             "\tfocus = { id = f_two ai_will_do = { factor = 0 } }\n}\n"
             "shared_focus = { id = s_one }\n",
    "event": "country_event = {\n\tid = x.1\n\toption = { name = x.1.a }\n"
             "\toption = { name = x.1.b ai_chance = { base = 5 } }\n}\n",
}


def test_417_each_kind_reads_the_variable_in_its_own_scope():
    for kind, text in SAMPLE.items():
        patched, count = sp.patch_text(kind, text)
        assert count >= 1, kind
        scope = sp.KIND_SPECS[kind].scope
        if scope:
            assert f"{scope} = {{ check_variable = {{ llmb_w_{kind}_1 = 1 }} }}" in patched, kind
            assert patched.count(f"{scope} = {{ check_variable") == 5 * count
        else:
            assert "= { check_variable" not in patched.replace("limit = { check_variable", "")
    ability, _ = sp.patch_text("ability", SAMPLE["ability"])
    assert "x_hold" in ability and "llmb_w_ability_2" not in ability      # no ai_will_do: refused
    decision = sp.scan("decision", SAMPLE["decision"])
    assert [(i.id, i.steerable) for i in decision] == [("dec_one", True), ("dec_two", False)]
    focus, n = sp.patch_text("focus", SAMPLE["focus"])
    assert n == 3 and re.search(r"id = f_one\s+ai_will_do = \{ base = 1 modifier", focus)
    assert sp.scan("focus", SAMPLE["focus"])[2].parent == "shared"
    event, n = sp.patch_text("event", SAMPLE["event"])
    assert n == 2 and re.search(r"x\.1\.a\s+ai_chance = \{ factor = 1 modifier", event)
    assert [i.id for i in sp.scan("event", SAMPLE["event"])] == ["x.1#1", "x.1#2"]


def weight(vm: ScriptVM, country: Country, block: list) -> float:
    """A weight block as the game computes it: base/factor, then each modifier in order."""
    value = 1.0
    for key, _op, raw in block:
        if key in ("base", "factor"):
            value = float(raw)
    for key, _op, mod in block:
        if key != "modifier":
            continue
        conds = []
        for k, o, v in mod:
            if k in ("FROM", "ROOT"):
                conds += v                      # the leader's / the sender's country: the test's one
            elif k not in ("factor", "add"):
                conds.append((k, o, v))
        if vm._all(country, conds):
            for k, _o, v in mod:
                if k == "factor":
                    value *= float(v)
                elif k == "add":
                    value += float(v)
    return value


def test_417_the_steps_weigh_as_documented():
    vm = ScriptVM(FakeMemory())
    ger = vm.countries["GER"] = Country("GER")
    patched, _ = sp.patch_text("ability", SAMPLE["ability"])
    block = S.block(S.block(S.block(S.parse(patched), "ability"), "x_attack"), "ai_will_do")
    seen = {}
    for step in sp.STEPS:
        vm.set(ger, "llmb_w_ability_1", sp.step_number(step))
        seen[step] = weight(vm, ger, block)
    assert seen == {"clear": -1, "forbid": 0, "more": 90, "much_more": 900, "only": 90000}
    patched, _ = sp.patch_text("focus", SAMPLE["focus"])
    tree = S.block(S.parse(patched), "focus_tree")
    two = [b for k, _o, b in tree if k == "focus" and S.text(b, "id") == "f_two"][0]
    vm.set(ger, "llmb_w_focus_2", 0)
    assert weight(vm, ger, S.block(two, "ai_will_do")) == 0          # the game's own weight
    vm.set(ger, "llmb_w_focus_2", 2)
    assert weight(vm, ger, S.block(two, "ai_will_do")) == 100        # (0 + 10) x 10


# --- clause 3: the live op ---------------------------------------------------------------------


def test_417_the_want_op_is_one_leaf_and_its_dispatch_sets_the_variable(ger, monkeypatch):
    monkeypatch.setattr(sp, "_BOUND", {})
    ops = mb_ops.all_ops(fake_body)
    op = next(o for o in ops if o.name == sp.OP_NAME)
    assert op.op >= mb_ops.FIRST_DOMAIN_OP and [a.table for a in op.args_schema] == ["value"] * 3
    tables = mb_ops.Tables()
    assert mb_ops.op_tree(op, "GER", tables) == []           # not installed: no leaf, ok=0
    written = sp.install(ger.mod, ger.index, ["GER"])
    assert (ger.mod / sp.DISPATCH_FILE) in written and (ger.mod / sp.ROWS_FILE).exists()
    leaf = mb_ops.op_tree(op, "GER", tables)
    assert leaf == ["set_variable = { llmb_mb_ok = 1 }", f"{sp.DISPATCH_EFFECT} = yes"]
    args = sp.want_args(ger.index, "focus", "GER_currency_reforms", "only", tag="GER")
    item = sp.lookup(ger.index, "focus", "GER_currency_reforms")
    number, cells = mb_ops.encode(sp.OP_NAME, args, ops, tables)
    assert number == op.op and cells[:3] == [1, item.row, 4]
    with pytest.raises(ValueError, match="not in SOV's table"):
        sp.want_args(ger.index, "focus", "GER_currency_reforms", "more", tag="SOV")
    with pytest.raises(ValueError, match="cannot be weighed"):
        bad = next(i for i in ger.catalog.for_kind("decision") if not i.steerable)
        sp.want_args(ger.index, "decision", bad.id, "more")
    # the dispatch, run by the fake game's interpreter, sets that row's variable on GER only
    vm = ScriptVM(FakeMemory(), [(ger.mod / sp.DISPATCH_FILE).read_text(encoding="utf-8")])
    g = vm.countries["GER"] = Country("GER")
    s = vm.countries["SOV"] = Country("SOV")
    option = sp.lookup(ger.index, "event", "germany.4#1")
    for kind, row, step in ((1, item.row, 4), (2, option.row, 1)):
        vm.set(g, "llmb_mb_a0", kind)
        vm.set(g, "llmb_mb_a1", row)
        vm.set(g, "llmb_mb_a2", step)
        vm.set(g, "llmb_mb_ok", 1)
        vm.run("GER", sp.DISPATCH_EFFECT)
        assert vm.get(g, "llmb_mb_ok") == 1
    assert vm.get(g, item.variable) == 4 and vm.get(g, option.variable) == 1
    assert vm.get(s, item.variable) == 0 and vm.unknown == []
    vm.set(g, "llmb_mb_a1", sp.ROW_LIMIT)                     # past the kind's rows
    vm.run("GER", sp.DISPATCH_EFFECT)
    assert vm.get(g, "llmb_mb_ok") == 2
    removed = sp.uninstall(ger.mod)
    assert ger.mod / sp.DISPATCH_FILE in removed and not sp.bound()
    assert not any(p.suffix == ".txt" for p in ger.mod.rglob("*"))


# --- clause 4: documented script -------------------------------------------------------------


def test_417_every_effect_and_trigger_generated_is_documented(ger):
    gates = " ".join(sp.gate(k, 7) for k in sp.KINDS)
    triggers = []
    for _k, _o, mod in S.parse(gates):
        assert {k for k, _o, _v in mod} <= {"factor", "add", "check_variable", "FROM", "ROOT"}
        triggers += [f"{k} = {{ {S.inline(v)} }}" for k, _o, v in mod if k not in ("factor", "add")]
    extra = [("common/scripted_triggers/llmb_steer_gates.txt",
              "llmb_steer_gates = { " + " ".join(triggers) + " }"),
             (sp.DISPATCH_FILE, ger.files[sp.DISPATCH_FILE])]
    checker = mod_docs.check(MOD, extra=extra, also_defined=mod_docs.playset_defined(INSTALL))
    assert checker.missing == [], checker.missing[:5]


def test_417_the_live_op_leaves_the_country_op_file_budget_alone(ger, monkeypatch):
    monkeypatch.setattr(sp, "_BOUND", {"installed": "x", "index": ger.index})
    op = next(o for o in mb_ops.all_ops(fake_body) if o.name == sp.OP_NAME)
    text = "\n".join(mb_ops.op_tree(op, "GER", mb_ops.Tables()))
    assert len(text.encode()) < 100
    size = len(ger.files[sp.DISPATCH_FILE].encode())
    print(f"dispatch {size / 1e6:.2f} MB")
    assert size < 6_000_000
