"""Coasts, reserves and thin fronts (#577): where the country's divisions are not.

Rehearsal 8 (review 4.4, 4.6): the Allies landed at Antwerp behind an empty coast, and Kaluga held
36 to 52 German divisions for two years while the west had 1 to 4 on landing day. Every number
needed to see that was in the save and the ``div`` lines; nothing put them side by side. This
module does, as facts with their dates, and leaves what to do with them to the model (#488):

* ``coast``: the coastal states this country controls with none of its divisions in them (a state
  is coastal when one of its land provinces is: mapdata ``Province.coastal``, the game's
  definition.csv column), with the naval base level of the state;
* ``reserves``: its divisions not on a front line, by state. On the line means: in a state that
  borders land an enemy controls, in land an enemy controls, in a state with an enemy division in
  it, or in a battle (world.Picture.fighting). The rest are counted here, wherever they stand;
* ``fronts``: per enemy, its own states bordering that enemy's land and its divisions in each,
  fewest first, and the enemy divisions seen next to its land and units (the save picture, what
  a player sees across the line);
* ``reserve_intents``: the standing front_intent ``reserve`` entries (#530);
* ``enemy_navy``: enemy task forces as spotting shows them (air_navy.spotted) and each enemy's
  ship count through fog.show (navair_links.fog_show). Convoys (the transports a landing needs) and
  naval invasions an enemy prepares are on no screen of the player's: said so, never counted.

Sources and dates. The save gives where every own division stands (as of the save's date). The
live ``div`` lines (live_front.LiveFront, about one game day old) give the own count in every
front state and the division total; where they are newer than the save they replace the save's
counts for those states, and each section says which source it used and its date. Control comes
from the live map when there is one. Fog: own divisions and own states need none; enemy divisions
are counted only in contact (the save picture), never in enemy-held states; foreign ship numbers
only through fog.show or spotting.

Used by the world-tree page ``fronts/coast_reserve.md``, the ``coast`` screen (``look
view=coast``), and the live look ``look view=now id=coast`` (:func:`live_look`), which re-asks the
game through the existing ``front``, ``country`` and ``states`` ops of world_sight (no new op).
"""

from __future__ import annotations

from collections import Counter

from . import hooks

PAGE = "fronts/coast_reserve.md"
VIEW = "coast"
#: Words ``look view=now id=`` takes for this look.
WORDS = ("coast", "coasts", "reserve", "reserves", "thin")
#: Rows shown per list; past it the rest is a count.
COAST_ROWS = 40
RESERVE_ROWS = 30
FRONT_ROWS = 15
#: The most coastal states the live look re-asks the game about (world_sight.MAX_STATES).
LIVE_RECHECK = 40
NOT_VISIBLE = ("enemy convoys (the transports a landing needs) and naval invasions an enemy "
               "prepares are on none of your screens: not known, not counted")
MAX_CHARS = 12000

_ADJ: dict[int, tuple[object, dict[int, set[int]]]] = {}


# --- the map ---------------------------------------------------------------------------------------


def _provinces(layer, sid: int) -> list[int]:
    found = (getattr(layer, "states", None) or {}).get(int(sid))
    return list(getattr(found, "provinces", None) or [])


def is_coastal(layer, sid: int) -> bool:
    """A land province of the state touches the sea (definition.csv's coastal column)."""
    provinces = getattr(layer, "provinces", None) or {}
    for p in _provinces(layer, sid):
        info = provinces.get(p)
        if info is not None and info.coastal and info.kind == "land":
            return True
    return False


def state_neighbours(layer) -> dict[int, set[int]]:
    """State -> the states one of its provinces borders (straits included), per layer."""
    got = _ADJ.get(id(layer))
    if got is not None and got[0] is layer:
        return got[1]
    of = {}
    for sid in getattr(layer, "states", None) or {}:
        for p in _provinces(layer, sid):
            of[p] = int(sid)
    out: dict[int, set[int]] = {}
    for p, sid in of.items():
        for n in layer.neighbours(p):
            other = of.get(n)
            if other is not None and other != sid:
                out.setdefault(sid, set()).add(other)
    if len(_ADJ) > 4:
        _ADJ.clear()
    _ADJ[id(layer)] = (layer, out)
    return out


