"""The navy page of the world tree (``navy.md``), the navy alerts, and the hourly navy reflex.

**The page** is what a player reads off the naval screens and the naval map, from the newest save
(air_navy.picture, read once per save):

* own fleets and task forces: ships, mission and its regions, where they are, admiral,
  organisation, strength, last battle;
* naval supremacy per sea region (the 1.20 naval supremacy map: the ``region`` block's dominance
  values), as our side's share: our and our faction's dominance against our enemies';
* convoys: our convoys sunk and the enemy convoys we sank, by month (``sunk_convoys_history``,
  only rows where we are the owner or the killer: our own ledger);
* battle reports the game showed us (``naval_combat_result`` with our tag in
  ``shown_to_countries`` or a ship of ours in it): ships sunk on each side;
* enemy task forces we see (air_navy.spotted: spotting levels from the defines; ranges below full
  spotting);
* enemy navies through the intel ledger: fleets, task forces, ships, ships by type, every number
  through ``fog.show`` with the NIntel item it follows (navair_links.FOG_ITEMS); ``???`` when fog
  cannot say. Never an exact foreign number by any other route.
* the levers: every navy order and what it does.

**Alerts** (registered with navair_links.register_detector): own ship lost, a naval battle report,
convoy losses rising, an enemy fleet newly spotted, naval supremacy lost in a region. The hourly
reflex's log lines (``LLMB|v5|an|navy|...``) give the same within the game hour:
``alerts_from_line``.

**The hourly reflex** (``hourly_effect``, the mod's ``llm_bridge_navy_hourly``, called by Track 5's
hourly chain in the LLM country's scope): a ship-loss sensor; the armed ``navy_reflex`` rules
(convoy escort under convoy threat; watch and contest per sea region).
"""

from __future__ import annotations

import re

from . import air_navy as AN
from . import navair_links as L

PAGE = "navy.md"
MAX_CHARS = 12000


def _names(ctx) -> tuple[dict[int, int], dict[int, str], set[int]]:
    return AN.region_map(getattr(ctx, "index", None))


def _region(rid, names) -> str:
    return AN._region(rid, names)


def _intel(ctx, tag: str):
    intel = getattr(ctx, "intel", None) or {}
    return intel.get(tag) if isinstance(intel, dict) else None


def _world(ctx):
    return getattr(ctx, "public", None) or getattr(ctx, "world", None)


def supremacy(data: dict, me: str, friends: set[str], foes: set[str]) -> dict[int, float | None]:
    """Sea region -> our side's share of the naval dominance there (None: nobody contests it),
    for every region where we, a partner or an enemy has any."""
    out: dict[int, float | None] = {}
    for rid, values in data["dominance"].items():
        ours = sum(v for t, v in values.items() if t == me or t in friends)
        theirs = sum(v for t, v in values.items() if t in foes)
        if not ours and not theirs:
            continue
        out[rid] = ours / (ours + theirs) if ours + theirs > 0 else None
    return out


def snapshot(save_text: str, me: str, world, index=None) -> dict:
    """The facts the alerts compare between two saves."""
    data = AN.picture(save_text)
    provinces, names, sea = AN.region_map(index)
    friends, foes = AN.sides(world, me)
    mine = [tf for tf in data["fleets"] if tf["tag"] == me]
    seen = AN.spotted(data, me, friends, foes, provinces, sea)
    convoys_lost: dict[int, int] = {}
    for row in data["sunk_convoys"]:
        if row["owner"] == me:
            convoys_lost[row["month"]] = convoys_lost.get(row["month"], 0) + row["convoys"]
    combats = [c for c in data["combats"] if _ours(c, me)]
    return {"date": data["date"], "ships": sum(tf["count"] for tf in mine),
            "capitals": sum(n for tf in mine for kind, n in tf["ships"].items()
                            if kind in AN.CAPITALS),
            "spotted": {(s["tag"], s["region"]) for s in seen},
            "supremacy": supremacy(data, me, friends, foes), "convoys_lost": convoys_lost,
            "combats": {(c["date"], c["location"]) for c in combats}, "combat_rows": combats,
            "names": names}


