"""#427 The surface probe and you/surfaces.md (wave 3c): a per-country mod script that logs, as
bitmasks, which decisions, buttons, inlays, ranges and actions the country's screens show and allow
now, and the numbers its windows show; the parser; the page and view.

The invented mod in tests/fixtures/surface_mod (on the small fixture game) runs everywhere; the
vanilla tests read the real HOI4 1.20 install (read only) and are skipped where it is absent.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from hoi4_harness import hooks, mb_ops, mod_docs
from hoi4_harness import surface_page as page
from hoi4_harness import surface_probe as P
from hoi4_harness.modcontext import script as S
from hoi4_harness.modcontext.catalog import SurfaceCatalog

HERE = Path(__file__).parent
GAME = HERE / "fixtures" / "modctx" / "game"
MOD = HERE / "fixtures" / "surface_mod"
INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
DOCS = INSTALL / "documentation"
needs_install = pytest.mark.skipif(not (INSTALL / "common").is_dir(),
                                   reason="needs the HOI4 install (read only)")


@pytest.fixture(scope="module")
def cat():
    return SurfaceCatalog.from_paths(GAME, [MOD])


@pytest.fixture(scope="module")
def fin(cat):
    return P.build_layout(cat, "FIN")


@pytest.fixture(autouse=True)
def _clean_states():
    page.reset()
    yield
    page.reset()


def _balanced(text: str) -> bool:
    depth = 0
    for line in text.splitlines():
        code = re.sub(r'"[^"]*"', '""', line.split("#", 1)[0])
        for ch in code:
            depth += {"{": 1, "}": -1}.get(ch, 0)
            if depth < 0:
                return False
    return depth == 0


def _keys(nodes, out: set) -> set:
    for key, _op, value in nodes:
        if key:
            out.add(key)
        if isinstance(value, list):
            _keys(value, out)
    return out


#: The tokens the probe's own wrapper writes (the guards inside are the game's, verbatim).
OWN_TOKENS = {"log", "set_temp_variable", "add_to_temp_variable", "set_variable", "if", "limit",
              "check_variable", "OR", "NOT", "AND", "any_country", "tag", "ROOT", "var", "value",
              "compare", "has_country_flag", "clr_country_flag", "set_country_flag", "always",
              "effect", "on_actions", "SWE", "GER", "for_each_scope_loop", "for_each_loop",
              "array", "index"}


def _own_tokens(script: str, guards: list[str]) -> set[str]:
    for g in sorted(guards, key=len, reverse=True):
        script = script.replace(g, "")
    keys = _keys(S.parse(script), set())
    return {k for k in keys if not k.startswith("llmb_")}


# --- the script ---------------------------------------------------------------------------------


def test_427_generated_script_parses_with_balanced_braces_and_documented_tokens(cat, fin):
    text = P.probe_script(cat, "FIN", fin)
    assert _balanced(text)
    nodes = S.parse(text)
    assert [n[0] for n in nodes] == ["llmb_FIN_surface_probe"]
    guards = [c.script for it in cat.items("FIN") for c in it.guard]
    guards += [P._human_view(g) for g in guards]
    guards += [g.replace("$TARGET$", t) for g in guards for t in ("SWE", "GER", "PREV")]
    unknown = _own_tokens(text, guards) - OWN_TOKENS
    assert not unknown, unknown
    on = P.on_actions("FIN")
    assert _balanced(on)
    events = {k for k, _o, _v in S.parse(on)[0][2]}
    assert events == {"on_weekly_FIN", "on_monthly_FIN", "on_daily_FIN"}
    assert f"has_country_flag = {P.FORCE_FLAG}" in on and f"clr_country_flag = {P.FORCE_FLAG}" in on
    assert "llmb_spf = 1" in on.split("on_monthly_FIN")[1].split("\n")[0]
    weekly = on.split("on_weekly_FIN")[1].split("\n")[0]
    assert "llmb_spf = 0" in weekly and f"NOT = {{ has_country_flag = {P.first_flag()} }}" in weekly


def _undocumented(files: dict[str, str], tag: str, also_defined=()) -> list:
    """mod_docs' check (the documentation snapshot) over the generated files; ``on_weekly_<TAG>``
    is documented as ``on_weekly_TAG``."""
    import tempfile

    documented = mod_docs.load_snapshot()
    extra = [(k, v) for k, v in files.items() if k.startswith("common/")]
    checker = mod_docs.check(Path(tempfile.mkdtemp()), extra=extra, also_defined=also_defined)
    return [m for m in checker.missing
            if not (m[1].endswith(f"_{tag}") and m[1][:-len(tag)] + "TAG" in documented)]


def test_427_generated_files_use_only_documented_keywords(cat):
    assert _undocumented(P.mod_files_for(cat, "FIN"), "FIN") == []


@needs_install
def test_427_every_wrapper_token_is_in_the_installs_documentation():
    docs = "\n".join(p.read_text(encoding="utf-8", errors="replace")
                     for p in DOCS.glob("*_documentation.md"))
    for token in ("set_temp_variable", "add_to_temp_variable", "set_variable", "check_variable",
                  "log", "any_country", "has_country_flag", "clr_country_flag", "set_country_flag",
                  "power_balance_value", "power_balance_weekly"):
        assert f"## {token}" in docs or f"### {token}" in docs, token
    on_actions = (INSTALL / "common" / "on_actions" / "00_on_actions.txt").read_text(
        encoding="utf-8", errors="replace")
    for hook in ("on_daily_GER", "on_weekly_GER", "on_monthly_GER"):
        assert re.search(rf"^\s*{hook}\s*=", on_actions, re.M) or hook == "on_weekly_GER" and \
            any(re.search(r"^\s*on_weekly_[A-Z]{3}\s*=", p.read_text(errors="replace"), re.M)
                for p in (INSTALL / "common" / "on_actions").glob("*.txt")), hook


def test_427_masks_hold_at_most_20_bits_and_log_change_only(cat, fin):
    text = P.probe_script(cat, "FIN", fin)
    assert all(len(ch.entries) <= P.BITS == 20 for ch in fin.chunks)
    adds = [int(v) for v in re.findall(r"add_to_temp_variable = \{ llmb_s[vaon] = (\d+) \}", text)]
    assert adds and max(adds) <= 2 ** 19
    assert sum(2 ** b for b in range(P.BITS)) < 2_147_483        # the fixed-point ceiling
    # Each chunk logs only when one of its five numbers changed, or when forced.
    for ch in fin.chunks:
        block = text.split(f"# chunk {ch.c}:")[1].split("# chunk")[0]
        assert "check_variable = { llmb_spf > 0 }" in block
        for s in ("g", "v", "a", "o", "n"):
            assert f"var = llmb_sp{ch.c}_{s} value = llmb_s{s} compare = equals" in block
    w = next(w for w in fin.windows if w.binding == "FIN_council_seats")
    assert w.change_only
    assert (f"check_variable = {{ var = llmb_spw{w.w} value = FIN_council_seats compare = equals }}"
            in text)


def test_427_group_clauses_wrap_items_and_windows_only_log_while_drawn(cat, fin):
    text = P.probe_script(cat, "FIN", fin)
    gui = text.split("# window numbers: FIN_council_gui")[1].split("# window numbers")[0]
    assert gui.lstrip().startswith(
        "if = { limit = { original_tag = FIN has_country_flag = FIN_council_open }")
    # The list-row number (THIS.FIN_loyalty) is logged once per row, in the row's scope (#662).
    assert "for_each_scope_loop = { array = FIN_council_members" in gui
    assert "|r=[?llmb_spr]|v=[?THIS.FIN_loyalty]" in gui
    assert "[?FIN_council_seats]" in gui


def test_427_targets_are_checked_per_listed_target_or_through_any_country(cat, fin):
    text = P.probe_script(cat, "FIN", fin)
    assert ("OR = { AND = { SWE = { has_war = no } SWE = { exists = yes } } AND = { GER = { has_war = "
            "no } GER = { exists = yes } } }") in text
    # FROM only at the top level: PREV is the target inside ROOT = { } in any_country.
    assert ("any_country = { NOT = { tag = ROOT } exists = yes ROOT = { PREV = { is_neighbor_of = "
            "ROOT } } }") in text
    # A scripted diplomatic action's clauses run in the target (ROOT the sender).
    assert "any_country = { NOT = { tag = ROOT } is_neighbor_of = ROOT ROOT = { original_tag = FIN }" in text


def test_427_is_ai_reads_as_a_human_sees_it_only_at_the_top_level():
    assert P._human_view("is_ai = no has_war = no") == "always = yes has_war = no"
    assert P._human_view("is_ai = yes") == "always = no"
    nested = "any_neighbor_country = { is_ai = no }"
    assert P._human_view(nested) == nested


def test_427_the_live_op_is_discovered_and_sets_the_force_flag():
    ops = mb_ops.collect_domain_ops(["surface_probe"])
    assert [op.name for op in ops] == ["surface_probe.surface_probe"]
    assert ops[0].args_schema == () and not mb_ops.route_kinds(ops[0])
    assert ops[0].effect_body("FIN", {}) == f"set_country_flag = {P.FORCE_FLAG}"
    assert "surface_probe" in mb_ops.scan_domain_modules(Path(P.__file__).parent)


def test_427_mod_files_hook_writes_the_three_files(cat, monkeypatch):
    hooks.load()
    assert P.files in hooks.MOD_FILES
    monkeypatch.setitem(P._CATALOGS, id(cat.ctx.index), cat)
    out = P.files(cat.ctx.index, "fin", {}, [])
    assert set(out) == {"common/scripted_effects/llmb_FIN_surface_probe.txt",
                        "common/on_actions/llmb_FIN_surface_on_actions.txt",
                        "llmb_FIN_surface_layout.txt"}
    layout = P.Layout.from_json(out["llmb_FIN_surface_layout.txt"])
    assert layout.to_json() == P.build_layout(cat, "FIN").to_json()
    assert P.known_layout("FIN", cat.playset_hash) is not None
    assert P.files(None, "FIN", {}, []) == {} and P.files(cat.ctx.index, "bad tag", {}, []) == {}
    # A layout read back from JSON compiles the same script.
    assert P.probe_script(cat, "FIN", layout) == out["common/scripted_effects/llmb_FIN_surface_probe.txt"]


def test_427_rows_follow_the_catalogs_stable_order(cat, fin):
    rows = {it.key: n for n, it in enumerate(cat.items("FIN"), 1)}
    for ch in fin.chunks:
        for e in ch.entries:
            assert rows[e.key] == e.row
    keys = [e.key for ch in fin.chunks for e in ch.entries]
    assert keys == [it.key for it in cat.items("FIN") if it.kind != "window_var"
                    and it.key not in fin.unprobed]


# --- the parser ----------------------------------------------------------------------------------


TRUTH = {
    "decision:FIN_hold_a_vote": {"vis": True, "av": True, "co": False},
    "decision:FIN_once_only": {"vis": True, "na": False},
    "decision:FIN_priced_by_script": {"vis": False},
    "decision:FIN_reads_from_var": {"vis": True},
    "targeted_decision:FIN_court_a_listed_one": {"vis": True, "av": True},
    "targeted_decision:FIN_court_a_neighbour": {"vis": True, "av": False},
    "gui_button:FIN_council_gui.fin_call_session_click": {"vis": True},
    "gui_button:FIN_council_gui.fin_member_pick_click": {"vis": True},
    "inlay_button:fin_reform_inlay.fin_push_reform": {"vis": True, "av": False},
    "continuous_focus:FIN_council_continuous": {"vis": True},
    "bop_range:FIN_council_balance.FIN_council_mid": {"vis": True},
}


def _windows(layout, values: dict[str, str]) -> dict[int, str]:
    return {w.w: values[w.binding] for w in layout.windows if w.binding in values}


def test_427_parser_round_trip_gives_back_each_items_state(fin):
    lines, _stored = P.simulate(fin, TRUTH, groups={"fin_reform_inlay": False},
                                windows=_windows(fin, {"FIN_council_seats": "41.000",
                                                       "FIN_council_mood": "3.000"}))
    state = P.SurfaceState("FIN")
    assert state.feed(["[effectbase.cpp:123]: " + ln for ln in lines]) == len(lines)
    decoded, shown = P.decode(fin, state)
    expect = {
        "decision:FIN_hold_a_vote": (P.BLOCKED, ("co",)),
        "decision:FIN_once_only": (P.RUNNING, ("na",)),
        "decision:FIN_priced_by_script": (P.HIDDEN, ()),
        "decision:FIN_reads_from_var": (P.UNCHECKED, ()),
        "targeted_decision:FIN_court_a_listed_one": (P.PRESS_NOW, ()),
        "targeted_decision:FIN_court_a_neighbour": (P.BLOCKED, ("av",)),
        "gui_button:FIN_council_gui.fin_call_session_click": (P.PRESS_NOW, ()),
        "gui_button:FIN_council_gui.fin_member_pick_click": (P.UNCHECKED, ()),
        "inlay_button:fin_reform_inlay.fin_push_reform": (P.HIDDEN, ()),
        "bop_range:FIN_council_balance.FIN_council_mid": (P.SHOWN, ()),
        "bop_range:FIN_council_balance.FIN_council_left_far": (P.HIDDEN, ()),
    }
    for key, (st, failed) in expect.items():
        assert (decoded[key].state, decoded[key].failed) == (st, failed), key
    assert shown["FIN_council_category"] and not shown["fin_reform_inlay"]
    assert {state.windows[w.w]["v"] for w in fin.windows if w.w in state.windows} == {"41.000", "3.000"}


def test_427_change_only_runs_keep_the_last_numbers(fin):
    lines, stored = P.simulate(fin, TRUTH, date="1936.1.6")
    again, stored = P.simulate(fin, TRUTH, date="1936.1.13", full=False, previous=stored)
    assert not [ln for ln in again if "|surf|" in ln]
    moved = dict(TRUTH, **{"decision:FIN_hold_a_vote": {"vis": True}})
    third, _ = P.simulate(fin, moved, date="1936.1.20", full=False, previous=stored)
    assert len([ln for ln in third if "|surf|" in ln]) == 1
    state = P.SurfaceState("FIN")
    state.feed(lines + again + third)
    decoded, _ = P.decode(fin, state)
    assert decoded["decision:FIN_hold_a_vote"].state == P.PRESS_NOW
    assert decoded["decision:FIN_once_only"].state == P.RUNNING          # from the first run
    assert state.date == "1936-01-20" and state.runs == 3


def test_427_parse_line_keeps_pipes_in_a_window_text_and_skips_unexpanded_tokens(fin):
    row = P.parse_line("x: LLMB|v5|surfw|tag=FIN|h=abc|w=2|v=Council §Y12§! | 3 seats")
    assert row == {"kind": "surfw", "tag": "FIN", "h": "abc", "w": "2", "v": "Council 12 | 3 seats"}
    assert P.parse_line("LLMB|v5|surfx|tag=FIN") is None and P.parse_line("nothing") is None
    state = P.SurfaceState("FIN")
    state.feed(["LLMB|v5|surf|tag=FIN|h=abc|c=1|g=[?llmb_sg]|vis=1|av=1|co=1|na=1",
                "LLMB|v5|surfw|tag=FIN|h=abc|w=2|v=[?FIN_council_seats]",
                "LLMB|v5|surf|tag=GER|h=abc|c=1|g=1|vis=1|av=1|co=1|na=1"])
    assert not state.chunks and not state.windows


def test_427_a_new_playset_drops_the_old_numbers_and_merge_keeps_the_newer(fin):
    old = P.SurfaceState("FIN")
    old.feed(P.simulate(fin, TRUTH, date="1936.1.6")[0])
    assert old.chunks
    old.feed(["LLMB|v5|surfbegin|tag=FIN|h=other|date=1936.2.1|full=1"])
    assert old.playset_hash == "other" and not old.chunks
    a, b = P.SurfaceState("FIN"), P.SurfaceState("FIN")
    a.feed(P.simulate(fin, TRUTH, date="1936.1.6")[0])
    b.feed(P.simulate(fin, dict(TRUTH, **{"decision:FIN_hold_a_vote": {"vis": True}}),
                      date="1936.1.13")[0])
    merged = a.merge(b)
    assert P.decode(fin, merged)[0]["decision:FIN_hold_a_vote"].state == P.PRESS_NOW
    assert P.decode(fin, b.merge(a))[0]["decision:FIN_hold_a_vote"].state == P.PRESS_NOW


# --- the page and view -------------------------------------------------------------------------


def _page(cat, layout, lines) -> str:
    items = {it.key: it for it in cat.items(layout.tag)}
    state = P.SurfaceState(layout.tag)
    state.feed(lines)
    return page.render(page.build(layout.tag, layout, state, items))


def test_427_page_on_the_mod_fixture_shows_what_the_screens_show(cat, fin):
    lines, _ = P.simulate(fin, TRUTH, groups={"fin_reform_inlay": False},
                          windows=_windows(fin, {"FIN_council_seats": "41.000",
                                                 "FIN_council_support": "0.620",
                                                 "FIN_council_mood": "3.000",
                                                 "FIN_reform_progress": "0.500"}))
    text = _page(cat, fin, lines)
    assert "## Decisions" in text and "### The Council (`FIN_council_category`)" in text
    assert ("- blocked: Hold a Vote (`FIN_hold_a_vote`) (25 political power): "
            "needs political power at least 25") in text
    assert "- running: `FIN_once_only`" in text
    assert "- press now: `FIN_court_a_listed_one` (targets: SWE, GER)" in text
    assert "- blocked: `FIN_court_a_neighbour`: needs the target {has_government democratic}" in text
    assert "- FIN_council_mood: 3.000" in text.split("### The Council")[1].split("###")[0]
    assert "- FIN_council_seats: 41.000" in text.split("### The Council")[1].split("###")[0]
    assert "press now: `FIN_council_gui.fin_call_session_click`" in text
    assert "### FIN_council_gui" not in text          # drawn in its category, listed there
    assert "per list row, checked at the press" in text
    assert "## Balance of power" in text and "current: `FIN_council_balance.FIN_council_mid`" in text
    assert "## Continuous focuses" in text and "steered:" in text
    # Hidden, undrawn and refused-by-visibility items are not named.
    assert "FIN_priced_by_script" not in text and "FIN_council_left_far" not in text
    assert "fin_reform_inlay" not in text and "FIN_reform_progress" not in text
    assert "Not listed:" in text and "not shown on your screens now" in text


def test_427_before_any_probe_line_nothing_is_named(cat, fin):
    text = _page(cat, fin, [])
    assert "no probe line yet" in text
    assert "FIN_" not in text


def test_427_a_category_with_no_visible_decision_hides_its_numbers(cat, fin):
    truth = {k: dict(v, vis=False) for k, v in TRUTH.items() if k.startswith(("decision", "targeted"))}
    lines, _ = P.simulate(fin, truth, windows=_windows(fin, {"FIN_council_mood": "3.000"}))
    text = _page(cat, fin, lines)
    assert "The Council" not in text and "FIN_council_mood" not in text


def test_427_a_closed_window_hides_its_numbers_even_from_an_old_line(cat, fin):
    first, stored = P.simulate(fin, TRUTH, windows=_windows(fin, {"FIN_council_seats": "41.000"}))
    closed, _ = P.simulate(fin, TRUTH, groups={"FIN_council_gui": False}, full=False,
                           previous=stored, date="1936.1.13")
    text = _page(cat, fin, first + closed)
    assert "FIN_council_seats" not in text and "fin_call_session_click" not in text


def test_427_view_filters_by_screen_or_group_and_the_page_is_registered(cat, fin, monkeypatch):
    lines, _ = P.simulate(fin, TRUTH)
    state = page.state_for("FIN")
    state.feed(lines)
    monkeypatch.setitem(P._CATALOGS, id(cat.ctx.index), cat)

    class Ctx:
        tag, index = "FIN", cat.ctx.index

    hooks.load()
    assert "surfaces" in hooks.VIEWS
    whole = hooks.VIEWS["surfaces"].fn(Ctx, None)
    assert set(whole["screens"]) >= {"decisions", "inlays", "balance_of_power"}
    only = hooks.VIEWS["surfaces"].fn(Ctx, "fin_reform_inlay")
    assert list(only["screens"]) == ["inlays"]
    council = hooks.VIEWS["surfaces"].fn(Ctx, "The Council")["screens"]["decisions"][0]
    assert any(r["id"] == "FIN_council_gui.fin_call_session_click" for r in council["items"])
    assert hooks.VIEWS["surfaces"].fn(Ctx, "decisions")["screens"].keys() == {"decisions"}
    assert "error" in hooks.VIEWS["surfaces"].fn(Ctx, "nothing_like_it")
    from hoi4_harness import world_file

    world_file.load_pages()
    assert world_file._PAGES.get("you/surfaces.md") is page.surfaces_page


def test_427_news_names_what_became_pressable(fin):
    P.remember_layout(fin)
    blocked = dict(TRUTH, **{"inlay_button:fin_reform_inlay.fin_push_reform": {"vis": True, "av": False}})
    first, stored = P.simulate(fin, blocked)
    notes = [page.news(ln, "FIN") for ln in first]
    assert not any(notes)
    opened = dict(blocked, **{"inlay_button:fin_reform_inlay.fin_push_reform": {"vis": True}})
    second, _ = P.simulate(fin, opened, full=False, previous=stored, date="1936.1.13")
    notes = [n for n in (page.news(ln, "FIN") for ln in second) if n]
    assert notes == ["1 newly available to press: fin_reform_inlay.fin_push_reform (you/surfaces.md)"]
    assert page.news("LLMB|v5|surfend|tag=GER|h=x", "FIN") is None


# --- vanilla --------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def vanilla():
    return SurfaceCatalog.from_paths(INSTALL)


@needs_install
@pytest.mark.parametrize("tag", ["SOV", "GER", "JAP", "USA", "ROM"])
def test_427_vanilla_probe_cost_stays_under_the_budget(vanilla, tag):
    layout = P.build_layout(vanilla, tag)
    cost = P.probe_cost(vanilla, tag, layout)
    for key, limit in P.COST_BUDGET.items():
        assert cost[key] <= limit, (tag, key, cost[key])
    text = P.probe_script(vanilla, tag, layout)
    assert _balanced(text)
    files = {f"common/scripted_effects/{P.effect_name(tag)}.txt": text,
             f"common/on_actions/llmb_{tag}_surface_on_actions.txt": P.on_actions(tag)}
    # Anything the snapshot lacks comes from the game's own guards, copied verbatim (vanilla's
    # scope words such as capital_scope); the probe's own wrapper adds nothing undocumented.
    guards = " ".join(c.script for it in vanilla.items(tag) for c in it.guard)
    missing = _undocumented(files, tag, mod_docs.playset_defined(INSTALL))
    assert all(re.search(rf"(?<![\w]){re.escape(m[1])}(?![\w])", guards) for m in missing), \
        [m for m in missing if m[1] not in guards][:5]
    assert all(len(ch.entries) <= P.BITS for ch in layout.chunks)


def _all_visible(layout) -> dict:
    return {e.key: {"vis": True} for ch in layout.chunks for e in ch.entries}


@needs_install
def test_427_vanilla_sov_page_shows_the_paranoia_window_numbers(vanilla):
    layout = P.build_layout(vanilla, "SOV")
    meter = next(w for w in layout.windows if w.binding == "SOV_paranoia_main_paranoiameter")
    lines, _ = P.simulate(layout, _all_visible(layout), windows={meter.w: "45.000"})
    text = _page(vanilla, layout, lines)
    # The window is drawn in its decision category, so its numbers sit there.
    section = text.split("### Political Paranoia (`SOV_paranoia_system`)")[1].split("\n### ")[0]
    assert "- SOV_paranoia_main_paranoiameter: 45.000" in section
    assert "## Decisions" in text and "press now:" in text
    # its cost is a variable, tested live since #649
    assert "press now: Inspection in the Army (`SOV_inspection_in_the_army`)" in section
    # the base game's debug decisions are refused as debug tools (#650)
    assert "not pressable here: `SOV_DEBUG_high_paranoia_decrease_dec`" in section
    # The window follows its decision category: hidden category, no numbers.
    hidden, _ = P.simulate(layout, _all_visible(layout), groups={"SOV_paranoia_system": False},
                           windows={meter.w: "45.000"})
    assert "paranoiameter" not in _page(vanilla, layout, hidden)


@needs_install
def test_427_vanilla_usa_page_shows_congress_support(vanilla):
    layout = P.build_layout(vanilla, "USA")
    support = next(w for w in layout.windows if w.binding == "USA.senators_support")
    assert support.kind == "var" and not support.change_only        # scoped: logged each run
    lines, _ = P.simulate(layout, _all_visible(layout), windows={support.w: "52.000"})
    text = _page(vanilla, layout, lines)
    section = text.split("(`USA_congress`)")[1].split("\n### ")[0]
    assert "- USA.senators_support: 52.000" in section


@needs_install
def test_427_vanilla_rom_diplomacy_window_and_jap_inlay(vanilla):
    rom = P.build_layout(vanilla, "ROM")
    lines, _ = P.simulate(rom, _all_visible(rom))
    text = _page(vanilla, rom, lines)
    # The diplomacy list's buttons are drawn per partner row (element.visible runs in the row), so
    # the probe cannot tell whether one is on screen: counted, never named.
    assert "rom_relation_background_click" not in text
    assert "gui_button:ROM_diplomacy_ui_container.rom_relation_background_click" in rom.unprobed
    assert "cannot be checked outside their own screen" in text
    jap = P.build_layout(vanilla, "JAP")
    inlay = "jap_imperial_influence_inlay_window"
    truth = _all_visible(jap)
    truth[f"inlay_button:{inlay}.army_faction_stamp_of_approval"] = {"vis": True, "av": False}
    lines, _ = P.simulate(jap, truth)
    text = _page(vanilla, jap, lines)
    assert "## Focus-tree windows" in text
    assert f"- blocked: `{inlay}.army_faction_stamp_of_approval`" in text
    assert "has_political_power > 74" in text or "political power" in text


# --- review fixes: nothing named that the screen does not show ---------------------------------


def _item(**kw):
    from hoi4_harness.modcontext.catalog import Clause, SurfaceItem

    guard = tuple(Clause(*c) for c in kw.pop("guard"))
    return SurfaceItem(tag="FIN", group="g", guard=guard, **kw)


def test_427_is_ai_is_read_through_logic_blocks_but_not_in_other_scopes():
    assert P._human_view("NOT = { is_ai = yes }") == "NOT = { always = no }"
    assert P._human_view("OR = { is_ai = no has_war = yes }") == "OR = { always = yes has_war = yes }"
    other = "any_neighbor_country = { is_ai = no }"
    assert P._human_view(other) == other


def test_427_a_scoped_prev_is_probed_and_an_unscoped_one_is_not():
    ok = _item(kind="decision", id="d1",
               guard=[("visible", "any_neighbor_country = { has_war_with = PREV }")])
    plan, why = P._plan_item(ok, set(), 10)
    assert plan is not None and plan.vis == ["any_neighbor_country = { has_war_with = PREV }"]
    bad = _item(kind="decision", id="d2", guard=[("visible", "has_war_with = PREV")])
    assert P._plan_item(bad, set(), 10)[0] is None


def test_427_game_computed_and_state_targets_are_never_looped_over_countries():
    computed = _item(kind="targeted_decision", id="t1", fidelity="no",
                     fidelity_reason="its targets are computed by the game (target_array or "
                                     "targets_dynamic)",
                     guard=[("target_trigger", "$TARGET$ = { has_war = no }")])
    plan, why = P._plan_item(computed, set(), 10)
    assert plan is None and "targets" in why
    states = _item(kind="targeted_decision", id="t2", targets=("123", "124"),
                   guard=[("target_trigger", "$TARGET$ = { is_coastal = yes }")])
    plan, _ = P._plan_item(states, set(), 10)
    assert plan.loops == 0 and "123 = { is_coastal = yes }" in plan.vis[0]
    two = _item(kind="targeted_decision", id="t3",
                guard=[("target_trigger", "$TARGET$ = { has_war = no }"),
                       ("available", "$TARGET$ = { is_neighbor_of = ROOT }")])
    assert P._plan_item(two, set(), 1)[0] is None            # needs two loops, one left


def test_427_a_group_whose_visibility_reads_from_is_not_probed(cat, monkeypatch):
    real = P._group_clauses

    def fake(catalog, group, pressable):
        clauses, why = real(catalog, group, pressable)
        if group == "FIN_council_gui":
            return [("window.visible", "FROM = { has_war = no }")], "its window.visible clause reads FROM"
        return clauses, why

    monkeypatch.setattr(P, "_group_clauses", fake)
    layout = P.build_layout(cat, "FIN")
    assert not [ch for ch in layout.chunks if ch.group == "FIN_council_gui"]
    assert "FROM = { has_war" not in P.probe_script(cat, "FIN", layout)
    assert "gui_button:FIN_council_gui.fin_call_session_click" in layout.unprobed


def test_427_a_list_row_visibility_leaves_the_button_unprobed():
    row_vis = _item(kind="gui_button", id="w.b", guard=[("element.visible", "exists = yes", "", "row")])
    assert P._plan_item(row_vis, set(), 10)[0] is None
    row_click = _item(kind="gui_button", id="w.c", guard=[("click_enabled", "exists = yes", "", "row")])
    assert P._plan_item(row_click, set(), 10)[0].flags == ["rows_unchecked"]


def test_427_loading_an_earlier_save_drops_the_numbers_of_the_lost_timeline(fin):
    state = P.SurfaceState("FIN")
    state.feed(P.simulate(fin, TRUTH, date="1937.6.1")[0])
    assert state.chunks
    state.feed([f"LLMB|v5|surfbegin|tag=FIN|h={fin.playset_hash}|date=1936.3.1|full=0"])
    assert not state.chunks and state.rewound
    state.feed(P.simulate(fin, TRUTH, date="1936.4.1")[0])
    assert state.chunks and not state.rewound


def test_427_the_alert_does_not_name_a_button_in_an_undrawn_category(fin):
    P.remember_layout(fin)
    hidden_cat = {k: dict(v, vis=False) for k, v in TRUTH.items()
                  if k.startswith(("decision", "targeted"))}
    button = "gui_button:FIN_council_gui.fin_call_session_click"
    first, stored = P.simulate(fin, dict(hidden_cat, **{button: {"vis": True, "av": False}}))
    for ln in first:
        page.news(ln, "FIN")
    second, _ = P.simulate(fin, dict(hidden_cat, **{button: {"vis": True}}), full=False,
                           previous=stored, date="1936.1.13")
    assert not [n for n in (page.news(ln, "FIN") for ln in second) if n]


def test_427_a_layout_from_json_compiles_only_against_its_own_playset(cat, fin):
    copy = P.Layout.from_json(fin.to_json())
    assert P.probe_script(cat, "FIN", copy) == P.probe_script(cat, "FIN", fin)
    other = P.Layout.from_json(dict(fin.to_json(), playset_hash="0" * 16))
    with pytest.raises(ValueError):
        P.probe_script(cat, "FIN", other)