def _front_date(live) -> str | None:
    """The date of the newest complete ``div`` run (live_front.LiveFront.front_date: set when a
    divend's count matched, also for a run of 0 lines at peace), or None when no run completed.
    An object without ``front_date`` (an older LiveFront) counts a run only when it has rows."""
    if live is None:
        return None
    if hasattr(live, "front_date"):
        return getattr(live, "front_date", None)
    return getattr(live, "date", None) if getattr(live, "front", ()) else None


def _newer(live_date: str | None, save_date: str | None) -> bool:
    """The live lines are at least as new as the save (dates as YYYY-MM-DD or YYYY.M.D)."""
    def key(text):
        try:
            return tuple(int(x) for x in str(text).replace("-", ".").split(".")[:3])
        except ValueError:
            return None
    a, b = key(live_date) if live_date else None, key(save_date) if save_date else None
    return a is not None and (b is None or a >= b)


# --- the facts -------------------------------------------------------------------------------------


def facts(me: str, *, pic=None, layer=None, live=None, intents=(), name_of=None,
          navy: dict | None = None) -> dict:
    """Everything this module shows, as one dict. ``pic``: world.Picture of the newest save;
    ``layer``: mapdata.MapLayer; ``live``: live_front.LiveFront or None; ``intents``: standing
    front_intent.Intent rows; ``navy``: :func:`enemy_navy`'s answer, or None (no save text)."""
    me = me.upper()
    name_of = name_of or (lambda sid: f"state {sid}")
    world = getattr(pic, "world", None)
    save_date = getattr(pic, "date", None)
    live_date = _front_date(live)
    use_live = live is not None and live_date is not None and _newer(live_date, save_date)
    out: dict = {"tag": me, "save_date": save_date, "live_date": live_date if use_live else None}
    if pic is None or layer is None or world is None:
        out["error"] = ("no save read yet (the game autosaves monthly)" if pic is None
                        else "the map layer is not loaded: no state borders or coasts known")
        return out

    # who holds each state: the live map where there is one, else the save
    control: dict[int, str] = {}
    for sid, st in (getattr(world, "states", None) or {}).items():
        holder = st.controller or st.owner
        if holder:
            control[int(sid)] = str(holder).upper()
    for sid, sc in (getattr(live, "control", None) or {}).items() if live is not None else ():
        control[int(sid)] = str(sc.controller).upper()
    enemies = {str(t).upper() for t in getattr(world, "enemies", ()) or ()}
    if live is not None:
        enemies |= {str(e.tag).upper() for e in getattr(live, "enemies", ()) or ()}
    enemies.discard(me)
    adj = state_neighbours(layer)

    # where the own divisions stand (save), and the live front counts that replace it
    save_count = Counter(int(d.state) for d in pic.own if d.state is not None)
    fighting = set(getattr(pic, "fighting", ()) or ())
    live_rows = {int(r.state): r for r in (getattr(live, "front", ()) or ())} if use_live else {}
    if use_live:
        # the run covers every held state with an enemy division in it: the save's contact is older
        enemy_in = {s for s, r in live_rows.items() if r.controller.upper() == me and r.foe}
    else:
        enemy_in = {int(d.state) for divs in (getattr(pic, "contact", {}) or {}).values() for d in divs
                    if d.state is not None and control.get(int(d.state)) == me}

    held = sorted(s for s, c in control.items() if c == me)
    facing: dict[int, set[str]] = {}
    for sid in held:
        foes = {control.get(n) for n in adj.get(sid, ())} & enemies
        if foes:
            facing[sid] = foes
    # The states the live run covers (llm_bridge_divisions.txt's every_state limit): held states
    # bordering enemy-held land, enemy-held states bordering held ones, held states with an enemy
    # division in them. The mod prints a line only for a state holding a division of either side,
    # so a covered state with no line has none of ours now.
    covered: set[int] = set()
    if use_live:
        covered = set(facing) | set(live_rows)
        mine = set(held)
        covered |= {s for s, c in control.items() if c in enemies and adj.get(s, set()) & mine}

    def own_in(sid: int) -> int:
        row = live_rows.get(sid)
        if row is not None:
            return int(row.own)
        return 0 if sid in covered else save_count.get(sid, 0)

    def source(sid: int) -> str:
        return "live" if sid in covered else "save"
    on_line = set(facing) | enemy_in | {s for s, c in control.items() if c in enemies}

    # coasts
    coastal = [s for s in held if is_coastal(layer, s)]
    ports = getattr(world, "ports", None) or {}
    empty = []
    for sid in coastal:
        if own_in(sid) > 0:
            continue
        port = max((ports.get(p, 0) for p in _provinces(layer, sid)), default=0)
        row = {"state": sid, "name": name_of(sid), "naval_base": port,
               "source": source(sid)}
        if sid in facing:
            row["borders_enemy"] = sorted(facing[sid])
        if sid in enemy_in:
            row["enemy_divisions_in_it"] = True
        empty.append(row)
    empty.sort(key=lambda r: (-r["naval_base"], r["state"]))
    out["coast"] = {"coastal_states_held": len(coastal), "with_none_of_your_divisions": len(empty),
                    "states": empty[:COAST_ROWS], "more": max(0, len(empty) - COAST_ROWS)}

    # reserves: own divisions not on a front line and not in battle (save positions)
    rear = Counter()
    in_battle = 0
    for d in pic.own:
        if d.key and d.key in fighting:
            in_battle += 1
            continue
        if d.state is None or int(d.state) in on_line:
            continue
        rear[int(d.state)] += 1
    where = [{"state": s, "name": name_of(s), "divisions": n,
              **({"coastal": True} if is_coastal(layer, s) else {})}
             for s, n in sorted(rear.items(), key=lambda kv: (-kv[1], kv[0]))]
    reserves: dict = {"source": f"save of {save_date}", "divisions_total": len(pic.own),
                      "not_on_a_front_line": sum(rear.values()), "in_battle": in_battle,
                      "where": where[:RESERVE_ROWS], "more_states": max(0, len(where) - RESERVE_ROWS)}
    if use_live:
        total = getattr(getattr(live, "numbers", None), "divisions", None)
        on_now = sum(int(r.own) for r in live_rows.values())
        reserves["live"] = {"source": f"div lines of {live_date}", "divisions_on_front_states": on_now}
        if total is not None:
            reserves["live"]["divisions_total"] = int(total)
            reserves["live"]["not_on_front_states"] = max(0, int(total) - on_now)
    out["reserves"] = reserves

    # fronts: per enemy, own states on that line and the own divisions in each, fewest first
    seen = {str(t).upper(): len(v) for t, v in (getattr(pic, "contact", {}) or {}).items()}
    fronts = []
    for enemy in sorted({e for foes in facing.values() for e in foes}):
        states = sorted((s for s, foes in facing.items() if enemy in foes), key=lambda s: (own_in(s), s))
        rows = [{"state": s, "name": name_of(s), "your_divisions": own_in(s),
                 "source": source(s)} for s in states]
        theirs = sorted(((s, own_in(s)) for s, c in control.items() if c == enemy and own_in(s)),
                        key=lambda kv: (-kv[1], kv[0]))
        fronts.append({"enemy": enemy, "your_front_states": len(states),
                       "your_divisions": sum(r["your_divisions"] for r in rows),
                       "states_with_none": sum(1 for r in rows if not r["your_divisions"]),
                       "your_divisions_in_their_land": sum(n for _s, n in theirs),
                       "in_their_land": [{"state": s, "name": name_of(s), "your_divisions": n,
                                          "source": source(s)}
                                         for s, n in theirs[:5]],
                       "enemy_divisions_seen_next_to_you": seen.get(enemy, 0),
                       "states": rows[:FRONT_ROWS], "more": max(0, len(rows) - FRONT_ROWS)})
    out["fronts"] = fronts

    out["reserve_intents"] = [{"id": i.id, "state": i.state, "name": name_of(i.state),
                               "since": i.date or "date unknown"}
                              for i in intents or () if getattr(i, "action", "") == "reserve"]
    out["enemy_navy"] = navy if navy is not None else {"note": "no save text read: not known"}
    out["enemy_navy"] = {**out["enemy_navy"], "not_visible": NOT_VISIBLE}
    return out