def _ours(combat: dict, me: str) -> bool:
    ships = combat.get("attacker", []) + combat.get("defender", [])
    return me in combat.get("shown", set()) or any(s["tag"] == me for s in ships)


# --- the page -----------------------------------------------------------------------------------


def render(ctx) -> str:
    me = (getattr(ctx, "tag", "") or "").upper()
    text = getattr(ctx, "save_text", "") or ""
    if not text:
        return f"# Navy ({me})\n\nNo save read yet.\n"
    data = AN.picture(text)
    world = _world(ctx)
    provinces, names, sea = _names(ctx)
    friends, foes = AN.sides(world, me)
    date = data["date"]
    out = [f"# Navy ({me}, save {date})", ""]

    mine = [tf for tf in data["fleets"] if tf["tag"] == me]
    out.append(f"## Your fleets: {len(mine)} task forces, {sum(tf['count'] for tf in mine)} ships")
    for tf in sorted(mine, key=lambda t: -t["count"]):
        admiral = data["admirals"].get(tf["hq"])
        regions = (" in " + ", ".join(_region(r, names) for r in tf["mission_regions"][:4])
                   if tf["mission_regions"] else "")
        out.append(f"- {tf['fleet']} / {tf['name']}: {AN._ships(tf['ships']) or 'no ships'}; "
                   f"{tf['mission']}{regions}; at {AN._where(tf, provinces, names)}"
                   + (f"; admiral {admiral}" if admiral else "")
                   + (f"; org {tf['org']:g}, strength {tf['strength']:g}" if tf["org"] is not None else "")
                   + (f"; last battle {tf['last_combat']}" if tf["last_combat"] else ""))
    if not mine:
        out.append("- no ships")

    sup = supremacy(data, me, friends, foes)
    out += ["", "## Naval supremacy (the naval map: your side's share of the dominance in the region)"]
    if sup:
        for rid, share in sorted(sup.items(), key=lambda kv: (kv[1] is None, kv[1] or 0)):
            band = ("nobody" if share is None else "yours" if share >= 0.6 else
                    "contested" if share >= 0.4 else "the enemy's")
            out.append(f"- {_region(rid, names)}: {'?' if share is None else f'{share:.0%}'} ({band})")
    else:
        out.append("- no sea region where you, your faction or your enemies hold dominance")

    out += ["", "## Convoys (your ledger: by month)"]
    lost: dict[int, dict[str, int]] = {}
    sank: dict[int, dict[str, int]] = {}
    for row in data["sunk_convoys"]:
        if row["owner"] == me:
            lost.setdefault(row["month"], {}).setdefault(row["killer"], 0)
            lost[row["month"]][row["killer"]] += row["convoys"]
        if row["killer"] == me:
            sank.setdefault(row["month"], {}).setdefault(row["owner"], 0)
            sank[row["month"]][row["owner"]] += row["convoys"]
    months = sorted(set(lost) | set(sank))[-4:]
    for m in months:
        bits = []
        if lost.get(m):
            bits.append(f"lost {sum(lost[m].values())} ("
                        + ", ".join(f"{n} to {t}" for t, n in sorted(lost[m].items())) + ")")
        if sank.get(m):
            bits.append(f"sank {sum(sank[m].values())} ("
                        + ", ".join(f"{n} of {t}" for t, n in sorted(sank[m].items())) + ")")
        out.append(f"- {AN.month_label(m)}: " + "; ".join(bits))
    if not months:
        out.append("- no convoy sunk either way")

    combats = [c for c in data["combats"] if _ours(c, me)]
    out += ["", "## Battle reports shown to you"]
    for c in combats[-8:]:
        rid = provinces.get(c["location"])
        parts = []
        for side in ("attacker", "defender"):
            ships = c.get(side, [])
            if not ships:
                continue
            tags = sorted({s["tag"] for s in ships})
            sunk = [s["name"] or s["kind"] for s in ships if s["sunk"]]
            parts.append(f"{side} {'/'.join(tags)} {len(ships)} ships"
                         + (f", sunk: {', '.join(sunk[:6])}" + (" ..." if len(sunk) > 6 else "")
                            if sunk else ", none sunk"))
        where = _region(rid, names) if rid else f"province {c['location']}"
        out.append(f"- {c['date']} at {where}: " + "; ".join(parts))
    if not combats:
        out.append("- none in the save")

    seen = AN.spotted(data, me, friends, foes, provinces, sea)
    out += ["", "## Enemy task forces you see (spotting by you and your faction)"]
    for s in seen[:30]:
        out.append(f"- {s['tag']} in {_region(s['region'], names)}: {AN.spotted_text(s, date)} "
                   f"[{s['how']}]")
    if not seen:
        out.append("- none spotted")
    out.append("(exact only at full spotting or as a battle report you got lists it; a surface "
               "force in a sea region you patrol or search from the air is a low spot: ship-count "
               "ranges as the game shows them; submarines only spotted or in a report)")

    out += ["", "## Enemy navies (intel ledger; ??? = the game shows nothing at your intel)"]
    for tag in sorted(foes):
        fleets = [tf for tf in data["fleets"] if tf["tag"] == tag]
        if not fleets:
            continue
        intel = _intel(ctx, tag)
        ships = sum(tf["count"] for tf in fleets)
        by_type: dict[str, int] = {}
        for tf in fleets:
            for kind, n in tf["ships"].items():
                by_type[kind] = by_type.get(kind, 0) + n
        n_fleets = len({tf["fleet"] for tf in fleets})
        line = (f"- {tag}: ships {L.fog_show('NAVY_SHIP_COUNT', ships, tag, intel, date)}, "
                f"task forces {L.fog_show('NAVY_TASKFORCE_COUNT', len(fleets), tag, intel, date)}, "
                f"fleets {L.fog_show('NAVY_FLEET_COUNT', n_fleets, tag, intel, date)}")
        if L.fog_allowed("NAVY_SHIP_TYPE_COUNT", intel):
            line += "; by type: " + ", ".join(
                f"{k.replace('_', ' ')} {L.fog_show('NAVY_SHIP_TYPE_COUNT', n, tag, intel, date)}"
                for k, n in sorted(by_type.items()))
        out.append(line)

    out += ["", "## Levers (orders; each reaches the game within the hour through the live channel, "
            "or with the next plan install)",
            "- naval_mission_priority {mission, level more|less|clear}: how readily the navy takes "
            "patrol / convoy_escort / strike_force / convoy_raiding / mines / invasion support",
            "- naval_invasion_priority {level, region?}; invasion_sea_control {level}",
            "- coast_defense {region, level}; naval_blockade {target, region, level} (plan install)",
            "- navy_reflex {kind convoy_escort|contest|watch, region?, on}: hourly rules the mod "
            "runs without waiting for you",
            "- set_region_order / steer_navy: naval dominance, convoy raiding regions and targets, "
            "strike force home base",
            "- not reachable by script: creating, splitting or merging task forces, refit and repair "
            "(the AI does them)"]
    page = "\n".join(out) + "\n"
    if len(page) > MAX_CHARS:
        page = page[:MAX_CHARS - 40].rsplit("\n", 1)[0] + "\n(page cut to its budget)\n"
    return page


