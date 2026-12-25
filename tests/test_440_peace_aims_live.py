"""#440 (parity audit wave 2d): peace_aims goes live. Each aim is a variable (on the state, on the
target country, on the country itself) that the mod's own ai_peace desires read; one op carries
a whole order in its eight cells, and the plan path sets the same variables.

The script is run in the fake game's VM (fakememgame.ScriptVM) with the state and country scopes,
``ROOT.var`` values and ``every_state``/``every_country`` added here, so a post goes through the
same normalise_order / order_to_op / encode / generated op file as in the game. The desires are
then evaluated on the variables the post left, as the game's peace AI sums them."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import baked, hooks, live_routes, mb_ops, peace
from hoi4_harness.event_steer import _Doc
from hoi4_harness.fakememgame import Country, FakeMemory, ScriptVM
from hoi4_harness.modcontext.script import parse

ROOT_DIR = Path(__file__).resolve().parents[1]
INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
TAGS = ("GER", "ITA", "LIT", "POL", "SOV")
STATES = ("10", "11", "12", "13", "64", "763")


def _index():
    return SimpleNamespace(tags=set(TAGS), states={s: SimpleNamespace(id=s) for s in STATES})


def _ops():
    return [op for op in mb_ops.all_ops(lambda t, o: ("", 0.0)) if op.name == peace.OP]


class PeaceVM(ScriptVM):
    """The fake game's VM plus the scopes and effects the peace script uses."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.states = {int(s): Country(f"#{s}") for s in STATES}
        self.root: Country | None = None
        #: the peace action being judged: (FROM, FROM.FROM.FROM)
        self.action: tuple[Country | None, Country | None] = (None, None)

    def run(self, tag: str, effect: str) -> None:
        self.root = self.countries[tag]
        super().run(tag, effect)

    def _value(self, scope, raw: str) -> float:
        if raw.startswith("ROOT."):
            return self.get(self.root, raw[len("ROOT."):])
        return super()._value(scope, raw)

    def _effect(self, scope, key, op, value) -> None:
        if key and key.isdigit() and isinstance(value, list):
            self._block(self.states[int(key)], value)
            return
        if key in self.countries and isinstance(value, list):
            self._block(self.countries[key], value)
            return
        if key == "clear_variable":
            scope.vars.pop(value, None)
            return
        if key in ("every_state", "every_possible_country"):
            pool = self.states.values() if key == "every_state" else self.countries.values()
            limit = next((v for k, _, v in value if k == "limit"), [])
            for item in list(pool):
                if self._all(item, limit):
                    self._block(item, [n for n in value if n[0] != "limit"])
            return
        super()._effect(scope, key, op, value)

    def _trigger(self, scope, key, op, value) -> bool:
        if key == "ROOT":
            return self._all(self.root, value)
        if key == "FROM":
            return self.action[0] is not None and self._all(self.action[0], value)
        if key == "FROM.FROM.FROM":
            return self.action[1] is not None and self._all(self.action[1], value)
        return super()._trigger(scope, key, op, value)

    # --- reading back ------------------------------------------------------------------------

    def state(self, state: str, tag: str = "GER") -> float:
        return self.get(self.states[int(state)], peace.state_var(tag))

    def country(self, target: str, key: str, tag: str = "GER") -> float:
        return self.get(self.countries[target], peace.country_var(tag, key))

    def desire(self, text: str, kind: str, taker: str, state: str | None = None,
               me: str = "GER") -> int:
        """The summed ai_desire of the file's entries for one peace action of ``me``'s."""
        (_name, _op, entries), = parse(text)
        self.action = (self.countries[taker], self.states[int(state)] if state else None)
        total = 0
        try:
            for _entry, _o, body in entries:
                fields = {k: v for k, _x, v in body}
                types = fields["peace_action_type"]
                types = [w for _n, _e, w in types] if isinstance(types, list) else [types]
                if kind in types and self._all(self.countries[me], fields["enable"]):
                    total += int(fields["ai_desire"])
        finally:
            self.action = (None, None)
        return total


