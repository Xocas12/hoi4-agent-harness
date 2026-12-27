"""Run checks: the patterns that lost the 12-15 runs, found in a run folder without a model.

After the 12-15 bench the diagnosis was made by hand from the transcript: the same law refused
three times, Sevilla's front order flipped five times, an economy-check line standing for months,
376k manpower left unspent. Each of those is a pattern a script can find. ``check_run`` finds
them in one run folder and, given the bench's results, compares the run with the game's AI alone
on the same scenario. ``review-run`` (review.py) asks a model for the rest; this part costs
nothing and reads the same way every time, so the loop between bench rounds starts from it.

Each finding is one line with its evidence. The checks:

* **refused again**: one action refused or failed two or more times (the model kept trying a
  lever that does not work, or the harness never told it why);
* **repeated call**: the same call with the same arguments sent three or more times;
* **order flips**: one state's front order changed three or more times, or changed back within
  ``FLIP_DAYS`` (an order needs weeks to show);
* **standing check**: an economy-check line in the brief for ``STANDING_BRIEFS`` briefs in a row
  (the model was told and did not, or could not, act);
* **manpower unspent**: manpower at the end several times the game's AI's on the same scenario
  while the run ended with fewer divisions;
* **micro rule**: a micro-controller rule whose orders left their sector worse more often than
  better (micro/dataset.py ``outcomes``);
* **against the AI**: the run's end against the AI arm's mean on controlled states and divisions.
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from .adapters.clock import days_between
from .review import _cut, _failed

FLIP_DAYS = 21
STANDING_BRIEFS = 4
REPEATS = 3
MANPOWER_RATIO = 2.0
_MANPOWER = re.compile(r"manpower ([\d,]+)")
_CHECKS = re.compile(r"Economy check \([^)]*\): ([^\n]+)")


@dataclass
class Finding:
    kind: str
    text: str
    weight: int = 1          # for the order of the report: what cost the most first

    def line(self) -> str:
        return f"- **{self.kind}**: {self.text}"


def _rows(transcript: Path):
    for line in transcript.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            yield row


def _call_key(call: dict) -> str:
    args = json.dumps(call.get("arguments") or {}, sort_keys=True, ensure_ascii=False)
    return f"{call.get('name')}({args})"


def transcript_findings(transcript: Path) -> list[Finding]:
    date = ""
    refused: dict[str, list[tuple[str, str]]] = defaultdict(list)
    sent: Counter = Counter()
    orders: dict[str, list[tuple[str, str]]] = defaultdict(list)
    checks_run: dict[str, list[str]] = defaultdict(list)       # check -> consecutive brief dates
    checks_best: dict[str, list[str]] = {}
    for row in _rows(transcript):
        kind = row.get("kind")
        if kind == "observe":
            date = str(row.get("date") or date)
            m = _CHECKS.search(str(row.get("brief") or ""))
            now = {c.strip() for c in m.group(1).split(";")} if m else set()
            if m or not row.get("is_delta"):
                for c in list(checks_run):
                    if c not in now:
                        checks_run.pop(c)
                for c in now:
                    checks_run[c].append(date)
                    if len(checks_run[c]) > len(checks_best.get(c, [])):
                        checks_best[c] = list(checks_run[c])
        elif kind == "llm":
            for call in row.get("tool_calls") or []:
                if call.get("name") in ("note", "advance_time"):
                    continue
                sent[_call_key(call)] += 1
                if call.get("name") == "set_front_order":
                    args = call.get("arguments") or {}
                    orders[str(args.get("state"))].append((date, str(args.get("order"))))
        elif kind == "actions":
            for result in row.get("results") or []:
                why = _failed(result)
                if why:
                    refused[str(result.get("name"))].append((date, why))
    out: list[Finding] = []
    for name, got in sorted(refused.items(), key=lambda kv: -len(kv[1])):
        if len(got) >= 2:
            dates = ", ".join(d for d, _ in got[:6])
            out.append(Finding("refused again", f"`{name}` refused or failed {len(got)} times ({dates}); "
                               f"first: {_cut(got[0][1], 220)}", 3 * len(got)))
    for key, n in sent.most_common():
        if n >= REPEATS:
            out.append(Finding("repeated call", f"`{_cut(key, 160)}` sent {n} times", n))
    for state, seq in sorted(orders.items()):
        changes = [(d, o) for i, (d, o) in enumerate(seq) if i == 0 or o != seq[i - 1][1]]
        quick = sum(1 for (d0, _), (d1, _) in zip(changes, changes[1:], strict=False)
                    if d0 and d1 and days_between(d0, d1) < FLIP_DAYS)
        if len(changes) >= 3 or quick:
            path = " -> ".join(f"{o} ({d})" for d, o in changes[:8])
            out.append(Finding("order flips", f"{state}: {len(changes)} orders, {quick} changed within "
                               f"{FLIP_DAYS} days: {path}", 2 * len(changes)))
    for check, dates in sorted(checks_best.items(), key=lambda kv: -len(kv[1])):
        if len(dates) >= STANDING_BRIEFS:
            out.append(Finding("standing check", f"\"{_cut(check, 120)}\" in {len(dates)} briefs in a row "
                               f"({dates[0]} to {dates[-1]})", len(dates)))
    return out


def _end_manpower(transcript: Path) -> int | None:
    last = None
    for row in _rows(transcript):
        if row.get("kind") == "observe":
            m = _MANPOWER.search(str(row.get("brief") or ""))
            if m:
                last = int(m.group(1).replace(",", ""))
    return last


def baseline(results: list[dict], key: str, arm: str = "ai") -> dict | None:
    """The game's AI arm on one scenario: mean end controlled states, divisions and manpower."""
    rows = [r for r in results if r.get("key") == key and r.get("arm") == arm and r.get("end")]
    if not rows:
        return None

    def mean(field):
        vals = [r["end"].get(field) for r in rows if r["end"].get(field) is not None]
        return sum(vals) / len(vals) if vals else None

    return {"runs": len(rows), "controlled_states": mean("controlled_states"),
            "divisions": mean("divisions"), "manpower": mean("manpower")}