L.register_page(PAGE, render)


# --- alerts -------------------------------------------------------------------------------------


def _snap(ctx) -> dict | None:
    text = getattr(ctx, "save_text", "") if ctx is not None else ""
    if not text:
        return None
    from . import readings

    me, world, index = (ctx.tag or "").upper(), _world(ctx), getattr(ctx, "index", None)
    # A save's snapshot is kept until the save after it has been compared (readings.kept). The
    # sides are this build's world's (the log can begin or end a war), so they go in by value.
    friends, foes = AN.sides(world, me)
    return readings.kept(text, "navy_page.snapshot", lambda: snapshot(text, me, world, index),
                         me, frozenset(friends), frozenset(foes), objects=(index,))


def detect(prev_ctx, ctx) -> list:
    """Navy alerts between two saves (the newer is ``ctx``)."""
    if prev_ctx is None or ctx is None:
        return []
    before, after = _snap(prev_ctx), _snap(ctx)
    if before is None or after is None:
        return []
    me = (ctx.tag or "").upper()
    date = after["date"]
    names = after["names"]
    out = []
    if after["ships"] < before["ships"]:
        lost = before["ships"] - after["ships"]
        caps = max(0, before.get("capitals", 0) - after.get("capitals", 0))
        big = caps > 0 or _big_loss(lost, before["ships"])
        out.append(L.make_alert("ship_lost", 2 if big else 1, me,
                                f"{lost} of your ships gone since {before['date']} "
                                f"({before['ships']} -> {after['ships']})"
                                + (f", {caps} of them capital ships" if caps else ""), date,
                                f"ship_lost:{me}:{date}"))
    for c in after["combat_rows"]:
        if (c["date"], c["location"]) in before["combats"]:
            continue
        own_sunk = sum(1 for side in ("attacker", "defender") for s in c.get(side, [])
                       if s["tag"] == me and s["sunk"])
        out.append(L.make_alert("naval_battle", 2 if own_sunk else 1, me,
                                f"naval battle {c['date']} at province {c['location']}: "
                                f"{own_sunk} of your ships sunk", date,
                                f"naval_battle:{me}:{c['date']}:{c['location']}"))
    if after["convoys_lost"]:
        month = max(after["convoys_lost"])
        now = after["convoys_lost"][month]
        was = before["convoys_lost"].get(month, 0)
        if now - was >= 5:
            out.append(L.make_alert("convoy_losses", 2 if now - was >= 20 else 1, me,
                                    f"{now - was} more convoys sunk in {AN.month_label(month)} "
                                    f"({now} this month)", date, f"convoy_losses:{me}:{month}:{now}"))
    for tag, rid in sorted(after["spotted"] - before["spotted"], key=lambda x: (x[0], x[1] or 0)):
        out.append(L.make_alert("enemy_fleet_spotted", 2, me,
                                f"{tag} task force spotted in {_region(rid, names)}", date,
                                f"enemy_fleet_spotted:{me}:{tag}:{rid}:{date}"))
    for rid, share in after["supremacy"].items():
        old = before["supremacy"].get(rid)
        if old is not None and share is not None and old >= 0.5 > share:
            out.append(L.make_alert("naval_supremacy_lost", 2, me,
                                    f"naval supremacy lost in {_region(rid, names)}: "
                                    f"{old:.0%} -> {share:.0%}", date,
                                    f"naval_supremacy_lost:{me}:{rid}:{date}"))
    return out


