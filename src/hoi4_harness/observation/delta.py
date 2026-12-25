"""Delta briefs: send what changed, not the whole world.

Nothing in a 1936 economy changes minute to minute. Re-sending an identical
situation report every turn is the main way a harness like this burns tokens for
nothing, so the loop sends one full brief and then diffs until either the diff
gets large or `full_brief_every` turns have passed.

Only scalars and queue *shapes* are diffed. Events are always included in full:
they are the reason the turn is happening.
"""

from __future__ import annotations

from .. import manpower_words
from ..types import GameState
from .forces import forces_changes, order_lines
from .fronts import front_changes

SCALARS = [
    ("political_power", "political power", 5.0),
    ("stability", "stability", 0.02),
    ("war_support", "war support", 0.02),
    ("manpower", "manpower", 5000),
    ("civilian_factories", "civ factories", 0.5),
    ("military_factories", "mil factories", 0.5),
    ("dockyards", "dockyards", 0.5),
    ("fuel", "fuel", 250),
    ("convoys", "convoys", 5),
]


#: Always shown on a delta brief's second line, whether they changed or not.
STATUS = [
    ("political_power", "political power"),
    ("stability", "stability"),
    ("war_support", "war support"),
    ("manpower", "manpower"),
]


def pp_spend_text(state: GameState) -> str:
    """The country's recent one-go purchases of political power (#234 item 2)."""
    spends = getattr(state, "pp_spends", None) or []
    if not spends:
        return ""
    shown = ", ".join(f"{amount} on {when}" for when, amount in spends[-4:])
    return (f"Political power spent in one go (newest last): {shown}. A law, an advisor or a "
            "decision: the Laws line shows what changed; the game's AI spends unless steer_spending "
            "holds it back.")


def own_surrender_text(state: GameState) -> str:
    """The country's own surrender progress, when it has any. Live 11-29 Germany went from a
    stable-looking 59 states to capitulation in 1942-05 and no brief ever showed this number;
    the war lines showed only the enemies' progress."""
    value = getattr(state, "surrender_progress", None)
    if value is None or value < 0.005:
        return ""
    text = f"YOUR OWN surrender progress {value * 100:.0f}% (100% = you capitulate)"
    ws = getattr(state, "war_support", None)
    if ws is not None and ws < 0.5 and state.known("war_support"):
        # War support under 50% lowers the surrender limit by up to 30%
        # (common/modifiers/00_static_modifiers.txt; #246 item 6): capitulation comes sooner.
        text += (f"; war support {ws * 100:.0f}% is under 50%, which lowers your surrender limit "
                 "(up to -30%): you capitulate earlier than 100% suggests")
    return text


def trend_text(state: GameState) -> str:
    """Where the slow numbers are heading: manpower and own surrender progress a month, with how
    long until manpower runs out or surrender reaches 100%. Nothing when neither is moving."""
    trends = getattr(state, "trends", None) or {}
    days = getattr(state, "trend_days", None)
    bits = []
    mp, mp_rate = getattr(state, "manpower", None), trends.get("manpower")
    recent, recent_days = trends.get("manpower_recent"), trends.get("manpower_recent_days")
    moving = mp_rate is not None and mp is not None and abs(mp_rate) >= max(1000, 0.02 * max(mp, 1))
    turned = (recent is not None and mp is not None and abs(recent) >= max(1000, 0.02 * max(mp, 1)))
    if moving or turned:
        # The last 30 days beside the whole window (#493): a 90-day fall said "bleeding" while
        # the last month had manpower rising.
        rate = recent if recent is not None else mp_rate
        name = manpower_words.label(state)
        bit = f"{name} {rate:+,.0f}/month"
        if recent is not None and mp_rate is not None:
            bit = (f"{name} {recent:+,.0f}/month over the last {recent_days:.0f} days "
                   f"({mp_rate:+,.0f}/month over {days} days)")
        if rate < 0:
            bit += (f" (about {mp / -rate:.0f} months to zero at the recent rate)"
                    if mp > 0 and recent is not None else
                    f" (about {mp / -rate:.0f} months to zero)" if mp > 0 else " (already zero)")
        bits.append(bit)
    sp, sp_rate = getattr(state, "surrender_progress", None), trends.get("surrender_progress")
    if sp_rate is not None and sp is not None and sp_rate >= 0.01:
        bits.append(f"your own surrender progress {sp_rate * 100:+.0f} points/month (about "
                    f"{(1 - sp) / sp_rate:.0f} months to capitulation at this rate)")
    if not bits:
        return ""
    return f"Trends (last {days} days): " + "; ".join(bits)


def _label(state: GameState, field: str, label: str) -> str:
    """The manpower figure by what it is (#517: the top bar's free figure or the pool)."""
    return manpower_words.label(state) if field == "manpower" else label


def _fmt(field: str, value) -> str:
    if field in {"stability", "war_support"}:
        return f"{value * 100:.0f}%"
    if isinstance(value, float):
        return f"{value:.0f}"
    if isinstance(value, int):
        return f"{value:,}"
    return str(value)


def _change(label: str, before: str, after: str) -> str:
    """The current value first. Live 11-28 a model read "PP: 59 -> 19" and wrote "59 PP" for a
    country holding 19: the old value came first and was taken for the new one."""
    return f"{label}: now {after} (was {before})"


