"""Render a GameState as a compact brief.

The brief is the single biggest recurring cost in a run, so it is written to a
budget: roughly 250-500 tokens for a full one, and a fraction of that for a
delta. Rules applied here:

* numbers, not prose -- no sentences the model can infer from a table;
* omit empty sections entirely rather than printing "none";
* collapse long lists (divisions, stockpiles) to the few that matter;
* say "unknown" for anything the adapter could not read, never 0.
"""

from __future__ import annotations

from .. import manpower_words
from ..types import GameState
from .forces import forces_lines, order_lines
from .fronts import summarise_fronts
from .mechanics import lines as mechanics_lines

_SEV = {"critical": "!!", "notable": "!", "info": "-"}


def _pct(x: float) -> str:
    return f"{x * 100:.0f}%"


def _val(state: GameState, field: str, fmt=str) -> str:
    return "unknown" if not state.known(field) else fmt(getattr(state, field))


def _country_label(state: GameState) -> str:
    """``Sweden (SWE)``, or just ``SWE`` when no adapter knows the name.

    The log reader sees a tag and nothing else, and the identifier index holds
    no localised names, so "Unknown (SWE)" is what it used to print.
    """
    name = (state.country_name or "").strip()
    if not name or name == "Unknown" or name == state.country:
        return state.country
    return f"{name} ({state.country})"


def unnamed_enemies(state: GameState) -> int:
    """Enemies the weekly camp line counts when no daily war line names any.

    The two disagree when the installed mod predates the call that prints the war lines
    (or a war started this week): the count is then the only sign of the war, and a
    brief that said "no wars" would be wrong. 0 when the war lines name the enemies.
    """
    camp = state.campaign
    if state.wars or camp is None or not camp.enemies:
        return 0
    return camp.enemies


def _unnamed_war_line(state: GameState) -> str:
    camp = state.campaign
    return (f"AT WAR with {camp.enemies} countries (the weekly count of {camp.date}; no daily "
            f"war line names them, so who and how strong is unknown: read the front picture)")


def _war_line(war, shown: str | None = None) -> str:
    """One war. What a reader could not see is left out, never filled in. ``shown`` is the enemy's
    division count as intel shows it (intel.py), when the caller gates it."""
    since = f" since {war.since}" if war.since else " (already on when telemetry began)"
    count = shown if shown is not None else war.enemy_divisions
    seen = [
        (f"enemy divisions {count} (by your intel)" if shown is not None
         else f"enemy {count} divisions") if count is not None else None,
        None if war.borders is None else ("borders us" if war.borders else "no shared border"),
        None if war.surrender_progress is None
        else f"surrender progress {war.surrender_progress * 100:.0f}%",
    ]
    seen = [bit for bit in seen if bit]
    if not seen:
        return f"AT WAR with {war.against}{since} (war score {war.war_score:+.0f})"
    score = [f"war score {war.war_score:+.0f}"] if war.war_score else []
    return f"AT WAR with {war.against}{since} ({', '.join(score + seen)})"


#: Above this many wars, the ones far away are folded into one line.
WARS_IN_FULL = 5


def war_lines(wars, intel: dict | None = None, date: str | None = None) -> list[str]:
    """A line per war; with many (a world war: Germany at war with 17 in 1940, most of them a
    British dominion or mandate with no border and no divisions), the far ones share one line."""
    wars = list(wars)
    # Fair play (#246 item 3, fog audit F5): the mod reads every enemy's exact division total; a
    # player sees it only by army intel (fog.py: ARMY_ARMY_COUNT 0.05 / 0.7). ``intel`` is the
    # ledger by tag (fog.intel_for); without one every count reads unknown, never exact.
    from ..intel import shown as by_intel

    intel = intel or {}
    shown: dict[str, str] = {}
    for w in wars:
        if w.enemy_divisions is not None:
            level = (intel.get(w.against) or {}).get("army")
            shown[w.against] = by_intel(w.enemy_divisions, level, f"{w.against}|army|{date}")
    # Live 11-29 two of four headline war lines were POL and EST at 100% surrender: gone
    # countries read as live wars. They share one line at the end.
    fallen = [w for w in wars if (w.surrender_progress or 0) >= 0.999]
    wars = [w for w in wars if w not in fallen]
    tail = (["Capitulated, still formally at war (nothing to fight): "
             + ", ".join(w.against for w in fallen)] if fallen else [])
    if len(wars) <= WARS_IN_FULL:
        return [_war_line(w, shown.get(w.against)) for w in wars] + tail
    near = [w for w in wars if w.borders or (w.surrender_progress or 0) > 0 or w.borders is None]
    far = [w for w in wars if w not in near]
    lines = [_war_line(w, shown.get(w.against)) for w in near]
    if far:
        if shown:
            # Ordered by tag, not by the true count, which would leak the ranking.
            far.sort(key=lambda w: w.against)
            armed = [f"{w.against} {shown[w.against]}" for w in far
                     if shown.get(w.against) not in (None, "unknown", "0")]
            empty = [w.against for w in far if shown.get(w.against) in (None, "unknown", "0")]
        else:
            far.sort(key=lambda w: -(w.enemy_divisions or 0))
            armed = [f"{w.against} {w.enemy_divisions}" for w in far if w.enemy_divisions]
            empty = [w.against for w in far if not w.enemy_divisions]
        text = f"AT WAR also with {len(far)} more, no shared border, none surrendering"
        if armed:
            text += ": divisions " + ", ".join(armed)
        if empty:
            text += (("; " if armed else ": ") + ", ".join(empty)
                     + (" unknown to your intel" if shown else " with none"))
        lines.append(text)
    return lines + tail


