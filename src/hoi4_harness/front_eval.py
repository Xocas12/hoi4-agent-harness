"""S11, the front evaluation (Track 8): does the LLM manage a front at least as well as the game's
own AI, and does it react to a breakthrough within a game day?

Two runs start from the same save (docs/s11-front-eval.md): one with the LLM managing the
country's fronts, one with the plain game AI. This module reads what each run left behind (its
saves and its game.log) and computes, per run and as a comparison:

* **states held / lost / gained**: the states the country controls at the end against the start
  (the saves' ``states`` blocks; the log's ``ctl`` lines give the timeline between saves);
* **casualties ratio**: own casualties over the enemy's in the war between them, from the save's
  ``war_relation`` block (``first_casualties`` / ``second_casualties``), the numbers the war
  screen shows; the change over the run when the start save has the war too;
* **encirclements suffered and made**: own and enemy divisions cut off (pockets.py on each save's
  picture; optional, it needs the map and a full read, about 40 s a save);
* **reaction time** to a breakthrough: from the ``ctl`` line of each own state lost to the first
  reaction line for it or a state next to it: the reflex (``frefl``, front_reflex.py) and the
  model's own order (``forder``, front_orders.effect with a tag), in game hours.

``compare(llm, base)`` returns the numbers and a verdict per criterion; PASS needs every one:
states held not worse than the baseline by more than STATES_SLACK, casualty ratio not worse by
more than CASUALTY_SLACK, own divisions cut off not more than the baseline, and the staged
breakthrough answered within REACT_HOURS game hours. A criterion that could not be measured is
not a pass: the verdict is INCOMPLETE (FAIL if a measured one failed), unless the caller names it
in ``skip`` (``--skip`` on the script), which the report then lists as skipped by choice.

The staged breakthrough is set up by the rig, never by the LLM: ``staged_effect`` is the inbox
line that hands the chosen front states to the enemy (set_state_controller, COUNTRY scope,
documentation/effects_documentation.md:7693), and ``pick_staged`` chooses them from the front
model at the moment of staging (the weakest own sector, its first two states).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .front_reflex import game_hours, stamp_of

STATES_SLACK = 1
CASUALTY_SLACK = 0.10
REACT_HOURS = 24

_WAR = re.compile(r'war_relation=\{\s*first="(\w+)"\s*second="(\w+)"[^{}]*?'
                  r'first_casualties=([\d.]+)\s*second_casualties=([\d.]+)')
_CTL = re.compile(r"LLMB\|v5\|ctl\|state=(\d+)\|to=(\w+)\|from=(\w+)")
_REACT = re.compile(r"LLMB\|v5\|(frefl|forder)\|tag=(\w+)\|(?:rule=\w+\|)?state=(\d+)")


@dataclass
class SaveFacts:
    date: str | None
    controlled: set[int]
    casualties: dict[str, tuple[float, float]]      # enemy -> (own, theirs)
    own_cut_off: int | None = None
    enemy_cut_off: int | None = None


@dataclass
class RunFacts:
    name: str
    tag: str
    enemies: list[str]
    start: SaveFacts | None = None
    end: SaveFacts | None = None
    saves: list[SaveFacts] = field(default_factory=list)
    lost: list[tuple[str, int, str]] = field(default_factory=list)      # (date, state, to)
    gained: list[tuple[str, int, str]] = field(default_factory=list)
    reactions: list[dict] = field(default_factory=list)

    def summary(self) -> dict:
        start, end = self.start, self.end
        held = len(end.controlled & start.controlled) if start and end else None
        out = {
            "run": self.name, "tag": self.tag, "enemies": self.enemies,
            "start_date": start.date if start else None, "end_date": end.date if end else None,
            "states_start": len(start.controlled) if start else None,
            "states_end": len(end.controlled) if end else None,
            "states_held": held,
            "states_lost": len(start.controlled - end.controlled) if start and end else None,
            "states_gained": len(end.controlled - start.controlled) if start and end else None,
            "casualty_ratio": casualty_ratio(start, end, self.enemies),
            "own_cut_off_max": _max(s.own_cut_off for s in self.saves),
            "enemy_cut_off_max": _max(s.enemy_cut_off for s in self.saves),
            "log_states_lost": len(self.lost), "log_states_gained": len(self.gained),
        }
        hours = [r["reflex_hours"] for r in self.reactions if r["reflex_hours"] is not None]
        model = [r["model_hours"] for r in self.reactions if r["model_hours"] is not None]
        out["losses_timed"] = len(self.reactions)
        out["reflex_hours_median"] = _median(hours)
        out["reflex_answered"] = len(hours)
        out["model_hours_median"] = _median(model)
        out["model_answered"] = len(model)
        return out


def _max(values):
    got = [v for v in values if v is not None]
    return max(got) if got else None


def _median(values):
    values = sorted(values)
    if not values:
        return None
    mid = len(values) // 2
    return values[mid] if len(values) % 2 else (values[mid - 1] + values[mid]) / 2


# --- saves ----------------------------------------------------------------------------------------


def war_casualties(text: str, tag: str) -> dict[str, tuple[float, float]]:
    """enemy -> (own casualties, theirs) for every war_relation ``tag`` is in. A relation appears
    in both countries' blocks; the larger reading wins (they are the same number)."""
    out: dict[str, tuple[float, float]] = {}
    for first, second, a, b in _WAR.findall(text):
        if tag not in (first, second):
            continue
        own, theirs = (float(a), float(b)) if first == tag else (float(b), float(a))
        other = second if first == tag else first
        old = out.get(other)
        if old is None or own + theirs > sum(old):
            out[other] = (own, theirs)
    return out


