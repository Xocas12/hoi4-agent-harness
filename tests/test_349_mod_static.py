"""#349: the live op tables an install writes are valid, documented script that stays small, runs
in the fake game, shows the player nothing, and is never rewritten while the game runs."""

from __future__ import annotations

import re
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import baked, live_rules, mb_ops, mio, mod_docs, peace, production

INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"
PLAN = {"rules": [{"id": "opening", "do": [
    {"name": "production_target", "arguments": {"equipment": "infantry_equipment_1", "factories": 45}}]}]}
#: What a player would see or that would act like a player: never in a live op.
DENYLIST = ("country_event", "news_event", "custom_effect_tooltip", "effect_tooltip", "popup",
            "console", "show_ideas_tooltip", "unit_leader_event", "state_event")


@pytest.fixture(scope="module")
def installed(tmp_path_factory):
    if not INSTALL.exists():
        pytest.skip("needs the HOI4 install (read only)")
    mod = tmp_path_factory.mktemp("mod")
    channel = baked.offline_channel(INSTALL, "GER")
    baked.use_channel("GER", channel)
    # steer_patch's switch is per process: an earlier test's live install (test_428's) turns it on,
    # and the op file would call a dispatch this mod does not hold (#439). Off for this install.
    from hoi4_harness import steer_patch

    bound = dict(steer_patch._BOUND)
    steer_patch._BOUND.pop("installed", None)
    try:
        mb_ops.install_live(mod, ["GER"], channel, plan=PLAN, person="POL", first=["POL"])  # widest
    finally:
        steer_patch._BOUND.clear()
        steer_patch._BOUND.update(bound)
    files = {rel: (mod / rel).read_text(encoding="utf-8")
             for rel in (mb_ops.ops_file("GER"), mb_ops.sub_file("GER"), mb_ops.DISPATCH_TAGS_FILE,
                         # #1356: the construction screen's state checks op 24's leaves call
                         mb_ops.trigger_file("GER"))}
    return SimpleNamespace(mod=mod, channel=channel, files=files)


def test_349_an_offline_install_is_documented_script(installed):
    for text in installed.files.values():
        assert "not generated" not in text, re.findall(r"# op .*not generated.*", text)
    # The surface op's leaf calls the press tree the same install writes (mb_ops.install_live ->
    # surface_ops.install_or_stub, #428); that file's own script (the playset's clauses verbatim)
    # is checked in test_surface_ops, so here only that it defines the effect.
    from hoi4_harness import surface_ops

    tree = (installed.mod / surface_ops.dispatch_file("GER")).read_text(encoding="utf-8")
    assert f"{surface_ops.press_effect('GER')} = {{" in tree
    # The live MIO leaves call scripted triggers and effects of their own (install_live_for
    # writes them with mio.live_mod_files): checked with the dispatch (#415).
    scripted = mio.live_script_files(installed.channel.index, "GER")
    # The peace op's leaf calls llmb_GER_peace_live, written by install_live_for with the op
    # files (peace.install_live, #440): checked with the dispatch too.
    scripted = {**scripted, **peace.files(installed.channel.index, "GER")}
    # The directive leaves call the select/raise effects the same install writes for every tag of
    # the playset (modgen.write_playset_tags, #703); the repo's copy has DEFAULT_TAGS' only.
    targets = "common/scripted_effects/llm_bridge_targets.txt"
    scripted[targets] = (installed.mod / targets).read_text(encoding="utf-8")
    checker = mod_docs.check(MOD, extra=list(installed.files.items()) + list(scripted.items()),
                             also_defined=set(mod_docs.playset_defined(INSTALL))
                             | {surface_ops.press_effect("GER")})
    assert checker.missing == [], checker.missing[:5]
    ops = installed.files[mb_ops.ops_file("GER")]
    for op in range(16, 27):
        if op != 23:
            assert f"check_variable = {{ llmb_mb_op = {op} }}" in ops or \
                f"check_variable = {{ llmb_mb_op < {op + 1} }}" in ops, op


#: The countries whose op files the size test measures: the six largest on 1.20 (#438).
SIZE_TAGS = ("GER", "SOV", "USA", "FRA", "ENG", "CHI")
#: A guard against the op files growing by accident, not a game limit (none is known for a
#: scripted-effects file). It was 12 MB for GER alone from #353 (b2fa2c1), a round number above
#: GER's 11.2 MB then; #438 shrank the files and measures all of SIZE_TAGS, and the budget sits
#: just above the largest of them. Raise it on purpose, with the new sizes in docs/live-channel.md.
OP_FILE_BUDGET = 12_000_000


