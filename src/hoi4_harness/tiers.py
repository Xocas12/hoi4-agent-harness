"""What goes into every prompt (tier A) and how to reach the rest (tier B).

Tier A, "front", is built from the mod's daily lines (live_front.LiveFront and the live state
brief), so it is about one game day old rather than as old as the newest save (live 12-16 that
was 17 days). It holds the date, the top bar, the wars, the front line, the map changes since the
last look, the neighbours and majors, and the news, in at most TIER_A_CHARS characters: each
section has its own budget and says "+N more: look <view>" when it is cut.

Tier B, "everything", is the full world and every screen. It is read once per save in the
background and served from a cache, so tier A only says where it is (``tier_b_pointer``).

Fog of war: tier A shows the player's own exact numbers, map facts (who controls which state,
which a human sees on the political map) and the enemy division figure through the same intel
band ``render.war_lines`` uses. It shows the whole-state foe count on the front exactly as the
live brief does today (observation/forces.py); it does not make either more exact.

``live_front`` is builder 1's module; this one only reads the fields of its interface, so a stub
with the same attributes works the same.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterable, Mapping

from . import game_calendar, manpower_words
from .playset_countries import majors

#: The hard cap on tier A.
TIER_A_CHARS = 6000
#: Budgets per section (characters, including the title line).
BUDGET = {"head": 260, "top": 700, "live": 700, "wars": 900, "front": 1200, "map": 900,
          "neighbours": 700, "news": 800}
WARS_SHOWN = 8
FRONT_STATES_SHOWN = 8
MAP_NAMES_SHOWN = 5
NEIGHBOURS_SHOWN = 10
NEWS_SHOWN = 15
#: Days this country's last live line may trail the log's newest line before tier A says so.
STALE_DAYS = 2
MAJORS = ("GER", "SOV", "ENG", "FRA", "ITA", "JAP", "USA")
#: The views of tier B, for the pointer.
TIER_B_VIEWS = ("everything", "map", "changes")
EVERYTHING_IDS = ("government", "own", "map", "elsewhere", "other_player", "capitulated")


def _days(earlier: str | None, later: str | None) -> int | None:
    try:
        return game_calendar.days_between(earlier or "", later or "")
    except ValueError:
        return None


def _section(title: str, lines: list[str], budget: int, view: str) -> list[str]:
    """``title`` and as many ``lines`` as fit in ``budget``; the rest counted with where to look."""
    if not lines:
        return []
    out, used = [title], len(title) + 1
    for n, line in enumerate(lines):
        tail = f"  +{len(lines) - n} more" + (f": look {view}" if view else "")
        if used + len(line) + 1 + (len(tail) + 1 if n < len(lines) - 1 else 0) > budget:
            out.append(tail)
            return out
        out.append(line)
        used += len(line) + 1
    return out


def _pct(value: float | None) -> str | None:
    if value is None:
        return None
    return f"{value * 100:.0f}%" if abs(value) <= 1.0 else f"{value:.0f}%"


def top_bar(numbers) -> str:
    """The top bar from the newest state line's key numbers (unknown fields left out)."""
    if numbers is None:
        return ""
    n = numbers
    bits = []
    if n.pp is not None:
        bits.append(f"political power {n.pp:.0f}")
    if (s := _pct(n.stab)) is not None:
        bits.append(f"stability {s}")
    if (s := _pct(n.ws)) is not None:
        bits.append(f"war support {s}")
    free = getattr(n, "manpower_free_k", None)
    if free is not None:
        source = "free_over" if getattr(n, "manpower_free_over", False) else "free"
        bits.append(manpower_words.phrase(free * 1000, source,
                                          n.manpower_k * 1000 if n.manpower_k is not None else None))
    elif n.manpower_k is not None:
        bits.append(manpower_words.phrase(n.manpower_k * 1000, "pool"))
    if n.fuel_k is not None:
        bits.append(f"fuel {n.fuel_k:,.0f}k" + (f"/{n.max_fuel_k:,.0f}k" if n.max_fuel_k is not None else ""))
    if n.convoys is not None:
        threat = _pct(n.convoy_threat) if n.convoy_threat is not None else None
        bits.append(f"convoys {n.convoys:.0f}" + (f" (threat {threat})" if threat else ""))
    if n.civ is not None or n.mil is not None:
        civ = f"{n.civ:.0f} civ" if n.civ is not None else "? civ"
        if n.avail_civ is not None:
            civ += f" ({n.avail_civ:.0f} free)"
        bits.append(f"factories {civ} / " + (f"{n.mil:.0f} mil" if n.mil is not None else "? mil"))
    if n.divisions is not None:
        bits.append(f"{n.divisions} divisions")
    if n.casualties_k is not None:
        bits.append(f"casualties {n.casualties_k:,.0f}k")
    if n.command_power is not None:
        bits.append(f"command power {n.command_power:.0f}")
    if n.controlled_states is not None:
        bits.append(f"controlled {n.controlled_states} states"
                    + (f" ({n.occupied_states} occupied)" if n.occupied_states is not None else ""))
    return " | ".join(bits)


