"""Check that the map side of the harness reads a total conversion's own map (#656).

For each mod given (a Workshop id or a folder), layered on its installed parents the same way
scripts/mod_coverage.py does, this loads what the world tree, the state lookups and the map
layer read, and counts what would leave the LLM blind or ambiguous:

* the map files the game loads (``map/default.map`` names, ``replace_path`` honoured): from the
  mod or from the base game;
* provinces, and states whose provinces are not on the map;
* states with an English name, and names two states share (``resolve_state`` refuses those);
* tags with an English name (a country the LLM would see only as a tag);
* the mod's own ideologies with an English name and a description.

Read only: the Workshop folder and the install are never written; the map cache goes to the
default cache folder (``HOI4_MAP_CACHE`` to move it).

    python scripts/tc_map_check.py 2438003901 2265420196 --out runs/tc-maps.json
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from mod_coverage import INSTALL, WORKSHOP, candidates, parents  # noqa: E402

from hoi4_harness.identifiers import IdentifierIndex, Playset  # noqa: E402
from hoi4_harness.mapdata import MapLayer, _default_map_names, resolve_file  # noqa: E402


def _named(names: dict[str, str], tag: str) -> bool:
    return any(k == tag or k.startswith(tag + "_") and not k.endswith("_ADJ") for k in names)


def state_name_counts(index) -> tuple[list[str], int]:
    """(names two or more states share, states that a lookup by their own name finds)."""
    named = [s for s in index.states.values() if s.name and s.name != s.key]
    counts = Counter(s.name.lower() for s in named)
    shared = sorted(n for n, c in counts.items() if c > 1)
    resolved = sum(1 for s in named if (r := index.resolve_state(s.name)) is not None and r.id == s.id)
    return shared, resolved


def check(game_dir: Path, mod_dirs: list[Path], name: str = "") -> dict:
    playset = Playset.from_paths(game_dir, mod_dirs)
    started = time.monotonic()
    out: dict = {"name": name or (mod_dirs[-1].name if mod_dirs else "vanilla")}
    names = _default_map_names(playset)
    where = {}
    for kind, file in names.items():
        found = resolve_file(playset, f"map/{file}")
        where[kind] = ("missing" if found is None else "vanilla"
                       if str(found).startswith(str(game_dir)) else "mod")
    out["map_from"] = where
    layer = MapLayer.load(playset)
    index = IdentifierIndex.build(playset)
    out["provinces"] = len(layer.provinces)
    out["states"] = len(index.states)
    off_map = [sid for sid, st in layer.states.items()
               if st.provinces and not all(p in layer.provinces for p in st.provinces)]
    out["states_off_map"] = len(off_map)
    out["states_off_map_sample"] = off_map[:5]
    out["states_named"] = sum(1 for s in index.states.values() if s.name and s.name != s.key)
    shared, resolved = state_name_counts(index)
    out["state_names_shared"] = len(shared)
    out["state_names_shared_sample"] = shared[:5]
    out["states_resolved_by_name"] = resolved
    ctx = index.mod_context()
    tags = list(index.tags)
    from hoi4_harness import world_public as WP

    vanilla_names = WP.country_names(game_dir)
    names = WP.country_names(game_dir, playset)
    out["tags"] = len(tags)
    # named as the world tree names them: the tag's own key or any ideology or cosmetic form
    out["tags_named_base_game_files"] = sum(1 for t in tags if _named(vanilla_names, t))
    out["tags_named"] = sum(1 for t in tags if _named(names, t))
    mech = ctx.mechanics()
    new_ideologies = mech["ideologies"]["new"]
    loc = ctx.names(set(new_ideologies) | {f"{i}_desc" for i in new_ideologies})
    out["ideologies_new"] = len(new_ideologies)
    out["ideologies_named"] = sum(1 for i in new_ideologies if loc.get(i))
    out["ideologies_described"] = sum(1 for i in new_ideologies if loc.get(f"{i}_desc"))
    out["seconds"] = round(time.monotonic() - started, 1)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mods", nargs="+", help="Workshop ids (or mod folders)")
    ap.add_argument("--workshop", type=Path, default=WORKSHOP)
    ap.add_argument("--game-dir", type=Path, default=INSTALL)
    ap.add_argument("--out", type=Path, default=ROOT / "runs" / "tc-maps.json")
    args = ap.parse_args(argv)
    mods = candidates(args.workshop) if args.workshop.is_dir() else {}
    results = []
    for ident in args.mods:
        if ident in mods:
            order, _missing = parents(ident, mods)
            dirs = [mods[m]["path"] for m in order] + [mods[ident]["path"]]
            name = mods[ident]["name"]
        else:
            dirs, name = [Path(ident)], Path(ident).name
        print(f"{ident} {name} ...", flush=True)
        try:
            row = check(args.game_dir, dirs, name)
        except Exception as exc:  # noqa: BLE001 - one mod's failure is a finding, not a stop
            row = {"name": name, "error": f"{type(exc).__name__}: {exc}"}
        row["id"] = ident
        results.append(row)
        print("  " + json.dumps(row, ensure_ascii=False), flush=True)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(results, indent=1, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