def test_349_the_largest_per_country_file_is_within_the_budget(installed, tmp_path_factory):
    import json

    sizes = json.loads((installed.mod / mb_ops.SIZES_FILE).read_text(encoding="utf-8"))
    assert sizes["GER"] == sum(len(t.encode("utf-8")) for rel, t in installed.files.items()
                               if rel != mb_ops.DISPATCH_TAGS_FILE)
    from hoi4_harness import steer_patch

    bound = dict(steer_patch._BOUND)                  # as the fixture: steer_patch off (#439)
    try:
        for tag in SIZE_TAGS[1:]:
            steer_patch._BOUND.pop("installed", None)
            mod = tmp_path_factory.mktemp(f"mod_{tag}")
            channel = baked.offline_channel(INSTALL, tag)
            baked.use_channel(tag, channel)
            mb_ops.install_live(mod, [tag], channel, plan=PLAN, person="GER", first=["GER"])
            sizes[tag] = json.loads((mod / mb_ops.SIZES_FILE).read_text(encoding="utf-8"))[tag]
    finally:
        steer_patch._BOUND.clear()
        steer_patch._BOUND.update(bound)
    for tag in SIZE_TAGS[1:]:
        baked._CHANNELS.pop(tag, None)          # leave the compiler registry as the fixture had it
    baked.use_channel("GER", installed.channel)
    print("live op tables, MB: " + ", ".join(f"{t} {sizes[t] / 1e6:.2f}" for t in SIZE_TAGS))
    largest = max(SIZE_TAGS, key=lambda t: sizes[t])
    assert 0 < sizes[largest] <= OP_FILE_BUDGET, (largest, sizes[largest])


def test_349_no_live_op_shows_the_player_anything(installed):
    for rel, text in installed.files.items():
        body = "\n".join(line.split("#", 1)[0] for line in text.splitlines())
        for token in DENYLIST:
            assert token not in body, (rel, token)
    dispatch = (MOD / "common" / "scripted_effects" / "llm_bridge_mailbox.txt").read_text(encoding="utf-8")
    body = "\n".join(line.split("#", 1)[0] for line in dispatch.splitlines())
    for token in DENYLIST:
        assert token not in body, token


def test_349_exactly_one_band_is_on_for_every_value_and_plan_values_are_exact(installed, monkeypatch):
    monkeypatch.setattr(production, "LIVE_TAGS", {"GER"})
    files = production.strategies(installed.channel.index, "GER", PLAN, [])
    text = files[production.strategy_file("GER")]
    bands: dict[str, list[tuple[float, float | None, int]]] = {}
    for block in re.finditer(r"(llmb_GER_pt_(\w+?)_b\d+) = \{\n\tallowed = \{ original_tag = GER \}\n"
                             r"\tenable = \{ check_variable = \{ llmb_pt_\w+ > ([\d.]+) \}"
                             r"(?: check_variable = \{ llmb_pt_\w+ < ([\d.]+) \})? \}\n.*?value = (\d+) \}",
                             text, re.S):
        hi = float(block.group(4)) if block.group(4) else None
        bands.setdefault(block.group(2), []).append((float(block.group(3)), hi, int(block.group(5))))
    assert "infantry_equipment" in bands and len(bands) >= 20
    for family, rows in bands.items():
        for v in range(1, 301):
            on = [value for lo, hi, value in rows if v > lo and (hi is None or v < hi)]
            assert len(on) == 1, (family, v, on)
            assert on[0] <= v
    on45 = [value for lo, hi, value in bands["infantry_equipment"] if 45 > lo and (hi is None or 45 < hi)]
    assert on45 == [45]                       # the launch plan's own value is an edge: exact
    assert production.held_at(45, production.BAND_EDGES) == 40
    assert production.held_at(0, production.BAND_EDGES) == 0