def _is_war_line(line: str) -> bool:
    return line.startswith(("AT WAR", "Capitulated, still formally at war"))


def live_lines(live_text: str | None, drop_wars: bool) -> list[str]:
    """The live brief's lines (render_full with ``front=False``) without its title; its war
    lines go when the wars section has the war lines already."""
    if not live_text:
        return []
    lines = [line for line in live_text.splitlines() if line.strip() and not line.startswith("## ")]
    return [line for line in lines if not (drop_wars and _is_war_line(line))]


def war_lines(enemies: Iterable, intel: Mapping | None, date: str | None,
              me: str | None = None) -> list[str]:
    """One line per enemy, border first: surrender progress and divisions through the same intel
    band render.war_lines uses (exact only at the intel a player would need for it). With ``me``
    the intel is ``me``'s published save ledger (fog.intel_for) whatever ``intel`` holds: the
    mod's raw per-target line carries the same four numbers for every target (fog audit F1)."""
    from . import fog
    from .intel import shown as by_intel

    intel = fog.intel_for(me) if me else (intel or {})
    rows = sorted(enemies, key=lambda e: (not e.border, -(e.surr or 0), e.tag))
    out = []
    for e in rows:
        bits = []
        if e.surr is not None:
            bits.append(f"{e.surr:.0f}% to surrender")
        if e.divs is not None:
            level = (intel.get(e.tag) or {}).get("army")
            bits.append(f"divisions {by_intel(e.divs, level, f'{e.tag}|army|{date}')}")
        out.append(f"{e.tag}" + (" (border)" if e.border else "") + (": " + "; ".join(bits) if bits else ""))
    if len(out) > WARS_SHOWN:
        rest = out[WARS_SHOWN:]
        out = out[:WARS_SHOWN] + [f"+{len(rest)} more: " + ", ".join(r.split(":", 1)[0] for r in rest)]
    return out


def front_lines(front, labels: Mapping[int, str]) -> list[str]:
    """Per enemy, the states on the line (yours, theirs, contested), then the states with the
    most enemy divisions. The foe count is the live reader's, already cut to what a player sees
    (#1150: live_front.LiveFrontReader._fogged); a count that is not visible shows as words."""
    me = front.tag
    states = list(front.front)
    if not states:
        return []
    per: dict[str, list[int]] = {}
    home = [0, 0, 0]
    for f in states:
        mine = f.controller == me
        enemy = f.controller if not mine else (f.owner if f.owner and f.owner != me else None)
        row = per.setdefault(enemy, [0, 0, 0]) if enemy else home
        row[0 if mine else 1] += 1
        row[2] += 1 if f.contested else 0
    out = []
    for enemy, (yours, theirs, contested) in sorted(per.items(), key=lambda kv: -(kv[1][0] + kv[1][1])):
        out.append(f"vs {enemy}: {yours} yours, {theirs} theirs, {contested} contested")
    if any(home):
        out.append(f"on your own land: {home[0]} states, {home[2]} contested")
    from .micro.foe_sight import present, total_words
    from .micro.foe_sight import words as foe_words

    ranked = sorted(states, key=lambda f: (not present(f), -(f.foe or 0), -f.own, f.state))
    for f in ranked[:FRONT_STATES_SHOWN]:
        if not present(f):
            break
        who = f.controller + (f"/{f.owner}" if f.owner and f.owner != f.controller else "")
        flags = (" core" if f.core else "") + (" contested" if f.contested else "")
        out.append(f"  {labels.get(f.state, 'state')}({f.state}) {who}{flags}: own {f.own}"
                   + (f" ({f.own_weak} weak)" if f.own_weak else "")
                   + f", foe {foe_words(f)}" + (f" ({f.foe_weak} weak)" if f.foe_weak else ""))
    rest = ranked[FRONT_STATES_SHOWN:]
    if rest:
        out.append(f"  ... {len(rest)} more states: own {sum(f.own for f in rest)}, "
                   f"foe {total_words(rest)}")
    return out


def net_changes(changes: Iterable) -> dict[int, tuple[str, str]]:
    """state -> (first ``from``, last ``to``) over the changes; a state that went back to whoever
    held it first is left out."""
    first: dict[int, str] = {}
    last: dict[int, str] = {}
    for c in changes:
        first.setdefault(c.state, c.frm)
        last[c.state] = c.to
    return {s: (first[s], last[s]) for s in last if first[s] != last[s]}