def _read(state: GameState, field: str):
    """A tooltip number of the state line (parity wave 4d), None when unread or unexpanded."""
    value = getattr(state, field, None)
    return None if value is None or not state.known(field) else value


def _pp_detail(state: GameState) -> str:
    """The PP tooltip's daily gain beside the net trend the reader derives from the PP readings."""
    bits = []
    growth = _read(state, "pp_growth")
    if growth is not None:
        bits.append(f"gain {growth:+.2f}/day")
    if getattr(state, "pp_per_day", None) is not None:
        bits.append(f"net {state.pp_per_day:+.1f}/day over {state.pp_trend_days} days, after what "
                    "the AI spent")
    return f" ({'; '.join(bits)})" if bits else ""


#: The war support tooltip's maluses, and the smallest one shown (half a point).
WS_MALUSES = (("ws_bombing", "bombing"), ("ws_casualties", "casualties"), ("ws_convoys", "convoys sunk"))
WS_MALUS_MIN = 0.005


def _ws_detail(state: GameState) -> str:
    """What the war support tooltip takes off for bombing, casualties and sunk convoys. The game
    keeps them negative (vanilla compares them with < 0); the size is what is shown."""
    bits = [f"{label} -{abs(value) * 100:.0f}%" for field, label in WS_MALUSES
            if (value := _read(state, field)) is not None and abs(value) >= WS_MALUS_MIN]
    return f" (lost to {', '.join(bits)})" if bits else ""


def _manpower_detail(state: GameState) -> list[str]:
    """Manpower in the deployment view and in the field, beside the pool."""
    bits = []
    deploying = _read(state, "manpower_deploying")
    if deploying is not None:
        bits.append(f"{deploying:,} in training/deployment")
    field_k = _read(state, "army_manpower_k")
    if field_k is not None:
        bits.append(f"{field_k * 1000:,.0f} in the army")
    return bits