def save_facts(path: Path, tag: str, *, layer=None, pockets: bool = False) -> SaveFacts:
    from . import world as W
    from .adapters import savegame as sg

    text = sg.read_text(Path(path))
    head = re.search(r'\bdate="([^"]+)"', text[:4000])
    date = sg.save_date(head.group(1)) if head else None
    states = W.read_states(text)
    controlled = {sid for sid, st in states.items() if (st.controller or st.owner) == tag}
    facts = SaveFacts(date, controlled, war_casualties(text, tag))
    if pockets and layer is not None:
        own, foe = cut_off_counts(Path(path), tag, layer)
        facts.own_cut_off, facts.enemy_cut_off = own, foe
    return facts


def cut_off_counts(path: Path, tag: str, layer) -> tuple[int, int]:
    """Own and enemy divisions cut off (pockets.py), from a full read of the save."""
    from . import pockets as PK
    from . import world as W

    world = W.read_world(Path(path), tag, layer=layer)
    pic = W.picture(world, tag, {}, layer)
    enc = PK.read(pic, layer)
    return (sum(p.divisions for p in enc.own_pockets), sum(p.divisions for p in enc.enemy_pockets))


def casualty_ratio(start: SaveFacts | None, end: SaveFacts | None, enemies) -> float | None:
    """Own over enemy casualties against ``enemies`` over the run (end minus start when the start
    has the war; the whole war otherwise). None when no casualties were exchanged."""
    if end is None:
        return None
    own = theirs = 0.0
    for enemy in enemies:
        e = end.casualties.get(enemy)
        if e is None:
            continue
        s = start.casualties.get(enemy, (0.0, 0.0)) if start else (0.0, 0.0)
        own += max(e[0] - s[0], 0.0)
        theirs += max(e[1] - s[1], 0.0)
    if theirs <= 0:
        return None
    return round(own / theirs, 3)


# --- the log --------------------------------------------------------------------------------------


def log_events(lines, tag: str, enemies, *, after: str | None = None, before: str | None = None):
    """``ctl`` losses and gains of ``tag``, and its reaction lines, from game.log lines."""
    from .live_front import parse_line

    lost, gained, reacts = [], [], []
    enemies = set(enemies)
    for raw in lines:
        if "LLMB|v5|" not in raw:
            continue
        parsed = parse_line(raw)
        if parsed is None:
            continue
        kind, day, fields = parsed
        if after and day and day < after or before and day and day > before:
            continue
        stamp = stamp_of(raw)
        if kind == "ctl":
            try:
                state = int(fields.get("state", ""))
            except ValueError:
                continue
            to, frm = fields.get("to"), fields.get("from")
            if frm == tag and (not enemies or to in enemies):
                lost.append((day, state, to, stamp))
            elif to == tag and (not enemies or frm in enemies):
                gained.append((day, state, frm, stamp))
        elif kind in ("frefl", "forder") and fields.get("tag") == tag:
            try:
                state = int(fields.get("state", ""))
            except ValueError:
                continue
            reacts.append((kind, state, stamp))
    return lost, gained, reacts


def reaction_times(lost, reacts, graph=None, only: set[int] | None = None) -> list[dict]:
    """Per lost state: game hours to the first reflex line and the first model order for it or a
    state next to it (``graph``: front_model.state_graph). None when no answer came."""
    out = []
    for day, state, to, stamp in lost:
        if only is not None and state not in only:
            continue
        near = {state, *((graph or {}).get(state, ()))}
        t0 = game_hours(stamp)
        row = {"date": day, "state": state, "to": to, "reflex_hours": None, "model_hours": None}
        for kind, st, s2 in reacts:
            t1 = game_hours(s2)
            if t0 is None or t1 is None or t1 < t0 or st not in near:
                continue
            key = "reflex_hours" if kind == "frefl" else "model_hours"
            if row[key] is None:
                row[key] = t1 - t0
        out.append(row)
    return out


