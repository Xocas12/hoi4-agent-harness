"""The air page of the world tree (``air.md``), the air alerts, and the hourly air sensor.

**The page** is what a player reads off the air screens and the air map, from the newest save
(air_navy.picture):

* own wings by strategic region: planes, type, mission, flying or not, mission efficiency; idle
  planes by type; what each plane type can fly;
* the air map's colour over each region our wings fly in (airsup.estimate: fighters on
  superiority/interception, ours and our faction's against our enemies', as a band only);
* air bases: planes stationed against capacity (overloaded bases fly less);
* enemy air activity we met: our country's own air combat record (``strategic_air`` /
  ``combat_history``: the enemy wings our wings fought, per region, in the last 7 days). That is
  the combat report the game shows us, never a look at the enemy's order of battle;
* enemy air forces through the intel ledger: wings and wings by type through ``fog.show``
  (``AIR_AIRWING_COUNT``, ``AIR_WING_TYPE_COUNT``); ``???`` when fog cannot say;
* the levers.

**Alerts**: air superiority lost over a region we fly in, planes lost, a base overloaded, a new
enemy air mission met (strategic bombing first). The hourly sensor lines
(``LLMB|v5|an|air|lost``) give plane losses within the game hour: ``alerts_from_line``.

**The hourly sensor** (``hourly_effect``, the mod's ``llm_bridge_air_hourly``). Air missions have
no reflex rule: script cannot read a region's air superiority (no trigger), and the AI re-plans
its wings every 4 days anyway; ``air_mission`` steers the region weights it plans with.
"""

from __future__ import annotations

import re

from . import air_navy as AN
from . import airsup
from . import navair_links as L

PAGE = "air.md"
MAX_CHARS = 12000
#: How far back the combat record counts as "now" (game hours).
CONTACT_HOURS = 7 * 24
#: Plane groups the hourly sensor watches: label -> the airframe archetype passed to
#: ``num_deployed_planes_with_type@<archetype>``. The variable takes an equipment (archetype) name:
#: every vanilla use passes one (common/decisions/ITA.txt:964-991, events/BBA_Italy.txt:1894-1901:
#: small_plane_airframe, small_plane_cas_airframe, small_plane_naval_bomber_airframe,
#: medium_plane_airframe, cv_small_plane_airframe, cv_small_plane_cas_airframe,
#: cv_small_plane_naval_bomber_airframe), and no equipment is named after a type token such as
#: ``fighter``, so ``@fighter`` (the documentation's example, dynamic_variables_documentation.md:
#: 557-558) would read 0. Archetypes: common/units/equipment/plane_airframes.txt:4 (small), :804
#: (cv_small), :1434 (medium), :2307 (large); x_plane_airframes.txt:8, :21, :35, :48 (the CAS and
#: naval bomber duplicates). large_plane_airframe has no vanilla use with this variable.
SENSOR_TYPES = {"fighter": "small_plane_airframe", "cas": "small_plane_cas_airframe",
                "naval_bomber": "small_plane_naval_bomber_airframe",
                "medium_plane": "medium_plane_airframe", "heavy_plane": "large_plane_airframe",
                "carrier_fighter": "cv_small_plane_airframe", "carrier_cas": "cv_small_plane_cas_airframe",
                "carrier_naval_bomber": "cv_small_plane_naval_bomber_airframe"}


def _world(ctx):
    return getattr(ctx, "public", None) or getattr(ctx, "world", None)


def _intel(ctx, tag: str):
    intel = getattr(ctx, "intel", None) or {}
    return intel.get(tag) if isinstance(intel, dict) else None


def bands(data: dict, me: str, friends: set[str], foes: set[str]) -> dict[int, str]:
    """Region -> the air map's band over each region a wing of ours flies an active mission in."""
    for_airsup = {tag: [{**w, "type": AN._AIRSUP_TYPE.get(w["kind"], w["type"]),
                         "mission": ("idle" if not w["active"] else "air_superiority" if AN._flies(
                             w["mission"], ("air superiority", "interception")) else "flying")}
                        for w in rows] for tag, rows in data["air"].items()}
    return {r: airsup.band(s) for r, s in airsup.estimate(for_airsup, me, friends, foes)}