def _vm(index=None, tag: str = "GER") -> tuple[PeaceVM, mb_ops.Tables]:
    index = index or _index()
    tables = mb_ops.with_op_tables(mb_ops.Tables(), _ops())
    texts = [mb_ops.dispatch_text(tag, _ops(), tables), peace.effects_file(tag, index),
             mb_ops.dispatch_tags_text([tag])]          # defines llmb_r1 / llmb_r2 (#438)
    vm = PeaceVM(FakeMemory(seed=3, heap_size=4 << 20, noise_regions=0), texts)
    for t in TAGS:
        vm.countries[t] = Country(t)
    return vm, tables


def _post(vm: PeaceVM, tables, args: dict, tag: str = "GER", index=None) -> list[int]:
    order = mb_ops.normalise_order({"name": "peace_aims", "arguments": args}, index or _index())
    op_name, op_args = mb_ops.order_to_op(order, mb_ops.op_table(_ops()))
    assert op_name == peace.OP
    op, cells = mb_ops.encode(op_name, op_args, _ops(), tables)
    country = vm.countries[tag]
    vm.set(country, "llmb_mb_op", op)
    for i, value in enumerate(cells):
        vm.set(country, f"llmb_mb_a{i}", value)
    vm.set(country, "llmb_mb_ok", 0)
    vm.run(tag, f"llm_bridge_mb_ops_{tag}")
    assert vm.get(country, "llmb_mb_ok") == mb_ops.OK_RAN, args
    assert not vm.unknown, vm.unknown
    return cells


def _give(index, who: str) -> int:
    return peace.GIVE + peace.tag_numbers(index).index(who) + 1


# --- the route --------------------------------------------------------------------------------


def test_440_the_route_table_lists_peace_aims_live_through_one_op():
    live_routes.refresh()
    try:
        assert live_routes.route("peace_aims") == live_routes.Live(peace.OP)
        assert "peace_aims" not in live_routes.HIDDEN
        assert live_routes.text("peace_aims") == live_routes.LIVE_TEXT
    finally:
        live_routes.refresh()
    (op,) = _ops()
    assert [a.name for a in op.args_schema] == ["head", *(f"c{i}" for i in range(1, 8))]
    assert all(a.table == mb_ops.VALUE_TABLE for a in op.args_schema)


def test_440_the_op_is_one_leaf_in_the_country_op_file():
    tables = mb_ops.with_op_tables(mb_ops.Tables(), _ops())
    (op,) = _ops()
    leaf = mb_ops.op_tree(op, "GER", tables)
    assert leaf[-1] == "llmb_GER_peace_live = yes" and len(leaf) == 2      # ok marker + the call
    text = mb_ops.dispatch_text("GER", _ops(), tables)
    assert text.count("llmb_GER_peace_live = yes") == 1


# --- a post, in the fake game ----------------------------------------------------------------


def test_440_a_post_sets_the_state_and_country_variables_it_names():
    index = _index()
    vm, tables = _vm(index)
    _post(vm, tables, {"take_states": [10, "11"], "give_states": {"LIT": [12]}, "leave_states": [13],
                       "puppet": ["POL"], "force_government": ["SOV"]})
    _post(vm, tables, {"liberate": ["ITA"]})
    assert [vm.state(s) for s in ("10", "11", "12", "13", "64")] == [
        peace.TAKE, peace.TAKE, _give(index, "LIT"), peace.LEAVE, 0]
    assert vm.country("POL", "puppet") == 1 and vm.country("SOV", "force_government") == 1
    assert vm.country("ITA", "liberate") == 1 and vm.country("POL", "liberate") == 0
    # the variables are GER's: another model country's aims are its own
    assert vm.get(vm.states[10], peace.state_var("ITA")) == 0


