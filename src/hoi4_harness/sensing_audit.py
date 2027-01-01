"""The sensing audit (#234 item 7): what the save knew that the brief left out, wake by wake.

The 11-29 gaps were found after the damage: a capitulation no brief warned of, a war on a guaranteed
country, wars whose cause nobody named. This reads a run's transcript and, for each wake, the
newest text save on or before its date, extracts a handful of facts a player would want in front
of them, and lists the ones the brief that wake does not mention. It looks for the fact's name
(a tag, a law) in the brief's text: a heuristic, so read the report as leads, not proof.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

#: Saves this many days older than the wake are too old to judge it by.
MAX_SAVE_AGE = 31


@dataclass
class Fact:
    what: str        # "at war with ENG"
    token: str       # what the brief must contain to count as saying it ("ENG")
    #: Instead of the token: a regex whose first group is a percentage, said when one match is
    #: under ``under`` (stability shown as 70% does not say "stability is under 50%").
    pattern: str = ""
    under: float = 0.0

    def said(self, brief: str) -> bool:
        if self.pattern and not self.under:      # a plain regex: one matching line says it
            return re.search(self.pattern, brief, flags=re.I | re.M) is not None
        if self.pattern:
            return any(float(m) < self.under for m in re.findall(self.pattern, brief, flags=re.I))
        return self.token.lower() in brief.lower()


def _save_date(path: Path) -> str | None:
    found = re.match(r"\w+_(\d{4})_(\d{2})_(\d{2})", path.stem)
    return f"{found.group(1)}-{found.group(2)}-{found.group(3)}" if found else None


#: The economy, trade and conscription laws (1.20), as the politics block lists them.
LAWS = frozenset({
    "civilian_economy", "low_economic_mobilisation", "partial_economic_mobilisation",
    "war_economy", "tot_economic_mobilisation", "isolation", "undisturbed_isolation",
    "free_trade", "export_focus", "limited_exports", "closed_economy",
    "disarmed_nation", "volunteer_only", "limited_conscription", "extensive_conscription",
    "service_by_requirement", "all_adults_serve", "scraping_the_barrel"})


def saves_by_date(save_dir: Path, player: str, run_dir: Path | None = None) -> list[tuple[str, Path]]:
    """The saves to judge by: the run's own (``harness_saves.json``) when it lists them, since
    every campaign of a country writes the same file names (two runs of GER on 11-29)."""
    out = []
    listed = None
    if run_dir is not None:
        try:
            listed = {s["name"]: s.get("date") for s in json.loads(
                (Path(run_dir) / "harness_saves.json").read_text(encoding="utf-8"))["saves"]}
        except (OSError, ValueError, KeyError, TypeError):
            listed = None
    for path in Path(save_dir).glob(f"{player.upper()}_*.hoi4"):
        if listed is not None and path.name not in listed:
            continue
        when = (listed or {}).get(path.name) or _save_date(path)
        if when:
            out.append((when, path))
    return sorted(out)


def facts(text: str, me: str) -> list[Fact]:
    """The facts the audit checks, from one save."""
    from .world import war_opponents

    me = me.upper()
    out = [Fact(f"at war with {tag}", tag) for tag in sorted(war_opponents(text, me))]
    start = text.find("\ncountries={")
    head = re.compile(rf"\n\t{re.escape(me)}=\{{\n").search(text, max(start, 0))
    block = ""
    if start >= 0 and head:
        end = text.find("\n\t}\n", head.end())
        block = "\n" + text[head.end():end if end > 0 else len(text)]   # politics may lead
    ideas = re.search(r"\n\t\tpolitics=\{.*?\n\t\t\tideas=\{([^}]*)\}", block, re.S)
    for law in sorted(set((ideas.group(1) if ideas else "").split()) & LAWS):
        out.append(Fact(f"law {law}", law))
    for guaranteed in sorted(set(re.findall(
            rf'guarantee=\{{\s*first="{re.escape(me)}"\s*second="(\w+)"', text))):
        out.append(Fact(f"you guarantee {guaranteed}", guaranteed))
    _low_facts(block, out)
    _loss_facts(text, me, out)
    _occupied_facts(text, me, out)
    if re.search(r"\n\t\tcapitulated=yes", block):
        out.append(Fact("you have capitulated", "capitulat"))
    return out


def _low_facts(block: str, out: list[Fact]) -> None:
    """#246 item 28: stability and war support under 50%, fuel under 25% of capacity (a low
    stockpile; the penalty of FUEL_PENALTY_START_RATIO is on a unit's own fuel, #694)."""
    for key, label in (("stability", "stability"), ("war_support", "war support")):
        found = re.search(rf"\n\t\t{key}=([\d.]+)", block)
        if found and float(found.group(1)) < 0.5:
            out.append(Fact(f"{label} {float(found.group(1)) * 100:.0f}% (under 50%)", label,
                            pattern=rf"{label}\D{{0,3}}(\d+(?:\.\d+)?)%", under=50))
    fuel = re.search(r"fuel_status=\{\s*fuel=([\d.]+)\s*max_fuel=([\d.]+)", block)
    if fuel and float(fuel.group(2)) > 0 and float(fuel.group(1)) / float(fuel.group(2)) < 0.25:
        share = float(fuel.group(1)) / float(fuel.group(2))
        out.append(Fact(f"fuel at {share * 100:.0f}% of capacity (under 25%)", "fuel"))