L.register_detector(detect)

#: ``LLMB|v5|an|navy|lost|tag=SOV|ships=12|was=14`` and the reflex / control lines.
_LINE = re.compile(r"LLMB\|v\d+\|an\|navy\|(?P<kind>[a-z_]+)\|(?P<rest>[^\r\n]*)")


def _fields(rest: str) -> dict[str, str]:
    return dict(part.split("=", 1) for part in rest.split("|") if "=" in part)


#: ship losses that wake the model on their own (#849, like #744's planes): this many ships at once,
#: or this share of the navy; a capital ship (air_navy.CAPITALS) wakes whatever the count
SHIP_WAKE = 3
SHIP_WAKE_SHARE = 0.25


def _big_loss(lost: int, was: int) -> bool:
    return lost >= SHIP_WAKE or lost >= SHIP_WAKE_SHARE * max(was, 1)


def alerts_from_line(line: str, me: str, game_date: str = "") -> list:
    """Alerts from one hourly navy line of game.log (the reflex layer's sensors), for ``me``."""
    m = _LINE.search(line)
    if not m:
        return []
    f = _fields(m.group("rest"))
    if f.get("tag", "").upper() != me.upper():
        return []
    kind = m.group("kind")
    if kind == "lost":
        try:
            lost = int(float(f["was"])) - int(float(f["ships"]))
        except (KeyError, ValueError):
            return []
        try:
            was = int(float(f["was"]))
        except ValueError:
            was = lost
        # one hour's line has no ship types: only a big hour wakes; a capital ship lost wakes at
        # the next save (``detect``), the rest is news (#849)
        return [L.make_alert("ship_lost", 2 if _big_loss(lost, was) else 1, me,
                             f"{lost} ship(s) lost within the hour "
                             f"({f['was']} -> {f['ships']})", game_date,
                             f"ship_lost_h:{me}:{game_date}:{f['ships']}")]
    if kind == "ctl":
        who = "the enemy now controls" if f.get("enemy") == "yes" else (
            "you now control" if f.get("ours") == "yes" else "control changed in")
        return [L.make_alert("naval_control", 2, me, f"{who} sea region {f.get('region')}",
                             game_date, f"naval_control:{me}:{f.get('region')}:{game_date}:"
                             f"{f.get('enemy')}{f.get('ours')}")]
    if kind == "reflex":
        return [L.make_alert("navy_reflex", 1, me, f"reflex {f.get('kind')} fired"
                             + (f" in region {f['region']}" if f.get("region") else "")
                             + f" (on={f.get('on')})", game_date,
                             f"navy_reflex:{me}:{f.get('kind')}:{f.get('region')}:{game_date}:"
                             f"{f.get('on')}")]
    return []