def base_load(data: dict, me: str) -> list[tuple[int, int | None, int, int]]:
    """(base id, state, planes, capacity) for each base our wings sit on."""
    load: dict[int, int] = {}
    for w in data["air"].get(me, []):
        if w.get("base"):
            load[w["base"]] = load.get(w["base"], 0) + int(w.get("planes") or 0)
    out = []
    for base, planes in load.items():
        info = data["base_info"].get(base) or {}
        out.append((base, info.get("state"), planes, int(info.get("capacity") or 0)))
    return sorted(out, key=lambda r: -(r[2] - r[3]))


def contacts(data: dict, me: str, foes: set[str] | None = None) -> dict[int, dict[tuple, int]]:
    """Region -> {(enemy tag, mission): most planes met at once} in the last CONTACT_HOURS."""
    now = AN.date_hours(data["date"]) or 0
    out: dict[int, dict[tuple, int]] = {}
    for rid, rows in data["contacts"](me).items():
        for r in rows:
            if now and now - r["hours"] > CONTACT_HOURS:
                continue
            if foes is not None and foes and r["tag"] not in foes:
                continue
            key = (r["tag"], r["mission"])
            group = out.setdefault(rid, {})
            group[key] = max(group.get(key, 0), r["planes"])
    return out


def snapshot(save_text: str, me: str, world, index=None) -> dict:
    data = AN.picture(save_text)
    friends, foes = AN.sides(world, me)
    _prov, names, _sea = AN.region_map(index)
    return {"date": data["date"], "planes": sum(w["planes"] for w in data["air"].get(me, [])),
            "bands": bands(data, me, friends, foes),
            "contacts": {(rid, tag, mission) for rid, g in contacts(data, me).items()
                         for (tag, mission) in g},
            "overloaded": {b for b, _s, planes, cap in base_load(data, me) if cap and planes > cap},
            "names": names}


# --- the page -----------------------------------------------------------------------------------