def map_changes(front, cursor: int) -> list:
    """The control changes after ``cursor``; from the start (0), only those the save does not
    have (LiveFront.since_seed; a stand-in without it: dated after the save's day)."""
    changes = front.changes_since(cursor)
    if not cursor:
        since_seed = getattr(front, "since_seed", None)
        if callable(since_seed):
            return since_seed(changes)
        if front.seed_date:
            return [c for c in changes if c.date > front.seed_date]
    return changes


def map_lines(net: Mapping[int, tuple[str, str]], me: str, labels: Mapping[int, str]) -> list[str]:
    """Grouped by (to, from), your own first, then the largest groups."""
    groups: dict[tuple[str, str], list[int]] = {}
    for state, (frm, to) in net.items():
        groups.setdefault((to, frm), []).append(state)

    def order(item):
        (to, frm), ids = item
        return (0 if to == me else 1 if frm == me else 2, -len(ids), to, frm)

    out = []
    for (to, frm), ids in sorted(groups.items(), key=order):
        ids = sorted(ids)
        named = ", ".join(f"{labels.get(i, 'state')}({i})" for i in ids[:MAP_NAMES_SHOWN])
        more = f" (+{len(ids) - MAP_NAMES_SHOWN})" if len(ids) > MAP_NAMES_SHOWN else ""
        if to == me:
            out.append(f"You took {len(ids)} state(s) from {frm}: {named}{more}")
        elif frm == me:
            out.append(f"Lost {len(ids)} to {to}: {named}{more}")
        else:
            # Not "took": the map does not say whether they fought for it (rehearsal 7: two
            # allies handing states over read as a war between them).
            out.append(f"Elsewhere: {len(ids)} state(s) went from {frm} to {to}: {named}{more}")
    return out


def neighbour_lines(front, net: Mapping[int, tuple[str, str]], world, names: Mapping[str, str],
                    other: str | None) -> list[str]:
    """One line each for the enemies, the other player, the countries whose land moved and the
    majors: states controlled now (and the change since the last look), wars, capitulated.
    Map-derived and public only."""
    me = front.tag
    held: dict[str, int] = {}
    for sc in front.control.values():
        held[sc.controller] = held.get(sc.controller, 0) + 1
    delta: dict[str, int] = {}
    for frm, to in net.values():
        delta[to] = delta.get(to, 0) + 1
        delta[frm] = delta.get(frm, 0) - 1
    order = ([other] if other else []) + [e.tag for e in front.enemies if e.border]
    order += [t for t, _ in sorted(delta.items(), key=lambda kv: -abs(kv[1]))] + list(majors(MAJORS))
    order += [e.tag for e in front.enemies]
    out = []
    for tag in dict.fromkeys(order):
        if not tag or tag == me or len(out) >= NEIGHBOURS_SHOWN:
            continue
        country = world.countries.get(tag) if world is not None else None
        n, d = held.get(tag, 0), delta.get(tag, 0)
        if not n and not d and country is None:
            continue                       # gone from the map, or a tag the save does not know
        label = names.get(tag, tag)
        if world is not None:
            from .world_public import display_name

            label = display_name(world, dict(names), tag)
        bits = [f"{n} states" + (f" ({d:+d})" if d else "")]
        if world is not None:
            foes = sorted({b if a == tag else a for (kind, a, b) in world.relations
                           if kind == "war_relation" and tag in (a, b)})
            if foes:
                more = f" (+{len(foes) - 6})" if len(foes) > 6 else ""
                bits.append("at war with " + ", ".join(foes[:6]) + more)
            if country is not None and country.capitulated:
                bits.append("capitulated")
        out.append(f"{label} ({tag}): " + "; ".join(bits))
    return out


def news_lines(notes: list[str] | None) -> list[str]:
    """The news since the last prompt, wars first, each newest first (baked.since_you_looked)."""
    if not notes:
        return []
    wars = [n for n in notes if n.startswith("war:")][::-1]
    chosen = (wars + [n for n in notes if not n.startswith("war:")][::-1])
    more = [f"and {len(chosen) - NEWS_SHOWN} older: look news"] if len(chosen) > NEWS_SHOWN else []
    return chosen[:NEWS_SHOWN] + more


def _with_live_control(world, front):
    """A copy of the save's PublicWorld with live owners and controllers (the cached one is not
    touched)."""
    if world is None or front is None or not front.control:
        return world
    owners = dict(world.owners)
    controllers = dict(world.controllers)
    for state, sc in front.control.items():
        if sc.owner:
            owners[state] = sc.owner
        controllers[state] = sc.controller
    return dataclasses.replace(world, owners=owners, controllers=controllers)


