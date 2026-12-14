"""The benchmark: fixed start saves, played by the model and by the game's AI alone, scored on
the outcome (step 1 of the plan to beat a casual player).

Every campaign so far either collapsed or was cut short, and nothing said whether the model did
better or worse than the game's AI left alone. This answers that, one scenario at a time:

1. the scenario's save is copied into the save folder as ``BENCH_<key>.hoi4`` with a fresh
   timestamp, so it is the top of the game's Load list;
2. the game is (re)started and that save loaded (``GameRestarter.load``: the same menu walk the
   memory guard uses);
3. a campaign runs for the scenario's months, under the arm's profile: ``model`` is the base
   profile as it is, ``ai`` the same with ``planner_enabled = false`` (the game's AI runs the
   country through ``human_ai``, the harness never wakes a model);
4. the run's newest recovery save is scored against the start save on what decides a war:
   states owned and controlled, divisions, factories, manpower, capitulation.

Results go to ``<runs>/results.jsonl``; :func:`report` puts the arms side by side per scenario.
One run per arm is an anecdote: the game varies between runs, so ``--repeats`` exists, and the
report shows the spread.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

ARMS = ("ai", "model")


@dataclass
class Scenario:
    key: str
    save: str           # file name in the save folder, or a path
    country: str
    months: int
    note: str = ""


def load_scenarios(path: Path) -> list[Scenario]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return [Scenario(**row) for row in data["scenarios"]]


def add_months(date: str, months: int) -> str:
    y, m, d = (int(x) for x in date.split("-"))
    m += months
    y += (m - 1) // 12
    m = (m - 1) % 12 + 1
    return f"{y:04d}-{m:02d}-{min(d, 28):02d}"


def save_path(scn: Scenario, save_dir: Path) -> Path:
    p = Path(scn.save)
    return p if p.is_absolute() else Path(save_dir) / p


def score(path: Path, tag: str) -> dict:
    """What decides a war, from one save, as the player's own screens show it."""
    from .world import read_world

    tag = tag.upper()
    world = read_world(Path(path), tag)
    owned = [sid for sid, st in world.states.items() if st.owner == tag]
    controlled = [sid for sid, st in world.states.items()
                  if (st.controller or st.owner) == tag]
    own = world.countries.get(tag)
    full = getattr(own, "full", None) if own is not None else None
    factories = world.factories(tag)
    return {
        "date": world.date,
        "owned_states": len(owned),
        "controlled_states": len(controlled),
        "divisions": len(own.divisions) if own is not None else 0,
        "civ": factories.get("civ", 0), "mil": factories.get("mil", 0),
        "capitulated": bool(getattr(own, "capitulated", False)),
        "enemies": len(world.enemies),
        # states the enemies at war hold: 0 with enemies before means every war was won
        "enemy_states": sum(1 for st in world.states.values()
                            if (st.controller or st.owner) in set(world.enemies)),
        "manpower": ((getattr(full, "economy", None) or {}).get("manpower") or {}).get("available")
        if full is not None else None,
    }


def prepare(scn: Scenario, save_dir: Path, clock: Callable[[], float] = time.time) -> Path:
    """Copy the scenario's save to ``BENCH_<key>.hoi4`` with a fresh mtime: the newest file, so
    the top of the Load list."""
    source = save_path(scn, save_dir)
    target = Path(save_dir) / f"BENCH_{scn.key}.hoi4"
    shutil.copyfile(source, target)
    now = clock()
    os.utime(target, (now, now))
    return target


def profile_for(base: dict, scn: Scenario, arm: str, start_date: str) -> dict:
    out = dict(base)
    out.update({"campaign": True, "country": scn.country.upper(), "start_date": start_date,
                "campaign_until": add_months(start_date, scn.months),
                "campaign_save_months": 1})
    if arm == "ai":
        # the game's AI alone: no model, and no controller or support orders under it either
        out["planner_enabled"] = False
        out["micro_controller"] = "off"
        out["micro_support"] = False
        out["campaign_briefing"] = False
        out["campaign_rebrief"] = []
    return out


NAME_DATE = re.compile(r"_(\d{4})_(\d{2})_(\d{2})_\d{2}\.hoi4$")


def name_date(path: Path) -> str | None:
    """The in-game date a save's own name carries (``CHI_1938_07_25_14.hoi4`` -> 1938-07-25)."""
    m = NAME_DATE.search(Path(path).name)
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else None


def first_run_save(run_dir: Path, save_dir: Path) -> Path | None:
    try:
        saves = json.loads((Path(run_dir) / "harness_saves.json").read_text(encoding="utf-8"))["saves"]
    except (OSError, ValueError, KeyError):
        return None
    for row in saves:
        p = Path(save_dir) / row["name"]
        if p.exists():
            return p
    return None


def newest_run_save(run_dir: Path, save_dir: Path) -> Path | None:
    try:
        saves = json.loads((Path(run_dir) / "harness_saves.json").read_text(encoding="utf-8"))["saves"]
    except (OSError, ValueError, KeyError):
        return None
    for row in reversed(saves):
        p = Path(save_dir) / row["name"]
        if p.exists():
            return p
    return None


