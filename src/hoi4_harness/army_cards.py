"""The army cards, live (view ``army_cards``, #838): what a player reads on each army's card and its
leader's panel.

A player sees, for every army and army group, live: the planning bonus bar, the entrenchment, how
the army's battles are going (the combat progress, offensive and defensive), how many divisions are
fighting or crossing a river, how many are ready for the plan, the acclimatisation, the leader's
skill and traits, and the army's organisation, strength and supply. Before this the model had the
commander, the divisions and the orders from the monthly save (``armies``) and nothing else.

Where it comes from:

* live, once a game day: the mod's ``al`` / ``alend`` lines (``mod/llm_bridge/common/scripted_effects/
  llm_bridge_armies_live.txt``), one per army leader with the game's own unit-leader variables
  (``avg_unit_planning_ratio``, ``avg_unit_entrenchment_ratio``, ``avg_combat_status`` ...), and the
  command power. Gathered by the news hook below as the lines arrive; a run is kept only when the
  end line's count matches what was read (a run read in half is dropped, as the front picture's is).
* the save: the armies (``armies_view.armies``: name, commander, divisions, orders), the leader's
  traits (``officer_view.officers``), and per army the organisation, strength and supply of its
  divisions, joined on the army's ``member={ unit={ id } }`` list. A division scope has no leader a
  script can read, so these three are the save's (up to a month old) and say so.

The live line names the leader (``[THIS.GetName]``), and the save names the army's commander the
same way the officer corps does; the two are joined on that name. A leader with no army in the save
(a new army since the last save) is still shown, by name.

Another country's army cards are on none of a player's screens: ``id=TAG`` is refused.
"""

from __future__ import annotations

import re
import threading

from . import hooks
from . import savescan as S

OTHER = "another country's army cards are on none of your screens: only your own armies are shown"

_LINE = re.compile(r"LLMB\|v5\|(al|alend)\|(.*)$")
_STAMP = re.compile(r"^\[[^\]]*\]\[(?P<y>\d{4})\.(?P<m>\d{1,2})\.(?P<d>\d{1,2})")
#: The ratio fields (0..1 in the game) shown as percents, with their label on the card.
RATIOS = (("plan", "planning_bonus"), ("ent", "entrenchment"), ("cmb", "combat_progress"),
          ("offs", "attack_progress"), ("defs", "defence_progress"), ("ready", "ready_for_plan"),
          ("cold", "cold_acclimatisation"), ("hot", "hot_acclimatisation"))
COUNTS = (("units", "divisions"), ("fight", "in_combat"), ("off", "attacking"), ("def", "defending"),
          ("river", "crossing_a_river"), ("plans", "battle_plans"), ("coldn", "in_cold_climate"),
          ("hotn", "in_hot_climate"))
LEVELS = (("skill", "skill"), ("atk", "attack"), ("dfn", "defence"), ("pln", "planning"),
          ("log", "logistics"))
#: Armies named in the war block of a prompt (the ones fighting, most divisions in combat first).
BRIEF_ARMIES = 4


def parse_line(line: str) -> dict | None:
    """One ``al`` / ``alend`` line as a dict with ``_line`` (which of the two), or None. The
    leader's name keeps any character but the pipe; a token the game did not
    expand (``[THIS.GetName]``) drops the line."""
    m = _LINE.search(line.rstrip("\r\n"))
    if not m:
        return None
    out: dict = {}
    for part in m.group(2).split("|"):
        key, sep, value = part.partition("=")
        if sep:
            out[key] = value
    if any("[" in str(v) for v in out.values()):
        return None
    out["_line"] = m.group(1)
    stamp = _STAMP.match(line)
    if stamp:
        out["_date"] = f"{int(stamp['y']):04d}-{int(stamp['m']):02d}-{int(stamp['d']):02d}"
    return out


def _float(raw) -> float | None:
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _pct(raw) -> int | None:
    value = _float(raw)
    return None if value is None else round(100 * max(0.0, min(1.0, value)))