# --- the hourly reflex (mod file llm_bridge_navy.txt) ------------------------------------------


def _ctl_block(rid: str) -> list[str]:
    """Watch one sea region: log each change of control; with contest armed, seek dominance."""
    up = AN.contest_up_flag(rid)
    log = f"LLMB|v5|an|navy|ctl|tag=[THIS.GetTag]|region={rid}"
    return [
        f"\tif = {{ limit = {{ has_country_flag = llmb_navy_reflex_watch_{rid} }}",
        f"\t\tif = {{ limit = {{ has_enemy_naval_control = {rid} NOT = {{ has_country_flag = "
        f"llmb_navy_enemy_ctl_{rid} }} }}",
        f"\t\t\tset_country_flag = llmb_navy_enemy_ctl_{rid}",
        f'\t\t\tlog = "{log}|enemy=yes"',
        "\t\t}",
        f"\t\tif = {{ limit = {{ NOT = {{ has_enemy_naval_control = {rid} }} has_country_flag = "
        f"llmb_navy_enemy_ctl_{rid} }}",
        f"\t\t\tclr_country_flag = llmb_navy_enemy_ctl_{rid}",
        f'\t\t\tlog = "{log}|enemy=no"',
        "\t\t}",
        # contest: on while armed and the enemy holds the region (also when armed after it took
        # it), off when the enemy loses it; its own flag and block, never the model's steer flags
        f"\t\tif = {{ limit = {{ has_country_flag = llmb_navy_reflex_contest_{rid} has_enemy_naval_control = "
        f"{rid} NOT = {{ has_country_flag = {up} }} }}",
        f"\t\t\tset_country_flag = {up}",
        f'\t\t\tlog = "LLMB|v5|an|navy|reflex|tag=[THIS.GetTag]|kind=contest|region={rid}|on=yes"',
        "\t\t}",
        f"\t\tif = {{ limit = {{ has_country_flag = {up} NOT = {{ has_enemy_naval_control = {rid} }} }}",
        f"\t\t\tclr_country_flag = {up}",
        f'\t\t\tlog = "LLMB|v5|an|navy|reflex|tag=[THIS.GetTag]|kind=contest|region={rid}|on=no"',
        "\t\t}",
        f"\t\tif = {{ limit = {{ has_naval_control = {rid} NOT = {{ has_country_flag = "
        f"llmb_navy_our_ctl_{rid} }} }}",
        f"\t\t\tset_country_flag = llmb_navy_our_ctl_{rid}",
        f'\t\t\tlog = "{log}|ours=yes"',
        "\t\t}",
        f"\t\tif = {{ limit = {{ NOT = {{ has_naval_control = {rid} }} has_country_flag = "
        f"llmb_navy_our_ctl_{rid} }}",
        f"\t\t\tclr_country_flag = llmb_navy_our_ctl_{rid}",
        f'\t\t\tlog = "{log}|ours=no"',
        "\t\t}",
        "\t}",
    ]


