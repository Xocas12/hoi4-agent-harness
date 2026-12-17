"""Front alerts (Track 8): what on the line should wake the model, compared between two looks.

Each detector takes the previous and the current world-tree context (Track 1's
``register_detector(fn(prev_ctx, ctx) -> list[Alert])``), builds the front model of both
(front_model.from_context, cached) and reports what changed:

* ``state_lost`` (1): an own state on the line went to the enemy;
* ``breakthrough`` (2): a state behind the line fell (it was not on the line at the last look),
  or a sector lost COLLAPSE_LOST states in a week;
* ``sector_collapsing`` (3): own divisions on a sector fell by COLLAPSE_SHARE or more since the
  last look, at least COLLAPSE_MIN of them;
* ``army_collapsing`` (3): the same over all fronts together (the 1941-04 SOV log: 43 front
  states to 10 in days), counting only fronts against a country still at war with us;
* ``front_closed`` (1): a front is gone because its enemy capitulated or made peace (its
  divisions did not vanish, the line did);
* ``enemy_offensive`` (2): the enemy seen across a sector rose by OFFENSIVE_SHARE and at least
  OFFENSIVE_MIN divisions;
* ``pocket_forming``: own divisions cut off (3), or a new salient (2);
* ``encirclement_chance`` (2): a new cut or enemy pocket on a sector;
* ``front_losing`` (2): the front report newly reads "losing".

Severity 2 and up wake the model (Track 3, debounced). Every number in the text is own, or a
count of enemy divisions *seen* across the line (the map shows those): the live whole-state
count is never used, so an alert says no more than a player sees.

Keys are stable per fact (``front:<kind>:<sector or state>``), so the same fact alerts once.
"""

from __future__ import annotations

from . import front_compat as FC
from . import front_model as FM

COLLAPSE_SHARE = 0.4
COLLAPSE_MIN = 5
OFFENSIVE_SHARE = 0.5
OFFENSIVE_MIN = 4


def _model(ctx):
    if ctx is None:
        return None
    if isinstance(ctx, FM.FrontModel):
        return ctx
    return FM.from_context(ctx)


def _alert(kind, severity, model, text, key):
    return FC.make_alert(kind=kind, severity=severity, tag=model.me, text=text,
                         game_date=model.date, key=key)


def _name(sec) -> str:
    return f"{sec.name} ({sec.key})"


def detect_losses(prev_ctx, ctx) -> list:
    now, before = _model(ctx), _model(prev_ctx)
    if now is None:
        return []
    old_lost = {st for s in (before.sectors() if before else ()) for st in s.lost}
    old_line = {st for s in (before.sectors() if before else ()) for st in s.own_states}
    out = []
    for sec in now.sectors():
        new = [st for st in sec.lost if st not in old_lost]
        if not new:
            continue
        deep = [st for st in new if before is not None and old_line and st not in old_line]
        if deep or sec.collapsing:
            why = (f"state(s) {', '.join(map(str, deep))} behind the line fell" if deep else
                   f"{len(sec.lost)} states lost in {FM.MOMENTUM_DAYS} days")
            out.append(_alert("breakthrough", 2, now,
                              f"Breakthrough against {sec.enemy} at {_name(sec)}: {why}. Own "
                              f"{sec.own_divs} divisions there; suggest {sec.suggest} ({sec.why}).",
                              f"front:breakthrough:{sec.key}:{min(new)}"))
        else:
            for st in new:
                out.append(_alert("state_lost", 1, now,
                                  f"State {st} on the {sec.enemy} line at {_name(sec)} went to {sec.enemy}.",
                                  f"front:lost:{st}:{now.date}"))
    return out