def reading(row: dict) -> dict:
    """An ``al`` row as the card shows it: counts, percents and the leader's levels."""
    out: dict = {"leader": row.get("name", "?"),
                 "leads": "army group" if row.get("kind") == "2" else "army"}
    for key, label in COUNTS:
        value = _float(row.get(key))
        if value is not None:
            out[label] = int(value)
    for key, label in RATIOS:
        pct = _pct(row.get(key))
        if pct is not None:
            out[f"{label}_pct"] = pct
    levels = {label: int(_float(row.get(key)) or 0) for key, label in LEVELS if row.get(key) is not None}
    if levels:
        out["leader_levels"] = levels
    # Acclimatisation means nothing to an army with no division in that climate.
    for climate in ("cold", "hot"):
        if not out.get(f"in_{climate}_climate"):
            out.pop(f"{climate}_acclimatisation_pct", None)
            out.pop(f"in_{climate}_climate", None)
    # Combat progress means nothing to an army with no division fighting.
    if not out.get("in_combat"):
        for label in ("combat_progress", "attack_progress", "defence_progress"):
            out.pop(f"{label}_pct", None)
    else:
        if not out.get("attacking"):
            out.pop("attack_progress_pct", None)
        if not out.get("defending"):
            out.pop("defence_progress_pct", None)
    return out


class Cards:
    """The live army lines of one country: the run being read and the last complete one."""

    def __init__(self, tag: str):
        self.tag = tag.upper()
        self._rows: list[dict] = []
        self.rows: list[dict] = []
        self.date: str | None = None
        self.command_power: float | None = None
        self.command_power_daily: float | None = None
        self.runs = 0

    def feed(self, row: dict) -> bool:
        """Take one parsed line; True when it closed a complete run."""
        if row.get("tag", "").upper() != self.tag:
            return False
        if row.get("_line") == "al":
            self._rows.append(row)
            return False
        rows, self._rows = self._rows, []
        try:
            n = int(float(row.get("n", "")))
        except ValueError:
            return False
        if n != len(rows):
            return False                    # a run read in part: keep the last whole one
        self.rows = rows
        self.date = row.get("_date") or self.date
        self.command_power = _float(row.get("cp"))
        self.command_power_daily = _float(row.get("cpd"))
        self.runs += 1
        return True

    def readings(self) -> list[dict]:
        return [reading(r) for r in self.rows]


_STATES: dict[str, Cards] = {}
_LOCK = threading.RLock()


def cards_for(tag: str) -> Cards:
    tag = tag.upper()
    with _LOCK:
        if tag not in _STATES:
            _STATES[tag] = Cards(tag)
        return _STATES[tag]


def reset() -> None:
    with _LOCK:
        _STATES.clear()


@hooks.news
def news(line: str, tag: str) -> str | None:
    """Gather the army lines as game.log brings them (no note: the cards are a screen, not news)."""
    if "LLMB|v5|al" not in line:
        return None
    row = parse_line(line)
    if row is None:
        return None
    with _LOCK:
        cards_for(str(tag)).feed(row)
    return None


# --- the save's half ---------------------------------------------------------------------------

_DIVISION = re.compile(r"\n\t\t\tdivision=\{")
_DIV_FIELD = re.compile(r"\n\t\t\t\t(organisation|strength|max_supply|army_current_supply_ratio|"
                        r"out_of_supply_days)=([0-9.\-]+)")
_DIV_ID = re.compile(r"\n\t\t\t\tid=\{ id=(\d+) type=\d+ \}")
_DIV_TEMPLATE = re.compile(r"\n\t\t\t\tdivision_template_id=\{ id=(\d+) type=\d+ \}")


def divisions(scan: S.SaveScan, tag: str) -> dict[str, dict]:
    """division id -> {template, organisation, strength, supply_share, out_of_supply_days}, read from
    the country's ``units`` block by its layout (only the division blocks are brace-matched)."""
    from .adapters import savegame as sg

    cache = ("army_cards_divisions", tag)
    if cache in scan._parsed:            # noqa: SLF001 - the scan's own per-save cache
        return scan._parsed[cache]       # noqa: SLF001
    scan._index()                        # noqa: SLF001
    span = (scan._spans or {}).get(tag)  # noqa: SLF001
    out: dict[str, dict] = {}
    if span:
        text = scan.text
        for m in _DIVISION.finditer(text, span[0], span[1]):
            brace = m.end() - 1
            end = sg.matching_brace(text, brace)
            ident = _DIV_ID.search(text, brace, end)
            if not ident:
                continue
            fields = {k: float(v) for k, v in _DIV_FIELD.findall(text, brace, end)}
            template = _DIV_TEMPLATE.search(text, brace, end)
            supply = None
            if fields.get("max_supply"):
                have = fields.get("army_current_supply_ratio", 0.0)
                supply = max(0.0, min(1.0, have / fields["max_supply"]))
            out[ident.group(1)] = {"template": template.group(1) if template else "",
                                   "organisation": fields.get("organisation"),
                                   "strength": fields.get("strength"),
                                   "supply_share": supply,
                                   "out_of_supply_days": int(fields.get("out_of_supply_days", 0))}
    scan._parsed[cache] = out            # noqa: SLF001
    return out


