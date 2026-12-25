"""#451: every focus and every event option can be steered. A focus without ``ai_will_do`` and an
option without ``ai_chance`` get a block that weighs the game's default weight (1, inferred from
the install's special-project documentation of the same blocks; the fake VM's weigher assumes it
too, so these tests pin the insertion and the gate arithmetic, and only live test 8 can show the
engine agrees) plus steer_patch's gate, so the unsteered game weighs them as before and a want moves
them like any other row; on in the live install, event_steer's compose and the plan copies, for
every file of the playset, mods included."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import baked, focus_steer, mb_ops
from hoi4_harness import event_steer as E
from hoi4_harness import steer_patch as sp
from hoi4_harness.fakememgame import Country, FakeMemory, ScriptVM
from hoi4_harness.modcontext import script as S

INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")

#: The game's weight of an entry without its weight block, read by hand from the install's
#: documentation (not from steer_patch): special_projects_documentation.md:322 (ai_chance
#: "defaults to 1") and special_projects/projects/documentation.md:143 (ai_will_do "Default
#: value is 1").
DOC_DEFAULT = 1.0
DOC_LINES = [("common/special_projects/special_projects_documentation.md", 322, "defaults to 1"),
             ("common/special_projects/projects/documentation.md", 143, "Default value is 1")]


def weight(vm: ScriptVM, country: Country, block: list | None) -> float:
    """A weight block as the game computes it: no block weighs the documented default; else
    base/factor (the default when neither is written), then each modifier in order."""
    if block is None:
        return DOC_DEFAULT
    value = DOC_DEFAULT
    for key, _op, raw in block:
        if key in ("base", "factor"):
            value = float(raw)
    for key, _op, mod in block:
        if key == "modifier" and vm._all(country, [n for n in mod if n[0] not in ("factor", "add")]):
            for k, _o, v in mod:
                if k == "factor":
                    value *= float(v)
                elif k == "add":
                    value += float(v)
    return value


def _block(entry: list, key: str) -> list | None:
    found = [b for k, _o, b in entry if k == key]
    return found[0] if found else None


def _focus(text: str, fid: str) -> list:
    for key, _o, body in S.parse(text):
        if key == "focus_tree":
            for k, _oo, focus in body:
                if k == "focus" and S.text(focus, "id") == fid:
                    return focus
        elif key in ("shared_focus", "joint_focus") and S.text(body, "id") == fid:
            return body
    raise KeyError(fid)


def _options(text: str, event: str) -> list[list]:
    for key, _o, body in S.parse(text):
        if key in ("country_event", "news_event") and S.text(body, "id") == event:
            return [b for k, _oo, b in body if k == "option"]
    raise KeyError(event)


FOCUS = ("focus_tree = {\n\tid = mod_tree\n"
         "\tfocus = { id = m_bare cost = 10 }\n"
         "\tfocus = { id = m_weighed cost = 10 ai_will_do = { factor = 3 } }\n}\n"
         "shared_focus = { id = m_shared cost = 5 }\n")
EVENTS = ("add_namespace = m\n"
          "country_event = {\n\tid = m.1\n\ttitle = m.1.t\n"
          "\toption = { name = m.1.a }\n"
          "\toption = { name = m.1.b }\n"
          "\toption = { name = m.1.c ai_chance = { factor = 4 } }\n}\n"
          "country_event = { id = m.2 title = m.2.t option = { name = m.2.a ai_chance = 5 } }\n")


# --- clause 1: the documented default, and the added block weighs it -----------------------------


def test_451_the_default_weight_is_the_installs_documented_one():
    assert sp.DEFAULT_WEIGHT == DOC_DEFAULT == 1
    assert sp.KIND_SPECS["focus"].missing == "ai_will_do = { factor = 1"
    assert sp.KIND_SPECS["event"].missing == "ai_chance = { factor = 1"
    if not INSTALL.exists():
        pytest.skip("needs the HOI4 install (read only) for the documentation lines")
    for rel, line, words in DOC_LINES:
        text = (INSTALL / rel).read_text(encoding="utf-8-sig", errors="replace").splitlines()
        assert words in text[line - 1], (rel, line, text[line - 1])


def test_451_an_unsteered_added_block_weighs_the_same_as_no_block_in_the_fake_vm():
    vm = ScriptVM(FakeMemory())
    ger = vm.countries["GER"] = Country("GER")
    patched, count = sp.patch_text("focus", FOCUS)
    assert count == 3
    rows = {i.id: i.row for i in sp.scan("focus", FOCUS)}
    for fid in ("m_bare", "m_weighed", "m_shared"):
        before = weight(vm, ger, _block(_focus(FOCUS, fid), "ai_will_do"))
        after = _block(_focus(patched, fid), "ai_will_do")
        assert after is not None
        assert weight(vm, ger, after) == before, fid                  # nothing set: the same
    # the bare focus weighs the default with the block too, and every want moves it
    bare = _block(_focus(patched, "m_bare"), "ai_will_do")
    seen = {}
    for step in sp.STEPS:
        vm.set(ger, sp.variable("focus", rows["m_bare"]), sp.step_number(step))
        seen[step] = weight(vm, ger, bare)
    assert seen == {"clear": 1, "forbid": 0, "more": 110, "much_more": 1100, "only": 110000}
    # event options: the AI's weights over one window are unchanged while nothing is set
    events, n = sp.patch_text("event", EVENTS)
    assert n == 3                                       # m.2's single-value ai_chance: refused
    fresh = Country("GER")
    plain = [weight(vm, fresh, _block(o, "ai_chance")) for o in _options(EVENTS, "m.1")]
    gated = [weight(vm, fresh, _block(o, "ai_chance")) for o in _options(events, "m.1")]
    assert plain == gated == [1, 1, 4]
    vm.set(fresh, sp.variable("event", 1), sp.step_number("only"))
    assert [weight(vm, fresh, _block(o, "ai_chance")) for o in _options(events, "m.1")] == [110000, 1, 4]


@pytest.fixture(scope="module")
def ger():
    if not INSTALL.exists():
        pytest.skip("needs the HOI4 install (read only)")
    channel = baked.offline_channel(INSTALL, "GER")
    files = sp.generate_files(channel.index, ["GER"])
    return SimpleNamespace(index=channel.index, channel=channel, catalog=sp.build(channel.index),
                           files=files)


def test_451_vanilla_ger_every_focus_and_option_is_steerable_and_weighs_as_before(ger):
    tree = ger.index.trees_for("GER")[0]
    mine = [i for i in ger.catalog.for_kind("focus") if i.parent == tree.id]
    assert len(mine) == 438 and all(i.steerable for i in mine)
    rows = sp.tag_rows(ger.index, "GER")
    assert sum(1 for i in rows if i.kind == "focus") == 438
    assert all(i.steerable for i in ger.catalog.for_kind("event"))
    events = sp._event_scan(ger.index, ger.catalog)
    offered = {i.id for i in ger.catalog.for_kind("event")
               if "GER" in events.get(i.parent, frozenset()) or not events.get(i.parent)}
    assert offered == {i.id for i in rows if i.kind == "event"}
    # a GER focus with no ai_will_do in the game's file: the copy weighs it 1 until a want is set
    rel = "common/national_focus/germany.txt"
    original = sp.read_text(sp.source_files(ger.index, "focus")[rel])
    copy = ger.files[rel].split("\n", 1)[1]
    bare = [i for i in mine if _block(_focus(original, i.id), "ai_will_do") is None]
    assert len(bare) == 326
    vm = ScriptVM(FakeMemory())
    c = vm.countries["GER"] = Country("GER")
    for item in bare[:25]:
        block = _block(_focus(copy, item.id), "ai_will_do")
        assert weight(vm, c, block) == weight(vm, c, None) == 1, item.id
        vm.set(c, item.variable, sp.step_number("only"))
        assert weight(vm, c, block) == 110000
        vm.set(c, item.variable, sp.step_number("forbid"))
        assert weight(vm, c, block) == 0
    # the dispatch carries every row and stays small; the per-country op file does not change
    size = len(ger.files[sp.DISPATCH_FILE].encode())
    print(f"dispatch {size / 1e6:.2f} MB")
    assert size < 6_000_000
    assert f"set_variable = {{ {bare[0].variable} = llmb_mb_a2 }}" in ger.files[sp.DISPATCH_FILE]


def test_451_the_want_op_leaf_does_not_grow_with_the_rows(ger, monkeypatch):
    monkeypatch.setattr(sp, "_BOUND", {"installed": "x", "index": ger.index})
    op = next(o for o in mb_ops.all_ops(lambda t, o: ("", 0.0)) if o.name == sp.OP_NAME)
    text = "\n".join(mb_ops.op_tree(op, "GER", mb_ops.Tables()))
    assert len(text.encode()) == 55                         # measured on main before #451


# --- clause 2: on in the live install, event_steer's compose and the plan copies, mods too -------


def _playset(tmp_path):
    """A game with no focus or event of its own and a mod that brings both, then the bridge."""
    from hoi4_harness.identifiers import Playset

    game = tmp_path / "game"
    (game / "common").mkdir(parents=True)
    (game / "events").mkdir()
    mod = tmp_path / "other_mod"
    (mod / "common" / "national_focus").mkdir(parents=True)
    (mod / "events").mkdir()
    (mod / "descriptor.mod").write_text('name="Other"\n', encoding="utf-8")
    (mod / "common" / "national_focus" / "mod_tree.txt").write_text(FOCUS, encoding="utf-8")
    (mod / "events" / "Mod.txt").write_text(EVENTS, encoding="utf-8")
    bridge = tmp_path / "llm_bridge"
    (bridge / "events").mkdir(parents=True)
    (bridge / "descriptor.mod").write_text('name="LLM Bridge"\n', encoding="utf-8")
    trees = [SimpleNamespace(id="mod_tree", focuses=["m_bare", "m_weighed"], shared=["m_shared"])]
    index = SimpleNamespace(playset=Playset.from_paths(game, [mod, bridge]), tags={"GER", "ENG"},
                            trees_for=lambda tag: trees if tag == "GER" else [])
    return index, bridge


def test_451_a_mods_focuses_and_options_without_weights_are_gated_by_the_live_install(tmp_path,
                                                                                      monkeypatch):
    monkeypatch.setattr(sp, "_BOUND", {})
    monkeypatch.setattr(sp, "_CACHE", {})
    index, bridge = _playset(tmp_path)
    baked._install_steer(bridge, "GER", index)
    assert sp.bound()
    table = json.loads((bridge / sp.ROWS_FILE).read_text(encoding="utf-8"))["tags"]["GER"]
    ids = {(k, i) for k, _r, i in table}
    assert {("focus", "m_bare"), ("focus", "m_weighed"), ("focus", "m_shared")} <= ids
    assert {("event", "m.1#1"), ("event", "m.1#2"), ("event", "m.1#3")} <= ids
    assert ("event", "m.2#1") not in ids                    # a single-value ai_chance
    focus = (bridge / "common" / "national_focus" / "mod_tree.txt").read_text(encoding="utf-8")
    bare = sp.lookup(index, "focus", "m_bare")
    assert f"ai_will_do = {{ factor = 1{sp.full_gate('focus', bare.row)} }}" in focus
    # event_steer's compose (the copy the live answers need) carries the added blocks too
    refused: list[str] = []
    E.install(bridge, index, "GER", {}, refused)
    copy = (bridge / "events" / "Mod.txt").read_text(encoding="utf-8")
    assert E.owner(bridge / "events" / "Mod.txt") == ""
    for n in (1, 2):
        item = sp.lookup(index, "event", f"m.1#{n}")
        assert f"ai_chance = {{ factor = 1{sp.gate('event', item.row)} }}" in copy
    vm = ScriptVM(FakeMemory())
    c = vm.countries["GER"] = Country("GER")
    body = copy.split("\n", 1)[1]
    assert [weight(vm, c, _block(o, "ai_chance")) for o in _options(body, "m.1")] == [1, 1, 4]


def test_451_the_plan_copies_carry_the_gate_on_a_focus_without_ai_will_do(tmp_path, monkeypatch):
    monkeypatch.setattr(sp, "_BOUND", {})
    monkeypatch.setattr(sp, "_CACHE", {})
    index, _bridge = _playset(tmp_path)
    rel = "common/national_focus/mod_tree.txt"
    rows = focus_steer.gate_rows(index, rel)
    assert set(rows) == {"m_bare", "m_weighed", "m_shared"}
    text, _ = focus_steer.compose(FOCUS, rows, {"m_bare": 0})
    vm = ScriptVM(FakeMemory())
    c = vm.countries["GER"] = Country("GER")
    block = _block(_focus(text, "m_bare"), "ai_will_do")
    assert weight(vm, c, block) == 1                        # no flag, no want: the game's own
    vm.set(c, sp.variable("focus", rows["m_bare"]), sp.step_number("only"))
    assert weight(vm, c, block) == 110000
    # the shared focus is outside focus_steer's plan patch: steer_patch's added block gates it
    assert f"ai_will_do = {{ factor = 1{sp.full_gate('focus', rows['m_shared'])} }}" in text
    # the plan answers an event whose options have no ai_chance: the plan's block gets the gate
    events = E.compose(EVENTS, {"m.1": ["GER"]},
                       {f"m.1#{n}": sp.lookup(index, "event", f"m.1#{n}").row for n in (1, 2, 3)})[0]
    for o in _options(events, "m.1")[:2]:
        assert "llmb_w_event_" in json.dumps(_block(o, "ai_chance"))


# --- clause 3: focus_steer and event_steer no longer refuse them, and say so ----------------------


def test_451_live_orders_take_a_focus_and_an_option_that_had_no_weight(tmp_path, monkeypatch):
    monkeypatch.setattr(sp, "_BOUND", {})
    monkeypatch.setattr(sp, "_CACHE", {})
    monkeypatch.setattr(E, "_WINDOWS", {})
    monkeypatch.setattr(E, "_CATALOGS", {})
    index, bridge = _playset(tmp_path)
    baked._install_steer(bridge, "GER", index)
    E.install(bridge, index, "GER", {}, [])
    sp.mark_installed(bridge)
    # answer_events: option 1 of m.1 has no ai_chance in the mod's file; it is answered live
    posts, notes = E.live_orders({"name": "answer_events", "arguments": {"events": {"m.1": 1}}},
                                 index, "GER")
    got = {p["arguments"]["row"]: p["arguments"]["step"] for p in posts}
    one, two, three = (sp.lookup(index, "event", f"m.1#{n}").row for n in (1, 2, 3))
    assert got == {one: 4, two: 1, three: 1} and notes == []
    # a single-value ai_chance still has no row: refused, with the reason
    with pytest.raises(E.LiveRefused, match="can be weighed live .*single value"):
        E.live_orders({"name": "answer_events", "arguments": {"events": {"m.2": 1}}}, index, "GER")
    # set_focus_path: the installed table has the bare focus, so it gets its want
    rows = focus_steer.installed_rows(bridge, "GER")
    assert rows is not None and "m_bare" in rows
    posts, wanted, left = focus_steer.wants(["m_bare", "m_shared"], [], rows, {})
    assert left == [] and wanted == {"m_bare": "only", "m_shared": "only"}


def test_451_the_reply_texts_no_longer_blame_a_missing_weight_block(tmp_path, monkeypatch):
    monkeypatch.setattr(focus_steer, "_STATE", {})
    focus_steer._save("GER", tmp_path, {"unsteerable": ["x"]})
    note = focus_steer.note("GER", tmp_path)
    assert "x cannot be weighed live" in note and "no row in the installed weight table" in note
    assert "no ai_will_do in the game's files" not in note
    opts = [E.Option(n, f"m.9.{n}", "", f"name = m.9.{n}") for n in (1, 2)]
    event = E.Event("m.9", "country_event", "events/Mod.txt", None, None, False, True, "", opts)
    assert "weighs the default 1" in E.ai_default(event)
    # an option without ai_chance next to one with: shown at the default, not as unknown
    opts[1] = E.Option(2, "m.9.2", "", "name = m.9.2 ai_chance = { factor = 3 }")
    assert "leans to option 2 (base weights 1/3)" in E.ai_default(event)
    doc = (Path(__file__).resolve().parents[1] / "docs" / "steer-patch.md").read_text(encoding="utf-8")
    assert "ai_will_do = { factor = 1 <the gate> }" in doc and "special_projects_documentation.md:322" in doc