def test_440_aims_add_up_and_a_state_named_again_takes_its_newest_aim():
    vm, tables = _vm()
    _post(vm, tables, {"leave_states": [10], "take_states": [11]})
    _post(vm, tables, {"take_states": [10], "puppet": ["POL"]})
    assert vm.state("10") == peace.TAKE and vm.state("11") == peace.TAKE
    assert vm.country("POL", "puppet") == 1
    _post(vm, tables, {"leave_states": [11]})
    assert vm.state("11") == peace.LEAVE and vm.state("10") == peace.TAKE


def test_440_drop_forgets_one_aim_and_clear_forgets_them_all():
    vm, tables = _vm()
    _post(vm, tables, {"take_states": [10, 11], "puppet": ["POL"], "liberate": ["ITA"],
                       "force_government": ["SOV"], "only": True})
    _post(vm, tables, {"drop_states": [10], "drop_countries": ["POL"]})
    assert vm.state("10") == 0 and vm.state("11") == peace.TAKE
    assert vm.country("POL", "puppet") == 0 and vm.country("ITA", "liberate") == 1
    assert vm.country("SOV", "force_government") == 1
    _post(vm, tables, {"clear": True})
    assert vm.state("11") == 0 and vm.country("SOV", "force_government") == 0
    assert vm.get(vm.countries["GER"], peace.only_var("GER")) == 0
    # clear with aims: the old ones go, these stay
    _post(vm, tables, {"take_states": [10]})
    _post(vm, tables, {"clear": True, "take_states": [64], "only": True})
    assert vm.state("10") == 0 and vm.state("64") == peace.TAKE
    assert vm.get(vm.countries["GER"], peace.only_var("GER")) == 1


def test_440_only_switches_on_and_off():
    vm, tables = _vm()
    _post(vm, tables, {"only": True})
    assert vm.get(vm.countries["GER"], peace.only_var("GER")) == 1
    _post(vm, tables, {"take_states": [10]})          # only left out: unchanged
    assert vm.get(vm.countries["GER"], peace.only_var("GER")) == 1
    _post(vm, tables, {"only": False})
    assert vm.get(vm.countries["GER"], peace.only_var("GER")) == 0


def test_440_gives_to_two_countries_in_one_post():
    index = _index()
    vm, tables = _vm(index)
    cells = _post(vm, tables, {"give_states": {"LIT": [10, 11], "POL": [12]}})
    assert cells[1:6] == [peace.K_TO * peace.CELL + peace.tag_numbers(index).index("LIT") + 1,
                          peace.K_GIVE * peace.CELL + 10, peace.K_GIVE * peace.CELL + 11,
                          peace.K_TO * peace.CELL + peace.tag_numbers(index).index("POL") + 1,
                          peace.K_GIVE * peace.CELL + 12]
    assert [vm.state(s) for s in ("10", "11", "12")] == [_give(index, "LIT")] * 2 + [_give(index, "POL")]


# --- what the AI then wants -------------------------------------------------------------------


def test_440_the_desires_add_to_exactly_the_wanted_actions():
    index = _index()
    vm, tables = _vm(index)
    text = peace.desires_file("GER", index)
    _post(vm, tables, {"take_states": [10], "give_states": {"LIT": [11]}, "leave_states": [12],
                       "puppet": ["POL"], "force_government": ["SOV"]})
    want, avoid = peace.WANT, peace.AVOID
    assert vm.desire(text, "take_states", "GER", "10") == want
    assert vm.desire(text, "take_states", "LIT", "11") == want
    assert vm.desire(text, "take_states", "POL", "11") == 0         # given to LIT, not POL
    assert vm.desire(text, "take_states", "GER", "11") == 0
    assert vm.desire(text, "take_states", "GER", "12") == avoid
    assert vm.desire(text, "take_states", "GER", "64") == 0         # no aim: the game's own
    assert vm.desire(text, "puppet", "POL") == want and vm.desire(text, "puppet", "SOV") == 0
    assert vm.desire(text, "force_government", "SOV") == want
    assert vm.desire(text, "liberate", "POL") == 0
    # another country's bids are untouched by GER's aims
    assert vm.desire(text, "take_states", "GER", "10", me="ITA") == 0