# --- enemy navies (fog) ----------------------------------------------------------------------------

_NAVY: dict[tuple, dict] = hooks.per_save({})


def enemy_navy(text: str, me: str, world, index, intel_of, key: tuple | None = None) -> dict:
    """Enemy task forces spotted (air_navy.spotted) and each enemy's ships through fog.show.
    ``world``: the public world (factions and wars, air_navy.sides); ``intel_of(tag)``: the intel
    ledger row for a tag, or None."""
    from . import air_navy as AN
    from . import navair_links as L

    if not text:
        return {"note": "no save text read: not known"}
    data = _NAVY.get(key) if key is not None else None
    if data is None:
        data = AN.picture(text)
        if key is not None:
            hooks.make_room(_NAVY, key)
            _NAVY[key] = data
    provinces, names, sea = AN.region_map(index)
    friends, foes = AN.sides(world, me)
    date = data.get("date") or ""
    spotted = [{"tag": s["tag"], "region": AN._region(s["region"], names),
                "ships": AN.spotted_text(s, date), "how": s["how"]}
               for s in AN.spotted(data, me, friends, foes, provinces, sea)]
    navies = []
    for tag in sorted(foes):
        fleets = [tf for tf in data["fleets"] if tf["tag"] == tag]
        if not fleets:
            continue
        ships = sum(tf["count"] for tf in fleets)
        navies.append({"tag": tag, "ships": L.fog_show("NAVY_SHIP_COUNT", ships, tag, intel_of(tag), date)})
    return {"source": f"save of {date}" if date else "save", "spotted_task_forces": spotted[:20],
            "enemy_ships": navies,
            "note": "ship counts as your intel shows them (??? or a range below full intel); task "
                    "forces only where you or your faction spot them"}


