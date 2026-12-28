"""#1191: an order that names a country, an operation or an option reaches it or is refused with the
reason, never acknowledged with nothing behind it. #1194: no such order is posted to a game that
numbers its countries from another table, and a save's old numbers are dropped.

The mod is made up: MUS and NAF hold land, FOR is defined without any. The orders run through the
generated script (the op file and the effects it calls) in the fake game's script VM."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import (
    air_navy,
    baked,
    diplo_live,
    espionage,
    hooks,
    mb_ops,
    memchannel,
    modgen,
    peace,
    projects_raids,
    steering,
)
from hoi4_harness.fakememgame import Country, FakeMemory, FakeState
from test_413_espionage_live import ArrayVM, _on

ROOT = Path(__file__).resolve().parents[1]
MOD = ROOT / "mod" / "llm_bridge"
GAME = Path(os.environ.get("HOI4_GAME_DIR")
            or "C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
KX = Path("C:/Program Files (x86)/Steam/steamapps/workshop/content/394360/2076426030")
ONE = ("GER", "FRA", "ENG", "MUS", "NAF", "FOR")
#: The same mod after an update that added AAA: every added country moves.
TWO = (*ONE, "AAA")
MOD_OPERATION = "aaa_mod_operation"
KINDS = ("espionage.spy_mission", "espionage.spy_operation", "espionage.decrypt_cipher",
         "espionage.agency_upgrade", "projects_raids.raid_priority",
         "projects_raids.prefer_prototype_option")


def _index(tags=ONE, vanilla=False):
    land = [t for t in tags if t != "FOR"]
    index = SimpleNamespace(
        playset=SimpleNamespace(is_vanilla=vanilla, layered=lambda *a, **k: []), tags=set(tags),
        states={str(i): SimpleNamespace(owner=t, owner_changes=()) for i, t in enumerate(land, 1)})

    def op(name, allowed=""):
        return espionage.Operation(name, 30, 10, 1, "", "", "", "", None, allowed)

    steal = "operation_steal_tech_army"
    index._espionage_catalog = espionage.Catalog(
        operations={o.id: o for o in (op(steal), op(MOD_OPERATION),
                                      op("heavy_water_raid", "tag = ENG"))},
        upgrades={u: espionage.Upgrade(u, "branch_crypto", 1, None, "", "", "")
                  for u in ("upgrade_crypto_strength", "zzz_mod_upgrade")},
        missions={m: ["neighbors"] for m in ("build_intel_network", "counter_intelligence")})
    return index


@pytest.fixture(autouse=True)
def _process_state():
    yield
    projects_raids.bind_index(None)
    air_navy.bind_index(None)
    diplo_live.bind(diplo_live.base_table())
    modgen.use_playset_tags(None)


class VM(ArrayVM):
    """The array VM, with the few keys these effects add."""

    def _effect(self, country, key, op, value) -> None:
        if key == "clear_array":
            self.arrays.pop((country.tag, value), None)
        elif key == "every_state":
            for state in self.states.values():
                if self._check_in(state, [n for k, _o, v in value if k == "limit" for n in v]):
                    self._in(state, value)
        elif key == "clear_variable" and not isinstance(country, Country):
            country.values.pop(value, None)
        elif key == "add_ai_strategy":
            self.log.append("raid " + " ".join(str(v) for _k, _o, v in value))
        else:
            super()._effect(country, key, op, value)

    def _trigger(self, country, key, op, value) -> bool:
        if key == "country_exists":
            return value in self.countries
        if key == "has_variable":
            return value in country.vars
        return super()._trigger(country, key, op, value)


def _ops(index):
    projects_raids.bind_index(index)
    modgen.use_playset_tags(index.tags)
    diplo_live.bind(diplo_live.table_for(index))
    return [o for o in mb_ops.collect_domain_ops(["espionage", "projects_raids"])
            if o.name in KINDS or o.name.startswith("espionage.")]


def _tables(index, ops):
    raw = mb_ops.Tables(tags=tuple(sorted(index.tags)),
                        extra={"ai.targets": modgen.target_tags(index.tags)})
    return mb_ops.with_op_tables(raw, ops)


class Rig:
    """An install of ``index``'s mod for GER in ``folder``, the game that loaded it, and a session
    on it (``installed``: another mod folder the session reads instead)."""

    def __init__(self, folder: Path, index, check=True, installed: Path | None = None):
        folder.mkdir(exist_ok=True)
        ops = _ops(index)
        mb_ops.install(folder, ["GER"], _tables(index, ops), ops, check=check)
        mb_ops.write_branches(folder, "GER", index, ops)
        self.index, self.folder = index, folder
        texts = [(folder / rel).read_text(encoding="utf-8")
                 for rel in (mb_ops.ops_file("GER"), mb_ops.DISPATCH_TAGS_FILE)]
        texts += [(MOD / "common/scripted_effects/llm_bridge_spy.txt").read_text(encoding="utf-8"),
                  projects_raids.raid_ladder_text(projects_raids.laddered(index, index.tags)),
                  projects_raids.pick_text(*projects_raids._live_lists(index),
                                           projects_raids.raid_targets(index), index)]
        self.vm = VM(FakeMemory(seed=3, heap_size=4 << 20, noise_regions=0), texts)
        for tag in ("GER", "MUS", "FRA"):               # NAF does not exist now
            self.vm.countries[tag] = Country(tag)
        self.posted = []
        self.answers = []
        s = self.session = memchannel.Session.__new__(memchannel.Session)
        s.mod_dir, s.index, s.lock = installed or folder, index, contextlib.nullcontext()
        s.channels = {"GER": SimpleNamespace(post=self.run, changed=False)}
        s.write_metrics = lambda force=False: None

    def run(self, op, cells, timeout_s=30.0):
        self.posted.append(op)
        if self.answers:
            return self.answers.pop(0)
        ger = self.vm.countries["GER"]
        self.vm.set(ger, "llmb_mb_op", op)
        for i in range(8):
            self.vm.set(ger, f"llmb_mb_a{i}", cells[i] if i < len(cells) else 0)
        self.vm.set(ger, "llmb_mb_ok", 0)
        self.vm.run("GER", "llm_bridge_mb_ops_GER")
        return memchannel.Ack(1, op, tuple(cells), int(self.vm.get(ger, "llmb_mb_ok")), 0.1, 1)

    def order(self, name, **args):
        return self.session.deliver_order("GER", {"name": name, "arguments": args})

    def on(self):
        return sorted(_on(self.vm, "GER", espionage.live_strategy_file(self.index, "GER")))


STEAL = {"operation": "operation_steal_tech_army"}


@pytest.mark.parametrize("name,args,blocks", [
    ("spy_mission", {"mission": "build_intel_network", "target": "MUS"},
     ["llmb_GER_esl_m_build_intel_network_MUS_more"]),
    ("spy_mission", {"mission": "counter_intelligence"},
     ["llmb_GER_esl_m_counter_intelligence_GER_more"]),
    ("spy_operation", {**STEAL, "target": "NAF", "level": "much_more"},
     ["llmb_GER_esl_m_build_intel_network_NAF_much_more",
      "llmb_GER_esl_o_operation_steal_tech_army_NAF_much_more"]),
    ("spy_operation", {"operation": MOD_OPERATION, "target": "MUS"},
     ["llmb_GER_esl_m_build_intel_network_MUS_more", f"llmb_GER_esl_o_{MOD_OPERATION}_MUS_more"]),
    ("decrypt_cipher", {"target": "MUS"}, ["llmb_GER_esl_d_MUS_more"]),
    ("decrypt_cipher", {"target": "MUS", "activate": True}, ["llmb_GER_esl_a_MUS_more"]),
    ("agency_upgrade", {"upgrade": "zzz_mod_upgrade"}, ["llmb_GER_esl_u_zzz_mod_upgrade_more"]),
])
def test_1191_a_spy_order_reaches_the_mods_own_countries_and_operations(tmp_path, name, args, blocks):
    rig = Rig(tmp_path, _index())
    got = rig.order(name, **args)
    assert isinstance(got, memchannel.Ack) and got.ok == mb_ops.OK_RAN, got
    assert rig.on() == blocks


LAND = "holds no land at the start"
RULED = "the game's own files rule it out"


@pytest.mark.parametrize("vanilla", [False, True])
@pytest.mark.parametrize("name,args,why", [
    ("spy_mission", {"mission": "build_intel_network", "target": "FOR"}, LAND),
    ("spy_operation", {**STEAL, "target": "FOR"}, LAND),
    ("decrypt_cipher", {"target": "FOR", "level": "stop"}, LAND),
    ("raid_priority", {"target": "FOR", "weight": 200}, LAND),
    ("raid_priority", {"target": "GER", "weight": 200}, "your own country"),
    ("spy_mission", {"mission": "build_intel_network"}, "your own country"),
    ("spy_operation", {"operation": "heavy_water_raid", "target": "FRA"}, RULED),
    ("agency_upgrade", {"upgrade": "upgrade_invisible_ink"}, RULED),
])
def test_1191_an_order_with_nothing_behind_it_is_refused_and_never_posted(tmp_path, name, args, why,
                                                                          vanilla):
    rig = Rig(tmp_path, _index(vanilla=vanilla), check=not vanilla)
    got = rig.order(name, **args)
    assert isinstance(got, memchannel.NotReady) and not got.transient and why in got.reason, got
    assert mb_ops.NOT_LIVE_ITEM in got.reason and rig.posted == [] and rig.on() == []
    told = baked.Delivery._plan(name, got.reason)
    assert not told.ok and "will not happen" in told.text


def test_1191_without_the_guard_the_same_posts_would_be_acknowledged(tmp_path):
    """What the guard is for: ok=1, and no block on."""
    rig = Rig(tmp_path, _index())
    (tmp_path / mb_ops.branches_file("GER")).unlink()
    for name, args in (("spy_mission", {"mission": "build_intel_network", "target": "FOR"}),
                       ("spy_operation", {**STEAL, "target": "FOR"}),
                       ("raid_priority", {"target": "FOR", "weight": 200})):
        assert rig.order(name, **args).ok == mb_ops.OK_RAN
    assert rig.on() == [] and not [x for x in rig.vm.log if x.startswith("raid ")]


def test_1191_a_raid_weight_reaches_the_mods_own_country(tmp_path):
    rig = Rig(tmp_path, _index())
    assert rig.order("raid_priority", target="MUS", weight=300).ok == mb_ops.OK_RAN
    assert [x for x in rig.vm.log if x.startswith("raid ")] == ["raid raid_target_country MUS 200"]
    # NAF holds land at the start and does not exist now: the game says so
    assert rig.order("raid_priority", target="NAF", weight=300).ok == mb_ops.OK_GUARD


def test_1191_vanillas_raid_file_is_the_committed_one():
    index = _index(diplo_live.base_table().tags, vanilla=True)
    ladder = projects_raids.raid_ladder_text(projects_raids.laddered(index, index.tags))
    committed = MOD / "common/scripted_effects"
    assert ladder == (committed / "llm_bridge_raid_ladder.txt").read_text(encoding="utf-8")
    projects, choices = projects_raids.VANILLA_PROJECTS, projects_raids.VANILLA_CHOICES
    assert projects_raids.pick_text(projects, {r: list(o) for r, o in choices.items()},
                                    projects_raids.raid_targets(index), index) \
        == (committed / "llm_bridge_project_picks.txt").read_text(encoding="utf-8")


def test_1191_navy_and_market_steers_name_the_mods_own_countries():
    index = _index()
    known = {"tag": set(steering.steer_tags(index)), "any_tag": set(index.tags)}
    text = steering.region_strategies(set(), set(), steering.steer_tags(index))
    for area, kind in (("navy", "raiding"), ("market", "buy_from"), ("market", "trade_desire")):
        level = next(iter(steering.AREAS[area][kind].levels))
        assert f"{steering.flag(area, kind, 'MUS', level)} = {{" in text
        assert f"{steering.flag(area, kind, 'FOR', level)} = {{" not in text
        assert steering.refusal(area, kind, "MUS", level, known) is None
        assert LAND in steering.refusal(area, kind, "FOR", level, known)
        assert "is not a country tag" in steering.refusal(area, kind, "SOV", level, known)
    vanilla = _index((*diplo_live.base_table().tags, "BAY"), vanilla=True)
    assert set(steering.steer_tags(vanilla)) == set(modgen.DEFAULT_TAGS)


def test_1191_a_steer_the_table_cannot_carry_says_why():
    pair = mb_ops.steer_pair("market", "buy_from", "FOR")
    tables = mb_ops.Tables(extra={"steer.pairs": (pair,), mb_ops.not_live_table("steer.pairs"):
                                  (f"{pair}\tFOR: {mb_ops.NO_LAND}",)})
    with pytest.raises(mb_ops.OpError, match=LAND):
        tables.number("steer.pairs", pair)


def test_1191_no_op_can_acknowledge_a_number_that_meets_nothing(caplog):
    ops = mb_ops.all_ops()
    assert [op.name for op in ops if mb_ops.unguarded(op)] == []
    names = {op.name for op in ops}
    assert set(mb_ops.ANSWERS_ITSELF) <= names and set(KINDS) <= names
    loose = mb_ops.LiveOp("new.op", (mb_ops.Arg("target", "ai.targets", carry=True),), lambda t, a: "")
    assert mb_ops.unguarded(loose)


def test_1191_an_undeclared_op_is_left_out_of_the_install(tmp_path, monkeypatch, caplog):
    loose = mb_ops.LiveOp("new.op", (mb_ops.Arg("n", mb_ops.VALUE_TABLE, 9),), lambda t, a: "", 900)
    seen = {}

    def stop(mod_dir, tags, tables, ops, **kw):
        seen["ops"], seen["check"] = [op.name for op in ops], kw["check"]
        (mod_dir / mb_ops.tables_file("GER")).write_text("{}", encoding="utf-8")
        return []

    monkeypatch.setattr(mb_ops, "all_ops", lambda *a, **k: [*_ops(index), loose])
    monkeypatch.setattr(mb_ops, "live_tables", lambda *a, **k: (mb_ops.Tables(), {"province": []}))
    monkeypatch.setattr(mb_ops, "install", stop)
    index = _index()
    with caplog.at_level(logging.WARNING):
        mb_ops.install_live(tmp_path, ["GER"], SimpleNamespace(index=index))
    assert "new.op" not in seen["ops"] and "espionage.spy_mission" in seen["ops"]
    assert "new.op left out" in caplog.text and seen["check"] is True
    tables, _table = mb_ops.load_installed(tmp_path, "GER")
    assert tables.branches["espionage.spy_mission"] == (
        (0, 1), frozenset(espionage.live_branches(index, "GER")["spy_mission"][1]))


def test_1191_the_branches_file_reads_back(tmp_path):
    values = {(1, 0), (1, 1), (1, 2), (1, 9), (2, 5)}
    op = mb_ops.LiveOp("x", (), branches=lambda index, tag: ((0, 2), values))
    path = mb_ops.write_branches(tmp_path, "GER", None, [op])
    assert json.loads(path.read_text(encoding="utf-8"))["x"]["values"] == {"1": "0-2,9", "2": "5"}
    assert mb_ops.load_branches(tmp_path, "GER") == {"x": ((0, 2), frozenset(values))}
    assert mb_ops.load_branches(tmp_path, "FRA") == {}


def test_1191_the_branches_are_the_blocks_the_game_loads():
    index = _index()
    text = espionage.live_strategy_file(index, "GER")
    targets = espionage.live_targets(index)
    cells, values = espionage.live_branches(index, "GER")["decrypt_cipher"]
    assert cells == (0,)
    assert {targets[r - 1] for (r,) in values} == set(re.findall(r"_esl_d_(\w{3})_more = ", text)) \
        == {"FRA", "ENG", "MUS", "NAF"}
    cells, values = projects_raids.raid_branches(index, "GER")
    assert {targets[r - 1] for (r,) in values} == {"FRA", "ENG", "MUS", "NAF"}


def test_1191_a_country_aim_at_your_own_country_is_refused(tmp_path):
    rig = Rig(tmp_path, _index())
    for key in ("puppet", "liberate", "force_government", "drop_countries"):
        got = rig.order("peace_aims", **{key: ["GER"]})
        assert isinstance(got, memchannel.NotReady) and "is your own country" in got.reason, got
    assert rig.posted == []
    assert peace.live_args({"puppet": ["MUS"]}, _index(), "GER")["c1"] > 0


# --- #1194: the same numbers, or no post ------------------------------------------------------------


def test_1194_the_game_is_asked_once_before_the_first_order(tmp_path):
    rig = Rig(tmp_path, _index())
    for target in ("MUS", "NAF"):
        assert rig.order("decrypt_cipher", target=target).ok == mb_ops.OK_RAN
    assert rig.posted[0] == mb_ops.OP_TABLES and rig.posted.count(mb_ops.OP_TABLES) == 1
    assert len(rig.posted) == 3


@pytest.mark.parametrize("session,loaded", [(ONE, TWO), (TWO, ONE)])
def test_1194_a_game_with_another_table_gets_no_order(tmp_path, session, loaded):
    here = Rig(tmp_path / "new", _index(session))
    game = Rig(tmp_path / "old", _index(loaded), installed=here.folder)
    for _ in range(2):
        got = game.order("decrypt_cipher", target="MUS")
        assert isinstance(got, memchannel.NotReady) and not got.transient
        assert "running game number the countries differently" in got.reason
    assert game.posted == [mb_ops.OP_TABLES] and game.on() == []
    assert any("|refused|table=" in line for line in game.vm.log)


def test_1194_without_the_check_the_wrong_country_would_be_hit(tmp_path):
    here = Rig(tmp_path / "new", _index(TWO))
    game = Rig(tmp_path / "old", _index(ONE), installed=here.folder)
    game.session._tables_agreed = {"GER": mb_ops.OK_RAN}
    assert game.order("decrypt_cipher", target="MUS").ok == mb_ops.OK_RAN
    assert game.on() == ["llmb_GER_esl_d_NAF_more"]


def test_1194_a_game_from_before_the_check_gets_no_order(tmp_path):
    here = Rig(tmp_path / "new", _index())
    game = Rig(tmp_path / "old", _index(vanilla=True), check=False, installed=here.folder)
    assert not game.order("decrypt_cipher", target="MUS").transient
    assert game.posted == [mb_ops.OP_TABLES]


def test_1194_no_answer_yet_is_not_a_refusal(tmp_path):
    rig = Rig(tmp_path, _index())
    paused = memchannel.NotReady("paused")
    rig.answers = [paused, memchannel.Timeout(1, 99, 30.0, retracted=True)]
    assert rig.order("decrypt_cipher", target="MUS") == paused
    got = rig.order("decrypt_cipher", target="MUS")
    assert isinstance(got, memchannel.NotReady) and got.transient
    assert rig.order("decrypt_cipher", target="MUS").ok == mb_ops.OK_RAN


def test_1194_vanilla_asks_nothing_and_its_op_file_has_no_check(tmp_path):
    rig = Rig(tmp_path, _index(vanilla=True), check=False)
    assert rig.order("decrypt_cipher", target="FRA").ok == mb_ops.OK_RAN
    assert mb_ops.OP_TABLES not in rig.posted
    assert mb_ops.SAVED_VAR not in (tmp_path / mb_ops.ops_file("GER")).read_text(encoding="utf-8")
    assert mb_ops.TABLES_ID not in (tmp_path / mb_ops.TABLES_FILE).read_text(encoding="utf-8")


def _aims(rig, *values):
    """States with these peace aims of GER; reads them back."""
    var = peace.state_var("GER")
    states = [FakeState(i, "FRA", "FRA") for i in range(1, len(values) + 1)]
    for state, value in zip(states, values, strict=True):
        state.values[var] = value
        rig.vm.states[state.id] = state
    return lambda: [s.values.get(var) for s in states]


def test_1194_a_save_from_another_table_loses_its_old_numbers(tmp_path):
    """The save's spy steer on NAF and the state given to country 5 mean other countries now."""
    old = Rig(tmp_path / "old", _index(ONE))
    assert old.order("decrypt_cipher", target="NAF").ok == mb_ops.OK_RAN
    saved = old.vm.saved(old.vm.countries["GER"])
    new = Rig(tmp_path / "new", _index(TWO))
    ger = new.vm.countries["GER"]
    for name, value in saved.items():
        new.vm.set(ger, name, value)
    new.vm.arrays = dict(old.vm.arrays)
    aims = _aims(new, 1, 2, 105)
    assert new.on() == ["llmb_GER_esl_d_MUS_more"]
    assert new.order("decrypt_cipher", target="FRA").ok == mb_ops.OK_RAN
    assert new.on() == ["llmb_GER_esl_d_FRA_more"] and aims() == [1, 2, None]
    assert any("|dropped|saved=" in line for line in new.vm.log)