def _shares(divs: dict[str, dict]) -> dict[str, dict]:
    """division id -> organisation and strength as a share of the best division of its template
    (the save holds no maximum; condition.py measures the same way)."""
    best_org: dict[str, list[float]] = {}
    best_str: dict[str, list[float]] = {}
    for d in divs.values():
        if d["organisation"] is not None:
            best_org.setdefault(d["template"], []).append(d["organisation"])
        if d["strength"] is not None:
            best_str.setdefault(d["template"], []).append(d["strength"])
    org = {t: max(v) for t, v in best_org.items() if len(v) > 1}
    strength = {t: max(v) for t, v in best_str.items() if len(v) > 1}
    out = {}
    for ident, d in divs.items():
        o, s = org.get(d["template"]), strength.get(d["template"])
        out[ident] = {"org": (d["organisation"] / o) if o and d["organisation"] is not None else None,
                      "str": (d["strength"] / s) if s and d["strength"] is not None else None}
    return out


def members(scan: S.SaveScan, tag: str) -> dict[str, list[str]]:
    """army name -> the division ids of its ``member={ unit={...} }`` list."""
    out: dict[str, list[str]] = {}
    theatres = scan.country(tag, "theatres") or {}
    for theatre in S.items(theatres.get("theatre")):
        if not isinstance(theatre, dict):
            continue
        for raw in S.items(theatre.get("orders_group")):
            if not isinstance(raw, dict) or not isinstance(raw.get("name"), str):
                continue
            out[raw["name"]] = [S.ident(m["unit"]) for m in S.items(raw.get("member"))
                                if isinstance(m, dict) and isinstance(m.get("unit"), dict)]
    return out


def _mean(values: list[float]) -> int | None:
    values = [v for v in values if v is not None]
    return round(100 * sum(values) / len(values)) if values else None


def fitness(scan: S.SaveScan, tag: str) -> dict[str, dict]:
    """army name -> average organisation, strength and supply of its divisions (percent), and how
    many are out of supply, from the save."""
    divs = divisions(scan, tag)
    shares = _shares(divs)
    out = {}
    for army, ids in members(scan, tag).items():
        mine = [i for i in ids if i in divs]
        if not mine:
            continue
        out[army] = {"organisation_pct": _mean([shares[i]["org"] for i in mine]),
                     "strength_pct": _mean([shares[i]["str"] for i in mine]),
                     "supply_pct": _mean([divs[i]["supply_share"] for i in mine]),
                     "out_of_supply": sum(1 for i in mine if divs[i]["out_of_supply_days"] > 0)}
        out[army] = {k: v for k, v in out[army].items() if v is not None}
    return out


def _norm(name: str) -> str:
    return re.sub(r"\s+", " ", S.clean(name or "")).strip().lower()