def render(ctx) -> str:
    me = (getattr(ctx, "tag", "") or "").upper()
    text = getattr(ctx, "save_text", "") or ""
    if not text:
        return f"# Air force ({me})\n\nNo save read yet.\n"
    data = AN.picture(text)
    world = _world(ctx)
    _prov, names, sea = AN.region_map(getattr(ctx, "index", None))
    friends, foes = AN.sides(world, me)
    date = data["date"]
    mine = data["air"].get(me, [])
    colour = bands(data, me, friends, foes)
    out = [f"# Air force ({me}, save {date})", "",
           f"## Your wings: {len(mine)} wings, {sum(w['planes'] for w in mine)} planes"]
    # region -> label -> [planes, planes x efficiency, planes with an efficiency, wings]
    by_region: dict[int, dict[str, list]] = {}
    idle: dict[str, int] = {}
    for w in mine:
        if w["mission"] == "idle" or not w["region"]:
            idle[w["type"]] = idle.get(w["type"], 0) + w["planes"]
            continue
        label = f"{w['type']} {w['mission']}" + ("" if w["active"] else " (not flying)")
        acc = by_region.setdefault(w["region"], {}).setdefault(label, [0, 0.0, 0, 0])
        acc[0] += w["planes"]
        acc[3] += 1
        if w.get("efficiency") is not None and w["active"]:
            acc[1] += w["planes"] * w["efficiency"]
            acc[2] += w["planes"]

    def part(label: str, acc: list) -> str:
        eff = f" at {acc[1] / acc[2]:.0f}% efficiency" if acc[2] else ""
        return f"{acc[0]} {label} ({acc[3]} wing{'s' if acc[3] > 1 else ''}{eff})"

    for rid, group in sorted(by_region.items(), key=lambda kv: -sum(a[0] for a in kv[1].values())):
        out.append(f"- {AN._region(rid, names)}{' (sea)' if rid in sea else ''}: "
                   + ", ".join(part(label, acc) for label, acc in
                               sorted(group.items(), key=lambda kv: -kv[1][0]))
                   + f"; air: {colour.get(rid, 'no colour (no active mission here)')}")
    if idle:
        out.append("- idle: " + ", ".join(f"{n} {t}" for t, n in sorted(idle.items())))
    kinds: dict[str, str] = {}
    for w in mine:
        kinds.setdefault(w["type"], w.get("can_fly") or "?")
    if kinds:
        out.append("- can fly: " + "; ".join(f"{t}: {m}" for t, m in sorted(kinds.items())))

    out += ["", "## Air bases (planes / capacity; past capacity a wing flies less)"]
    loads = base_load(data, me)
    for base, state, planes, cap in loads[:12]:
        flag = " OVERLOADED" if cap and planes > cap else ""
        out.append(f"- base {base} (state {state or '?'}): {planes} / {cap or '?'}{flag}")
    if not loads:
        out.append("- no wings on bases")

    met = contacts(data, me, foes)
    out += ["", f"## Enemy air you met (your combat record, last {CONTACT_HOURS // 24} days)"]
    for rid, group in sorted(met.items(), key=lambda kv: -sum(kv[1].values())):
        out.append(f"- {AN._region(rid, names)}: " + ", ".join(
            f"{tag} {n} planes on {mission}" for (tag, mission), n in
            sorted(group.items(), key=lambda kv: -kv[1])[:6]))
    if not met:
        out.append("- no air combat with an enemy")

    out += ["", "## Enemy air forces (intel ledger; ??? = the game shows nothing at your intel)"]
    for tag in sorted(foes):
        rows = data["air"].get(tag, [])
        if not rows:
            continue
        intel = _intel(ctx, tag)
        line = f"- {tag}: wings {L.fog_show('AIR_AIRWING_COUNT', len(rows), tag, intel, date)}"
        if L.fog_allowed("AIR_WING_TYPE_COUNT", intel):
            by_type: dict[str, int] = {}
            for w in rows:
                by_type[w["type"]] = by_type.get(w["type"], 0) + 1
            line += "; wings by type: " + ", ".join(
                f"{t} {L.fog_show('AIR_WING_TYPE_COUNT', n, tag, intel, date)}"
                for t, n in sorted(by_type.items()))
        out.append(line)

    out += ["", "## Levers",
            "- air_mission {mission, region, level more|much_more|avoid|clear}: raises the region "
            "in your AI's air plan (or keeps planes out); the AI flies what the region calls for "
            "with the planes that suit it and re-plans every 4 days. Reaches the game within the "
            "hour through the live channel.",
            "- set_region_order air_superiority {region}: the standing order for the same region "
            "weight as air_mission much_more",
            "- steer_production units / air_balance: the plane mix; steer_spending air_xp",
            "- not reachable: one wing's mission or base by hand (the AI re-plans them), aces "
            "(the game assigns them)"]
    page = "\n".join(out) + "\n"
    if len(page) > MAX_CHARS:
        page = page[:MAX_CHARS - 40].rsplit("\n", 1)[0] + "\n(page cut to its budget)\n"
    return page


L.register_page(PAGE, render)


# --- alerts -------------------------------------------------------------------------------------

_ORDER = {"yours (green)": 2, "contested (yellow)": 1, "ENEMY's (red)": 0}


def _snap(ctx) -> dict | None:
    text = getattr(ctx, "save_text", "") if ctx is not None else ""
    if not text:
        return None
    return snapshot(text, (ctx.tag or "").upper(), _world(ctx), getattr(ctx, "index", None))


def detect(prev_ctx, ctx) -> list:
    if prev_ctx is None or ctx is None:
        return []
    before, after = _snap(prev_ctx), _snap(ctx)
    if before is None or after is None:
        return []
    me = (ctx.tag or "").upper()
    date = after["date"]
    names = after["names"]
    out = []
    for rid, band in after["bands"].items():
        old = before["bands"].get(rid)
        if old in _ORDER and band in _ORDER and _ORDER[band] < _ORDER[old] and band == "ENEMY's (red)":
            out.append(L.make_alert("air_superiority_lost", 2, me,
                                    f"air over {AN._region(rid, names)} turned the enemy's "
                                    f"(was {old})", date, f"air_superiority_lost:{me}:{rid}:{date}"))
    lost = before["planes"] - after["planes"]
    if lost > 0 and (lost >= 100 or lost >= 0.1 * max(before["planes"], 1)):
        out.append(L.make_alert("planes_lost", 2, me,
                                f"{lost} planes fewer since {before['date']} "
                                f"({before['planes']} -> {after['planes']})", date,
                                f"planes_lost:{me}:{date}"))
    for base in sorted(after["overloaded"] - before["overloaded"]):
        out.append(L.make_alert("air_base_overloaded", 1, me, f"air base {base} is over capacity",
                                date, f"air_base_overloaded:{me}:{base}:{date}"))
    for rid, tag, mission in sorted(after["contacts"] - before["contacts"]):
        sev = 2 if "strategic bombing" in mission else 1
        out.append(L.make_alert("enemy_air_mission", sev, me,
                                f"{tag} {mission} met over {AN._region(rid, names)}", date,
                                f"enemy_air_mission:{me}:{rid}:{tag}:{mission}:{date}"))
    return out