def test_1194_a_save_of_the_same_table_keeps_its_steers(tmp_path):
    rig = Rig(tmp_path, _index())
    aims = _aims(rig, 105)         # a new game: the plan gave a state before the first order
    rig.order("decrypt_cipher", target="MUS")
    rig.session._tables_agreed.clear()                                  # a new session, a load
    rig.order("decrypt_cipher", target="FRA")
    assert rig.on() == ["llmb_GER_esl_d_FRA_more", "llmb_GER_esl_d_MUS_more"] and aims() == [105]


def test_1194_a_new_plan_does_not_change_the_number():
    ops = _ops(_index())
    tables, table = _tables(_index(), ops), mb_ops.op_table(ops)
    ids = mb_ops.table_ids(tables, table)
    for more in ({"plan_rules": ("a",)}, {"province.buildings": ("bunker",)}):
        tables.extra.update(more)
        assert mb_ops.table_ids(tables, table) == ids
    tables.extra["steer.pairs"] = ("market.buy_from:MUS",)
    assert mb_ops.table_ids(tables, table)[0] != ids[0]
    assert mb_ops.table_ids(tables, table)[1] == ids[1]


@pytest.mark.skipif(not (KX.is_dir() and os.environ.get("HOI4_REAL_FILES") == "1"),
                    reason="needs the installed KaiserreduX and HOI4_REAL_FILES=1")