def run_facts(name: str, tag: str, enemies, saves, log: Path | None = None, *, layer=None,
              pockets: bool = False, staged: set[int] | None = None) -> RunFacts:
    from .front_model import state_graph

    facts = RunFacts(name, tag, list(enemies))
    for path in saves:
        facts.saves.append(save_facts(path, tag, layer=layer, pockets=pockets))
    facts.saves.sort(key=lambda s: s.date or "")
    if facts.saves:
        facts.start, facts.end = facts.saves[0], facts.saves[-1]
    if log is not None and Path(log).is_file():
        with Path(log).open(encoding="utf-8", errors="replace") as handle:
            lost, gained, reacts = log_events(handle, tag, enemies,
                                              after=facts.start.date if facts.start else None)
        facts.lost = [(d, s, t) for d, s, t, _ in lost]
        facts.gained = [(d, s, t) for d, s, t, _ in gained]
        facts.reactions = reaction_times(lost, reacts, state_graph(layer), staged)
    return facts


# --- the comparison -------------------------------------------------------------------------------


#: The S11 criteria, all required for a PASS unless skipped by name.
CRITERIA = ("states", "casualties", "encircled", "reaction")


def compare(llm: RunFacts, base: RunFacts, skip=()) -> dict:
    """``verdict`` is PASS only when every criterion not in ``skip`` was measured and passed;
    FAIL when a measured one failed; INCOMPLETE when none failed but one was not measured."""
    skip = tuple(skip or ())
    unknown = [k for k in skip if k not in CRITERIA]
    if unknown:
        raise ValueError(f"not an S11 criterion: {unknown}; one of {', '.join(CRITERIA)}")
    a, b = llm.summary(), base.summary()
    checks = {}
    if a["states_end"] is not None and b["states_end"] is not None:
        checks["states"] = {"llm": a["states_end"], "base": b["states_end"],
                            "pass": a["states_end"] >= b["states_end"] - STATES_SLACK}
    if a["casualty_ratio"] is not None and b["casualty_ratio"] is not None:
        checks["casualties"] = {"llm": a["casualty_ratio"], "base": b["casualty_ratio"],
                                "pass": a["casualty_ratio"] <= b["casualty_ratio"] * (1 + CASUALTY_SLACK)}
    if a["own_cut_off_max"] is not None and b["own_cut_off_max"] is not None:
        checks["encircled"] = {"llm": a["own_cut_off_max"], "base": b["own_cut_off_max"],
                               "pass": a["own_cut_off_max"] <= b["own_cut_off_max"]}
    reactions = [r for r in llm.reactions]
    if reactions:
        first = reactions[0]
        answered = [h for h in (first["reflex_hours"], first["model_hours"]) if h is not None]
        checks["reaction"] = {"state": first["state"], "reflex_hours": first["reflex_hours"],
                              "model_hours": first["model_hours"],
                              "pass": bool(answered) and min(answered) <= REACT_HOURS}
    missing = [k for k in CRITERIA if k not in checks and k not in skip]
    if any(not c["pass"] for c in checks.values()):
        verdict = "FAIL"
    elif missing or not checks:
        verdict = "INCOMPLETE"
    else:
        verdict = "PASS"
    return {"verdict": verdict, "checks": checks, "missing": missing,
            "skipped": [k for k in CRITERIA if k in skip and k not in checks],
            "llm": a, "base": b}


def report_md(result: dict) -> str:
    rows = ["| check | LLM | baseline | pass |", "|---|---|---|---|"]
    for name, c in result["checks"].items():
        if name == "reaction":
            rows.append(f"| reaction (state {c['state']}) | reflex {c['reflex_hours']} h, model "
                        f"{c['model_hours']} h | - | {'yes' if c['pass'] else 'NO'} |")
        else:
            rows.append(f"| {name} | {c['llm']} | {c['base']} | {'yes' if c['pass'] else 'NO'} |")
    out = [f"S11 front evaluation: **{result['verdict']}**", "", *rows]
    if result["missing"]:
        out += ["", "Not measured (required for a PASS): " + ", ".join(result["missing"])]
    if result.get("skipped"):
        out += ["", "Skipped by choice: " + ", ".join(result["skipped"])]
    out += ["", "```json", json.dumps({"llm": result["llm"], "base": result["base"]}, indent=1), "```"]
    return "\n".join(out)


# --- staging --------------------------------------------------------------------------------------


def pick_staged(model, n: int = 2) -> list[int]:
    """The own front states to hand the enemy for the staged breakthrough: the sector with the
    fewest own divisions per state (a thin stretch, where a real breakthrough would come), its
    first ``n`` own states. Deterministic for one model."""
    sectors = [s for s in model.sectors() if s.own_states]
    if not sectors:
        return []
    sectors.sort(key=lambda s: (s.own_divs / max(len(s.own_states), 1), s.key))
    return sorted(sectors[0].own_states)[:n]


def staged_effect(enemy: str, states) -> str:
    """The rig's inbox line for the staged breakthrough: the enemy takes control of ``states``
    (set_state_controller, COUNTRY scope: documentation/effects_documentation.md:7693). It fires
    on_state_control_changed as a real loss does, so the reflex and the model see one."""
    return " ".join(f"{enemy} = {{ set_state_controller = {int(s)} }}" for s in states)