def _loss_facts(text: str, me: str, out: list[Fact]) -> None:
    """#246 item 28: ships the country lost in the 60 days before the save (said by the brief's
    "Ships sunk" line, #268)."""
    from . import losses as LS
    from .adapters import savegame as sg
    from .world import _days

    date = sg.save_date(sg._head(text).get("date") or "") if text else None
    if not date:
        return
    lost = [r for r in LS.read(text, me).lost
            if r[0] and 0 <= (_days(r[0], date) or 0) <= LS.WINDOW_DAYS]
    if lost:
        out.append(Fact(f"{len(lost)} of your ships sunk in the last {LS.WINDOW_DAYS} days",
                        "Ships sunk"))


def _occupied_facts(text: str, me: str, out: list[Fact]) -> None:
    """#246 item 28: own states another country holds, one fact per holder. Said by a line of the
    brief that names the holder and says it holds or took land."""
    from .peace import read_save

    held: dict[str, int] = {}
    for owner, controller in read_save(text).states.values():
        if owner == me and controller and controller != me:
            held[controller] = held.get(controller, 0) + 1
    took = r"(?:took control|lost to|held by|holds|occupie[sd])"
    for tag, count in sorted(held.items()):
        out.append(Fact(f"{tag} holds {count} of your states", tag,
                        pattern=rf"\b{tag}\b[^\n]*{took}|{took}[^\n]*\b{tag}\b"))


def guarantor_facts(text: str, me: str, targets) -> list[Fact]:
    """#246 item 28: who guarantees each country a directive is aimed at (the save keeps a
    guarantee in the guarantor's block). Said by a line that names both and the guarantee."""
    out = []
    for target in sorted(targets):
        for by in sorted(set(re.findall(
                rf'guarantee=\{{\s*first="(\w+)"\s*second="{re.escape(target)}"', text)) - {me}):
            out.append(Fact(f"{by} guarantees {target}, a directive target", by,
                            pattern=rf"^(?=.*\b{by}\b)(?=.*\b{target}\b)(?=.*guarant)"))
    return out


def _directives(row: dict, targets: set[str]) -> None:
    """Keep ``targets`` as the countries the run's directives are aimed at, from one transcript row
    (a model reply's tool calls, or a reflex's actions)."""
    for call in (row.get("tool_calls") or []) + (row.get("actions") or []):
        if not isinstance(call, dict):
            continue
        target = str((call.get("arguments") or {}).get("target") or "").upper()
        if call.get("name") == "clear_ai_directives":
            targets.clear()
        elif call.get("name") == "set_ai_directive" and target:
            targets.add(target)


def audit(run_dir: Path, save_dir: Path, me: str, limit: int = 0) -> list[dict]:
    """One row per wake: its date, the save used and its age, and the facts the brief missed."""
    transcript = Path(run_dir) / "transcript.jsonl"
    saves = saves_by_date(save_dir, me, run_dir)
    cache: dict[Path, list[Fact]] = {}
    texts: dict[Path, str] = {}
    targets: set[str] = set()
    rows = []
    for line in transcript.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if row.get("kind") != "observe" or not row.get("date"):
            _directives(row, targets)
            continue
        when, brief = str(row["date"]), str(row.get("brief", ""))
        usable = [(d, p) for d, p in saves if d <= when]
        if not usable:
            continue
        save_date, path = usable[-1]
        from .game_calendar import days_between

        age = days_between(save_date, when)
        if age > MAX_SAVE_AGE:
            continue
        if path not in cache:
            texts[path] = path.read_text(encoding="utf-8", errors="replace")
            cache[path] = facts(texts[path], me)
        found = cache[path] + guarantor_facts(texts[path], me.upper(), targets)
        missed = [f.what for f in found if not f.said(brief)]
        rows.append({"date": when, "save": path.name, "save_age": age,
                     "facts": len(found), "missed": missed})
        if limit and len(rows) >= limit:
            break
    return rows


def render(rows: list[dict]) -> str:
    if not rows:
        return "No wake had a save within 31 days before it: nothing to audit."
    total = sum(r["facts"] for r in rows)
    missed = sum(len(r["missed"]) for r in rows)
    out = [f"# Sensing audit: {len(rows)} wakes, {missed} of {total} save facts not in the brief",
           ""]
    counts: dict[str, int] = {}
    for row in rows:
        for what in row["missed"]:
            kind = what.rsplit(" ", 1)[0] if what.startswith(("at war with", "you guarantee")) else what
            counts[kind] = counts.get(kind, 0) + 1
    out.append("## Most often missed")
    out += [f"- {kind}: {n} wakes" for kind, n in sorted(counts.items(), key=lambda kv: -kv[1])[:15]]
    out += ["", "## By wake", ""]
    for row in rows:
        if row["missed"]:
            out.append(f"- {row['date']} (save {row['save_age']}d old): " + "; ".join(row["missed"]))
    return "\n".join(out) + "\n"