L.register_detector(detect)

_LINE = re.compile(r"LLMB\|v\d+\|an\|air\|(?P<kind>[a-z_]+)\|(?P<rest>[^\r\n]*)")


#: One hour's loss that wakes the model on its own: this many planes of a type, or this share of
#: them. Smaller hourly losses are notes, and wake only summed (LossTally).
HOUR_WAKE_PLANES = 100
HOUR_WAKE_SHARE = 0.25
#: Summed hourly losses wake once they reach this many planes, or this share of the most planes
#: the tally saw, within TALLY_DAYS game days (rehearsal 10: "20 planes lost within the hour"
#: woke a planning turn every game day or two of a long air war).
TALLY_PLANES = 150
TALLY_SHARE = 0.15
TALLY_DAYS = 7


def _hour_loss(line: str, me: str) -> tuple[str, int, int] | None:
    """``(type, planes before, planes now)`` of a ``LLMB|v5|an|air|lost`` line of ``me``."""
    m = _LINE.search(line)
    if not m or m.group("kind") != "lost":
        return None
    f = dict(part.split("=", 1) for part in m.group("rest").split("|") if "=" in part)
    if f.get("tag", "").upper() != me.upper():
        return None
    try:
        now, was = int(float(f["planes"])), int(float(f["was"]))
    except (KeyError, ValueError):
        return None
    return f.get("type", "planes"), was, now


def _big(lost: int, was: int) -> bool:
    return lost >= HOUR_WAKE_PLANES or lost >= HOUR_WAKE_SHARE * max(was, 1)


def alerts_from_line(line: str, me: str, game_date: str = "", tally: LossTally | None = None) -> list:
    """The planes-lost alert of one hourly line. A big hour wakes (severity 2); a small one is a
    note (1). With ``tally`` a small hour is added to it, and only the sum crossing its line
    gives an alert (a wake): one per stretch of a long air war, not one per hour."""
    got = _hour_loss(line, me)
    if got is None:
        return []
    what, was, now = got
    lost = was - now
    if lost <= 0:
        return []
    big = _big(lost, was)
    if tally is not None and not big:
        return tally.add(me, what, lost, was, game_date)
    return [L.make_alert("planes_lost", 2 if big else 1, me, f"{lost} {what} lost within the hour "
                         f"({was} -> {now})", game_date, f"planes_lost_h:{me}:{what}:{game_date}:{now}")]


def _day_number(date: str) -> int | None:
    try:
        y, m, d = (int(x) for x in date[:10].split("-"))
    except ValueError:
        return None
    return y * 365 + sum((31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)[:m - 1]) + d


class LossTally:
    """Small hourly plane losses summed over a stretch of game days. ``add`` returns one wake
    alert when the stretch's sum reaches TALLY_PLANES or TALLY_SHARE of the most planes seen in
    it, then starts a new stretch. The sum wakes at most once in TALLY_DAYS: what is lost in
    between is carried to the next wake. A stretch older than TALLY_DAYS that did not reach the
    line starts over."""

    def __init__(self, days: int = TALLY_DAYS, planes: int = TALLY_PLANES,
                 share: float = TALLY_SHARE) -> None:
        self.days, self.planes, self.share = days, planes, share
        self.start: int | None = None
        self.start_date = ""
        self.lost: dict[str, int] = {}
        self.most: dict[str, int] = {}
        self.last_wake: int | None = None

    def _crossed(self) -> bool:
        total, most = sum(self.lost.values()), sum(self.most.values())
        return bool(self.lost) and (total >= self.planes or total >= self.share * max(most, 1))

    def _reset(self, day: int | None, date: str) -> None:
        self.start, self.start_date, self.lost, self.most = day, date, {}, {}

    def add(self, me: str, what: str, lost: int, was: int, game_date: str) -> list:
        day = _day_number(game_date or "")
        if self.start is None:
            self._reset(day, (game_date or "")[:10])
        elif day is not None and day - self.start > self.days and not self._crossed():
            self._reset(day, game_date[:10])
        self.lost[what] = self.lost.get(what, 0) + lost
        self.most[what] = max(self.most.get(what, 0), was)
        if not self._crossed():
            return []
        if day is not None and self.last_wake is not None and day - self.last_wake < self.days:
            return []                   # woke lately: carried to the next wake
        total = sum(self.lost.values())
        parts = ", ".join(f"{n} {kind}" for kind, n in sorted(self.lost.items(), key=lambda x: -x[1]))
        since = self.start_date or game_date
        alert = L.make_alert("planes_lost", 2, me,
                             f"{total} planes lost since {since} ({parts}), hour by hour",
                             game_date, f"planes_lost_sum:{me}:{since}:{game_date}")
        self.last_wake = day
        self._reset(day, (game_date or "")[:10])
        return [alert]


