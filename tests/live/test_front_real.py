"""Track 8 on real data (opt-in: HOI4_REAL_SAVE=1): the front model, pages and alerts from the
1941-05-01 autosave and from the real game.log, whose SOV lines show the April 1941 collapse.

Inputs are copied into tmp_path first; the game install is only read. The save header's player
field is never read or printed.
"""

from __future__ import annotations

import os
import re
import shutil
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("HOI4_REAL_SAVE") != "1",
                                reason="real-save test: set HOI4_REAL_SAVE=1")

from hoi4_harness import front_alerts as FA  # noqa: E402
from hoi4_harness import front_compat as FC  # noqa: E402
from hoi4_harness import front_eval as FE  # noqa: E402
from hoi4_harness import front_model as FM  # noqa: E402
from hoi4_harness import front_orders as FO  # noqa: E402
from hoi4_harness import front_page as FP  # noqa: E402

DOCS = Path(os.environ.get("HOI4_DOCS_DIR")
            or Path.home() / "OneDrive" / "Documents" / "Paradox Interactive" / "Hearts of Iron IV")
GAME = Path(os.environ.get("HOI4_GAME_DIR")
            or "C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
TIMES: dict[str, float] = {}


def _copy(tmp: Path, src: Path) -> Path:
    if not src.is_file():
        pytest.skip(f"{src.name} not found")
    dst = tmp / src.name
    shutil.copy2(src, dst)
    return dst


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    if not (GAME / "map" / "provinces.bmp").is_file():
        pytest.skip("no HOI4 install")
    from hoi4_harness.airsup import region_names
    from hoi4_harness.combat_rules import CombatRules
    from hoi4_harness.identifiers import IdentifierIndex, Playset
    from hoi4_harness.mapdata import MapLayer
    from hoi4_harness.regions import read_regions
    from hoi4_harness.rivers import Crossings

    tmp = tmp_path_factory.mktemp("front_real")
    save = _copy(tmp, DOCS / "save games" / "autosave.hoi4")
    playset = Playset.from_paths(GAME)
    started = time.perf_counter()
    layer = MapLayer.load(playset)
    index = IdentifierIndex.build(playset)
    rules = CombatRules.from_playset(playset)
    crossings = Crossings.load(layer, playset, rules)
    regs = read_regions(playset)
    for rid, name in region_names(index).items():
        if rid in regs:
            regs[rid].name = name
    TIMES["static"] = time.perf_counter() - started
    return {"tmp": tmp, "save": save, "layer": layer, "index": index, "rules": rules,
            "crossings": crossings, "regions": FM.regions_by_state(layer, regs)}


def _inputs(env, tag, fog):
    from hoi4_harness import frontodds as FOD
    from hoi4_harness import pockets as PK
    from hoi4_harness import world as W
    from hoi4_harness.world_file import read_ledger

    started = time.perf_counter()
    world = W.read_world(env["save"], tag, layer=env["layer"])
    TIMES[f"read {tag}"] = time.perf_counter() - started
    order = list(getattr(getattr(world, "full", None), "order", []) or [])
    ledger = read_ledger(env["save"], tag, order) if order else {}
    started = time.perf_counter()
    pic = W.picture(world, tag, ledger, env["layer"])
    enc = PK.read(pic, env["layer"])
    odds = FOD.by_sector(FOD.approaches(pic, env["layer"], env["rules"], env["crossings"]))
    inp = FM.FrontInputs(me=tag, pic=pic, layer=env["layer"], odds=odds, enc=enc, intel=ledger,
                         fog=fog, regions=env["regions"],
                         name_of=lambda s: W._state_name(env["index"], s))
    TIMES[f"inputs {tag}"] = time.perf_counter() - started
    return inp, world


@pytest.fixture(scope="module")
def ger(env):
    return _inputs(env, "GER", FC._FallbackFog)


@pytest.fixture(scope="module")
def sov(env):
    return _inputs(env, "SOV", FC._FallbackFog)


def test_ger_1941_fronts_build_quickly_and_fit_the_pages(ger):
    inp, world = ger
    started = time.perf_counter()
    model = FM.build(inp)
    build_s = time.perf_counter() - started
    lines, summary = FP.lines_text(model), FP.summary_text(model)
    print(f"\nGER: {len(model.fronts)} fronts, {len(model.sectors())} sectors, build {build_s:.2f} s, "
          f"lines {len(lines)} chars, summary {len(summary)} chars; times {TIMES}")
    assert model.save_date == "1941-05-01"
    assert model.fronts and len(model.sectors()) >= 3
    assert build_s < 2.0
    assert len(lines) <= FP.PAGE_MAX and len(summary) <= FP.SUMMARY_MAX
    # without Track 1's fog the enemy totals are hidden, never exact
    print(summary)
    assert not any(s.name.startswith("region ") for s in model.sectors())     # named regions
    for enemy, front in model.fronts.items():
        assert front.enemy_total in (None, "???")
        true = len(world.countries[enemy].divisions) if enemy in world.countries else None
        if true and true > 9:
            assert f"total {true}" not in lines + summary, enemy
    # each sector a model can order resolves to state flags
    some = model.sectors()[0]
    pairs = FO.sector_orders(model, {some.key: "hold"})
    assert pairs and all(order == "hold" for _, order in pairs)


def test_sov_1941_remnant_reads_as_cut_off_or_outnumbered(sov):
    inp, _world = sov
    model = FM.build(inp)
    text = FP.summary_text(model)
    print("\n" + text)
    front = model.fronts.get("GER")
    assert front is not None and front.sectors
    # 10 Soviet divisions against 26 German ones seen: every sector holds or breaks out
    assert all(s.suggest in ("hold", "exploit") for s in front.sectors if s.foe_seen)
    assert any(s.cut_off or (s.foe_seen or 0) >= FM.OUTNUMBERED * max(s.own_divs, 1)
               for s in front.sectors)
    assert "OUTNUMBERED" in text or "UNDEFENDED" in text or "CUT OFF" in text


def _cut_log(src: Path, dst: Path, until: str) -> int:
    """The log up to the end of the game day ``until`` (YYYY.MM.DD)."""
    n = 0
    with src.open(encoding="utf-8", errors="replace") as fin, dst.open("w", encoding="utf-8") as out:
        for line in fin:
            m = re.match(r"^\[[^\]]*\]\[(\d{4}\.\d{2}\.\d{2})", line)
            if m and m.group(1) > until:
                break
            out.write(line)
            n += 1
    return n


def test_the_april_1941_sov_collapse_wakes_the_model_at_severity_three(env, tmp_path):
    from hoi4_harness.live_front import LiveFrontReader

    src = _copy(tmp_path, DOCS / "logs" / "game.log")
    log = tmp_path / "cut.log"
    _cut_log(src, log, "1941.04.06")
    reader = LiveFrontReader(log, "SOV")
    started = time.perf_counter()
    before_live = reader.poll()
    read_s = time.perf_counter() - started
    _cut_log(src, tmp_path / "next.log", "1941.04.07")
    shutil.copyfile(tmp_path / "next.log", log)
    started = time.perf_counter()
    after_live = reader.poll()
    poll_s = time.perf_counter() - started
    common = dict(me="SOV", layer=env["layer"], regions=env["regions"], fog=FC._FallbackFog)
    before = FM.build(FM.FrontInputs(live=before_live, **common))
    after = FM.build(FM.FrontInputs(live=after_live, **common))
    own_before = sum(s.own_divs for s in before.sectors())
    alerts = FA.detect_all(before, after)
    own_after = sum(s.own_divs for s in after.sectors())
    print(f"\nlive read {read_s:.2f} s, poll {poll_s:.3f} s; sectors {len(before.sectors())} -> "
          f"{len(after.sectors())}, own on the line {own_before} -> {own_after}; "
          f"alerts {[(a.kind, a.severity) for a in alerts]}")
    assert before.live_date == "1941-04-06" and after.live_date == "1941-04-07"
    assert own_before >= 40
    assert ("army_collapsing", 3) in {(a.kind, a.severity) for a in alerts}
    assert poll_s < 0.5


def test_the_evaluation_reads_real_casualties_and_states(env):
    facts = FE.save_facts(env["save"], "GER")
    assert facts.date == "1941-05-01"
    own, theirs = facts.casualties["SOV"]
    assert (own, theirs) == (138537.0, 1253471.0)       # the war screen's numbers in the save
    assert len(facts.controlled) > 150
    same = FE.RunFacts("a", "GER", ["SOV"], start=facts, end=facts, saves=[facts])
    result = FE.compare(same, same)
    # one save against itself: states compare; casualties over no time, pockets and a reaction
    # are not measured, so the gate says INCOMPLETE rather than PASS
    assert result["checks"]["states"]["pass"] and result["verdict"] == "INCOMPLETE"
    assert set(result["missing"]) >= {"encircled", "reaction"}
    skipped = FE.compare(same, same, skip=result["missing"])
    assert skipped["verdict"] == "PASS"