def test_440_only_penalises_what_no_aim_in_force_wants():
    index = _index()
    vm, tables = _vm(index)
    text = peace.desires_file("GER", index)
    _post(vm, tables, {"take_states": [10], "give_states": {"LIT": [11]}, "puppet": ["POL"],
                       "only": True})
    want, avoid = peace.WANT, peace.AVOID
    assert vm.desire(text, "take_states", "GER", "10") == want
    assert vm.desire(text, "take_states", "GER", "64") == avoid
    assert vm.desire(text, "take_states", "LIT", "11") == want
    assert vm.desire(text, "take_states", "GER", "11") == avoid      # LIT's, not GER's
    assert vm.desire(text, "puppet", "POL") == want and vm.desire(text, "puppet", "SOV") == avoid
    assert vm.desire(text, "liberate", "ITA") == avoid
    # a later order's aim is spared too (aims add up), and only off lifts the penalty
    _post(vm, tables, {"take_states": [64]})
    assert vm.desire(text, "take_states", "GER", "64") == want
    _post(vm, tables, {"only": False})
    assert vm.desire(text, "liberate", "ITA") == 0


def test_440_the_plan_path_sets_the_same_variables_as_a_post():
    index = _index()
    args = {"take_states": [10], "give_states": {"LIT": [11]}, "leave_states": [12],
            "puppet": ["POL"], "liberate": ["ITA"], "only": True}
    live, tables = _vm(index)
    _post(live, tables, {"take_states": [13], "force_government": ["SOV"]})
    _post(live, tables, {**args, "clear": True})
    plan, _ = _vm(index)
    lines = peace.peace_aims({"take_states": [13], "force_government": ["SOV"]}, "GER", index)
    lines += peace.peace_aims({**args, "clear": True}, "GER", index)
    plan.load("llmb_test_plan = {\n" + "\n".join(lines) + "\n}\n")
    plan.run("GER", "llmb_test_plan")
    assert not plan.unknown, plan.unknown
    for s in STATES:
        assert plan.state(s) == live.state(s), s
    for t in TAGS:
        for key in peace.COUNTRY_AIMS:
            assert plan.country(t, key) == live.country(t, key), (t, key)
    assert plan.get(plan.countries["GER"], peace.only_var("GER")) == 1


# --- refusals ---------------------------------------------------------------------------------


def test_440_more_aims_than_one_post_carries_are_refused_with_how_to_split():
    order = {"name": "peace_aims", "arguments": {"take_states": [10, 11, 12, 13],
                                                 "give_states": {"LIT": [64, 763]},
                                                 "puppet": ["POL"]}}
    with pytest.raises(mb_ops.OpError) as caught:
        mb_ops.normalise_order(order, _index())
    text = str(caught.value)
    assert mb_ops.NOT_LIVE_ITEM in text and "at most 7" in text and "several peace_aims orders" in text
    # seven fit
    seven = {"take_states": [10, 11, 12, 13], "give_states": {"LIT": [64]}, "puppet": ["POL"]}
    assert mb_ops.normalise_order({"name": "peace_aims", "arguments": seven}, _index())["arguments"]["c7"]


@pytest.mark.parametrize("args, why", [
    ({"reparations": True}, "cannot be steered"),
    ({"take_states": [999]}, "no state 999"),
    ({"take_states": [10], "drop_states": [10]}, "both dropped and set"),
    ({"give_states": {"LIT": [10], "POL": [10]}}, "given to two countries"),
    ({"take_states": [10], "give_states": {"LIT": [10]}}, "both taken and given away"),
    ({"only": "yes"}, "only is true or false"),
    ({}, "no aim given"),
    ({"puppet": ["POL"], "liberate": ["POL"]}, "a country holds one aim"),
    ({"head": 1}, "unknown aim"),
])
def test_440_a_bad_live_order_is_refused_before_the_post(args, why):
    with pytest.raises(mb_ops.OpError, match=why) as caught:
        mb_ops.normalise_order({"name": "peace_aims", "arguments": args}, _index())
    # marked not live: Delivery reports it refused, never "goes into the plan" as accepted
    assert mb_ops.NOT_LIVE_ITEM in str(caught.value)
    out = baked.Delivery._plan("peace_aims", str(caught.value))
    assert out.ok is False