# --- the hourly sensor (mod file llm_bridge_air.txt) --------------------------------------------


def _sensor(var: str, source: str, what: str) -> list[str]:
    """Print when ``source`` fell by 5% or 20 planes from the base; the base follows gains."""
    return [
        f"\tset_temp_variable = {{ {var}_now = {source} }}",
        f"\tif = {{ limit = {{ has_variable = {var}_base check_variable = {{ {var}_now < {var}_base }} }}",
        f"\t\tset_temp_variable = {{ {var}_lost = {var}_base }}",
        f"\t\tsubtract_from_temp_variable = {{ {var}_lost = {var}_now }}",
        f"\t\tset_temp_variable = {{ {var}_cut = {var}_base }}",
        f"\t\tmultiply_temp_variable = {{ {var}_cut = 0.05 }}",
        f"\t\tif = {{ limit = {{ OR = {{ check_variable = {{ {var}_lost > {var}_cut }} "
        f"check_variable = {{ {var}_lost > 19 }} }} }}",
        f'\t\t\tlog = "LLMB|v5|an|air|lost|tag=[THIS.GetTag]|type={what}|planes=[?{var}_now]'
        f'|was=[?{var}_base]"',
        f"\t\t\tset_variable = {{ {var}_base = {var}_now }}",
        "\t\t}",
        "\t}",
        f"\tif = {{ limit = {{ NOT = {{ has_variable = {var}_base }} }} "
        f"set_variable = {{ {var}_base = {var}_now }} }}",
        f"\tif = {{ limit = {{ check_variable = {{ {var}_now > {var}_base }} }} "
        f"set_variable = {{ {var}_base = {var}_now }} }}",
    ]


def hourly_effect() -> str:
    """``llm_bridge_air_hourly``: run every game hour in the LLM country's scope."""
    out = [
        "# GENERATED by src/hoi4_harness/air_page.py (air_navy.static_files). Do not edit by hand.",
        "# Track 9a's hourly air sensor: a line when the country's deployed planes (all, and per",
        "# main type) fall by 5% or 20 planes from the last line. Called by Track 5's hourly chain as",
        "# `llm_bridge_air_hourly = yes` in the scope of each LLM country. Tokens:",
        "#   if effects_documentation.md:4678, log :4803, set_variable :7890, set_temp_variable :7822,",
        "#   subtract_from_temp_variable :8199, multiply_temp_variable :5013;",
        "#   check_variable triggers_documentation.md:2136, has_variable :5042, or :7043, not :6648;",
        "#   num_deployed_planes dynamic_variables_documentation.md:554,",
        "#   num_deployed_planes_with_type@<archetype> :557 (an airframe archetype, as every vanilla use",
        "#   passes: common/decisions/ITA.txt:964-991; air_page.SENSOR_TYPES).",
        "# No reflex rule: no trigger reads a region's air superiority, and the AI re-plans wings",
        "# every 4 days (NAI DAYS_BETWEEN_AIR_PRIORITIES_UPDATE); air_mission steers its region weights.",
        "",
        "llm_bridge_air_hourly = {",
    ]
    out += _sensor("llmb_air", "num_deployed_planes", "planes")
    for label, archetype in SENSOR_TYPES.items():
        out += _sensor(f"llmb_air_{label}", f"num_deployed_planes_with_type@{archetype}", label)
    out += ["}", ""]
    return "\n".join(out)