def result_findings(row: dict | None, base: dict | None, transcript: Path | None) -> list[Finding]:
    if not row or not row.get("end") or not base:
        return []
    end = row["end"]
    out = []
    cs, bcs = end.get("controlled_states"), base.get("controlled_states")
    if cs is not None and bcs is not None:
        out.append(Finding("against the AI", f"controlled states {cs} against the AI's {bcs:.1f} "
                           f"(mean of {base['runs']}); divisions {end.get('divisions')} against "
                           f"{base['divisions']:.1f}", 10 if cs < bcs else 0))
    mp = end.get("manpower")
    if mp is None and transcript is not None and transcript.exists():
        mp = _end_manpower(transcript)
    bmp, bdiv = base.get("manpower"), base.get("divisions")
    if mp and bmp and mp > MANPOWER_RATIO * bmp and bdiv and (end.get("divisions") or 0) < bdiv:
        out.append(Finding("manpower unspent", f"{mp:,} manpower at the end against the AI's "
                           f"{bmp:,.0f}, with {end.get('divisions')} divisions against {bdiv:.0f}", 8))
    return out


def micro_findings(run_dir: Path, horizon: int = 30) -> list[Finding]:
    from .micro import dataset as D

    try:
        found = D.outcomes(D.extract_run(run_dir, horizon))
    except Exception:  # noqa: BLE001 - a run with no micro data has nothing to say here
        return []
    out = []
    for g in found:
        if g["scored"] >= 5 and g["worse"] > g["better"]:
            out.append(Finding("micro rule", f"{g['controller']} `{g['order']}` by \"{g['rule']}\": "
                               f"{g['worse']} sectors worse, {g['better']} better of {g['scored']} "
                               f"scored over {horizon} days", g["worse"]))
    return out


def check_run(run_dir: Path, results: list[dict] | None = None) -> list[Finding]:
    run_dir = Path(run_dir)
    transcript = run_dir / "transcript.jsonl"
    out: list[Finding] = []
    if transcript.exists():
        out += transcript_findings(transcript)
    out += micro_findings(run_dir)
    if results:
        row = next((r for r in reversed(results) if f"{r.get('key')}-{r.get('arm')}-{r.get('rep')}"
                    == run_dir.name), None)
        base = baseline(results, row["key"]) if row else None
        out += result_findings(row, base, transcript)
    out.sort(key=lambda f: -f.weight)
    return out


def not_run(run_dir: Path, results: list[dict] | None = None) -> list[str]:
    """The checks that had nothing to read in ``run_dir`` (#895), one line each: a folder with
    none of their inputs must not read as a clean bill."""
    run_dir = Path(run_dir)
    out = []
    if not (run_dir / "transcript.jsonl").exists():
        out.append("refused again, repeated call, order flips, standing check: not run (no "
                   "transcript.jsonl here; a campaign or bench run folder has one, a play-ai "
                   "session folder does not)")
    row = next((r for r in results or () if f"{r.get('key')}-{r.get('arm')}-{r.get('rep')}"
                == run_dir.name), None)
    if row is None:
        out.append("manpower unspent, against the AI: not run (no bench result for this folder)")
    return out


def render(run_dir: Path, found: list[Finding], skipped: list[str] | None = None) -> str:
    head = [f"# Checks of {Path(run_dir).name}", "",
            "Patterns found by script (runcheck.py), heaviest first. Each needs a fix in the harness, "
            "the guidance or the model's brief before the next round, or a reason it does not.", ""]
    body = [f.line() for f in found] or ["- nothing found"]
    if skipped:
        body += ["", "Checks that could not run:"] + [f"- {line}" for line in skipped]
    return "\n".join(head + body) + "\n"
