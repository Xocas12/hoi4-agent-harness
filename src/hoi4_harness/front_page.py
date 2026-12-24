"""The fronts in the world tree (Track 8): one short summary for the top of the tree and the
sector table of every front, both rendered from front_model.FrontModel.

Pages (registered with world_file.register_page, Track 1, through front_compat):

* ``fronts/summary.md``: one screen (at most SUMMARY_MAX characters): per enemy one line, then
  the sectors that need a decision now (cut off, collapsing, outnumbered, an encirclement on).
  Tier A pages quote it.
* ``fronts/lines.md``: every front's sector table (at most PAGE_MAX characters; past it the
  quietest sectors are folded into one count). One row per sector: own divisions and their
  state, the enemy seen across the line (and the live count only through fog.show), the odds,
  momentum, supply, dig-in, air, risks and chances, the standing order and a suggested posture.

``render_all(ctx)`` also returns one page per enemy (``fronts/<TAG>.md``) for a tree that writes
a set of pages from one renderer.

The model decides per sector: the page names each sector by a stable key with its states (own and
enemy) and the states its suggested posture would flag (front_orders.sector_states), and the model
orders ``set_front_order(state, order)`` on those states, so no division-by-division reasoning is
needed in the prompt. (``set_sector_posture``, front_orders.SECTOR_TOOL, is not a registered order
kind, so the page does not offer it: #403.)
"""

from __future__ import annotations

from . import front_compat as FC
from . import front_model as FM

SUMMARY_PATH = "fronts/summary.md"
LINES_PATH = "fronts/lines.md"
SUMMARY_MAX = 1500
PAGE_MAX = 12_000
#: Sectors named in the summary.
SUMMARY_SECTORS = 4

POSTURES = ("push", "exploit", "attack", "careful", "probe", "hold", "reserve", "clear")
HOW = ("Decide per sector, not per division: order set_front_order(state, order) on the sector's "
       "states, with order one of " + ", ".join(POSTURES) + " (offensive orders go on the enemy "
       "states, hold and careful on your own and the enemy's, reserve on the sector's reserve "
       "state behind the line; each sector's suggestion names the states). The game's AI moves "
       "the divisions; an order stands until changed and takes days to show. Leave a sector alone "
       "to let the AI run it.")
#: States named per side in a sector's cell; past it "+N".
STATES_SHOWN = 6


def _ids(states) -> str:
    states = [int(s) for s in states]
    more = len(states) - STATES_SHOWN
    return " ".join(str(s) for s in states[:STATES_SHOWN]) + (f" +{more}" if more > 0 else "")


def _states(sec: FM.Sector) -> str:
    parts = []
    if sec.own_states:
        parts.append(f"own {_ids(sec.own_states)}")
    if sec.foe_states:
        parts.append(f"enemy {_ids(sec.foe_states)}")
    if sec.reserve_state is not None:
        parts.append(f"reserve {int(sec.reserve_state)}")
    return f" (states: {'; '.join(parts)})" if parts else ""


def _suggest(sec: FM.Sector) -> str:
    """The suggested posture, with the states set_front_order would flag for it."""
    from .front_orders import sector_states

    try:
        states = sector_states(sec, sec.suggest)
    except ValueError:              # "leave": nothing to order
        states = []
    return f"{sec.suggest} on {', '.join(str(s) for s in states)}" if states else sec.suggest


def _pct(x: float | None) -> str:
    return "?" if x is None else f"{round(100 * x)}%"


def _dates(model: FM.FrontModel) -> str:
    return f"save {model.save_date or 'none'}, live {model.live_date or 'none'}"


def _flags(sec: FM.Sector) -> str:
    bits = []
    if sec.cut_off:
        bits.append("CUT OFF")
    if sec.collapsing:
        bits.append(f"COLLAPSING (-{len(sec.lost)} states)")
    elif sec.lost:
        bits.append(f"-{len(sec.lost)} state{'s' * (len(sec.lost) != 1)}")
    if sec.gained:
        bits.append(f"+{len(sec.gained)} state{'s' * (len(sec.gained) != 1)}")
    if sec.foe_seen is not None and sec.own_divs and sec.foe_seen >= FM.OUTNUMBERED * sec.own_divs:
        bits.append("OUTNUMBERED")
    elif not sec.own_divs and sec.foe_seen:
        bits.append("UNDEFENDED")
    if sec.chances:
        bits.append("encirclement on")
    return ", ".join(bits)