# --- inputs from a page or a view ------------------------------------------------------------------


def _intents(run_dir) -> list:
    if not run_dir:
        return []
    from . import front_intent

    try:
        return front_intent.Book(run_dir).standing()
    except Exception:  # noqa: BLE001 - the intents are extra
        return []


def _name_of(index):
    from . import world as W

    return lambda sid: W._state_name(index, sid)


def _picture(observer, me: str):
    """The own picture the observer already built for this save, else one from its world."""
    memo = getattr(observer, "_pic_memo", None)
    if memo is not None:
        return memo[1]
    world = getattr(observer, "world", None)
    if world is None:
        return None
    from . import world as W

    return W.picture(world, me, {}, getattr(observer, "layer", None))


def _save_key(path) -> tuple | None:
    """(path, mtime, size) of a save file, as hooks.save_stamp names one read from disk (the
    navy cache's key comes from the context: the save its text is, #905); None: not cached."""
    if not path:
        return None
    try:
        from pathlib import Path

        stat = Path(path).stat()
    except OSError:
        return None
    return (str(path), stat.st_mtime, stat.st_size)


def from_page(ctx) -> dict:
    """The facts for a world-tree PageContext (pic, layer, live, run_dir, save_text, intel)."""
    me = str(ctx.tag).upper()
    index = getattr(ctx, "index", None)
    intel = getattr(ctx, "intel", None) or {}
    try:
        text = ctx.save_text
    except Exception:  # noqa: BLE001 - no text: the navy part says so
        text = ""
    navy = enemy_navy(text, me, getattr(ctx, "public", None) or getattr(ctx, "world", None), index,
                      lambda tag: intel.get(tag) if isinstance(intel, dict) else None,
                      key=hooks.save_stamp(ctx)) if text else None
    return facts(me, pic=getattr(ctx, "pic", None) or getattr(ctx, "picture", None),
                 layer=getattr(ctx, "layer", None), live=getattr(ctx, "live", None),
                 intents=_intents(getattr(ctx, "run_dir", None)), name_of=_name_of(index), navy=navy)


@hooks.view(VIEW, "id-less: coastal states you hold with none of your divisions, your divisions "
                  "not on a front line by state, your front states per enemy with your divisions "
                  "in each, and the enemy navies you see; from the newest save only (look "
                  "view=now id=coast for the live counts)")
def coast_view(ctx: hooks.ViewContext, ident: str | None) -> dict:
    observer = getattr(ctx, "observer", None)
    me = str(ctx.tag).upper()
    pic = _picture(observer, me) if observer is not None else None
    if pic is None:
        return {"error": "no save has been read yet (the game autosaves monthly)"}
    from . import fog

    intel = fog.intel_for(me)
    navy = enemy_navy(ctx.text(), me, ctx.world, ctx.index, lambda tag: intel.get(tag),
                      key=hooks.save_stamp(ctx))
    got = facts(me, pic=pic, layer=getattr(observer, "layer", None),
                intents=_intents(getattr(observer, "run_dir", None)), name_of=_name_of(ctx.index),
                navy=navy)
    return {"view": VIEW, "source": "the newest save only: no live div lines in this screen (look "
                                    "view=now id=coast asks the game now)", **got}


# --- the page --------------------------------------------------------------------------------------


def _ids(rows, key="state") -> str:
    return ", ".join(f"{r['name']} ({r[key]})" for r in rows)


