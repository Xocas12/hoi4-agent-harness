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

# The gate as docs/steer-patch.md writes it, by hand (not from steer_patch): five modifiers on
# one variable, the check wrapped in FROM/ROOT for abilities/diplomatic actions.
# (placeholders that no scope name contains: a bare "T" also replaced the T of ROOT)
_CHECK = (r"(?:check_variable = \{ <V> <T> \}|FROM = \{ check_variable = \{ <V> <T> \} \}"
          r"|ROOT = \{ check_variable = \{ <V> <T> \} \})")


def _check(test: str) -> str:
    return _CHECK.replace("<V>", r"llmb_w_[a-z]+_\d+").replace("<T>", test)


DOC_GATE = (rf" modifier = \{{ factor = 0 {_check('= 1')} \}}"
            rf" modifier = \{{ add = 10 {_check('> 1')} \}}"
            rf" modifier = \{{ factor = 10 {_check('> 1')} \}}"
            rf" modifier = \{{ factor = 10 {_check('> 2')} \}}"
            rf" modifier = \{{ factor = 100 {_check('> 3')} \}}")


#: The pick gate a focus gets after the five (#477), as docs/llm-decisions.md writes it: two
#: modifiers, no factor (the factor = 10000 third went in #477's review, #498).
DOC_PICK = (r" modifier = \{ factor = 0 check_variable = \{ llmb_xh_focus = 1 \} "
            r"NOT = \{ check_variable = \{ llmb_x_focus = \d+ \} \} \}"
            r" modifier = \{ add = 10 check_variable = \{ llmb_x_focus = \d+ \} \}")
DOC_GATE = DOC_GATE + f"(?:{DOC_PICK})?"


#: The block added to a focus / event option without one (#451), as docs/steer-patch.md writes it.
DOC_ADDED = rf" (?:ai_will_do|ai_chance) = \{{ factor = 1{DOC_GATE} \}} "


def strip(text: str) -> str:
    """The patched text with the header, every added block and every gate removed, from their
    documented shapes, not from patch_text's insert list or steer_patch's own regex."""
    bom = "\ufeff" if text.startswith("\ufeff") else ""
    body = text[len(bom):]
    head, _, rest = body.partition("\n")
    assert head.rstrip("\r") == sp.HEADER
    return bom + re.sub(DOC_GATE + " ", "", re.sub(DOC_ADDED, "", rest))


def raw(path: Path) -> str:
    """The original file's bytes as text (BOM and line endings kept)."""
    return path.read_bytes().decode("utf-8")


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
    focus = sp.lookup(ger.index, "focus", "GER_remilitarize_the_rhineland")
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
    # the vanilla files the strict reader refuses (unbalanced braces) are named, not dropped
    assert ger.refused == [r for r in ger.refused if "was not read" in r]
    assert set(ger.catalog.skipped) <= {"common/national_focus/TSR_lingguang_incident_joint_branch.txt",
                                        "common/doctrines/subdoctrines/sea/navy_submarine_doctrines.txt"}


def test_417_the_per_country_table(ger):
    rows = sp.tag_rows(ger.index, "GER")
    kinds = {k: sum(1 for i in rows if i.kind == k) for k in sp.KINDS}
    print("GER table:", kinds)
    ids = {(i.kind, i.id) for i in rows}
    assert ("focus", "GER_remilitarize_the_rhineland") in ids
    assert ("focus", "SOV_collectivization") not in ids        # another country's tree
    assert all(i.steerable for i in rows)
    tree = ger.index.trees_for("GER")[0]
    assert kinds["focus"] == sum(1 for i in ger.catalog.for_kind("focus")
                                 if i.parent == tree.id and i.steerable) > 100
    decisions = {d.id for d in ger.index.mod_context().decision_for("GER")}
    assert {i.id for i in rows if i.kind == "decision"} == decisions & {
        i.id for i in ger.catalog.for_kind("decision") if i.steerable}
    # a GER event is in, a SOV-only event is out, a generic one is in
    named = sp._event_scan(ger.index, ger.catalog)
    assert any(i.kind == "event" and "GER" in named[i.parent] for i in rows)
    sov_only = [e for e, tags in sp._event_scan(ger.index, ger.catalog).items() if tags == {"SOV"}]
    assert sov_only and not any(("event", f"{e}#1") in ids for e in sov_only)
    # the files copied for GER are exactly the files of its rows (and the dispatch, and since
    # #477 the AI strategy plans with a focus list, which test_477 checks)
    assert {f for f in ger.files if not f.startswith(sp.PLAN_FOLDER + "/")} - {sp.DISPATCH_FILE} == {
        i.file for i in rows}


