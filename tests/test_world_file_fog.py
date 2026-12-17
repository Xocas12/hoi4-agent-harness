"""Fog in the world tree: the F1/F3 fixes and the leak scan on the synthetic save.

These tests use only what the world file had before fog.py (WorldFile, refresh, the files on
disk), so they also run against 1d1f4ff, where they must fail: that is the negative control
(PLAN Track 1). fog.py is imported only where it exists.

Sweden (SWE) is the LLM's country, Germany (GER) the person's; Germany has 2 divisions, 23 civilian
factories, a stockpile of 1,234 rifles, a destroyer task force and a current focus
``GER_secret_focus``.
"""

from __future__ import annotations

import contextlib
import re
from dataclasses import replace

import pytest

from hoi4_harness import world_file as WF
from orders_helpers import load_layer, write_grid_game
from test_world_full import full_save

#: fog.py's sentinels (kept literal: the module may not exist in the tree under test).
SPAN = re.compile("⟦[^⟧]*⟧")


def with_ledger(text, civ, army, navy, air):
    """The save with Sweden's intel ledger on Germany (country order SWE, GER: entry 0 is a
    placeholder, 1 is SWE, 2 is GER)."""
    block = ("\t\tintel={\n\t\t\tintel={\n\t\t\t\t{\n\t\t\t\t}\n\t\t\t\t{\n\t\t\t\t}\n"
             f"\t\t\t\t{{\n\t\t\t\t\tcivilian={civ}\n\t\t\t\t\tarmy={army}\n"
             f"\t\t\t\t\tnavy={navy}\n\t\t\t\t\tairforce={air}\n\t\t\t\t}}\n\t\t\t}}\n\t\t}}\n")
    return text.replace("\n\tSWE={\n", "\n\tSWE={\n" + block, 1)


def log_lines(civ, army, navy, air):
    stamp = "[10:00:00][1936.03.05.12]: LLMB|v5|"
    return "".join(stamp + line + "\n" for line in (
        "state|date=x|tag=SWE|pp=42|stab=63|ws=18|civ=12|mil=5|doc=2|mp=50000|ai=1|techs=10|rslots=2|surr=0",
        f"intel|tag=SWE|of=GER|civ={civ}|army={army}|navy={navy}|air={air}"))


def game(tmp_path, ledger=(50, 50, 50, 50), logged=(50, 50, 50, 50)):
    root = tmp_path / "game"
    layer = load_layer(write_grid_game(root))
    saves = tmp_path / "save games"
    saves.mkdir()
    (saves / "autosave.hoi4").write_text(with_ledger(full_save(), *ledger), encoding="utf-8")
    log = tmp_path / "game.log"
    log.write_text(log_lines(*logged), encoding="utf-8")
    out = tmp_path / "world"
    world = WF.WorldFile(out, "SWE", "GER", save_dir=saves, log_path=log, game_dir=root, layer=layer)
    return world, out


def read(out, path):
    return (out / path).read_text(encoding="utf-8")


def tagging():
    try:
        from hoi4_harness import fog
    except ImportError:
        return contextlib.nullcontext()
    return fog.tagging()


# --- F1: the intel source -------------------------------------------------------------------------


def test_f1_the_save_ledger_decides_not_the_mods_intel_line(tmp_path):
    # The mod's line says 2% army intel on Germany (it logs the same numbers for every target);
    # the save's ledger says 90%. The ledger is what the game's ledger screen shows.
    world, out = game(tmp_path, ledger=(90, 90, 90, 90), logged=(2, 2, 2, 2))
    world.refresh()
    page = read(out, "countries/GER.md")
    assert "divisions: 2 |" in page, page
    assert "army 90%" in page and "army 2%" not in page


def test_f1_a_ledger_too_low_hides_what_the_log_line_would_show(tmp_path):
    world, out = game(tmp_path, ledger=(2, 2, 2, 2), logged=(90, 90, 90, 90))
    world.refresh()
    page = read(out, "countries/GER.md")
    assert "divisions: 2 |" not in page and "23/" not in page


# --- F3: focus gating -----------------------------------------------------------------------------