def text(f: dict) -> str:
    """The page's Markdown."""
    head = f"# Coasts, reserves and fronts: {f['tag']}"
    if "error" in f:
        return f"{head}\n\n({f['error']})\n"
    dates = f"save of {f['save_date']}" + (f"; live div lines of {f['live_date']} for the states on "
                                             "your fronts" if f.get("live_date") else "")
    out = [head, "", f"As of: {dates}.", ""]
    c = f["coast"]
    out += [f"## Coastal states you hold with none of your divisions: {c['with_none_of_your_divisions']} "
            f"of {c['coastal_states_held']}", ""]
    for r in c["states"]:
        extra = []
        if r["naval_base"]:
            extra.append(f"naval base {r['naval_base']}")
        if r.get("borders_enemy"):
            extra.append("borders " + ", ".join(r["borders_enemy"]))
        if r.get("enemy_divisions_in_it"):
            extra.append("enemy divisions in it")
        extra.append(r["source"])
        out.append(f"- {r['name']} ({r['state']}): " + "; ".join(extra))
    if c["more"]:
        out.append(f"- and {c['more']} more")
    if not c["states"]:
        out.append("- none")
    r = f["reserves"]
    out += ["", f"## Your divisions not on a front line ({r['source']})", "",
            f"{r['not_on_a_front_line']} of {r['divisions_total']} divisions stand in a state that does "
            "not border enemy-held land, is not enemy-held and has no enemy division in it, and are "
            f"not in a battle; {r['in_battle']} are in a battle."]
    live = r.get("live")
    if live:
        line = f"Live ({live['source']}): {live['divisions_on_front_states']} divisions in front states"
        if "divisions_total" in live:
            line += f", {live['not_on_front_states']} of {live['divisions_total']} elsewhere"
        out.append(line + ".")
    out.append("")
    for w in r["where"]:
        coast = " (coastal)" if w.get("coastal") else ""
        out.append(f"- {w['name']} ({w['state']}): {w['divisions']}{coast}")
    if r["more_states"]:
        out.append(f"- and {r['more_states']} more states")
    if f["reserve_intents"]:
        out += ["", "Standing front_intent reserve: " + "; ".join(
            f"{i['name']} ({i['state']}) since {i['since']}" for i in f["reserve_intents"])]
    out += ["", "## Your front states per enemy (your divisions in each, fewest first)", ""]
    for fr in f["fronts"]:
        out.append(f"### {fr['enemy']}: {fr['your_divisions']} divisions in {fr['your_front_states']} "
                   f"states, {fr['states_with_none']} with none; enemy divisions seen next to your "
                   f"land and units: {fr['enemy_divisions_seen_next_to_you']} (save)")
        out += [f"- {s['name']} ({s['state']}): {s['your_divisions']} ({s['source']})" for s in fr["states"]]
        if fr["more"]:
            out.append(f"- and {fr['more']} more states")
        if fr["in_their_land"]:
            out.append(f"- in {fr['enemy']}-held states: {fr['your_divisions_in_their_land']} divisions ("
                       + "; ".join(f"{s['name']} ({s['state']}) {s['your_divisions']}"
                                   for s in fr["in_their_land"]) + ")")
    if not f["fronts"]:
        out.append("- no state of yours borders enemy-held land")
    n = f["enemy_navy"]
    out += ["", f"## Enemy navies ({n.get('source', 'not known')})", ""]
    for s in n.get("spotted_task_forces", []):
        out.append(f"- {s['tag']} task force in {s['region']}: {s['ships']} [{s['how']}]")
    for s in n.get("enemy_ships", []):
        out.append(f"- {s['tag']}: ships {s['ships']}")
    if n.get("note"):
        out.append(f"({n['note']})")
    out.append(f"Not shown: {n['not_visible']}.")
    page = "\n".join(out) + "\n"
    if len(page) > MAX_CHARS:
        page = page[:MAX_CHARS - 40].rsplit("\n", 1)[0] + "\n(page cut to its budget)\n"
    return page


def render(ctx) -> str:
    return text(from_page(ctx))


def _register() -> None:
    try:
        from . import world_file
    except ImportError:  # pragma: no cover
        return
    world_file.register_page(PAGE, render)


_register()


# --- the live look ---------------------------------------------------------------------------------