# --- clause 2: round trip and fidelity ---------------------------------------------------------


def test_417_every_copy_is_the_original_plus_the_gates_byte_for_byte(ger):
    checked = 0
    for rel, patched in ger.files.items():
        if rel == sp.DISPATCH_FILE or rel.startswith(sp.PLAN_FOLDER + "/"):
            continue
        kind = next(k for k in sp.KINDS if rel.startswith(sp.KIND_SPECS[k].folder + "/"))
        original = raw(sp.source_files(ger.index, kind)[rel])
        assert strip(patched) == original, rel
        assert patched.startswith("\ufeff") == original.startswith("\ufeff")
        body = patched.lstrip("\ufeff").partition("\n")[2]
        S.parse(body)                                       # the game-style reader takes it
        # braces balance, or are off only at the end of the file as in the original (#914:
        # vanilla navy_submarine_doctrines.txt ends inside its last entry)
        event_steer._Doc(body, strict=event_steer.EDGES)
        before, after = sp.scan(kind, original, rel), sp.scan(kind, body, rel)
        assert [(i.id, i.steerable) for i in before] == [(i.id, i.steerable) for i in after], rel
        # one gate per weight block of a steerable entry
        gates = len(re.findall(DOC_GATE, body))
        assert gates == len(sp.GATE_RE.findall(body))
        doc = event_steer._Doc(original, strict=event_steer.EDGES)
        want = sum(len(sp._verdict(kind, doc, e)[1]) for e in sp._entries(kind, doc))
        assert gates == want, rel
        checked += 1
    plans = sum(1 for rel in ger.files if rel.startswith(sp.PLAN_FOLDER + "/"))
    assert checked == len(ger.files) - 1 - plans > 100


def test_417_patch_text_composes_over_event_steers_patch(ger):
    rel = "events/Germany.txt" if "events/Germany.txt" in ger.files else next(
        r for r in ger.files if r.startswith("events/"))
    original = sp.read_text(sp.source_files(ger.index, "event")[rel])
    logged, _ = event_steer.patch(original, {})
    rows = {i.id: i.row for i in ger.catalog.items if i.file == rel and i.kind == "event"}
    both, count = sp.patch_text("event", logged, rows)
    alone, count_alone = sp.patch_text("event", original, rows)
    assert count == count_alone > 0
    assert both.count("llmb_w_event_") == alone.count("llmb_w_event_")
    assert re.sub(DOC_GATE + " ", "", re.sub(DOC_ADDED, "", both)) == logged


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


@pytest.mark.parametrize("kind", sorted(SAMPLE))
def test_417_a_patched_sample_is_the_original_plus_the_documented_gates(kind):
    """The byte-for-byte check of the install test, on the samples, so CI runs it: removing the
    documented gate (and on a focus the documented pick gate) and added blocks gives the original
    back. The install test went red when the pick gate lost its factor in #498 and DOC_PICK kept it."""
    patched, count = sp.patch_text(kind, SAMPLE[kind])
    assert count > 0 and len(re.findall(DOC_GATE, patched)) == count     # one block per sample entry
    assert strip(f"{sp.HEADER}\n{patched}") == SAMPLE[kind]
    if kind in sp.PICK_KINDS:
        assert re.search(DOC_PICK, patched)


#: Written by hand from the docs: ability weights read the country through FROM (vanilla's
#: generic_leader_abilities.txt), ai_desire through ROOT (the sender).
SCOPES = {"ability": "FROM", "diplo": "ROOT"}


