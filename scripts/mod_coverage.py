"""Run the mod atlas (#590) over the installed Workshop mods and write docs/mod-coverage.md (#591).

For each Workshop mod with scripted GUIs or decisions: its installed parents (the descriptor's
``dependencies`` matched by name) are layered first, the atlas lists what this mod defines, and
the static checks generate and check every press and the probe of its two busiest countries.

Read only: the Workshop folder and the install are never written. Results go to ``--json-dir``
(runs/mod-coverage, not committed) and ``--doc``.

    python scripts/mod_coverage.py                         # every mod present
    python scripts/mod_coverage.py --only 2076426030 2913150560
    python scripts/mod_coverage.py --doc-only              # the doc from the JSON already written
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import traceback
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from hoi4_harness.identifiers import IdentifierIndex, Mod, Playset  # noqa: E402
from hoi4_harness.modcontext.atlas import Atlas, static_checks  # noqa: E402
from hoi4_harness.modcontext.catalog import SurfaceCatalog  # noqa: E402

STEAM = Path("C:/Program Files (x86)/Steam/steamapps")
WORKSHOP = STEAM / "workshop/content/394360"
INSTALL = STEAM / "common/Hearts of Iron IV"
#: The rig's playset (docs/overnight.md): run first, and named in the doc.
RIG = ("2076426030", "2913150560")


def descriptor(folder: Path) -> dict:
    path = folder / "descriptor.mod"
    if not path.is_file():
        # some Workshop mods ship only their own <name>.mod (Thousand Week Reich: twr.mod, #656)
        own = sorted(folder.glob("*.mod"))
        path = own[0] if own else path
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return {}
    name = re.search(r'(?m)^\s*name\s*=\s*"([^"]*)"', text)
    deps = re.search(r"(?ms)^\s*dependencies\s*=\s*\{(.*?)\}", text)
    return {"name": name.group(1) if name else "",
            "dependencies": re.findall(r'"([^"]+)"', deps.group(1)) if deps else []}


def candidates(workshop: Path) -> dict[str, dict]:
    out = {}
    for folder in sorted(workshop.iterdir()):
        if not folder.is_dir():
            continue
        info = descriptor(folder)
        if not info:
            continue
        info["path"] = folder
        info["guis"] = (folder / "common/scripted_guis").is_dir()
        info["decisions"] = (folder / "common/decisions").is_dir()
        out[folder.name] = info
    return out


def parents(mod_id: str, mods: dict[str, dict], seen=None) -> tuple[list[str], list[str]]:
    """(installed parents in load order, dependency names not installed)."""
    seen = seen if seen is not None else set()
    by_name = {}
    for mid, info in mods.items():
        by_name.setdefault(info["name"], mid)
    order: list[str] = []
    missing: list[str] = []
    for dep in mods[mod_id]["dependencies"]:
        mid = by_name.get(dep)
        if mid is None:
            missing.append(dep)
            continue
        if mid in seen or mid == mod_id:
            continue
        seen.add(mid)
        sub, gone = parents(mid, mods, seen)
        order += [m for m in sub if m not in order]
        if mid not in order:
            order.append(mid)
        missing += gone
    return order, missing


def run_one(mod_id: str, mods: dict[str, dict], game: Path, probes: int) -> dict:
    info = mods[mod_id]
    chain, missing = parents(mod_id, mods)
    # A dependency list also names alternatives (a submod for KR, KX or R56): of the installed
    # parents that depend on nothing (the base mods), only the first is layered.
    roots = [c for c in chain if not mods[c]["dependencies"]]
    chain = [c for c in chain if c not in roots[1:]]
    started = time.perf_counter()
    paths = [mods[m]["path"] for m in chain] + [info["path"]]
    result: dict = {"id": mod_id, "name": info["name"], "parents": [mods[m]["name"] for m in chain],
                    "missing_dependencies": missing}
    try:
        playset = Playset.from_paths(game, paths)
        index = IdentifierIndex.build(playset)
        own = Mod.load(info["path"]).name
        cat = SurfaceCatalog(index.mod_context())
        atlas = Atlas(cat, sources={own})
        windows = atlas.windows()
        result["built_s"] = round(time.perf_counter() - started, 1)
        result["coverage"] = atlas.coverage()
        busy = Counter(w.owners[0] for w in windows if w.owners and w.entries)
        tags = [t for t, _n in busy.most_common(probes)]
        checks = static_checks(atlas, tags)
        result["checks"] = checks.to_dict()
        result["probe_tags"] = tags
        result["pages_sample"] = [atlas.page(w) for w in windows if w.kind == "scripted_gui"
                                  and any(e.verdict == "pressable" for e in w.entries)][:1]
    except Exception as exc:  # noqa: BLE001 - one mod's failure is a result, not the end
        result["error"] = f"{type(exc).__name__}: {exc}"
        result["traceback"] = traceback.format_exc()[-3000:]
    result["seconds"] = round(time.perf_counter() - started, 1)
    return result


# --- the doc -------------------------------------------------------------------------------------


def _cell(cov: dict, kind: str) -> str:
    row = cov.get("items", {}).get(kind)
    if not row or not row["total"]:
        return "-"
    if kind == "window_var":
        return f"{row['total']} / {row['readable']} / - / {row['refused']}"
    return f"{row['total']} / {row['readable']} / {row['pressable'] + row['steered']} / {row['refused']}"


def render_doc(results: list[dict]) -> str:
    lines = [
        "# Mod coverage: the atlas on the installed Workshop mods (#591)",
        "",
        "Generated by `python scripts/mod_coverage.py` (read only: the Workshop folder and the",
        "install are never written) from the mod atlas (`modcontext/atlas.py`, docs/mod-atlas.md).",
        "Each mod is layered on its installed parents and only what the mod itself defines is",
        "counted. Cells are `catalogued / readable / pressable / refused`: readable means the surface",
        "probe can log its state or value; pressable is a direct press or, for continuous focuses",
        "and scripted diplomacy, the AI-steering patch. Numbers have no press column.",
        "",
        "Static checks: every pressable item's press script is generated (`surface_ops.press_script`)",
        "and checked for balanced braces and with `scope_check` following the playset's scripted",
        "triggers and effects; `harness` findings are scope errors the generated script adds, `mod`",
        "findings are the mod's own (a scripted trigger wrong in every scope, or a clause copied",
        "verbatim that is wrong where the mod itself uses it). Probes: the two countries with the",
        "most screens.",
        "",
        "| Mod | Screens (GUI / categories) | GUI buttons | Counters | Decisions | Missions | "
        "Presses checked | Harness findings | Mod's own | Probes | Time |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    totals: Counter = Counter()
    reasons: dict[str, Counter] = {}
    errors = []
    for r in results:
        name = r["name"].replace("|", "\\|") + (" (rig)" if r["id"] in RIG else "")
        if "error" in r:
            errors.append(r)
            lines.append(f"| {name} `{r['id']}` | error: {r['error'][:80]} | | | | | | | | | "
                         f"{r['seconds']} s |")
            continue
        cov = r["coverage"]
        wins = cov["windows"]
        checks = r["checks"]
        probes = "; ".join(
            f"{t} " + ("error" if p.get("error") else
                       f"{len(p.get('harness', []))}h/{len(p.get('mod_own', []))}m"
                       + (" unbalanced" if p.get("unbalanced") else ""))
            for t, p in checks.get("probes", {}).items()) or "-"
        lines.append(
            f"| {name} `{r['id']}` | {wins.get('scripted_gui', {}).get('total', 0)} / "
            f"{wins.get('decision_category', {}).get('total', 0)} | {_cell(cov, 'gui_button')} | "
            f"{_cell(cov, 'window_var')} | {_cell(cov, 'decision')} | {_cell(cov, 'mission')} | "
            f"{checks['pressed']} | {len(checks['harness'])} | {len(checks['mod_own'])} | {probes} | "
            f"{r['seconds']} s |")
        for kind, row in cov["items"].items():
            for k, v in row.items():
                totals[(kind, k)] += v
        for kind, pairs in cov["reasons"].items():
            bucket = reasons.setdefault(kind, Counter())
            for label, n in pairs:
                bucket[label] += n
    lines += ["", "## Totals", "",
              "| Kind | Catalogued | Readable | Pressable | Steered | Read only | Refused |",
              "|---|---|---|---|---|---|---|"]
    for kind in sorted({k for k, _ in totals}):
        lines.append(f"| {kind} | {totals[(kind, 'total')]} | {totals[(kind, 'readable')]} | "
                     f"{totals[(kind, 'pressable')]} | {totals[(kind, 'steered')]} | "
                     f"{totals[(kind, 'read_only')]} | {totals[(kind, 'refused')]} |")
    lines += ["", "## What cannot be done, and why", ""]
    for kind in sorted(reasons):
        lines.append(f"- **{kind}**: " + "; ".join(f"{label} {n}"
                                                   for label, n in reasons[kind].most_common(8)))
    harness = [(r["name"], k, t) for r in results if "checks" in r for k, t in r["checks"]["harness"]]
    harness += [(r["name"], f"probe {tag}", t) for r in results if "checks" in r
                for tag, p in r["checks"].get("probes", {}).items() for t in p.get("harness", [])]
    lines += ["", "## Harness findings left", ""]
    lines += [f"- {m}: {k}: {t}" for m, k, t in harness[:60]] or ["None."]
    refused = [(r["name"], k, t) for r in results if "checks" in r for k, t in r["checks"]["failed"]]
    if refused:
        lines += ["", "## Presses the route refused while generating", ""]
        lines += [f"- {m}: {k}: {t[:200]}" for m, k, t in refused[:40]]
    if errors:
        lines += ["", "## Mods that did not build", ""]
        lines += [f"- {r['name']} `{r['id']}`: {r['error']}" for r in errors]
    samples = [(r["name"], r["pages_sample"][0]) for r in results if r.get("pages_sample")]
    if samples:
        lines += ["", "## A page per mod (the first custom window with a button the LLM can press)", ""]
        for name, page in samples[:12]:
            lines += [f"### {name}", "", page.replace("\n## ", "\n#### ").replace("## ", "#### ", 1), ""]
    return "\n".join(lines).rstrip() + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workshop", type=Path, default=WORKSHOP)
    ap.add_argument("--game-dir", type=Path, default=INSTALL)
    ap.add_argument("--only", nargs="*", default=None, help="these Workshop ids only")
    ap.add_argument("--json-dir", type=Path, default=ROOT / "runs" / "mod-coverage")
    ap.add_argument("--doc", type=Path, default=ROOT / "docs" / "mod-coverage.md")
    ap.add_argument("--probes", type=int, default=2, help="countries whose probe is checked per mod")
    ap.add_argument("--doc-only", action="store_true", help="rewrite the doc from the JSON files")
    ap.add_argument("--resume", action="store_true", help="skip mods whose JSON is already written")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # mod names are not all ASCII
    args.json_dir.mkdir(parents=True, exist_ok=True)
    if not args.doc_only:
        mods = candidates(args.workshop)
        wanted = [m for m in mods if (mods[m]["guis"] or mods[m]["decisions"])]
        if args.only:
            wanted = [m for m in args.only if m in mods]
        wanted.sort(key=lambda m: (m not in RIG, m))
        if args.resume:
            wanted = [m for m in wanted if not (args.json_dir / f"{m}.json").is_file()]
        for mod_id in wanted:
            print(f"{mod_id} {mods[mod_id]['name']} ...", flush=True)
            result = run_one(mod_id, mods, args.game_dir, args.probes)
            (args.json_dir / f"{mod_id}.json").write_text(json.dumps(result, indent=1, ensure_ascii=False),
                                                          encoding="utf-8")
            print(f"  {result.get('error') or 'ok'} in {result['seconds']} s", flush=True)
    results = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(args.json_dir.glob("*.json"))]
    results.sort(key=lambda r: (r["id"] not in RIG, r["name"].lower()))
    args.doc.write_text(render_doc(results), encoding="utf-8")
    print(f"wrote {args.doc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