def test_f3_intel_036_hides_the_current_and_completed_focus(tmp_path):
    # 36% civilian: under the 50% the taken focuses need and the 70% the current one needs
    # (CIVILIAN_INTEL_NEEDED_TO_SHOW_FOCUS_TREE / _CURRENT_FOCUS).
    world, out = game(tmp_path, ledger=(36, 36, 36, 36), logged=(36, 36, 36, 36))
    world.refresh()
    for path in ("countries/GER.md", "world/countries.md", "INDEX.md"):
        assert "GER_secret_focus" not in read(out, path), path


def test_f3_at_70_percent_the_current_focus_shows(tmp_path):
    world, out = game(tmp_path, ledger=(72, 36, 36, 36), logged=(72, 36, 36, 36))
    world.refresh()
    assert "working on: GER_secret_focus" in read(out, "countries/GER.md")


# --- the leak scan ----------------------------------------------------------------------------------


def _perturb(world_file):
    """Every true value about Germany moves (in memory): one more division off the map, +3
    factories, +11 rifles, one more task force; the public world's division count +1."""
    obs = world_file._observer
    world = obs.world
    ger = world.countries["GER"]
    ger.divisions.append(replace(ger.divisions[0], id="probe", province=-1))
    original = world.factories
    world.factories = lambda tag: (original(tag) if tag == "SWE"
                                   else {k: v + 3 for k, v in original(tag).items()})
    full = world.full.countries["GER"]
    full.stockpile = {k: v + 11 for k, v in full.stockpile.items()}
    full.fleets = full.fleets + [dict(full.fleets[0])]
    public = world_file._public
    if public is not None and "GER" in public.countries:
        public.countries["GER"].divisions += 1
    for memo in ("_pic_memo", "_enc_key"):
        setattr(obs, memo, None)
    # The tree keeps save-only sections between log passes: the perturbed world is a new save.
    getattr(world_file, "_section_cache", {}).clear()


def _texts(out):
    skip = {"INDEX.md", "changes.md"}
    return {str(p.relative_to(out)).replace("\\", "/"): SPAN.sub(" ", p.read_text(encoding="utf-8"))
            for p in out.rglob("*.md") if str(p.relative_to(out)).replace("\\", "/") not in skip}


@pytest.mark.parametrize("levels", [(2, 2, 2, 2), (8, 20, 8, 20), (36, 40, 20, 40)])
def test_the_leak_scan_finds_no_foreign_number_outside_fog(tmp_path, levels):
    """Render, move every true value about Germany, render again: outside fog.show's sentinels
    nothing may move. 1d1f4ff fails this: its factory, stockpile and ship ranges start at 5%
    and are not fog.show's."""
    world, out = game(tmp_path, ledger=levels, logged=levels)
    with tagging():
        world.refresh()
        before = _texts(out)
        _perturb(world)
        world.build(world.read())
        after = _texts(out)
    moved = {path: (before.get(path), after.get(path)) for path in set(before) | set(after)
             if before.get(path) != after.get(path)}
    detail = []
    for path, (a, b) in moved.items():
        a_lines, b_lines = (a or "").splitlines(), (b or "").splitlines()
        detail += [f"{path}: {x!r} -> {y!r}" for x, y in zip(a_lines, b_lines, strict=False) if x != y][:3]
    assert not moved, "\n".join(detail)


def test_every_foreign_view_passes_the_leak_scan(tmp_path):
    world, out = game(tmp_path, ledger=(8, 20, 8, 20), logged=(8, 20, 8, 20))
    views = ("country", "navy", "air", "economy", "politics", "research", "diplomacy", "faction")
    with tagging():
        world.refresh()
        src = world._last[0]
        before = {v: SPAN.sub(" ", repr(src.foreign_view(v, "GER"))) for v in views}
        _perturb(world)
        src = world.read()
        after = {v: SPAN.sub(" ", repr(src.foreign_view(v, "GER"))) for v in views}
    assert before == after, {v: (before[v], after[v]) for v in views if before[v] != after[v]}


def test_the_scan_itself_sees_a_number_that_skips_the_sentinels(tmp_path):
    """Without fog.tagging the same perturbation moves the ranges: the scan is not blind."""
    world, out = game(tmp_path, ledger=(36, 40, 20, 40), logged=(36, 40, 20, 40))
    world.refresh()
    before = _texts(out)
    _perturb(world)
    world.build(world.read())
    assert before != _texts(out)