def detect_collapse(prev_ctx, ctx) -> list:
    now, before = _model(ctx), _model(prev_ctx)
    if now is None or before is None:
        return []
    out = []
    old = {s.key: s for s in before.sectors()}
    for sec in now.sectors():
        prev = old.get(sec.key)
        if prev is None or not prev.own_divs:
            continue
        drop = prev.own_divs - sec.own_divs
        if drop >= COLLAPSE_MIN and drop >= COLLAPSE_SHARE * prev.own_divs:
            out.append(_alert("sector_collapsing", 3, now,
                              f"Sector {_name(sec)} against {sec.enemy} is collapsing: own divisions "
                              f"{prev.own_divs} -> {sec.own_divs}. Suggest hold and reserves behind it.",
                              f"front:collapse:{sec.key}"))
    # A front that is gone because the war with its enemy ended (capitulation, peace) took its
    # sectors with it: that is not an army collapsing. Count only enemies still at war now.
    closed = sorted(e for e in before.fronts if e not in now.fronts and e not in now.enemies)
    for enemy in closed:
        out.append(_alert("front_closed", 1, now,
                          f"The {enemy} front has closed: {enemy} is no longer at war with us "
                          f"({before.fronts[enemy].own_divs} own divisions were on it).",
                          f"front:closed:{enemy}"))
    total_now = sum(s.own_divs for s in now.sectors())
    total_before = sum(s.own_divs for s in before.sectors() if s.enemy not in closed)
    drop = total_before - total_now
    if total_before and drop >= COLLAPSE_MIN and drop >= COLLAPSE_SHARE * total_before:
        out.append(_alert("army_collapsing", 3, now,
                          f"The army on the line is collapsing: {total_before} -> {total_now} own "
                          "divisions on all fronts since the last look.",
                          f"front:army_collapse:{now.date}"))
    return out


def detect_offensive(prev_ctx, ctx) -> list:
    now, before = _model(ctx), _model(prev_ctx)
    if now is None or before is None:
        return []
    old = {s.key: s for s in before.sectors()}
    out = []
    for sec in now.sectors():
        prev = old.get(sec.key)
        if prev is None or prev.foe_seen is None or sec.foe_seen is None:
            continue
        rise = sec.foe_seen - prev.foe_seen
        if rise >= OFFENSIVE_MIN and rise >= OFFENSIVE_SHARE * max(prev.foe_seen, 1):
            out.append(_alert("enemy_offensive", 2, now,
                              f"Enemy build-up at {_name(sec)}: {prev.foe_seen} -> {sec.foe_seen} "
                              f"{sec.enemy} divisions seen across the line; own {sec.own_divs}.",
                              f"front:offensive:{sec.key}:{now.date}"))
    return out


def detect_pockets(prev_ctx, ctx) -> list:
    now, before = _model(ctx), _model(prev_ctx)
    if now is None:
        return []
    old = {s.key: s for s in (before.sectors() if before else ())}
    out = []
    for sec in now.sectors():
        prev = old.get(sec.key)
        old_risk = set(prev.risk) if prev else set()
        for risk in sec.risk:
            if risk in old_risk:
                continue
            cut = risk.startswith("CUT OFF")
            out.append(_alert("pocket_forming", 3 if cut else 2, now,
                              f"{'Own divisions cut off' if cut else 'Pocket forming'} at {_name(sec)} "
                              f"against {sec.enemy}: {risk}.",
                              f"front:pocket:{sec.key}:{risk.split(':')[0]}"))
        old_chances = set(prev.chances) if prev else set()
        for chance in sec.chances:
            if chance not in old_chances:
                out.append(_alert("encirclement_chance", 2, now,
                                  f"Encirclement chance at {_name(sec)}: {chance}.",
                                  f"front:chance:{sec.key}:{chance[:40]}"))
    return out


def detect_reading(prev_ctx, ctx) -> list:
    now, before = _model(ctx), _model(prev_ctx)
    if now is None:
        return []
    out = []
    for enemy, front in now.fronts.items():
        was = before.fronts.get(enemy).reading if before and enemy in before.fronts else None
        if front.reading and front.reading.startswith("losing") and not (was or "").startswith("losing"):
            out.append(_alert("front_losing", 2, now, f"The {enemy} front is losing: {front.reading}.",
                              f"front:losing:{enemy}"))
    return out


DETECTORS = (detect_losses, detect_collapse, detect_offensive, detect_pockets, detect_reading)


def detect_all(prev_ctx, ctx) -> list:
    out = []
    for fn in DETECTORS:
        out.extend(fn(prev_ctx, ctx))
    return out


def register() -> None:
    for fn in DETECTORS:
        FC.register_detector(fn)


register()