def live_look(sight, fallback=None) -> dict:
    """``look view=now id=coast``: the save screen (``coast``, its own date) and, asked of the game
    now through world_sight's existing ops: the division total (``country``), the own divisions
    in every front state (``front``), and the save's unguarded coastal states re-asked
    (``states``, up to LIVE_RECHECK of them)."""
    from . import world_sight as WS

    saved = None
    if fallback is not None:
        try:
            saved = fallback(VIEW, None)
        except Exception as exc:  # noqa: BLE001 - the save part is a help, never a crash
            saved = {"error": f"{type(exc).__name__}: {exc}"}
    front = sight.ask("front", {})
    if front.block is None:
        return sight._not_live(front.why, VIEW, None, fallback)
    me = sight.tag
    rows = []
    # #1150: enemy counts cut to what a player sees, as in the front look
    sight._reading = sight._reading_for(front.block.get("date"))

    def seen_foe(f, sid):
        out: dict = {}
        sight._foe(f, sid, out)
        return out.get("enemy") or 0

    for f in front.block["front"]:
        sid = WS._num(f.get("state"))
        rows.append({"state": sid, "controller": str(f.get("ctl") or "").upper(),
                     "own": WS._num(f.get("own")) or 0, "foe": seen_foe(f, sid)})
    on_line = sum(r["own"] for r in rows)
    yours = sorted((r for r in rows if r["controller"] == me), key=lambda r: (r["own"], r["state"] or 0))
    thin = []
    for r in yours[:FRONT_ROWS]:
        row = {"state": r["state"], "your_divisions": r["own"]}
        name = sight._name(r["state"])
        if name:
            row["name"] = name
        if r["foe"]:
            row["enemy_divisions_in_it"] = r["foe"]
        thin.append(row)
    invaded = [{"state": r["state"], **({"name": sight._name(r["state"])} if sight._name(r["state"]) else {}),
                "enemy_divisions_in_it": r["foe"], "your_divisions": r["own"]}
               for r in yours if r["foe"]]
    body: dict = {"view": "now", "id": VIEW,
                  "your_states_with_enemy_divisions_in_them": invaded,
                  "front_states_yours_fewest_first": thin,
                  "front_states_yours": len(yours), "divisions_in_front_states": on_line}
    complete = front.block.get("front_n") is not None and front.block["front_n"] == len(rows)
    if not complete:
        body["front_complete"] = False
    country = sight.ask("country", {"of": me})
    total = None
    if country.block is not None and country.block["countries"]:
        total = WS._num(country.block["countries"][0].get("divs"))
    if total is not None:
        body["divisions_total"] = total
        body["divisions_not_in_front_states"] = max(0, int(total) - on_line)
    else:
        body["divisions_total"] = f"not answered ({country.why or 'no country line'})"
    # the save's empty coasts, asked again now
    listed = []
    if isinstance(saved, dict) and isinstance(saved.get("coast"), dict):
        listed = [r["state"] for r in saved["coast"].get("states", [])]
    if listed:
        ask = listed[:LIVE_RECHECK]
        still, now_held, lost = [], [], []
        answered = 0
        for i in range(0, len(ask), WS.STATES_PER_POST):
            chunk = ask[i:i + WS.STATES_PER_POST]
            got = sight.ask("states", dict(zip(WS._ARG_NAMES, chunk, strict=False)))
            if got.block is None:
                body["coast_recheck_stopped"] = got.why
                break
            for f in got.block["states"]:
                answered += 1
                sid, own = WS._num(f.get("state")), WS._num(f.get("own")) or 0
                if str(f.get("ctl") or "").upper() != me:
                    lost.append(sid)
                elif own:
                    now_held.append({"state": sid, "your_divisions": own})
                else:
                    still.append({"state": sid, **({"name": sight._name(sid)} if sight._name(sid) else {}),
                                  **({"enemy_divisions_in_it": seen_foe(f, sid)}
                                     if WS._num(f.get("vis")) == 1 and WS._num(f.get("foe")) else {})})
        if answered:
            body["coast_with_none_of_your_divisions_now"] = still
            if now_held:
                body["coast_with_your_divisions_now"] = now_held
            if lost:
                body["coast_no_longer_yours"] = lost
        body["coast_rechecked"] = f"{answered} of the save's {len(listed)} listed" + (
            f" (of {saved['coast'].get('with_none_of_your_divisions')} in all)"
            if saved["coast"].get("more") else "")
    out = sight._stamped(body, front.block["date"], front.wall)
    if saved is not None:
        out["save_screen"] = saved
        out["save_screen_note"] = ("as of the newest save (its own date): coastal states, where the "
                                   "divisions off the line stand, enemy navies")
    else:
        out["save_screen_note"] = "no save screen here: look view=coast for coasts and positions"
    return out