# --- the files --------------------------------------------------------------------------------


def test_440_the_files_are_balanced_and_the_same_for_every_plan(tmp_path):
    index = _index()
    files = peace.files(index, "GER")
    assert set(files) == {"common/peace_conference/ai_peace/llmb_GER_peace.txt",
                          "common/scripted_effects/llmb_GER_peace.txt"}
    for text in files.values():
        _Doc(text)                                            # balanced braces, strictly
    assert peace.peace_files(index, "GER", {"rules": []}, []) == files
    plan = {"rules": [{"id": "a", "do": [{"name": "peace_aims", "arguments": {"take_states": [10]}}]}]}
    assert peace.peace_files(index, "GER", plan, []) == files
    desires = files["common/peace_conference/ai_peace/llmb_GER_peace.txt"]
    names = re.findall(r"(?m)^\t(\w+) = \{", desires)
    assert len(names) == len(set(names)) and all(n.startswith("llmb_GER_") for n in names)
    assert desires.count("enable = { tag = GER ") == len(names)     # no other country's bids
    assert "llmb_peace_aims" not in desires
    effects = files["common/scripted_effects/llmb_GER_peace.txt"]
    # clear reaches countries not on the map too (a liberate aim is set on one)
    assert "every_possible_country = { limit" in effects and "every_country" not in effects
    # the live install writes both and removes the clear effect of before 2d (one definition)
    old = tmp_path / "common/scripted_effects/llmb_GER_peace_clear.txt"
    old.parent.mkdir(parents=True)
    old.write_text("llmb_GER_peace_clear = { }\n", encoding="utf-8")
    written = peace.install_live(tmp_path, index, "GER")
    assert sorted(p.relative_to(tmp_path).as_posix() for p in written) == sorted(files)
    assert not old.exists()
    assert hooks.owned_files(tmp_path, "GER") == sorted(written)


def test_440_every_live_install_writes_the_peace_files(tmp_path):
    index = _index()
    written = baked._write_live_files(tmp_path, "GER", index, None)
    assert {p.relative_to(tmp_path).as_posix() for p in written} >= set(peace.files(index, "GER"))


@pytest.fixture
def plugged(monkeypatch):
    monkeypatch.setattr(hooks, "_loaded", True)
    monkeypatch.setattr(hooks, "ORDERS", {peace.ORDER: hooks.PlanOrder(peace.ORDER, "", {},
                                                                       peace.peace_aims)})
    monkeypatch.setattr(hooks, "MOD_FILES", [peace.peace_files])
    return SimpleNamespace(index=_index(), config=SimpleNamespace(effect_command="eval_effect"))


def test_440_a_plan_rule_compiles_to_the_variables_and_installs_the_files(plugged, tmp_path):
    plan = {"rules": [{"id": "aims", "do": [{"name": "peace_aims", "arguments": {
        "take_states": [10], "give_states": {"LIT": [11]}}}]}]}
    compiled = baked.compile_plan(plan, "GER", plugged)
    effects = compiled.files[baked.effects_file("GER")]
    assert "10 = { set_variable = { llmb_pa_GER = 1 } }" in effects
    assert f"11 = {{ set_variable = {{ llmb_pa_GER = {_give(plugged.index, 'LIT')} }} }}" in effects
    assert "set_country_flag = llmb_peace_aims" not in effects
    mod = tmp_path / "mod"
    baked.install(compiled, mod)
    for rel in peace.files(plugged.index, "GER"):
        assert (mod / rel).exists()


# --- the docs ---------------------------------------------------------------------------------