def render_delta(previous: GameState, current: GameState) -> str:
    """A short 'what changed' brief. Returns the date line at minimum."""
    lines = [f"## {current.country} -- {current.date} (changes since {previous.date})"]
    # The numbers a decision turns on, every time, changed or not. Live 11-28 a model wrote "war
    # support unknown" in its plan: the delta had left it out because it moved under 2 points.
    status = [f"{_label(current, field, label)} {_fmt(field, getattr(current, field))}"
              for field, label in STATUS if current.known(field)]
    surrender = own_surrender_text(current)
    if surrender:
        status.append(surrender)
    if status:
        lines.append("Now: " + " | ".join(status))
    spent = pp_spend_text(current)
    if spent and pp_spend_text(previous) != spent:
        lines.append(spent)
    trend = trend_text(current)
    if trend:
        lines.append(trend)

    for field, label, threshold in SCALARS:
        was_known, is_known = previous.known(field), current.known(field)
        if was_known != is_known:
            # Silence here would leave the model with the last value it saw, or
            # no value until the next full brief.
            before = _fmt(field, getattr(previous, field)) if was_known else "unknown"
            after = _fmt(field, getattr(current, field)) if is_known else "unknown"
            lines.append(_change(label, before, after))
            continue
        if not is_known:
            continue
        if field == "manpower" and (getattr(previous, "manpower_source", "")
                                    != getattr(current, "manpower_source", "")):
            continue        # the pool before, the top bar's free figure now (#517): no change to say
        before, after = getattr(previous, field), getattr(current, field)
        if abs(after - before) >= threshold:
            lines.append(_change(_label(current, field, label), _fmt(field, before),
                                 _fmt(field, after)))

    if previous.national_focus != current.national_focus and current.known("national_focus"):
        was = previous.national_focus or "none"
        now = current.national_focus or "NONE SELECTED"
        lines.append(_change("Focus", was, now))

    def free_slots(state: GameState) -> int | str:
        if not state.known("research"):
            return "unknown"
        return sum(1 for slot in state.research if not slot.technology)

    before_free, after_free = free_slots(previous), free_slots(current)
    if after_free != before_free:
        lines.append(_change("Research slots free", str(before_free), str(after_free)))

    if len(previous.construction) != len(current.construction):
        lines.append(_change("Construction queue", str(len(previous.construction)),
                             str(len(current.construction))))

    def production_counts(state: GameState) -> dict[str, int | None]:
        counts: dict[str, int | None] = {}
        for line in state.production:
            was = counts.get(line.equipment, 0)
            counts[line.equipment] = (
                was + line.factories if was is not None and line.factories is not None else None
            )
        return counts

    before_lines, after_lines = production_counts(previous), production_counts(current)
    if previous.known("production") != current.known("production"):
        # The whole collection appeared or went out of view: one line says so, not one per
        # equipment (each would read "N -> unknown" for a change that is about the reader).
        if current.known("production"):
            lines.append(f"Production: unknown -> {len(current.production)} line(s)")
        else:
            lines.append("Production: unknown")
    else:
        for equipment in sorted(set(before_lines) | set(after_lines)):
            before = before_lines.get(equipment, 0) if previous.known("production") else None
            after = after_lines.get(equipment, 0) if current.known("production") else None
            if before != after:
                lines.append(
                    f"Production {equipment}: {before if before is not None else 'unknown'} -> "
                    f"{after if after is not None else 'unknown'} factories"
                )

    before_wars = {w.against for w in previous.wars}
    after_wars = {w.against for w in current.wars}
    for tag in sorted(after_wars - before_wars):
        lines.append(f"NEW WAR: {tag}")
    for tag in sorted(before_wars - after_wars):
        lines.append(f"War ended: {tag}")

    lines.extend(front_changes(previous.fronts, current.fronts))
    lines.extend(forces_changes(previous, current))
    if current.order_status != previous.order_status:
        lines.extend(order_lines(current))

    if previous.posture != current.posture:
        lines.append(f"AI posture: {previous.posture or 'default'} -> {current.posture}")
    for theater in sorted(set(previous.theater_postures) | set(current.theater_postures)):
        was = previous.theater_postures.get(theater)
        now = current.theater_postures.get(theater)
        if was != now:
            lines.append(
                f"AI posture on {theater}: {was or 'global'} -> {now or 'global'}"
            )
    if set(previous.ai_directives) != set(current.ai_directives):
        added = [d for d in current.ai_directives if d not in previous.ai_directives]
        dropped = [d for d in previous.ai_directives if d not in current.ai_directives]
        if added:
            lines.append("New directives: " + "; ".join(added))
        if dropped:
            lines.append("Dropped directives: " + "; ".join(dropped))
    if len(previous.delegated_armies) != len(current.delegated_armies):
        lines.append(
            f"Armies under AI control: {len(previous.delegated_armies)} -> "
            f"{len(current.delegated_armies)}"
        )

    if current.events:
        lines.append("Since last turn:")
        for event in current.events[:6]:
            marker = {"critical": "!!", "notable": "!"}.get(event.severity, "-")
            lines.append(f"  {marker} {event.text}")

    if len(lines) == 1:
        lines.append("(nothing material changed)")
    return "\n".join(lines)


def keep_unreported(previous: GameState, baseline: GameState) -> GameState:
    """Hold each scalar a delta left out at the value the model last saw.

    Diffing against the latest state instead lets a value that creeps up just
    under its threshold every turn move for ever unreported: the baseline
    moves with it. Holding it means the creep shows once it adds up.
    """
    for field, _label, threshold in SCALARS:
        if not (previous.known(field) and baseline.known(field)):
            continue
        if abs(getattr(baseline, field) - getattr(previous, field)) < threshold:
            setattr(baseline, field, getattr(previous, field))
    return baseline


def delta_is_large(previous: GameState, current: GameState, threshold: int = 12) -> bool:
    """When too much has moved, a full brief is cheaper than an unreadable diff."""
    return len(render_delta(previous, current).splitlines()) > threshold