def test_349_each_new_op_runs_in_the_fake_game(installed, tmp_path):
    """One post per new op through the generated dispatch: the expected flag or variable, no
    unknown script (mod effects the leaves call are stubbed: this checks the dispatch, not them)."""
    from hoi4_harness.fakememgame import FakeGame
    from memgame_helpers import session, session_ready

    tables, domains = mb_ops.live_tables(installed.channel.index, "GER", plan=PLAN)
    ops = [op for op in mb_ops.all_ops(mb_ops.baked_body_fn(installed.channel))
           if 16 <= op.op <= 26 or op.name == "air_navy.an_air_mission"]
    mod = tmp_path / "mod"
    mb_ops.install(mod, ["GER"], tables, ops, domains={"province": domains["province"][:3]})
    texts = [(mod / rel).read_text(encoding="utf-8")
             for rel in (mb_ops.ops_file("GER"), mb_ops.sub_file("GER"), mb_ops.DISPATCH_TAGS_FILE)]
    called = sorted(set(re.findall(r"\b(llm_bridge_(?:select|raise|set_posture|clear)\w*) = yes",
                                   texts[0])))
    stubs = "\n".join(f"{name} = {{ set_country_flag = stub_{name} }}" for name in called)
    game = FakeGame(("GER",), seed=11, extra_texts=[*texts, stubs], rate=2.0)
    game.advance(2)
    s = session(game, ("GER",), tmp_path / "run", mod_dir=mod)
    session_ready(game, s)
    ger = game.vm.countries["GER"]
    ger.wars.add("POL")
    ger.controls.add(64)

    def post(name, args):
        ack = s.post("GER", name, args)
        assert getattr(ack, "ok", None) is not None, (name, ack)
        return ack.ok

    assert post("steer", {"pair": "production.equipment:infantry", "level": "more"}) == 1
    assert "llmb_steer_production_equipment_infantry_more" in ger.flags
    assert post("ai_directive", {"directive": "invade", "target": "DEN"}) == 1
    assert {"stub_llm_bridge_select_DEN", "stub_llm_bridge_raise_invade"} <= ger.flags
    assert post("ai_posture", {"posture": "defensive"}) == 1
    assert any(f.startswith("stub_llm_bridge_set_posture") for f in ger.flags)
    assert post("clear_directives", {}) == 1
    assert post("region_order", {"region": 29, "order": "dominate"}) == 1
    assert "llmb_region_dominate_29" in ger.flags
    assert post("prod_target", {"family": "infantry_equipment", "factories": 45}) == 1
    assert game.vm.get(ger, "llmb_pt_infantry_equipment") == 45
    assert post("build_target", {"building": "synthetic_refinery", "count": 15}) == 1
    assert game.vm.get(ger, "llmb_bt_synthetic_refinery") == 15
    assert post("cond", {"item": "at_war_with:POL"}) == 1
    assert post("cond", {"item": "at_war_with:SOV"}) == 2
    assert post("cond", {"item": "controls_state:64"}) == 1
    assert post("cond", {"item": "at_war:yes"}) == 1
    version = baked.plan_version(PLAN["rules"][0])
    assert post("plan_off", {"rule": version}) == 1
    assert f"llmb_plan_off_{version}" in ger.flags
    assert post("air_navy.an_air_mission", {"mission": "interception", "region": 2, "level": "more"}) == 1
    assert "llmb_steer_air_importance_2_more" in ger.flags
    assert any("name=air_mission" in line and "mission=" in line for line in game.vm.log)
    assert game.vm.unknown == [], game.vm.unknown[:5]


def test_349_apply_never_reinstalls_the_live_op_tables(tmp_path, monkeypatch):
    from hoi4_harness.responder import Responder

    def forbidden(*a, **k):
        raise AssertionError("the live op tables were reinstalled while the game runs")

    monkeypatch.setattr(mb_ops, "install", forbidden)
    monkeypatch.setattr(mb_ops, "install_live", forbidden)
    monkeypatch.setattr(baked, "install_live_for", forbidden)
    calls = []
    monkeypatch.setattr(baked, "install", lambda *a, **k: calls.append("install") or [])
    monkeypatch.setattr(baked, "write_live_files", lambda *a, **k: calls.append("live_files") or [])
    monkeypatch.setattr(baked, "compile_plan", lambda plan, *a, **k: SimpleNamespace(refused=[]))
    monkeypatch.setattr(baked, "save", lambda *a, **k: None)
    r = Responder.__new__(Responder)
    r.tag, r.run_dir, r.mod_dir, r.live = "GER", tmp_path, tmp_path / "mod", True
    r.delivery = baked.Delivery("GER", None, enabled=True, run_dir=tmp_path)
    r.plan = {"rules": [], "says": []}
    r._plan_lock = threading.Lock()
    r.channel, r.person, r.news = None, None, None
    r.policy = SimpleNamespace(record_act=lambda *a, **k: None)
    r.feed = SimpleNamespace(push=lambda *a, **k: None)
    r.live_rules = live_rules.LiveRules("GER", tmp_path, fire=lambda rule: None,
                                        probe=lambda item, rid: None)
    rules = [{"id": "a", "do": [{"name": "set_ai_directive",
                                 "arguments": {"directive": "invade", "target": "DEN"}}]},
             {"id": "b", "when": {"pp_over": 100}, "every_weeks": 2,
              "do": [{"name": "set_ai_posture", "arguments": {"posture": "defensive"}}]}]
    host = SimpleNamespace(changes=lambda: {"rules": rules, "drop": ["zzz"], "say": []}, refused=[])
    report = Responder.apply(r, host, "test")
    assert calls == ["install", "live_files"], calls
    assert any("conditional" in line for line in report)