def hourly_effect(sea: list[str]) -> str:
    """``llm_bridge_navy_hourly``: run every game hour in the LLM country's scope."""
    out = [
        "# GENERATED by src/hoi4_harness/navy_page.py (air_navy.static_files) from the playset's sea",
        "# regions. Do not edit by hand. Track 9a's hourly navy reflexes and sensors.",
        "#",
        "# Called by Track 5's hourly chain as `llm_bridge_navy_hourly = yes` in the scope of each LLM",
        "# country. Every token is documented in the game's documentation/*.md:",
        "#   if effects_documentation.md:4678, log :4803, set_variable :7890, set_temp_variable :7822,",
        "#   set_country_flag :6732, clr_country_flag :2793;",
        "#   check_variable triggers_documentation.md:2136, has_variable :5042, has_country_flag :3660,",
        "#   convoy_threat :2364, has_enemy_naval_control :3841, has_naval_control :4429, not :6648;",
        "#   num_ships dynamic_variables_documentation.md:684.",
        "# Lines: LLMB|v5|an|navy|lost (ships fewer than at the last line), |reflex (an armed reflex",
        "# acted), |ctl (naval control of a watched sea region changed). navy_page.alerts_from_line.",
        "",
        "llm_bridge_navy_hourly = {",
        "\t# Ship-loss sensor: the count at the last line is the base; a loss prints, a gain moves",
        "\t# the base up silently.",
        "\tset_temp_variable = { llmb_nv_now = num_ships }",
        "\tif = { limit = { has_variable = llmb_nv_base check_variable = { llmb_nv_now < llmb_nv_base } }",
        '\t\tlog = "LLMB|v5|an|navy|lost|tag=[THIS.GetTag]|ships=[?llmb_nv_now]|was=[?llmb_nv_base]"',
        "\t}",
        "\tset_variable = { llmb_nv_base = llmb_nv_now }",
        "",
        f"\t# Convoy escort reflex: over {AN.ESCORT_ON:g} convoy threat raise convoy escort, under "
        f"{AN.ESCORT_OFF:g} let it go.",
        "\tif = { limit = { has_country_flag = llmb_navy_reflex_convoy_escort }",
        f"\t\tif = {{ limit = {{ NOT = {{ has_country_flag = llmb_navy_reflex_escort_up }} "
        f"convoy_threat > {AN.ESCORT_ON:g} }}",
        "\t\t\tset_country_flag = llmb_navy_reflex_escort_up",
        '\t\t\tlog = "LLMB|v5|an|navy|reflex|tag=[THIS.GetTag]|kind=convoy_escort|on=yes"',
        "\t\t}",
        f"\t\tif = {{ limit = {{ has_country_flag = llmb_navy_reflex_escort_up convoy_threat < "
        f"{AN.ESCORT_OFF:g} }}",
        "\t\t\tclr_country_flag = llmb_navy_reflex_escort_up",
        '\t\t\tlog = "LLMB|v5|an|navy|reflex|tag=[THIS.GetTag]|kind=convoy_escort|on=no"',
        "\t\t}",
        "\t}",
        "",
        "\t# Watched sea regions (navy_reflex watch / contest).",
    ]
    for rid in sea:
        out += _ctl_block(str(rid))
    out += ["}", ""]
    return "\n".join(out)