def play_command(profile: Path, run_dir: Path, game_dir: Path | None) -> list[str]:
    cmd = [sys.executable, "-m", "hoi4_harness.cli", "play", "--campaign", "--profile", str(profile),
           "--live", "--run-dir", str(run_dir)]
    if game_dir:
        cmd += ["--game-dir", str(game_dir)]
    return cmd


def run_one(scn: Scenario, arm: str, rep: int, *, base: dict, save_dir: Path, game_dir: Path | None,
            runs_root: Path, load_game: Callable[[Path], object],
            run: Callable[[list[str]], int] | None = None,
            scorer: Callable[[Path, str], dict] = score, log: Callable[[str], None] = print) -> dict:
    """One scenario, one arm, one repeat. Returns the result row (also appended to results)."""
    run = run or (lambda cmd: subprocess.call(cmd))
    source = save_path(scn, save_dir)
    try:
        start = scorer(source, scn.country)
    except ValueError as exc:
        # A binary start save (live 11-30: CHI_1938_07_25_14.hoi4) cannot be read. The run's
        # first recovery save, taken on its opening day in text, is scored as the start instead.
        if name_date(source) is None:
            raise
        log(f"bench {scn.key}: {exc}; the start is scored from the run's first save")
        start = {"date": name_date(source), "from_first_save": True}
    run_dir = Path(runs_root) / f"{scn.key}-{arm}-{rep}"
    run_dir.mkdir(parents=True, exist_ok=True)
    profile = run_dir / "profile.json"
    profile.write_text(json.dumps(profile_for(base, scn, arm, start["date"]), indent=2), encoding="utf-8")
    prepared = prepare(scn, save_dir)
    log(f"bench {scn.key} {arm} #{rep}: loading {prepared.name} ({start['date']}, "
        f"{scn.months} months)")
    load_game(prepared)
    code = run(play_command(profile, run_dir, game_dir))
    end_save = newest_run_save(run_dir, save_dir)
    end = scorer(end_save, scn.country) if end_save is not None else None
    if start.get("from_first_save"):
        first = first_run_save(run_dir, save_dir)
        start = scorer(first, scn.country) if first is not None else None
    row = {"key": scn.key, "arm": arm, "rep": rep, "country": scn.country, "returncode": code,
           "start": start, "end": end, "end_save": end_save.name if end_save else None,
           "at": time.strftime("%Y-%m-%d %H:%M")}
    with open(Path(runs_root) / "results.jsonl", "a", encoding="utf-8") as handle:
        handle.write(json.dumps(row) + "\n")
    log(f"bench {scn.key} {arm} #{rep}: done (exit {code}); end "
        + (json.dumps({k: end[k] for k in ('date', 'controlled_states', 'divisions', 'capitulated')})
           if end else "UNSCORED: no save from the run"))
    return row


METRICS = ("controlled_states", "owned_states", "divisions", "mil", "civ")


def report(rows: list[dict]) -> str:
    """Per scenario and arm: the change in each metric from the start, the mean over repeats
    with the range, and capitulations."""
    out = []
    by: dict[tuple[str, str], list[dict]] = {}
    for r in rows:
        if r.get("end") and r.get("start"):
            by.setdefault((r["key"], r["arm"]), []).append(r)
    for key in sorted({k for k, _ in by}):
        out.append(f"## {key}")
        out.append("| arm | runs | " + " | ".join(f"d {m}" for m in METRICS) + " | capitulated | wars won |")
        out.append("|---|---|" + "---|" * len(METRICS) + "---|---|")
        for arm in ARMS:
            got = by.get((key, arm), [])
            if not got:
                continue
            cells = []
            for m in METRICS:
                deltas = [r["end"][m] - r["start"][m] for r in got]
                mean = sum(deltas) / len(deltas)
                spread = f" [{min(deltas):+d}..{max(deltas):+d}]" if len(deltas) > 1 else ""
                cells.append(f"{mean:+.1f}{spread}")
            cap = sum(1 for r in got if r["end"]["capitulated"])
            won = sum(1 for r in got if won_wars(r))
            out.append(f"| {arm} | {len(got)} | " + " | ".join(cells)
                       + f" | {cap}/{len(got)} | {won}/{len(got)} |")
        out.append("")
    return "\n".join(out) if out else "No scored runs yet."


def won_wars(row: dict) -> bool:
    """At war at the start, at peace and standing at the end: every enemy beaten (or a white peace,
    which a civil war or a capitulation-only war does not have)."""
    start, end = row.get("start") or {}, row.get("end") or {}
    return bool(start.get("enemies")) and not end.get("enemies") and not end.get("capitulated")


def read_results(runs_root: Path) -> list[dict]:
    path = Path(runs_root) / "results.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def as_dict(scn: Scenario) -> dict:
    return asdict(scn)