def _foe(sec: FM.Sector) -> str:
    parts = []
    if sec.foe_seen is not None:
        parts.append(f"{sec.foe_seen} seen")
    if sec.foe_live is not None:
        parts.append(f"{sec.foe_live} in those states (army intel)")
    return "; ".join(parts) or "?"


def _order(sec: FM.Sector) -> str:
    if not sec.order:
        return "-"
    return sec.order + (f" ({sec.order_days}d)" if sec.order_days is not None else "")


def summary_lines(model: FM.FrontModel, limit: int = SUMMARY_SECTORS) -> list[str]:
    """The one-screen summary, as lines (also what Tier A quotes)."""
    if not model.fronts:
        return [f"No land front ({_dates(model)})."]
    out = [f"Fronts ({_dates(model)}):"]
    for enemy, front in sorted(model.fronts.items(), key=lambda kv: -kv[1].own_divs):
        bad = sum(1 for s in front.sectors if s.cut_off or s.collapsing)
        line = (f"- {enemy}: {len(front.sectors)} sectors, own {front.own_divs} on the line, "
                f"enemy seen {front.foe_seen}")
        if front.enemy_total is not None:
            line += f" (total {front.enemy_total})"
        if bad:
            line += f"; {bad} in trouble"
        if front.reading:
            line += f"; {front.reading}"
        out.append(line)
    urgent = [s for s in model.sectors() if _flags(s)]
    urgent.sort(key=FM._urgency)
    for sec in urgent[:limit]:
        out.append(f"  ! {sec.key} {sec.name}: {_flags(sec)}; suggest {_suggest(sec)} ({sec.why})")
    if model.own_pockets:
        out.append("  ! own divisions cut off: " + "; ".join(model.own_pockets[:2]))
    if model.idle_armies:
        out.append(f"  idle armies (no front): {', '.join(model.idle_armies[:4])}")
    return out


def summary_text(model: FM.FrontModel) -> str:
    lines = summary_lines(model)
    text = "\n".join(lines)
    while len(text) > SUMMARY_MAX and len(lines) > 2:
        lines = lines[:-1]
        text = "\n".join([*lines, "  ... more in fronts/lines.md"])
    return text[:SUMMARY_MAX]


HEADER = ("| sector | own (weak, low org, low supply, cut off) | enemy | odds | 7 days | dig-in | air | "
          "risk / chance | order | suggest |")
RULE = "|---|---|---|---|---|---|---|---|---|---|"


def sector_row(sec: FM.Sector) -> str:
    own = (f"{sec.own_divs} ({sec.own_weak}, {sec.own_low_org}, {sec.own_low_supply}, {sec.own_cut_off})"
           f"{' live' if 'live' in sec.source else ''}")
    odds = "-" if sec.odds_verdict is None else (
        f"{sec.odds:.2f} {sec.odds_verdict}" if sec.odds is not None else sec.odds_verdict)
    move = []
    if sec.gained:
        move.append(f"+{len(sec.gained)}")
    if sec.lost:
        move.append(f"-{len(sec.lost)}")
    notes = "; ".join([*sec.risk[:2], *sec.chances[:2]]) or "-"
    dig = "-" if sec.dig_in is None else sec.dig_in
    air = "-" if sec.air is None else _pct(sec.air)
    return (f"| {sec.key} {sec.name}{_states(sec)} | {own} | {_foe(sec)} | {odds} | "
            f"{' '.join(move) or '0'} | {dig} | {air} | {notes} | {_order(sec)} | "
            f"{_suggest(sec)}: {sec.why} |")


