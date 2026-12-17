"""Track 1 on the real 1941 autosave (SOV capitulated to GER) and its game.log. Opt-in:
HOI4_REAL_SAVE=1. Inputs are copied into tmp_path; nothing in the user folder is written.

One full read of the save (the session's own readers, as baked.GameSight has them: the own
observer and the WorldWatch), then every check renders the tree again from those readers: the
extra work, the budgets, the log pass, and the leak scan (fog.tagging + fog_audit.perturb: every
foreign value moved, the tree rendered again, nothing outside fog.show may move) at four ledgers.
"""

from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

import pytest

REAL = Path(os.environ.get("HOI4_USER_DIR")
            or Path.home() / "OneDrive" / "Documents" / "Paradox Interactive" / "Hearts of Iron IV")
GAME = Path(os.environ.get("HOI4_INSTALL_DIR")
            or "C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
pytestmark = pytest.mark.skipif(
    os.environ.get("HOI4_REAL_SAVE") != "1" or not (REAL / "save games" / "autosave.hoi4").is_file()
    or not GAME.is_dir(), reason="real-save test: set HOI4_REAL_SAVE=1")

ME, PLAYER = "SOV", "GER"
#: Foreign countries whose every view is rendered into the scan besides the tree's pages.
VIEW_TAGS = ("GER", "ITA", "ENG", "USA", "JAP", "FIN", "HUN", "D08")
VIEWS = ("country", "navy", "air", "economy", "politics", "research", "diplomacy", "faction")


@pytest.fixture(scope="module")
def session(tmp_path_factory):
    from hoi4_harness import world_file as WF
    from hoi4_harness.config import HarnessConfig

    root = tmp_path_factory.mktemp("real")
    saves = root / "save games"
    saves.mkdir()
    shutil.copyfile(REAL / "save games" / "autosave.hoi4", saves / "autosave.hoi4")
    shutil.copyfile(REAL / "logs" / "game.log", root / "game.log")
    index = HarnessConfig(game_dir=GAME, country=ME).build_index()
    first = WF.WorldFile(root / "first", ME, PLAYER, save_dir=saves, log_path=root / "game.log",
                         game_dir=GAME, index=index)
    started = time.perf_counter()
    report = first.refresh()
    cold = time.perf_counter() - started
    # The session's save reader, as baked.GameSight hands it to the tree (public=watch): its one
    # read of the save also serves the pages that need the save's text (PageContext.save_text).
    from hoi4_harness.world_public import WorldWatch

    watch = WorldWatch(saves, GAME, PLAYER, me=ME, index=index)
    assert watch.check(settle_seconds=0), watch.error
    return {"root": root, "saves": saves, "index": index, "first": first, "report": report,
            "watch": watch, "cold_seconds": cold}


def tree(session, name, **kwargs):
    from hoi4_harness import world_file as WF

    first = session["first"]
    return WF.WorldFile(session["root"] / name, ME, PLAYER, save_dir=session["saves"],
                        log_path=session["root"] / "game.log", game_dir=GAME, index=session["index"],
                        observer=first._observer, public=session["watch"], adapter=first._adapter,
                        **kwargs)


def render(world_file):
    """Every page and every foreign view, as text, inside fog.tagging()."""
    from hoi4_harness import fog

    with fog.tagging():
        world_file.refresh()
        texts = dict(world_file._texts)
        src = world_file._last[0]
        for tag in VIEW_TAGS:
            for view in VIEWS:
                texts[f"view/{view}/{tag}"] = repr(src.foreign_view(view, tag))
    return texts


def force(session, levels):
    """Publish a ledger (all countries at ``levels``, or the save's own with None)."""
    from hoi4_harness import fog
    from hoi4_harness import fog_audit as FA
    from hoi4_harness.world import Intel

    obs = session["first"]._observer
    real = session.setdefault("real_ledger", dict(obs.ledger))
    tags = set(obs.world.countries) | set(session["first"]._public.countries)
    ledger = real if levels is None else {t: Intel(*levels) for t in tags if t != ME}
    obs.ledger = ledger
    fog.publish(ME, ledger, obs.world.date)
    FA.reset(obs)
    return ledger


def test_with_the_session_readers_the_tree_parses_nothing_and_stays_in_budget(session):
    force(session, None)
    world_file = tree(session, "shared")
    started = time.perf_counter()
    report = world_file.refresh()
    extra = time.perf_counter() - started
    print(f"cold build {session['cold_seconds']:.1f} s; with the session's readers {extra:.1f} s; "
          f"{report.line()}")
    assert world_file.save_reads == 0
    assert extra < 15.0
    texts = world_file._texts
    total = sum(len(t) for t in texts.values())
    assert total < 300_000, total
    assert len(texts["INDEX.md"]) <= 6000
    over = {p: len(t) for p, t in texts.items() if len(t) > 12000}
    assert not over, over
    assert "world/strength.md" in texts


def test_a_log_pass_takes_under_half_a_second(session):
    force(session, None)
    world_file = tree(session, "logpass")
    world_file.refresh()
    times = []
    for _ in range(3):
        started = time.perf_counter()
        world_file.on_log_lines(["[10:00:00][1941.05.14.12]: LLMB|v5|tension|tag=GER|threat=60"])
        times.append(time.perf_counter() - started)
    print("log passes", [round(t, 3) for t in times])
    assert sorted(times)[1] < 0.5


@pytest.mark.parametrize("name, levels", [
    ("zero", (0.04, 0.04, 0.04, 0.04)), ("mid", (0.36, 0.1, 0.2, 0.2)),
    ("high", (0.55, 0.6, 0.5, 0.6)), ("ledger", None)])
def test_the_leak_scan_finds_nothing(session, name, levels):
    from hoi4_harness import fog_audit as FA

    ledger = force(session, levels)
    obs, public = session["first"]._observer, session["first"]._public
    before = render(tree(session, f"scan-{name}-a"))
    restore = FA.perturb(obs.world, ME, public)
    try:
        FA.reset(obs)
        after = render(tree(session, f"scan-{name}-b"))
    finally:
        restore()
        FA.reset(obs)
    moved = FA.diff(before, after)
    focus = [h for h in FA.scan(before, obs.world, ME, public, ledger) if h.item == "focus"]
    for hit in (moved + focus)[:30]:
        print(hit.text())
    assert not moved and not focus, f"{len(moved)} moved, {len(focus)} focus ids"


def test_one_range_per_country_on_every_page(session):
    import re

    force(session, None)
    texts = render(tree(session, "seeds"))
    page = re.search(r"divisions: (⟦[^⟧]*⟧)", texts["countries/ITA.md"]).group(1)
    row = next(line for line in texts["world/countries.md"].splitlines() if line.startswith("ITA "))
    strength = next(line for line in texts["world/strength.md"].splitlines() if line.startswith("ITA "))
    assert page in row and page in strength


def test_the_fog_table_and_the_staleness_alert(session):
    from hoi4_harness import fog_audit as FA

    ledger = force(session, None)
    table = FA.table(ledger, ME, ["GER", "ITA"])
    assert "GER | divisions | army |" in table and "00_defines.lua:4071" in table
    world_file = tree(session, "alerts")
    world_file.refresh()
    kinds = {a.kind for a in world_file.alerts}
    # SOV's own lines stop at 05-02 while GER's run to 05-14 in this log (the real case).
    assert "stale_log" in kinds, [a.line() for a in world_file.alerts]
    assert "stale_log" in world_file.index_text() or "lines stop at" in world_file.index_text()