def build_tier_a(front, live_text: str | None, watch, cursor: int, notes: list[str] | None,
                 names: Mapping[str, str] | None, *, intel: Mapping | None = None,
                 other: str | None = None, live_date: str | None = None) -> tuple[str, int]:
    """Tier A and the new cursor (the newest control change's seq). ``front`` is a
    live_front.LiveFront (or None: no reader, the live lines only); ``live_text`` the live brief
    rendered with ``front=False``; ``watch`` the WorldWatch (its save date, map and labels);
    ``cursor`` the seq this consumer saw last (0: since the save)."""
    names = dict(names or getattr(watch, "names", None) or {})
    labels = getattr(watch, "labels", None) or {}
    other = other or getattr(watch, "other", None)
    saved = watch.save_date() if watch is not None and hasattr(watch, "save_date") else None
    live_date = (getattr(front, "date", None) if front is not None else None) or live_date
    head = f"NOW, live from the game ({live_date or 'date unknown'})."
    if saved:
        gap = _days(saved, live_date)
        older = (f"{gap} days older" if gap and gap > 0 else "the same day" if gap == 0
                 else f"{-gap} days AFTER the live date: the game was loaded from an earlier save"
                 if gap is not None else "age unknown")
        head += f" The save is from {saved} ({older}; look \"everything\")."
    else:
        head += (" The newest save is still being read (or there is none), so the map below is "
                 "the live lines only; look \"everything\" later.")
    parts = [head[:BUDGET["head"]]]
    log_date = getattr(front, "log_date", None) if front is not None else None
    behind = _days(live_date, log_date)
    if behind is not None and behind >= STALE_DAYS:
        # Review of f2831ab: SOV's last line was 05-02 in a log running to 05-14, and tier A
        # still called it "now".
        parts.append(f"STALE: {getattr(front, 'tag', 'your country')}'s last live line is {behind} "
                     f"days older than the newest line in the log ({log_date}); the mod may no "
                     "longer be ticking for this country, so the numbers above are that old.")
    new_cursor = cursor
    if front is not None:
        bar = top_bar(front.numbers)
        if bar:
            parts += _section("Top bar:", [bar], BUDGET["top"], "economy")
    has_wars = bool(front is not None and front.enemies)
    parts += _section("Your country (live):", live_lines(live_text, drop_wars=True),
                      BUDGET["live"], "everything own")
    if not has_wars:
        # No live war lines from the reader: the live brief's own (render.war_lines, banded).
        parts += _section("Wars:", [line for line in live_lines(live_text, drop_wars=False)
                                    if _is_war_line(line)], BUDGET["wars"], "public")
    if front is not None:
        if has_wars:
            parts += _section("Wars:", war_lines(front.enemies, intel, live_date,
                                                getattr(front, "tag", None)), BUDGET["wars"],
                              "public")
        parts += _section("Front:", front_lines(front, labels), BUDGET["front"], "fronts")
        net = net_changes(map_changes(front, cursor))
        title = "Map since you last looked:" if cursor else "Map since the save:"
        # The cursor moves past every change below, so what the budget cuts must stay reachable:
        # "map id=since:<cursor>" lists the same changes in full.
        parts += _section(title, map_lines(net, front.tag, labels), BUDGET["map"],
                          f"map id=since:{cursor}")
        world = _with_live_control(getattr(watch, "world", None), front)
        parts += _section("Neighbours and majors:", neighbour_lines(front, net, world, names, other),
                          BUDGET["neighbours"], "map id=TAG")
        new_cursor = max(cursor, front.seq)
    # The notes are consumed once shown: what the budget cuts stays in the "news" view.
    parts += _section("News since you looked (wars first, newest first):", news_lines(notes),
                      BUDGET["news"], "news")
    text = "\n".join(parts)
    if len(text) > TIER_A_CHARS:
        tail = f"\n  ...(cut: look news, map id=since:{cursor})"
        text = text[:TIER_A_CHARS - len(tail)].rsplit("\n", 1)[0] + tail
    return text, new_cursor


def tier_b_pointer(sight) -> str:
    """One or two lines: which save the rest comes from, its age, that it is cached, the views."""
    watch = sight.watch
    saved = watch.save_date() if hasattr(watch, "save_date") else None
    path = getattr(watch, "_path", None)
    live = sight.live_date() if hasattr(sight, "live_date") else None
    if not saved:
        return ("Everything else (the whole world, every screen) comes from the newest save, which "
                "is still being read; until then the views say so.")
    gap = _days(saved, live)
    age = f", {gap} days before the live date" if gap and gap > 0 else ""
    name = f" ({path.name})" if path is not None else ""
    return (f"Everything else is in the save of {saved}{name}{age}, read once and kept, so a "
            "screen opened again is quick (one with live numbers is rendered again each game "
            f"day): look \"everything\" (id={'|'.join(EVERYTHING_IDS)}), \"map\" (live control, "
            "id=TAG), \"changes\" (what changed in what you looked at before) or any screen.")