def front_lines(front: FM.Front) -> list[str]:
    head = f"## {front.enemy}"
    bits = []
    if front.enemy_total is not None:
        bits.append(f"enemy divisions {front.enemy_total} (army intel)")
    if front.border is not None:
        bits.append("borders us" if front.border else "no shared border")
    if front.surrender is not None:
        bits.append(f"their surrender progress {front.surrender:g}%")
    if front.movement:
        bits.append(front.movement)
    if front.reading:
        bits.append(front.reading)
    out = [head]
    if bits:
        out.append("; ".join(bits))
    out += ["", HEADER, RULE, *(sector_row(s) for s in front.sectors), ""]
    return out


def lines_text(model: FM.FrontModel, budget: int = PAGE_MAX) -> str:
    head = [f"# Fronts of {model.me} ({_dates(model)})", "",
            "Own numbers are exact. Enemy: 'seen' counts the divisions in provinces next to your land "
            "and units, as the map shows them; the whole-state count is shown only as your army "
            "intel allows. Odds: best approach, effective ratio (1.15 worth attacking).", HOW, ""]
    if model.reserves is not None:
        head.append(f"Own divisions behind the line (not on a front state): {model.reserves}")
    if model.unassigned:
        head.append(f"Divisions in no army: {model.unassigned}")
    if model.idle_armies:
        head.append(f"Armies with no front: {', '.join(model.idle_armies)}")
    if model.notes:
        head += [f"Note: {n}" for n in model.notes]
    head.append("")
    if not model.fronts:
        return "\n".join([*head, "No land front."])
    body: list[str] = []
    for _enemy, front in sorted(model.fronts.items(), key=lambda kv: -kv[1].own_divs):
        body += front_lines(front)
    text = "\n".join([*head, *body])
    if len(text) <= budget:
        return text
    # Fold the quietest sectors of each front until it fits.
    keep = max(1, max(len(f.sectors) for f in model.fronts.values()))
    while keep > 1:
        keep = max(1, keep * 3 // 4)
        body = []
        for _enemy, front in sorted(model.fronts.items(), key=lambda kv: -kv[1].own_divs):
            shown = FM.Front(front.enemy, front.sectors[:keep], front.enemy_total, front.reading,
                             front.movement, front.border, front.surrender)
            body += front_lines(shown)[:-1]
            rest = front.sectors[keep:]
            if rest:
                body.append(f"... {len(rest)} quieter sectors folded (own {sum(s.own_divs for s in rest)} "
                            f"divisions, nothing lost or cut off)" if not any(
                                s.lost or s.cut_off for s in rest) else
                            f"... {len(rest)} more sectors folded")
            body.append("")
        text = "\n".join([*head, *body])
        if len(text) <= budget:
            return text
    return text[:budget]


def enemy_text(model: FM.FrontModel, enemy: str) -> str:
    front = model.fronts.get(enemy)
    if front is None:
        return f"# Front against {enemy}\n\nNo land front against {enemy} ({_dates(model)})."
    text = "\n".join([f"# Front against {enemy} ({_dates(model)})", "", HOW, "", *front_lines(front)])
    return text[:PAGE_MAX]


# --- page renderers (PageContext -> str) ----------------------------------------------------------


def render_summary(ctx) -> str:
    return "# Fronts\n\n" + summary_text(FM.from_context(ctx))


def render_lines(ctx) -> str:
    return lines_text(FM.from_context(ctx))


def render_all(ctx) -> dict[str, str]:
    model = FM.from_context(ctx)
    out = {SUMMARY_PATH: "# Fronts\n\n" + summary_text(model), LINES_PATH: lines_text(model)}
    for enemy in model.fronts:
        out[f"fronts/{enemy}.md"] = enemy_text(model, enemy)
    return out


PAGES = [(SUMMARY_PATH, render_summary), (LINES_PATH, render_lines)]


def register(register_page=None) -> None:
    """Register both pages: with ``register_page`` when given, else with Track 1's
    world_file.register_page through front_compat (kept locally when Track 1 is absent)."""
    for path, fn in PAGES:
        if register_page is not None:
            register_page(path, fn)
        else:
            FC.register_page(path, fn)


register()