def test_440_the_docs_describe_the_live_route():
    feature = (ROOT_DIR / "docs" / "features" / "peace.md").read_text(encoding="utf-8")
    assert "peace.aims" in feature and "llmb_pa_<TAG>" in feature
    assert "Aims are compiled before launch" not in feature
    live = (ROOT_DIR / "docs" / "peace-surrender-live-tests.md").read_text(encoding="utf-8")
    h = live.split("## H.", 1)[1]
    assert "not available while the game runs" not in h and "llmb_pa_" in h
    f = live.split("## F.", 1)[1].split("## G.", 1)[0]
    assert "while the game runs" in f.lower() and "peace.aims" in f


# --- the 1.20 install (read only) -------------------------------------------------------------


@pytest.fixture(scope="module")
def install():
    if not (INSTALL / "documentation").is_dir():
        pytest.skip("needs the HOI4 install (read only)")
    return baked.offline_channel(INSTALL, "GER").index


def _keywords(text: str) -> set[str]:
    text = re.sub(r"#[^\n]*", "", text)
    words = set(re.findall(r"(?<![\w.])([A-Za-z_][A-Za-z0-9_.]*)\s*(?:=|>|<)", text))
    own = set(re.findall(r"(?m)^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*\{", text))
    # else_if: every vanilla file and every mailbox tree (mb_ops.tree) use it; no document names it
    return {w for w in words - own - {"else_if"} if not w.startswith(("llmb_", "ROOT.llmb_"))
            and not re.fullmatch(r"[A-Z][A-Z0-9]{2}", w)}


def test_440_every_keyword_is_in_the_installs_documentation_or_a_vanilla_file(install):
    docs = "\n".join(p.read_text(encoding="utf-8", errors="replace")
                     for p in (INSTALL / "documentation").glob("*.md"))
    docs += (INSTALL / "common/peace_conference/ai_peace/_documentation.md").read_text(encoding="utf-8")
    files = peace.files(install, "GER")
    missing = {}
    for rel, text in files.items():
        for word in sorted(_keywords(text)):
            if not re.search(rf"(?:^#+ |`|\b){re.escape(word)}\b", docs, re.M):
                missing.setdefault(rel, []).append(word)
    # FROM.FROM.FROM and peace_ai_desires/peace_action_type/ai_desire are the ai_peace
    # documentation's own words; FROM and every_* are in the effects and triggers documents.
    assert not missing, missing


def test_440_the_files_on_the_1_20_install_are_small(install):
    files = peace.files(install, "GER")
    sizes = {rel: len(text.encode("utf-8")) for rel, text in files.items()}
    print("peace files for GER:", {rel: f"{n / 1e3:.0f} kB" for rel, n in sizes.items()})
    assert sum(sizes.values()) < 600_000
    states = [s for s in install.states if str(s).isdigit()]
    effects = files["common/scripted_effects/llmb_GER_peace.txt"]
    assert effects.count("ROOT.llmb_pa_v") == len(states)
    for text in files.values():
        _Doc(text)


def test_440_a_country_named_again_takes_its_newest_aim_live_and_in_the_plan():
    index = _index()
    vm, tables = _vm(index)
    _post(vm, tables, {"puppet": ["POL"]})
    _post(vm, tables, {"liberate": ["POL"]})
    assert vm.country("POL", "puppet") == 0 and vm.country("POL", "liberate") == 1
    plan, _ = _vm(index)
    lines = peace.peace_aims({"puppet": ["POL"]}, "GER", index) + \
        peace.peace_aims({"liberate": ["POL"]}, "GER", index)
    plan.load("llmb_test_plan = {\n" + "\n".join(lines) + "\n}\n")
    plan.run("GER", "llmb_test_plan")
    assert plan.country("POL", "puppet") == 0 and plan.country("POL", "liberate") == 1


def test_440_a_state_given_to_the_poster_itself_is_wanted_as_a_take():
    # a live post cannot refuse the poster's own tag; the give desire covers it
    index = _index()
    vm, tables = _vm(index)
    _post(vm, tables, {"give_states": {"GER": [10]}})
    assert vm.desire(peace.desires_file("GER", index), "take_states", "GER", "10") == peace.WANT