def test_417_each_kind_reads_the_variable_in_its_own_scope():
    for kind, text in SAMPLE.items():
        patched, count = sp.patch_text(kind, text)
        assert count >= 1, kind
        scope = SCOPES.get(kind, "")
        if scope:
            assert f"{scope} = {{ check_variable = {{ llmb_w_{kind}_1 = 1 }} }}" in patched, kind
            assert patched.count(f"{scope} = {{ check_variable") == 5 * count
        else:
            plain = patched.replace("limit = { check_variable", "")
            if kind in sp.PICK_KINDS:                    # the pick gate (#477) checks no scope either
                plain = plain.replace("NOT = { check_variable", "")
            assert "= { check_variable" not in plain, kind
    ability, _ = sp.patch_text("ability", SAMPLE["ability"])
    assert "x_hold" in ability and "llmb_w_ability_2" not in ability      # no ai_will_do: refused
    decision = sp.scan("decision", SAMPLE["decision"])
    assert [(i.id, i.steerable) for i in decision] == [("dec_one", True), ("dec_two", False)]
    # a focus or event option without its weight block gets one at the game's default (#451);
    # the other kinds still refuse such an entry
    focus, n = sp.patch_text("focus", SAMPLE["focus"])
    assert n == 3 and focus.count("ai_will_do = { factor = 1 modifier") == 2
    scanned = sp.scan("focus", SAMPLE["focus"])
    assert [(i.id, i.steerable, i.parent) for i in scanned] == [
        ("f_one", True, "t"), ("f_two", True, "t"), ("s_one", True, "shared")]
    event, n = sp.patch_text("event", SAMPLE["event"])
    assert n == 2 and event.count("ai_chance = { factor = 1 modifier") == 1
    assert [(i.id, i.steerable) for i in sp.scan("event", SAMPLE["event"])] == [
        ("x.1#1", True), ("x.1#2", True)]
    assert {k for k in sp.KINDS if sp.KIND_SPECS[k].add_missing} == {"focus", "event"}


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
    args = sp.want_args(ger.index, "focus", "GER_remilitarize_the_rhineland", "only", tag="GER")
    item = sp.lookup(ger.index, "focus", "GER_remilitarize_the_rhineland")
    number, cells = mb_ops.encode(sp.OP_NAME, args, ops, tables)
    assert number == op.op and cells[:3] == [1, item.row, 4]
    with pytest.raises(ValueError, match="not in SOV's table"):
        sp.want_args(ger.index, "focus", "GER_remilitarize_the_rhineland", "more", tag="SOV")
    with pytest.raises(ValueError, match="cannot be weighed"):
        bad = next(i for i in ger.catalog.for_kind("decision") if not i.steerable)
        sp.want_args(ger.index, "decision", bad.id, "more")
    # the dispatch, run by the fake game's interpreter, sets that row's variable on GER only
    vm = ScriptVM(FakeMemory(), [(ger.mod / sp.DISPATCH_FILE).read_text(encoding="utf-8")])
    g = vm.countries["GER"] = Country("GER")
    s = vm.countries["SOV"] = Country("SOV")
    option = next(i for i in sp.tag_rows(ger.index, "GER") if i.kind == "event")
    for kind, row, step in ((1, item.row, 4), (2, option.row, 1)):
        vm.set(g, "llmb_mb_a0", kind)
        vm.set(g, "llmb_mb_a1", row)
        vm.set(g, "llmb_mb_a2", step)
        vm.set(g, "llmb_mb_ok", 1)
        vm.run("GER", sp.DISPATCH_EFFECT)
        assert vm.get(g, "llmb_mb_ok") == 1
    assert vm.get(g, item.variable) == 4 and vm.get(g, option.variable) == 1
    assert vm.get(s, item.variable) == 0 and vm.unknown == []
    for row in (sp.ROW_LIMIT, 0):                             # past the kind's rows, or none
        vm.set(g, "llmb_mb_a1", row)
        vm.set(g, "llmb_mb_ok", 1)
        vm.run("GER", sp.DISPATCH_EFFECT)
        assert vm.get(g, "llmb_mb_ok") == 2
    # the op stays off when the bound playset numbers rows unlike the installed dispatch
    stamp = sp.installed_fingerprint(ger.mod)
    assert stamp == sp.fingerprint(ger.catalog)
    monkeypatch.setattr(sp, "fingerprint", lambda catalog: "000000000000")
    assert not sp.mark_installed(ger.mod) and mb_ops.op_tree(op, "GER", tables) == []
    monkeypatch.undo()
    monkeypatch.setattr(sp, "_BOUND", {})
    sp.install(ger.mod, ger.index, ["GER"])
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


def test_417_install_leaves_another_patchers_copy_alone_and_drops_its_own_stale_copies(ger, tmp_path,
                                                                                      monkeypatch):
    monkeypatch.setattr(sp, "_BOUND", {})
    rows = sp.tag_rows(ger.index, "GER")
    theirs = next(i.file for i in rows if i.kind == "event")
    (tmp_path / theirs).parent.mkdir(parents=True)
    (tmp_path / theirs).write_text(event_steer.HEADER + " tags=GER\nfoo\n", encoding="utf-8")
    stale = tmp_path / "common/national_focus/llmb_old.txt"
    stale.parent.mkdir(parents=True)
    stale.write_text(sp.HEADER + "\n", encoding="utf-8")
    refused: list[str] = []
    sp.install(tmp_path, ger.index, ["GER"], refused=refused)
    assert (tmp_path / theirs).read_text(encoding="utf-8").startswith(event_steer.HEADER)
    assert any(theirs in r and "another patcher" in r for r in refused)
    assert not stale.exists()
    ours = next(i.file for i in rows if i.kind == "focus")
    assert sp.owned(tmp_path / ours)
    sp.uninstall(tmp_path)