def view(scan: S.SaveScan | None, index, me: str, ident: str | None) -> dict:
    me = me.upper()
    if ident and ident.upper() != me and len(ident) == 3 and ident.isalpha() and ident.isupper():
        return {"error": OTHER}
    cards = cards_for(me)
    live = cards.readings()
    by_leader = {_norm(r["leader"]): r for r in live}
    armies_out: list[dict] = []
    used: set[str] = set()
    save_date = None
    if scan is not None and scan.text:
        from .armies_view import armies
        from .officer_view import officers

        save_date = _save_date(scan.text)
        got = armies(scan, index, me)
        traits = {_norm(o["name"]): o for o in officers(scan, index, me)}
        fit = fitness(scan, me)
        groups = [(g, "army group") for g in got.get("army_groups", [])]
        for raw, kind in groups + [(a, "army") for a in got.get("armies", [])]:
            commander = raw.get("commander") or {}
            key = _norm(commander.get("name", ""))
            card: dict = {"name": raw["name"], "kind": kind,
                          "commander": commander.get("name") or "none"}
            officer = traits.get(key)
            if officer:
                card["commander_skill"] = officer.get("skill")
                card["commander_traits"] = officer.get("traits", [])
            if kind == "army":
                card["divisions"] = raw.get("divisions")
                card["army_group"] = raw.get("army_group")
                if raw["name"] in fit:
                    card["from_save"] = fit[raw["name"]]
            if key and key in by_leader and key not in used:
                card["live"] = {k: v for k, v in by_leader[key].items() if k not in ("leader", "leads")}
                used.add(key)
            armies_out.append({k: v for k, v in card.items() if v is not None})
    for key, r in by_leader.items():
        if key not in used:
            armies_out.append({"name": f"(led by {r['leader']})", "kind": r["leads"],
                               "commander": r["leader"],
                               "live": {k: v for k, v in r.items() if k not in ("leader", "leads")}})
    if ident and ident.upper() != me:
        found = [a for a in armies_out if a["name"].lower() == ident.lower()
                 or _norm(a.get("commander", "")) == _norm(ident)]
        if not found:
            return {"error": f"no army or commander named {ident!r}"}
        armies_out = found
    out: dict = {"view": "army_cards", "country": me, "armies": armies_out}
    if cards.date:
        out["live_as_of"] = cards.date
    if cards.command_power is not None:
        out["command_power"] = round(cards.command_power, 1)
        if cards.command_power_daily is not None:
            out["command_power_daily"] = round(cards.command_power_daily, 2)
    if save_date:
        out["save_date"] = save_date
    notes = []
    if not cards.runs:
        notes.append("no live army line has arrived yet (they come once a game day while the game "
                     "runs): only the save's part is shown")
    notes.append("live: planning bonus, entrenchment, combat progress, acclimatisation, divisions in "
                 "combat, leader levels (game date live_as_of). from_save: organisation, strength and "
                 "supply as a percent of full, and divisions out of supply (save_date).")
    out["note"] = " ".join(notes)
    return out


def _save_date(text: str) -> str | None:
    m = re.search(r'(?m)^date="?(\d{4})\.(\d{1,2})\.(\d{1,2})', text[:4096])
    return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}" if m else None


@hooks.view("army_cards", "your army cards, live: per army and army group the planning bonus, "
                          "entrenchment, combat progress, divisions in combat, acclimatisation, the "
                          "commander's skill and traits, organisation/strength/supply, command power; "
                          "id=army or commander name")
def army_cards_view(ctx: hooks.ViewContext, ident: str | None) -> dict:
    return view(S.of(ctx), ctx.index, ctx.tag, ident)


def ledger_lines(tag: str) -> list[str]:
    """Lines for the war block of every prompt: the armies in combat now, the ones with most
    divisions fighting first, each with its battles' progress, planning and entrenchment. [] when
    no army is fighting or no live line has come."""
    cards = cards_for(tag)
    fighting = sorted((r for r in cards.readings() if r.get("in_combat")),
                      key=lambda r: -r.get("in_combat", 0))
    if not fighting:
        return []
    lines = [f"Armies in combat (live, {cards.date or 'today'}; look view=army_cards):"]
    for r in fighting[:BRIEF_ARMIES]:
        parts = [f"{r['in_combat']}/{r.get('divisions', '?')} divisions fighting"]
        if r.get("combat_progress_pct") is not None:
            parts.append(f"battles {r['combat_progress_pct']}%")
        if r.get("planning_bonus_pct") is not None:
            parts.append(f"planning {r['planning_bonus_pct']}%")
        if r.get("entrenchment_pct") is not None:
            parts.append(f"dug in {r['entrenchment_pct']}%")
        lines.append(f"  - {r['leader']} ({r['leads']}): " + ", ".join(parts))
    if len(fighting) > BRIEF_ARMIES:
        lines.append(f"  - and {len(fighting) - BRIEF_ARMIES} more armies in combat")
    return lines
