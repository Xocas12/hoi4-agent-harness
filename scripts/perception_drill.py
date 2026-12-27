"""Perception drill: fire each hookable event in a test game through the mod route and check that
the LLM country was told, with the facts a human sees (docs/perception-coverage.md).

For the rig only, on a scratch game the owner has freed: never on a game a person is playing.
Nothing here sends a key, a click or a console line. Each drill posts its effect through the
inbox (``inbox.Inbox``: a mod file the game reloads by itself, docs/inbox.md), waits for the
game's acknowledgement in game.log, then looks for its expected facts where the model reads them:

* ``log``: the mod line in game.log (the event was sensed at all);
* ``timeline``: the responder's ``<run_dir>/timeline.jsonl`` marks (alert idents, wake reasons);
* ``tree``: the world tree folder the prompt's INDEX comes from (``<run_dir>/.../INDEX.md`` and pages).

A row passes when every check it names finds its pattern after the drill was posted. The result
is one line per row and a JSON file (``--out``), so the coverage table's live column can be
filled from it.

Usage (on the rig, with the harness running for --tag in a scratch game):
  python scripts/perception_drill.py --mod-dir <mod> --log <game.log> --run-dir <run> \
      --tag GER --enemy POL --state 10 --enemy-state 85 [--rows B1,D20] [--dry-run]

``--dry-run`` prints every drill's effect and checks and touches nothing.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Drill:
    row: str                       # the row of docs/perception-coverage.md
    what: str
    effects: tuple[str, ...]       # console-style lines the inbox converts (eval_effect TAG = {...})
    checks: tuple[tuple[str, str], ...]   # (where, regex) with {tag} {enemy} {state} {enemy_state}
    wait_s: float = 120.0
    notes: str = field(default="")


#: A number as the game prints a variable (never an unexpanded ``[?llmb_x]``).
NUM = r"-?[0-9][0-9.,]*"


DRILLS: tuple[Drill, ...] = (
    Drill("B1", "war declared on us",
          ("eval_effect {enemy} = {{ declare_war_on = {{ target = {tag} type = annex_everything }} }}",),
          (("log", r"LLMB\|v5\|evt\|.*kind=1\b"), ("timeline", r"evt\|1\|{enemy}\|{tag}"))),
    Drill("B4", "a state of ours taken",
          ("eval_effect {state} = {{ set_state_controller_to = {enemy} }}",),
          (("log", r"LLMB\|v5\|ctl\|.*state={state}\b"), ("timeline", r"ctl\|{state}\b|lost"))),
    Drill("D20", "our state bombed (#829)",
          ("eval_effect {state} = {{ damage_building = {{ type = industrial_complex damage = 2 }} }}",),
          (("log", r"LLMB\|v5\|bomb\|tag={tag}\|state={state}\|.*civ_d=[1-9]"),
           ("timeline", r"bomb\|{state}\|")),
          notes="damage_building does not set days_since_last_strategic_bombing: if the bomb line "
                "stays silent, bomb the state with real bombers and drill again"),
    Drill("E3", "a foreign state's damage in a look (#829)",
          ("eval_effect {enemy_state} = {{ damage_building = {{ type = arms_factory damage = 1 }} }}",),
          (("log", r"LLMB\|v5\|sights\|.*state={enemy_state}\|.*mil_d=[1-9]"),),
          notes="needs a look at the state afterwards: ask the LLM country 'look at state {enemy_state}'"),
    Drill("B7", "a nuke dropped on our state",
          ("eval_effect {enemy} = {{ launch_nuke = {{ state = {state} }} }}",),
          (("log", r"LLMB\|v5\|evt\|.*kind=36"), ("timeline", r"evt\|36\|")),
          notes="the target state in the alert is the nukes agent's (#818)"),
    Drill("B9", "a faction join",
          ("eval_effect {enemy} = {{ add_to_faction = {enemy2} }}",),
          (("log", r"LLMB\|v5\|(evt|diplo)\|"),)),
    Drill("B10", "a guarantee",
          ("eval_effect {enemy} = {{ give_guarantee = {tag} }}",),
          (("log", r"LLMB\|v5\|diplo\|k=guarantee"),)),
    Drill("A22", "a war goal justified against us",
          ("eval_effect {enemy} = {{ create_wargoal = {{ type = annex_everything target = {tag} }} }}",),
          (("log", r"LLMB\|v5\|"),),
          notes="create_wargoal skips the justification pulse; the evt 22 line needs a real "
                "justification, so this row may only show the war goal in the claims view"),
    # Round 2 (#935, #939, and the live clauses of #838, #847, #851, #824). A drill with no effect
    # only reads: it checks that the mod's line expands in a live game (a "[?" token would mean a
    # variable or loc command the game did not know) and that the model's text carries it.
    Drill("A60", "the country watch line expands (energy, coal, danger, trains, coup) (#935)", (),
          (("log", r"LLMB\|v5\|cw\|tag={tag}\|energy=" + NUM + r"\|coal=" + NUM + r"\|coalp=" + NUM
             + r"\|cthr=" + NUM + r"\|mthr=" + NUM + r"\|ndiv=" + NUM + r"\|nships=" + NUM + r"\|trains="
             + NUM + r"\|coup=[01]"),
            ("log", r"LLMB\|v5\|cwend\|tag={tag}")),
          notes="compare by eye: energy with the energy tooltip, trains with the logistics screen; "
                "the brief's Factories line (energy N% of demand) is rewritten only at a save, so "
                "it is read from the tree after the run, not inside this drill's window"),
    Drill("G48", "the weekly production totals line expands (#935)", (),
          (("log", r"LLMB\|v5\|cwstat\|tag={tag}\|air_transport=" + NUM + r"\|.*\|infantry=[1-9]"),),
          wait_s=600.0, notes="weekly: up to 7 game days"),
    Drill("F21", "mines laid on an enemy coast reach the brief (#935)", (),
          (("log", r"LLMB\|v5\|cwmine\|tag={tag}\|(on|by)=[A-Z0-9]{{3}}\|n=[1-9]"),),
          notes="needs a war at sea with mines laid; a quiet front logs no cwmine line"),
    Drill("F5", "the army cards expand, the name included (#838)", (),
          (("log", r"LLMB\|v5\|al\|tag={tag}\|kind=[12]\|name=[^\[|]+\|skill=" + NUM + r"\|"),
           ("log", r"LLMB\|v5\|alend\|tag={tag}\|n=" + NUM)),
          notes="[THIS.GetName] in army-leader scope: an unexpanded name drops the line; "
                "kind is 1 (army) or 2 (army group)"),
    Drill("G9", "the modifier totals expand (#847)", (),
          (("log", r"LLMB\|v5\|cmod\|tag={tag}\|cat=politics\|political_power_gain=" + NUM),
           ("log", r"LLMB\|v5\|scrend\|tag={tag}\|n=" + NUM)),
          notes="owner: compare political_power_gain with the political power tooltip"),
    Drill("G37", "attaches read both ways (#847)", (),
          (("log", r"LLMB\|v5\|(att|scrend)\|tag={tag}\|"),),
          notes="an att line only when an attache exists; the scrend line proves the run"),
    Drill("G3", "the pick states expand (#851)", (),
          (("log", r"LLMB\|v5\|pick\|tag={tag}\|k=l\|id=[a-z_0-9]+\|s=[0-3]"),
           ("log", r"LLMB\|v5\|pickend\|tag={tag}\|n=" + NUM + r"\|pp=" + NUM)),
          notes="owner: compare the law states with the politics screen"),
    Drill("A8", "research slots and the technologies running expand (#946)", (),
          (("log", r"LLMB\|v5\|state\|.*\|tag={tag}\|.*\|rslots=[1-9]"),
           ("log", r"LLMB\|v5\|research\|tag={tag}\|id=[A-Za-z0-9_]+"))),
    Drill("D4", "a state modifier added to our state reaches the brief after the next save (#824)",
          ("eval_effect {tag} = {{ {state} = {{ add_dynamic_modifier = {{ modifier = kurdish_agitation "
           "days = 90 }} }} }}",),
          (("tree", r"State modifiers since the previous save[^\n]*\({state}\) gained"),),
          wait_s=1800.0, notes="the brief line comes with the next autosave (monthly on the rig)"),
)


def _fill(text: str, values: dict[str, str]) -> str:
    return text.format(**values)


def plan(rows: set[str] | None, values: dict[str, str]) -> list[dict]:
    out = []
    for d in DRILLS:
        if rows and d.row not in rows:
            continue
        out.append({"row": d.row, "what": d.what,
                    "effects": [_fill(e, values) for e in d.effects],
                    "checks": [(w, _fill(p, values)) for w, p in d.checks],
                    "wait_s": d.wait_s, "notes": _fill(d.notes, values) if d.notes else ""})
    return out


def _read_from(path: Path, offset: int) -> str:
    try:
        with path.open("rb") as fh:
            fh.seek(offset)
            return fh.read().decode("utf-8", "replace")
    except OSError:
        return ""


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _strings(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in _strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in _strings(v)]
    return []


def _timeline_text(run_dir: Path, since: float) -> str:
    """The strings of every timeline entry since ``since`` (its ``ts``), decoded: plan and wake
    reasons (the alert texts the model was given) and alert idents. A play-ai session writes one
    timeline per country, ``<run_dir>/<session>/<tag>/timeline.jsonl``, so all are read (#1021)."""
    parts: list[str] = []
    for p in sorted(run_dir.rglob("timeline.jsonl")):
        try:
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if not isinstance(entry, dict):
                continue
            ts = entry.get("ts")
            if isinstance(ts, (int, float)) and ts < since:
                continue
            parts.extend(_strings(entry))
    return "\n".join(parts)


def _tree_text(run_dir: Path, since: float) -> str:
    """What the model was shown: the world tree's .md files written since ``since``, and the alert
    texts that reached it as plan and wake reasons (the timelines, #1021)."""
    parts = []
    for p in run_dir.rglob("*.md"):
        try:
            if p.stat().st_mtime >= since:
                parts.append(p.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
    parts.append(_timeline_text(run_dir, since))
    return "\n".join(parts)


def run(drills: list[dict], mod_dir: Path, log: Path, run_dir: Path) -> list[dict]:
    from hoi4_harness.inbox import Inbox

    inbox = Inbox(mod_dir=mod_dir, log_path=log)
    results = []
    for d in drills:
        started = time.time()
        offsets = {"log": _size(log)}
        if d["effects"]:
            batches = inbox.post(d["effects"])
            acked = inbox.wait([b.id for b in batches], timeout=d["wait_s"])
        else:
            acked = True                      # a reading drill: nothing to post
        found: dict[str, bool] = {}
        deadline = time.time() + d["wait_s"]
        while time.time() < deadline:
            texts = {"log": _read_from(log, offsets["log"]),
                     "timeline": _timeline_text(run_dir, started),
                     "tree": _tree_text(run_dir, started)}
            found = {f"{w}:{p}": bool(re.search(p, texts[w])) for w, p in d["checks"]}
            if all(found.values()):
                break
            time.sleep(2.0)
        results.append({"row": d["row"], "what": d["what"], "acked": acked,
                        "pass": acked and all(found.values()), "checks": found,
                        "notes": d["notes"]})
    return results


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--mod-dir", type=Path)
    ap.add_argument("--log", type=Path)
    ap.add_argument("--run-dir", type=Path)
    ap.add_argument("--tag", required=True)
    ap.add_argument("--enemy", required=True)
    ap.add_argument("--enemy2", default="ROM", help="a third country for the faction drill")
    ap.add_argument("--state", required=True, help="a state the drilled country controls")
    ap.add_argument("--enemy-state", required=True, help="a state the enemy controls")
    ap.add_argument("--rows", default="", help="comma list of rows (default: all)")
    ap.add_argument("--out", type=Path, default=Path("perception-drill.json"))
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    values = {"tag": args.tag.upper(), "enemy": args.enemy.upper(), "enemy2": args.enemy2.upper(),
              "state": str(args.state), "enemy_state": str(args.enemy_state)}
    rows = {r.strip().upper() for r in args.rows.split(",") if r.strip()} or None
    drills = plan(rows, values)
    if args.dry_run:
        for d in drills:
            print(f"{d['row']}: {d['what']}")
            for e in d["effects"]:
                print(f"  post: {e}")
            for w, p in d["checks"]:
                print(f"  check {w}: {p}")
            if d["notes"]:
                print(f"  note: {d['notes']}")
        return 0
    if not (args.mod_dir and args.log and args.run_dir):
        ap.error("--mod-dir, --log and --run-dir are needed unless --dry-run")
    results = run(drills, args.mod_dir, args.log, args.run_dir)
    for r in results:
        print(f"{r['row']}: {'PASS' if r['pass'] else 'FAIL'} {r['what']}"
              + ("" if r["acked"] else " (the inbox batch was never acknowledged)"))
    args.out.write_text(json.dumps(results, indent=2), encoding="utf-8")
    return 0 if all(r["pass"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