def test_1191_the_installed_kaiserredux():
    from hoi4_harness.identifiers import IdentifierIndex, Playset

    index = IdentifierIndex.build(Playset.from_paths(GAME, [KX]))
    text = espionage.live_strategy_file(index, "GER")
    assert len(text) < 3_000_000                        # test_413's limit for the file
    for block in ("m_build_intel_network_RUS_more", "o_operation_steal_tech_army_RUS_more",
                  "d_RUS_more", "a_RUS_more"):
        assert f"llmb_GER_esl_{block} = {{" in text
    targets = espionage.live_targets(index)
    row = targets.index("RUS") + 1
    assert (row,) in projects_raids.raid_branches(index, "GER")[1]
    known = steering.known_ids(index)
    assert steering.refusal("market", "buy_from", "RUS", "more", known) is None
    assert steering.refusal("navy", "raiding", "RUS", "more", known) is None
    operations, _upgrades = espionage.live_rows(index)
    assert "FNG_anqing_infiltration" in operations
    with pytest.raises(hooks.OrderError, match="is not an operation GER can run"):
        espionage._operation({"operation": "FNG_anqing_infiltration", "target": "RUS"}, "GER", index)
    ladder = projects_raids.raid_ladder_text(projects_raids.laddered(index, index.tags))
    print({"espionage": len(text), "ladder": len(ladder), "steers": len(steering.region_strategies(
        *steering.regions(index.playset), steering.steer_tags(index), index.equipment_archetypes()))})


def test_1191_the_rig_compares_days_per_second_from_two_logs(tmp_path, capsys):
    import importlib.util

    spec = importlib.util.spec_from_file_location("log_speed", ROOT / "scripts" / "log_speed.py")
    log_speed = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(log_speed)

    def log(name, step):
        rows = ["[10:00:00][no_game_date][x.cpp:1]: menu"]
        at = 23 * 3600 + 59 * 60                            # the run passes midnight
        for d in range(1, 21):
            at += step + (300 if d == 10 else 0)            # one pause of five minutes
            t = at % 86400
            rows.append(f"[{t // 3600:02d}:{t // 60 % 60:02d}:{t % 60:02d}][1936.02.{d:02d}.24]: LLMB")
        path = tmp_path / name
        path.write_text("\n".join(rows), encoding="utf-8")
        return str(path)

    assert log_speed.main([log("a.log", 4), log("b.log", 5)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert "a.log: 0.25 days/s (18.0 days in 72 s, 304 s of pauses" in out[0]
    assert "b.log: 0.2 days/s" in out[1] and out[1].endswith("-20.0% against the first")