def render_full(state: GameState, max_events: int = 6, max_fronts: int = 3,
                front: bool = True) -> str:
    """A complete situation brief.

    Fronts are capped at ``max_fronts`` full lines plus one folded line, however
    many the war has -- see observation/fronts.py. ``front=False`` leaves out the fronts, the
    front picture and the front orders (tiers.build_tier_a has its own front section).
    """
    lines: list[str] = []
    lines.append(f"## {_country_label(state)} -- {state.date}")

    lines.append(
        "political power {pp} | stability {stab} | war support {ws} | {mp}".format(
            pp=_val(state, "political_power", lambda v: f"{v:.0f}") + _pp_detail(state),
            stab=_val(state, "stability", _pct),
            ws=_val(state, "war_support", _pct) + _ws_detail(state),
            mp=("manpower unknown" if not state.known("manpower")
                else manpower_words.of_state(state, _manpower_detail(state))),
        )
    )
    from .delta import own_surrender_text, pp_spend_text, trend_text

    spent = pp_spend_text(state)
    if spent:
        lines.append(spent)

    surrender = own_surrender_text(state)
    if surrender:
        lines[-1] += " | " + surrender
    trend = trend_text(state)
    if trend:
        lines.append(trend)
    # Live 11-29 the brief read "fuel unknown | convoys unknown" above "Fuel 561,352 of 762,000;
    # convoys 301" from the save: what the live telemetry lacks is left out here, not denied.
    # The rest of the top bar, live from the state line (#831, topbar_alerts.py), on this line
    # because the INDEX Now block keeps only the brief's first lines. It replaces the save's fuel
    # and convoys when it has its own.
    from .. import topbar_alerts

    bar = topbar_alerts.bits(state.raw.get("topbar") if isinstance(state.raw, dict) else None)
    from .. import country_watch

    bar += country_watch.bits(state.raw.get("country_watch") if isinstance(state.raw, dict) else None)
    has = {b.split(" ", 1)[0] for b in bar}
    extra = "".join(
        f" | {label} {_val(state, field, fmt)}" for field, label, fmt in (
            ("fuel", "fuel", lambda v: f"{v:.0f}"), ("convoys", "convoys", str))
        if state.known(field) and label not in has) + "".join(f" | {b}" for b in bar)
    lines.append(
        "Factories: {civ} / {mil} mil / {dock} dockyards{extra}".format(
            civ=_val(state, "civilian_factories") + " civ" + (
                f" (+{state.trade_civilian_factories} from trade)"
                if state.trade_civilian_factories else ""),
            mil=_val(state, "military_factories"),
            dock=_val(state, "dockyards"),
            extra=extra,
        )
    )

    if state.resources:
        detail = ", ".join(f"{k} {v}" for k, v in sorted(state.resources.items()))
        lines.append(f"Resources: {detail}")

    if state.national_focus:
        left = state.focus_days_remaining
        bits = []
        live = (getattr(state, "raw", None) or {}).get("focus_progress") or {}
        if live.get("id") == state.national_focus and live.get("percent") is not None:
            bits.append(f"about {live['percent']}% done")       # the daily fprog line (G10)
        if left is not None:
            bits.append(f"{left}d left")
        lines.append(f"Focus: {state.national_focus}" + (f" ({', '.join(bits)})" if bits else ""))
    elif state.known("national_focus"):
        lines.append("Focus: NONE SELECTED")
    else:
        # Shouting NONE SELECTED for a field the adapter cannot see sends the
        # model to start a focus that may already be running.
        lines.append("Focus: unknown")

    busy = [s for s in state.research if s.technology]
    free = len(state.research) - len(busy)
    if state.known("research"):
        detail = "; ".join(
            s.technology + (f" ({s.days_remaining}d)" if s.days_remaining is not None else "")
            for s in busy
        ) or "idle"
        lines.append(f"Research: {detail}" + (f" | {free} SLOT(S) FREE" if free else ""))

    if state.production:
        military = [line for line in state.production if line.kind == "military"]
        assigned = sum(line.factories or 0 for line in military)
        assignments_known = all(line.factories is not None for line in military)
        detail = "; ".join(
            f"{line.equipment} x{line.factories if line.factories is not None else 'unknown'} "
            f"({_pct(line.efficiency) if line.efficiency is not None else 'unknown'} eff)"
            for line in state.production[:6]
        )
        if len(state.production) > 6:
            rest = state.production[6:]
            detail += f"; +{len(rest)} more line(s), {sum(r.factories or 0 for r in rest)} factories"
        idle = (
            state.military_factories - assigned
            if state.known("military_factories") and assignments_known else 0
        )
        lines.append(f"Production: {detail}" + (f" | {idle} MIL FACTORIES IDLE" if idle > 0 else ""))

    if state.construction:
        head = state.construction[0]
        lines.append(
            f"Construction: {len(state.construction)} queued, "
            f"next {head.building} in {head.state} ({_pct(head.progress)})"
        )
    elif state.known("construction"):
        lines.append("Construction: QUEUE EMPTY")

    if state.divisions:
        total = sum(g.count for g in state.divisions)
        by_template = "; ".join(f"{g.count}x {g.template} @ {g.location}" for g in state.divisions[:5])
        if len(state.divisions) > 5:
            by_template += f"; +{sum(g.count for g in state.divisions[5:])} more"
        lines.append(f"Army: {total} divisions -- {by_template}")

    saved = state.raw.get("save_date") if isinstance(state.raw, dict) else None
    if saved and saved != state.date:
        # Production, the queue and the army come from a save, which is as old as
        # the day it was taken; the numbers above are today's from the log.
        lines.append(f"(production, construction queue and army as of the save of {saved})")

    if state.stockpiles:
        top = sorted(state.stockpiles.items(), key=lambda kv: -kv[1])[:4]
        lines.append("Stockpile: " + ", ".join(f"{k} {v:,}" for k, v in top))

    if state.wars:
        from .. import fog

        # The save's ledger (published by the last save read), never the mod's raw intel line.
        lines.extend(war_lines(state.wars, fog.intel_for(state.country), state.date))
    elif unnamed_enemies(state):
        lines.append(_unnamed_war_line(state))
    lines.extend(mechanics_lines(state))
    if front:
        lines.extend(summarise_fronts(state.fronts, limit=max_fronts))
        lines.extend(forces_lines(state))
        lines.extend(order_lines(state))

    if state.delegated_armies or state.ai_directives or state.posture or state.theater_postures:
        bits = []
        if state.delegated_armies:
            bits.append(f"{len(state.delegated_armies)} army(s) delegated to the game AI")
        if state.posture:
            bits.append(f"posture {state.posture}" + (" (global)" if state.theater_postures else ""))
        # One entry per theater, each a country a front faces: "GER: offensive".
        bits.extend(f"{tag}: {p}" for tag, p in sorted(state.theater_postures.items()))
        if state.ai_directives:
            bits.append("directives: " + "; ".join(state.ai_directives[:4]))
        lines.append("AI control: " + " | ".join(bits))

    if state.events:
        lines.append("Since last turn:")
        for event in state.events[:max_events]:
            lines.append(f"  {_SEV.get(event.severity, '-')} {event.text}")
        if len(state.events) > max_events:
            lines.append(f"  ... and {len(state.events) - max_events} more")

    if state.unknown_fields:
        lines.append("(not in the live telemetry: " + ", ".join(state.unknown_fields[:8])
                     + "; the save-based sections show what the newest save has of them)")

    return "\n".join(lines)
