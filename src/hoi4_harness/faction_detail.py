"""The faction screen in full: influence, initiative, contribution, manifest and goals (view
``faction_detail``), the faction initiative the AI spends (order ``faction_initiative_priority``),
and the leader's buttons, live while the game runs (#420): add a goal, remove a member, dismantle,
and change a rule (``set_faction_rule``, steered so the game's AI pays the initiative). See "the
faction screen's buttons, live" below.

``world_full.view_faction`` already gives the members, the rules and the goals' status. A
player on the faction screen also sees each member's faction influence (and its sources on
hover), the share that decides who may take the lead, the faction initiative points and the
member's contribution, and what each goal asks for. That is here.

Where it comes from (checked 12-16 on a 1.20 autosave of 1939 and the 1.20 install):

* top-level ``faction={ }`` blocks: ``members`` (the leader first), ``template``, ``ideology``,
  ``rule_status.rules``, ``goal_status`` (``manifest``, ``goals`` with ``status``,
  ``completed_goals``), ``power_projection_from_effects``;
* top-level ``faction_system.countries``: ``{ index=<country index> data={ influence_status
  initiative contribution completed_faction_goals } }``, the index being the country's place in
  ``countries`` (savescan.SaveScan.order). ``influence_status`` holds up to five sources by
  number. Their meaning was read off that save against the defines (``NFactions``) and the
  tooltip's five lines (factions_l_english.yml ``*_INFLUENCE``): 0 war score (steps of 0.1:
  FACTION_INFLUENCE_WAR_SCORE_FACTOR), 1 events and effects, 2 industrial capacity (multiples
  of 5: FACTION_INFLUENCE_INDUSTRIAL_CAPACITY_FACTOR), 3 contribution (equal to the member's
  ``contribution``), 4 the leader's default influence (200: FACTION_INFLUENCE_LEADER_BONUS).
  Sources 0 and 1 are told apart by those steps only; treat their split as likely, the total as
  exact;
* ``common/factions/goals/*.txt``: each goal's ``name``, ``description``, ``category`` and the
  ``completed`` trigger, the manifest's ``is_manifest = yes``; ``common/factions/rules`` for the
  rule names (localisation keys are the rule ids).

Visibility: your own faction in full. Another faction's members, leader, manifest and goals are
on its faction page for anyone (as world_full.view_faction has it); its influence split is not.
"""

from __future__ import annotations

import re
from pathlib import Path

from . import bundle, hooks
from . import savescan as S
from .baked_effects import _marker
from .event_steer import _Doc
from .playset_text import DEFINES, define
from .spirits import _children

SOURCES = {"0": "war score", "1": "events and effects", "2": "industrial capacity",
           "3": "contribution", "4": "faction leader default"}
#: NFactions.BECOME_FACTION_LEADER_INFLUENCE_THRESHOLD in common/defines/00_defines.lua (1.20).
TAKE_LEAD_SHARE = DEFINES["BECOME_FACTION_LEADER_INFLUENCE_THRESHOLD"]
#: NDiplomacy.ASSUME_FACTION_LEADERSHIP_PP_COST and _COOLDOWN_DAYS (00_defines.lua:248, 251, 1.20).
TAKE_LEAD_PP = DEFINES["ASSUME_FACTION_LEADERSHIP_PP_COST"]
TAKE_LEAD_COOLDOWN_DAYS = DEFINES["ASSUME_FACTION_LEADERSHIP_COOLDOWN_DAYS"]
#: What the screen's "Take over faction" asks besides the share (diplomacy_l_english.yml,
#: DIPLOMACY_ASSUME_FACTION_LEADERSHIP_*, 1.20 install; #722).
TAKE_LEAD_ALSO = (f"{TAKE_LEAD_PP} political power",
                  "in all of the current leader's wars",
                  "not capitulated in an ongoing war",
                  "not a subject of another country",
                  f"{TAKE_LEAD_COOLDOWN_DAYS} days since the faction formed or its leader last changed",
                  "whatever the faction's change-leader rule asks (rules above)")


def take_lead_also() -> list[str]:
    """:data:`TAKE_LEAD_ALSO` with this playset's price and wait (#1160)."""
    pp, days = (define(f"ASSUME_FACTION_LEADERSHIP_{k}") for k in ("PP_COST", "COOLDOWN_DAYS"))
    return [f"{pp:g} political power", *TAKE_LEAD_ALSO[1:4],
            f"{days:g} days since the faction formed or its leader last changed", TAKE_LEAD_ALSO[5]]


#: The ids the game's AI spends faction initiative on (common/factions/_documentation.md,
#: "AI Faction Initiative Spending"; used in common/ai_strategy/default.txt).
INITIATIVE_IDS = ("program", "unlock_doctrine_sharing", "unlock_faction_commander")
#: NFactions.FACTION_INITIATIVE_CHANGE_RULE_COST (1.20): what a rule change costs the faction.
RULE_COST = DEFINES["FACTION_INITIATIVE_CHANGE_RULE_COST"]
#: The weights faction_initiative_priority takes (the live op's table: one leaf each).
WEIGHTS = (-50, -10, -5, -2, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 20, 50)

REFUSED = {
    "take_faction_lead": (
        "set_faction_leader skips the faction's change-leader rules and the 40% influence share "
        "the game asks; use steer_spending pp become_faction_leader (the AI does it at the "
        "game's price when the rules let it)"),
    "faction_goal_slot": "add_faction_goal_slot gives a slot the game never sells",
    "create_faction": (
        "no trigger reads what the game's create-faction button asks, so an effect could make a "
        "faction a player could not; set_ai_directive ally steers the game's AI, which creates "
        "or joins a faction itself, at its price (steered, not verified live)"),
    "invite_to_faction": (
        "add_to_faction skips the invited country's answer; set_ai_directive ally steers the "
        "game's AI, which invites itself and the other side answers (steered)"),
}


def _goals(index) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for path in S.files(index, "common/factions/goals"):
        text = S.read(path)
        try:
            doc = _Doc(text, strict=False)
        except ValueError:
            continue
        for goal, a, b in _children(doc, -1, len(text)):
            out[goal] = {"name": doc.value(a + 1, b, "name") or goal,
                         "description": doc.value(a + 1, b, "description") or "",
                         "category": doc.value(a + 1, b, "category") or (
                             "manifest" if doc.value(a + 1, b, "is_manifest") == "yes" else ""),
                         "completed": S.inner(doc, a, b, "completed", 600),
                         "on_complete": S.inner(doc, a, b, "complete_effect", 400)}
    return out


def _templates(index) -> dict[str, str]:
    """faction template id -> its ``name`` (a localisation key, or the name itself)."""
    out: dict[str, str] = {}
    for path in S.files(index, "common/factions/templates"):
        text = S.read(path)
        try:
            doc = _Doc(text, strict=False)
        except ValueError:
            continue
        for template, a, b in _children(doc, -1, len(text)):
            out[template] = doc.value(a + 1, b, "name") or template
    return out


def _goal_names(index, ids) -> dict[str, str]:
    defs = S.cached(index, "faction_goals", _goals) if index is not None else {}
    keys = {defs.get(g, {}).get("name", g) for g in ids}
    names = S.loc(index, keys) if index is not None else {}
    return {g: S.clean(names.get(defs.get(g, {}).get("name", g), "")) or g for g in ids}


def _members_data(scan: S.SaveScan) -> dict[str, dict]:
    """tag -> its ``faction_system`` entry (influence by source, initiative, contribution)."""
    system = scan.top("faction_system") or {}
    out = {}
    for entry in S.items(system.get("countries")):
        if not isinstance(entry, dict):
            continue
        tag = scan.tag_of(entry.get("index"))
        data = entry.get("data") if isinstance(entry.get("data"), dict) else {}
        if not tag:
            continue
        sources = {}
        for src in S.items(data.get("influence_status")):
            if isinstance(src, dict) and str(src.get("index")) in SOURCES:
                sources[SOURCES[str(src.get("index"))]] = round(S.num(src.get("data")), 1)
        out[tag] = {"sources": sources, "total": round(sum(sources.values()), 1),
                    "initiative": round(S.num(data.get("initiative")), 2),
                    "contribution": round(S.num(data.get("contribution")), 1),
                    "completed_goals": [str(g) for g in S.items(data.get("completed_faction_goals"))
                                        if isinstance(g, str)],
                    "member_upgrades": [str(u) for u in S.items(data.get("member_upgrades"))
                                        if isinstance(u, str)]}
    return out


def _faction_of(scan: S.SaveScan, tag: str) -> dict | None:
    for block in scan.tops("faction"):
        members = [str(m) for m in S.items(block.get("members")) if isinstance(m, str)]
        if tag in members:
            return {**block, "_members": members}
    return None


def view(scan: S.SaveScan, index, me: str, ident: str | None) -> dict:
    if ident and not scan.has_country(ident.upper()):
        defs = S.cached(index, "faction_goals", _goals) if index is not None else {}
        if ident in defs:
            d = defs[ident]
            names = S.loc(index, {d["name"], d["description"]})
            return {"view": "faction_detail", "goal": ident,
                    "name": S.clean(names.get(d["name"], "")) or ident, "category": d["category"],
                    "description": S.cut(S.clean(names.get(d["description"], "")), 500),
                    "done_when": d["completed"] or "(no completion trigger: never completes)",
                    "on_complete": d["on_complete"]}
        return {"error": f"no country {ident!r} in the last save and no faction goal of that id"}
    tag = (ident or me).upper()
    faction = _faction_of(scan, tag)
    if faction is None:
        return {"view": "faction_detail", "country": tag, "faction": None,
                "note": f"{tag} is in no faction"}
    members = faction["_members"]
    status = faction.get("goal_status") if isinstance(faction.get("goal_status"), dict) else {}
    manifest = str(status.get("manifest", ""))
    goals = [g for g in S.items(status.get("goals")) if isinstance(g, dict) and g.get("goal")
             and str(g.get("goal")) != manifest]
    completed = [str(g) for g in S.items(status.get("completed_goals")) if isinstance(g, str)]
    ids = [str(g["goal"]) for g in goals] + completed + ([manifest] if manifest else [])
    names = _goal_names(index, ids)
    defs = S.cached(index, "faction_goals", _goals) if index is not None else {}
    rules = [str(r) for r in S.items((faction.get("rule_status") or {}).get("rules"))
             if isinstance(r, str)]
    rule_names = S.loc(index, rules) if index is not None else {}
    template = str(faction.get("template", ""))
    key = (S.cached(index, "faction_templates", _templates) if index is not None else {}).get(template)
    name = (S.name_of(index, key, key) if key else "") or template.replace("faction_template_", "")
    out = {"view": "faction_detail", "country": tag,
           "faction": str(faction.get("name") or "") or name,
           "ideology": faction.get("ideology"), "leader": members[0] if members else None,
           "members": members,
           "manifest": {"id": manifest, "name": names.get(manifest, manifest)} if manifest else None,
           "goals": [{"id": str(g["goal"]), "name": names.get(str(g["goal"])),
                      "category": defs.get(str(g["goal"]), {}).get("category", ""),
                      "status": g.get("status")} for g in goals],
           "completed_goals": [names.get(g, g) for g in completed],
           "rules": [S.clean(rule_names.get(r, "")) or r for r in rules],
           "power_projection_from_effects": S.num(faction.get("power_projection_from_effects"))}
    if me not in members:
        out["note"] = ("you are not a member: the members' influence, initiative and contribution "
                       "are on the faction screen of its members only")
        return out
    data = _members_data(scan)
    total = sum(data.get(m, {}).get("total", 0.0) for m in members) or 0.0
    ranked = sorted(members, key=lambda m: -data.get(m, {}).get("total", 0.0))
    rows = []
    for rank, member in enumerate(ranked, 1):
        d = data.get(member, {})
        share = d.get("total", 0.0) / total if total > 0 else 0.0
        row = {"tag": member, "influence": d.get("total", 0.0), "share_pct": round(100 * share, 1),
               "rank": rank}
        if member == me or len(rows) < 6:
            row["sources"] = d.get("sources", {})
            row["initiative"] = d.get("initiative", 0.0)
            row["contribution"] = d.get("contribution", 0.0)
        rows.append(row)
    mine = next(r for r in rows if r["tag"] == me)
    out["influence"] = rows[:12] + ([mine] if mine not in rows[:12] else [])
    out["you"] = {"rank": mine["rank"], "share_pct": mine["share_pct"], "lead": members[0] == me,
                  "take_lead_needs_share_pct": round(
                      100 * define("BECOME_FACTION_LEADER_INFLUENCE_THRESHOLD"))}
    if members[0] != me:
        out["you"]["take_lead_also_needs"] = take_lead_also()
    out["orders"] = {
        "faction_initiative_priority": "weights what the game's AI spends your faction "
                                       "initiative on: " + ", ".join(INITIATIVE_IDS),
        "add_faction_goal": "as leader, adds a goal to a free slot of its term (live)",
        "kick_from_faction": "as leader, removes a member the dismissal rules let go (live)",
        "dismantle_faction": ("as leader, dismantles a faction that holds nobody but you "
                              "and your subjects (live; confirm: true)"),
        "set_faction_rule": "as leader, makes the game's AI change a rule, at its price of "
                            f"{define('FACTION_INITIATIVE_CHANGE_RULE_COST'):g} "
                            "faction initiative (steered, live)",
        **{k: f"refused: {v}" for k, v in REFUSED.items()}}
    return out


@hooks.view("faction_detail", "your faction in full as its screen shows it: each member's "
                              "influence (share, rank and sources), initiative and contribution, "
                              "the manifest and goals by name; id=TAG: that country's faction "
                              "(influence only if it is yours); id=faction goal id: what the goal "
                              "asks and gives")
def faction_detail_view(ctx: hooks.ViewContext, ident: str | None) -> dict:
    scan = S.of(ctx)
    if not scan.text:
        return {"error": "no save has been read yet (the game autosaves monthly)"}
    return view(scan, ctx.index, ctx.tag, ident)


@hooks.order("faction_initiative_priority",
             "Weight what the game's AI spends your faction initiative on (its own choice, at the "
             "game's price): program (joint special project facilities), unlock_doctrine_sharing, "
             "unlock_faction_commander. value: weight, e.g. 10 (the game's own default uses 2-10); "
             "negative to avoid. Runs while you are in a faction.",
             {"type": "object", "properties": {
                 "spend_on": {"type": "string", "enum": list(INITIATIVE_IDS)},
                 "value": {"type": "integer", "enum": list(WEIGHTS)}},
              "required": ["spend_on", "value"]})
def faction_initiative_priority(args: dict, tag: str, index) -> list[str]:
    spend_on = str(args.get("spend_on") or "")
    if spend_on not in INITIATIVE_IDS:
        raise hooks.OrderError(f"spend_on is one of {', '.join(INITIATIVE_IDS)}, got {spend_on!r}")
    try:
        value = float(args.get("value"))
    except (TypeError, ValueError):
        raise hooks.OrderError(f"value is a number, got {args.get('value')!r}") from None
    value = round(value)       # ai_strategy values are whole numbers (a save stores them so)
    if value not in WEIGHTS:
        raise hooks.OrderError(f"value is one of {', '.join(map(str, WEIGHTS))} (the game's own "
                               "weights are 2-10)")
    # the marker inside the guard: the rule's done-flag is set only a week the guard held
    mark = _marker("faction_initiative_priority", {"spend_on": spend_on, "value": value})
    return [f"if = {{ limit = {{ is_in_faction = yes }} add_ai_strategy = {{ type = "
            f"spent_faction_initiative_priority id = {spend_on} value = {value} }} {mark} }}"]




# --- the faction screen's buttons, live (parity audit wave 1e) -------------------------------------
#
# What a faction leader presses on the faction screen, each behind the game's own conditions from
# common/factions (the scopes are in the 1.20 install's common/factions/_documentation.md):
#
# * add a goal: the goal's ``visible`` and ``available`` (ROOT = the faction leader, FROM = the
#   member at the screen: both are this country for its own press), not taken before, and a free
#   slot of its term (NFactions.MAX_NUM_*_TERM_GOALS = 1, plus the faction's
#   goal_status.extra_goal_slots.<term> from add_faction_goal_slot, which only the save says: the
#   post carries it, #486; 1 without it, stricter than the screen, never looser). A human may also
#   replace an unfinished goal for 1 faction initiative (REPLACING_UNFINISHED_FACTION_GOAL_COST);
#   no trigger reads the initiative, so replacing is not offered: the leaf answers 2 until a slot
#   is free;
# * remove a member: while any dismissal rule is active, only a member that meets one of the active
#   rules' ``dismiss_member_trigger`` (dismissal_rules_applicability, factions_l_english.yml);
# * dismantle the faction;
# * change a rule (set_faction_rule): steered. A change costs 1 faction initiative and no trigger
#   reads the initiative, so the set_faction_rule effect (which would make it free) is never used.
#   Each rule's ``ai_will_do`` ("Faction Rules initiative spending priority are scripted in the
#   faction rules themselves", _documentation.md) gets a term read from a variable of the leader
#   (rule_steer_files), and the order sets the variable: the game's AI changes the rule itself,
#   paying the initiative, when it has it and the rule is available.
#
# The live per-country file has a 12 MB budget (#349) and was at 11.8 MB, so the conditions shared
# by every leaf (a term's slot is free, a member may be dismissed) are scripted triggers in the
# committed mod (mod_texts, llm_bridge_faction_triggers.txt), and the leaves only call them. The
# mailbox's tables start with the 1.20 ids below (their rows never move); a goal or rule a mod
# adds follows them, read from the installed effects file when the ops are collected
# (FactionListOp, #1099 audit). A test compares the 1.20 ids with the install when it is there.

#: The 1.20 goals the faction screen offers, by term (common/factions/goals; a test compares them
#: with the install when it is there).
GOAL_TERMS_120: dict[str, tuple[str, ...]] = {
    "short_term": (
        "faction_goal_a_great_fortress", "faction_goal_an_armored_fist",
        "faction_goal_an_infantry_army", "faction_goal_building_up_guam",
        "faction_goal_coastal_security", "faction_goal_convoy_sufficiency",
        "faction_goal_develop_baku_oil_fields", "faction_goal_develop_chinese_metals",
        "faction_goal_develop_curacao_oil", "faction_goal_develop_guyanan_bauxite",
        "faction_goal_develop_indonesian_riches", "faction_goal_develop_iraqi_oil",
        "faction_goal_develop_lappland_metals", "faction_goal_develop_malayan_riches",
        "faction_goal_develop_mexican_oil", "faction_goal_develop_persian_oil",
        "faction_goal_develop_ploiesti_oil_fields", "faction_goal_develop_suriname_bauxite",
        "faction_goal_develop_venezuelan_oil", "faction_goal_ensure_military_r_d",
        "faction_goal_expand_azores_bases", "faction_goal_expand_bahamas_bases",
        "faction_goal_expand_bermuda_bases", "faction_goal_expand_caroline_islands_bases",
        "faction_goal_expand_ceylonese_bases", "faction_goal_expand_cretan_bases",
        "faction_goal_expand_cypriot_bases", "faction_goal_expand_faroese_bases",
        "faction_goal_expand_guadalcanal_bases", "faction_goal_expand_gulf_of_aden_bases",
        "faction_goal_expand_iceland_bases", "faction_goal_expand_maltese_bases",
        "faction_goal_expand_midway_island_bases", "faction_goal_expand_narvik_bases",
        "faction_goal_expand_newfoundland_bases",
        "faction_goal_expand_singapore_naval_base", "faction_goal_expand_trinidad_bases",
        "faction_goal_expand_wake_island_bases", "faction_goal_fortify_bosporus",
        "faction_goal_fortify_danish_belts", "faction_goal_fortify_dardanelles",
        "faction_goal_fortify_gibraltar", "faction_goal_fortify_iwo_jima",
        "faction_goal_fortify_manila_bay", "faction_goal_fortify_okinawa",
        "faction_goal_fortify_panama_canal", "faction_goal_fortify_strait_of_hormuz",
        "faction_goal_fortify_suez_canal", "faction_goal_growing_the_faction",
        "faction_goal_guerilla_expansion", "faction_goal_military_infrastructure",
        "faction_goal_north_subjugated", "faction_goal_one_germany",
        "faction_goal_preemptive_strike_on_fascism", "faction_goal_production_quotas",
        "faction_goal_south_subjugated", "faction_goal_spy_master",
        "faction_goal_stall_the_fascist_threat", "faction_goal_unlock_military",
        "faction_goal_unlock_research", "faction_goal_war_on_communism",
        "faction_goal_war_on_democracy", "faction_goal_west_subjugated"),
    "medium_term": (
        "faction_goal_a_large_faction", "faction_goal_a_military_base",
        "faction_goal_aggressive_defense", "faction_goal_air_superiority",
        "faction_goal_airborne_corps", "faction_goal_control_attu_island",
        "faction_goal_control_azores", "faction_goal_control_bahamas_bases",
        "faction_goal_control_baku_oil_fields", "faction_goal_control_bermuda",
        "faction_goal_control_bosporus", "faction_goal_control_brittany_bases",
        "faction_goal_control_caroline_islands", "faction_goal_control_ceylon",
        "faction_goal_control_chinese_metals", "faction_goal_control_crete",
        "faction_goal_control_curacao_oil", "faction_goal_control_cyprus",
        "faction_goal_control_danish_belts", "faction_goal_control_dardanelles",
        "faction_goal_control_faroe_islands", "faction_goal_control_gibraltar",
        "faction_goal_control_guadalcanal", "faction_goal_control_gulf_of_aden_bases",
        "faction_goal_control_guyanan_bauxite", "faction_goal_control_hawaii",
        "faction_goal_control_iceland", "faction_goal_control_indonesian_riches",
        "faction_goal_control_iraqi_oil", "faction_goal_control_iwo_jima",
        "faction_goal_control_lappland_metals", "faction_goal_control_malayan_riches",
        "faction_goal_control_malta", "faction_goal_control_manila",
        "faction_goal_control_mexican_oil", "faction_goal_control_midway_island",
        "faction_goal_control_narvik", "faction_goal_control_newfoundland_bases",
        "faction_goal_control_okinawa", "faction_goal_control_panama_canal",
        "faction_goal_control_persian_oil", "faction_goal_control_ploiesti_oil_fields",
        "faction_goal_control_singapore", "faction_goal_control_strait_of_hormuz",
        "faction_goal_control_suez_canal", "faction_goal_control_suriname_bauxite",
        "faction_goal_control_the_chinese_capitals",
        "faction_goal_control_the_chinese_coast", "faction_goal_control_trinidad",
        "faction_goal_control_venezuelan_oil", "faction_goal_control_wake_island",
        "faction_goal_convoy_escort_force", "faction_goal_guardians_of_peace",
        "faction_goal_high_seas_fleet", "faction_goal_imperial_glory",
        "faction_goal_indifference_is_a_threat", "faction_goal_industrial_expansion",
        "faction_goal_industrial_research", "faction_goal_marine_corps",
        "faction_goal_mountaineer_corps", "faction_goal_secure_european_continent",
        "faction_goal_secure_north_africa", "faction_goal_secure_the_oil_supply",
        "faction_goal_subjugate_the_faction", "faction_goal_submarine_force",
        "faction_goal_the_arteries_of_trade", "faction_goal_the_greater_game",
        "faction_goal_the_northern_mandate", "faction_goal_the_southern_mandate",
        "faction_goal_the_two_seas", "faction_goal_undo_versailles",
        "faction_goal_undoing_brest_litowsk"),
    "long_term": (
        "faction_goal_align_china", "faction_goal_contain_japanese_expansion_asia",
        "faction_goal_defeat_of_anti_communists", "faction_goal_defeat_of_anti_fascists",
        "faction_goal_defeat_of_communism", "faction_goal_defeat_of_fascism",
        "faction_goal_defeating_our_enemies",
        "faction_goal_disarm_aggression_central_powers",
        "faction_goal_eastern_european_security", "faction_goal_eliminate_the_twin_threats",
        "faction_goal_great_offensive", "faction_goal_industrial_domination",
        "faction_goal_liberate_territory", "faction_goal_no_japanese_in_china",
        "faction_goal_resource_control", "faction_goal_rule_the_waves",
        "faction_goal_secure_chinese_waters", "faction_goal_strategic_bombing_campaign",
        "faction_goal_the_atomic_race", "faction_goal_the_red_tide",
        "faction_goal_war_on_communism_in_asia"),
}
#: The 1.20 rules with an ai_will_do (the ones set_faction_rule can steer).
RULES_120 = (
    "call_to_war_rule_faction_leader_only", "call_to_war_rule_major_only",
    "change_leader_rule_industry", "change_leader_rule_manifest_below_35",
    "change_leader_rule_manpower", "change_leader_rule_never",
    "dismissal_rule_ideology_communist", "dismissal_rule_ideology_democratic",
    "dismissal_rule_ideology_fascist", "dismissal_rule_ideology_not_communism",
    "dismissal_rule_ideology_not_democratic", "dismissal_rule_offensive_war",
    "dismissal_rule_world_tension", "faction_peace_china_focus",
    "faction_peace_rule_conquest_focus", "faction_peace_rule_ideology_focus",
    "faction_peace_rule_liberation_focus", "faction_peace_rule_no_puppeting",
    "faction_peace_rule_puppeting_focus", "faction_peace_take_claimed_focus",
    "generate_wargoal_threat_reduction_20", "generate_wargoal_threat_reduction_40",
    "government_in_exile_allowed", "guarantee_threat_reduction_15",
    "guarantee_threat_reduction_40", "joining_rule_africa_only", "joining_rule_americas_only",
    "joining_rule_asia_only", "joining_rule_asia_pacific_ocenania_only",
    "joining_rule_balkans_only", "joining_rule_baltics_only", "joining_rule_china_only",
    "joining_rule_communist_only", "joining_rule_democratic_non_aligned",
    "joining_rule_east_asia_only", "joining_rule_fascist_only",
    "joining_rule_has_no_offensive_war", "joining_rule_has_no_war",
    "joining_rule_hispanic_only", "joining_rule_islamic_only", "joining_rule_neighbors_only",
    "joining_rule_non_communist", "joining_rule_non_democratic", "joining_rule_non_fascist",
    "joining_rule_nordics_only", "joining_rule_puppets_only",
    "joining_rule_same_continent_only", "joining_rule_same_ideology",
    "joining_rule_support_percentage", "manpower_contribution_high",
    "manpower_contribution_medium", "manpower_contribution_small",
    "war_declaration_generated_tension_10", "war_declaration_generated_tension_25",
    "war_declaration_rule_any_country", "war_declaration_rule_faction_leader_only",
    "war_declaration_rule_independent_countries_only", "war_declaration_rule_major_only",
    "war_declaration_threat_25", "war_declaration_threat_50", "war_declaration_threat_75")
GOALS_120 = tuple(sorted(g for goals in GOAL_TERMS_120.values() for g in goals))
_TERM_OF = {g: term for term, goals in GOAL_TERMS_120.items() for g in goals}


def playset_goals(defs: dict) -> tuple[str, ...]:
    """The goals the effects file covers: the 1.20 ones, then the playset's other goals of a term
    the screen offers, sorted (KaiserreduX adds 7, #1099 audit; vanilla adds none, so its rows and
    file stay as they were)."""
    extra = sorted(g for g, d in defs["goals"].items()
                   if d["category"] in GOAL_TERMS_120 and g not in _TERM_OF)
    return (*GOALS_120, *extra)


def playset_rules(defs: dict) -> tuple[str, ...]:
    """The rules the effects file steers: the 1.20 ones, then the playset's other rules with an
    ai_will_do, sorted (KaiserreduX adds 17)."""
    extra = sorted(r for r, d in defs["rules"].items() if d["ai"] and r not in RULES_120)
    return (*RULES_120, *extra)
#: set_faction_rule levels: what the leader's variable holds (the rule's ai_will_do reads it).
RULE_LEVELS = {"prefer": 1, "avoid": -1, "clear": 0}
#: Added to a preferred rule's ai_will_do (vanilla's own terms are 1-10).
RULE_PREFER_ADD = 1000
TRIGGERS_FILE = "common/scripted_triggers/llm_bridge_faction_triggers.txt"
EFFECTS_FILE = "common/scripted_effects/llm_bridge_faction.txt"

_LIVE_INDEX: list = [None]
_DEFS: dict = {}


def term_trigger(term: str) -> str:
    return f"llm_bridge_faction_{term}_slot_free"


def term_count(term: str) -> str:
    """The effect that counts the term's unfinished goals and its slots for :func:`term_trigger`."""
    return f"llm_bridge_faction_count_{term}"


#: #486: tag -> () -> the newest save's path (or None), bound by the responder: how many slots a
#: term has is only in the save (goal_status.extra_goal_slots; no 1.20 trigger reads it).
_SAVE_OF: dict = {}
_SLOTS: dict = {}
#: The mailbox cell add_faction_goal's ``slots`` argument travels in (the op's second).
SLOTS_CELL = "llmb_mb_a1"


def bind_save(tag: str, fn) -> None:
    if fn is None:
        _SAVE_OF.pop(tag.upper(), None)
    else:
        _SAVE_OF[tag.upper()] = fn


def goal_slots(tag: str, goal: str, index=None) -> int:
    """#486: how many goals of ``goal``'s term ``tag``'s faction may hold unfinished, from the
    newest save: 1 plus ``goal_status.extra_goal_slots.<term>``. 0 when no save says (the game's
    guard then takes 1)."""
    fn = _SAVE_OF.get(str(tag or "").upper())
    if fn is None:
        return 0
    try:
        path = fn()
        if path is None:
            return 0
        term = _TERM_OF.get(goal)
        if term is None and index is not None:
            term = (faction_defs(index)["goals"].get(goal) or {}).get("category")
        stat = Path(path).stat()
        key = (str(path), stat.st_mtime_ns, stat.st_size, tag.upper())
        if key not in _SLOTS:
            faction = _faction_of(S.SaveScan(hooks.save_text(path)), tag.upper()) or {}
            status = faction.get("goal_status")
            extra = status.get("extra_goal_slots") if isinstance(status, dict) else None
            _SLOTS.clear()
            _SLOTS[key] = extra if isinstance(extra, dict) else {}
        return 1 + int(_SLOTS[key].get(term) or 0)
    except Exception:  # noqa: BLE001 - an unreadable save never stops a post
        return 0


DISMISS_TRIGGER = "llm_bridge_faction_may_dismiss"
#: Set (cleared first, so its date is the join's) by the daily faction poll on a country it sees
#: join a faction (llm_bridge_wd_faction_change, common/scripted_effects/llm_bridge_world.txt),
#: for every country, whichever way it joined (#782).
JOINED_FLAG = "llmb_wd_joined"
#: NDiplomacy.NUM_DAYS_TO_ENABLE_KICKING_NEW_MEMBERS_OF_FACTION, common/defines/00_defines.lua:45
#: (1.20); read from the install when it has the define (kick_days).
KICK_DAYS_120 = DEFINES["NUM_DAYS_TO_ENABLE_KICKING_NEW_MEMBERS_OF_FACTION"]
_KICK_DEFINE = re.compile(r"\bNUM_DAYS_TO_ENABLE_KICKING_NEW_MEMBERS_OF_FACTION\s*=\s*(\d+)")


def kick_days(game_dir: Path, playset=None) -> int:
    """How long a new member is safe from a kick: the playset's define when a mod sets it (#1160),
    the install's, else the 1.20 value."""
    if playset is not None and getattr(playset, "mods", None):
        from .playset_text import Fitter

        set_by_mod = Fitter(playset).changed.get("NUM_DAYS_TO_ENABLE_KICKING_NEW_MEMBERS_OF_FACTION")
        if set_by_mod is not None:
            return int(float(set_by_mod))
    path = Path(game_dir) / "common" / "defines" / "00_defines.lua"
    if not path.exists():
        return KICK_DAYS_120
    m = _KICK_DEFINE.search(path.read_text(encoding="utf-8-sig", errors="replace"))
    if not m:
        raise ValueError(f"{path}: no NUM_DAYS_TO_ENABLE_KICKING_NEW_MEMBERS_OF_FACTION")
    return int(m.group(1))
GOAL_EFFECT = "llm_bridge_add_"
KICK_EFFECT = "llm_bridge_kick_"


def goal_effect(goal: str) -> str:
    return f"{GOAL_EFFECT}{goal}"


def _from_as_root(trigger: str) -> str:
    """A goal's or rule's condition with FROM (the member at the screen; for a dismissal rule, the
    leader) as ROOT. The live ops run in the hidden hourly event of the country itself
    (llm_bridge_hourly.txt: llmb_hour.1), so ROOT is the country that presses, the leader and the
    member at the screen at once; FROM and ROOT are absolute, so this holds in nested scopes too."""
    if re.search(r"\b(FROM|ROOT)\.", trigger):
        raise ValueError(f"a chained scope the live op cannot place: {trigger[:120]}")
    return re.sub(r"\bFROM\b", "ROOT", trigger)


def _game_triggers(game_dir: Path, playset=None) -> dict[str, str]:
    """The game's scripted triggers (common/scripted_triggers), name -> flattened body; with a
    playset, the playset's (#1099)."""
    out: dict[str, str] = {}
    paths = (playset.layered("common/scripted_triggers") if playset is not None
             else sorted((Path(game_dir) / "common" / "scripted_triggers").glob("*.txt")))
    for path in paths:
        text = S.read(path)
        try:
            doc = _Doc(text, strict=False)
        except ValueError:
            continue
        for name, a, b in _children(doc, -1, len(text)):
            out[name] = _flat(text[a + 1:b])
    return out


_CALL = re.compile(r"(?<![\w.:@])([A-Za-z_]\w*) = (yes|no)\b")


def _inline(trigger: str, game: dict[str, str], depth: int = 0) -> str:
    """``trigger`` with each call of a game scripted trigger (``name = yes``) replaced by its body
    (``name = no`` by ``NOT = { body }``): the game expands them the same way, and the committed
    mod is checked without the game's files (test_mod_docs), where a call reads as unknown."""
    if depth > 6:
        raise ValueError("scripted triggers nested too deep")

    def one(m: re.Match) -> str:
        body = game.get(m.group(1))
        if body is None:
            return m.group(0)
        if "$" in body:
            raise ValueError(f"{m.group(1)} takes parameters")
        body = _inline(body, game, depth + 1)
        return f"AND = {{ {body} }}" if m.group(2) == "yes" else f"NOT = {{ {body} }}"

    return _CALL.sub(one, trigger)


def _checks_out(body: str, defined: set[str]) -> list[str]:
    """The keywords of ``body`` (a trigger) that mod_docs cannot find in the game's documentation."""
    from . import mod_docs

    checker = mod_docs.Checker(mod_docs.load_snapshot(), defined)
    checker.file(TRIGGERS_FILE, f"llmb_probe = {{ {body} }}")
    return sorted({key for _rel, key, _where in checker.missing})


def mod_texts(game_dir: Path, playset=None) -> dict[str, str]:
    """The committed mod files (relative to mod/llm_bridge), from the 1.20 install's
    common/factions: one trigger per goal term (true while the faction has no unfinished goal of
    it), the dismissal check (in the member's scope), and one effect per goal the faction screen
    offers that adds it behind the screen's conditions and answers the mailbox (llmb_mb_ok 1 when
    added, 2 when a condition said no). A goal whose condition uses script mod_docs cannot find in
    the game's documentation is left out, with the reason, so the file stays checked script.
    ``playset``: read the goals, rules, scripted triggers and country tags from it instead of the
    install (#1099: a conversion mod replaces common/factions and common/country_tags)."""
    from .baked_effects import _marker as marker

    game_dir = Path(game_dir)

    class _Install:
        pass

    _Install.playset = playset if playset is not None else type("P", (), {"layered": staticmethod(
        lambda folder, pattern="*.txt": sorted((game_dir / folder).rglob(pattern)))})()

    defs = faction_defs(_Install())
    game = _game_triggers(game_dir, playset)
    # Only the mod's own triggers count as defined: test_mod_docs checks the committed mod alone, so a
    # vanilla scripted trigger (is_controlled_by_ROOT_or_ally) would read as unknown there.
    defined = {term_trigger(t) for t in GOAL_TERMS_120} | {DISMISS_TRIGGER}
    head = ["# GENERATED by src/hoi4_harness/faction_detail.py (mod_texts) from the 1.20 install's",
            "# common/factions. Do not edit by hand. Read by the live faction ops (mb_ops leaves).",
            "# has_faction_goal, has_completed_faction_goal, has_active_rule, is_faction_leader:",
            "# triggers_documentation.md; add_faction_goal: effects_documentation.md.", ""]
    trig = list(head)
    counting: list[str] = []
    for term, goals in GOAL_TERMS_120.items():
        trig.append(f"# Fewer unfinished {term} goals than the term's slots (#486):")
        trig.append(f"# {term_count(term)} left both numbers.")
        trig += [f"{term_trigger(term)} = {{", "\tcheck_variable = { llmb_fg_n < llmb_fg_cap }",
                 "}", ""]
        extra = sorted(g for g, d in defs["goals"].items()
                       if playset is not None and d["category"] == term and g not in _TERM_OF)
        counting += [f"# The {term} slots ({SLOTS_CELL}, from the save; 1 when it is empty: "
                     f"NFactions.MAX_NUM_{term.upper()}_GOALS)",
                     "# and the faction's unfinished goals of the term.",
                     f"{term_count(term)} = {{",
                     "\tset_temp_variable = { llmb_fg_n = 0 }",
                     "\tset_temp_variable = { llmb_fg_cap = 1 }",
                     f"\tif = {{ limit = {{ check_variable = {{ {SLOTS_CELL} > 1 }} }} "
                     f"set_temp_variable = {{ llmb_fg_cap = {SLOTS_CELL} }} }}",
                     *[f"\tif = {{ limit = {{ has_faction_goal = {g} NOT = {{ has_completed_faction_goal "
                       f"= {g} }} }} add_to_temp_variable = {{ llmb_fg_n = 1 }} }}"
                       for g in (*goals, *extra) if playset is None or g in defs["goals"]],
                     "}", ""]
    dismissal = {r: d["dismiss"] for r, d in sorted(defs["rules"].items())
                 if d["type"] == "dismissal_rules"}
    trig.append("# In the member's scope: no dismissal rule is active, or an active one's "
                "dismiss_member_trigger holds")
    trig.append("# (dismissal_rules_applicability, factions_l_english.yml; the rules' FROM, the "
                "leader, is ROOT).")
    trig.append("# Also refused on the diplomacy screen: a subject (DIPLOMACY_KICK_FROM_FACTION_IS_A_SUBJECT)"
                " and the game rule")
    days = kick_days(game_dir, playset)
    trig.append("# allow_kick_faction = BLOCKED, and a member of fewer than "
                f"{days} days (NUM_DAYS_TO_ENABLE_KICKING_NEW_MEMBERS_OF_FACTION,")
    trig.append(f"# 00_defines.lua): the flag {JOINED_FLAG} the daily faction poll sets on a join "
                "(#782; a member since the")
    trig.append("# game start has none, and the poll may see a join up to a day late).")
    kick_rule = playset is None or _has_game_rule(playset, "allow_kick_faction")
    trig += [f"{DISMISS_TRIGGER} = {{", "\tis_subject = no",
             *(["\tNOT = { has_game_rule = { rule = allow_kick_faction option = BLOCKED } }"]
               if kick_rule else []),
             f"\tNOT = {{ has_country_flag = {{ flag = {JOINED_FLAG} days < {days} }} }}",
             "\tOR = {", "\t\tAND = {"]
    trig += [f"\t\t\tNOT = {{ has_active_rule = {r} }}" for r in dismissal]
    trig.append("\t\t}")
    trig += [f"\t\tAND = {{ has_active_rule = {r} {_from_as_root(t)} }}"
             for r, t in dismissal.items() if t]
    trig += ["\t}", "}", ""]
    eff = list(head) + counting
    left_out = []
    for goal in (playset_goals(defs) if playset is not None else GOALS_120):
        d = defs["goals"].get(goal)
        term = _TERM_OF.get(goal) or d["category"]
        if d is None or d["category"] != term:
            left_out.append(f"{goal}: not a {term} goal in the install")
            continue
        try:
            conditions = " ".join(_from_as_root(_inline(d[k], game)) for k in ("visible", "available")
                                  if d[k])
        except ValueError as exc:
            left_out.append(f"{goal}: {exc}")
            continue
        unknown = _checks_out(conditions, defined)
        if unknown:
            left_out.append(f"{goal}: its conditions use {', '.join(unknown)}, which the game's "
                            "documentation does not list")
            continue
        guard = " ".join(x for x in ("is_faction_leader = yes", f"{term_trigger(term)} = yes",
                                     f"NOT = {{ has_faction_goal = {goal} }}", conditions) if x)
        eff += [f"{goal_effect(goal)} = {{",
                "\tset_variable = { llmb_mb_ok = 2 }",
                f"\t{term_count(term)} = yes",
                f"\tif = {{ limit = {{ {guard} }} add_faction_goal = {goal} set_variable = {{ "
                f"llmb_mb_ok = 1 }} {marker('add_faction_goal', {'goal': goal})} }}",
                "}", ""]
    eff += ["# Remove a member (kick_from_faction): the leader check of baked_effects, and the "
            "dismissal rules", "# (llm_bridge_faction_may_dismiss in the member's scope)."]
    if playset is not None:
        from .playset_vocab import tags as playset_tags

        kick_targets = sorted(playset_tags(playset))
    else:
        kick_targets = _country_tags(game_dir)
    for target in kick_targets:
        eff += [f"{KICK_EFFECT}{target} = {{",
                "\tset_variable = { llmb_mb_ok = 2 }",
                f"\tif = {{ limit = {{ is_faction_leader = yes is_in_faction_with = {target} "
                f"{target} = {{ {DISMISS_TRIGGER} = yes }} }} remove_from_faction = {target} "
                f"set_variable = {{ llmb_mb_ok = 1 }} {marker('kick_from_faction', {'target': target})} }}",
                "}", ""]
    eff += ["# Steer a rule (set_faction_rule): the variable the patched ai_will_do reads; the mailbox",
            "# answer is 1 only where the steer can act now (leader, and for prefer: not active yet)."]
    for rule in (playset_rules(defs) if playset is not None else RULES_120):
        if rule not in defs["rules"] or not defs["rules"][rule]["ai"]:
            continue
        for level, value in RULE_LEVELS.items():
            when = {"prefer": f"is_faction_leader = yes NOT = {{ has_active_rule = {rule} }}",
                    "avoid": "is_faction_leader = yes", "clear": "always = yes"}[level]
            eff += [f"{rule_effect(rule, level)} = {{",
                    f"\tset_variable = {{ {rule_variable(rule)} = {value} }}",
                    "\tset_variable = { llmb_mb_ok = 2 }",
                    f"\tif = {{ limit = {{ {when} }} set_variable = {{ llmb_mb_ok = 1 }} }}",
                    "}", ""]
    if left_out:
        eff += ["# Left out (not live; the plan order adds them behind the leader check only):"]
        eff += [f"# - {line}" for line in left_out]
        eff.append("")
    return {TRIGGERS_FILE: "\n".join(trig), EFFECTS_FILE: "\n".join(eff)}


def _has_game_rule(playset, rule: str) -> bool:
    """Whether the playset's common/game_rules define ``rule`` (KaiserreduX replaces the folder
    and has no allow_kick_faction, #1099)."""
    pattern = re.compile(rf"(?m)^\s*{re.escape(rule)}\s*=\s*\{{")
    return any(pattern.search(re.sub(r"#[^\n]*", "", S.read(p)))
               for p in playset.layered("common/game_rules"))


def _country_tags(game_dir: Path) -> list[str]:
    tags: set[str] = set()
    for path in sorted((Path(game_dir) / "common" / "country_tags").glob("*.txt")):
        text = re.sub(r"#[^\n]*", "", S.read(path))
        tags |= set(re.findall(r"(?m)^\s*([A-Z][A-Z0-9]{2})\s*=", text))
    return sorted(tags)


_MOD = bundle.root() / "mod" / "llm_bridge"
#: The installed mod whose effects file the leaves call, once playset_static wrote it for the
#: session's playset (#1099); else the committed vanilla one.
_INSTALLED: list = [None]


def bind_mod_dir(mod_dir) -> None:
    _INSTALLED[0] = None if mod_dir is None else Path(mod_dir)
    for key in [k for k in _DEFS if isinstance(k, str) and k.startswith("committed:")]:
        del _DEFS[key]


def _committed(prefix: str) -> frozenset[str]:
    """The ids the committed effects file has an effect ``<prefix><id>`` for."""
    key = f"committed:{prefix}"
    if key not in _DEFS:
        try:
            installed = _INSTALLED[0] / EFFECTS_FILE if _INSTALLED[0] is not None else None
            if installed is None or not installed.exists():
                installed = _MOD / EFFECTS_FILE
            text = installed.read_text(encoding="utf-8")
        except OSError:
            text = ""
        _DEFS[key] = frozenset(re.findall(rf"^{prefix}(\w+) = \{{", text, re.M))
    return _DEFS[key]


def live_goals() -> frozenset[str]:
    """The goals the committed effects file adds (the others are left out of it, with why)."""
    return _committed(GOAL_EFFECT)


def bind_index(index) -> None:
    """Give the live leaves the playset index (the goals' conditions are read from it)."""
    _LIVE_INDEX[0] = index
    _DEFS.clear()


def _live_index():
    if _LIVE_INDEX[0] is not None:
        return _LIVE_INDEX[0]
    try:
        from .air_navy import _LIVE_INDEX as bound  # mb_ops.install_live binds it first

        return bound[0]
    except Exception:  # noqa: BLE001
        return None


def _flat(text: str) -> str:
    return " ".join(re.sub(r"#[^\n]*", "", text).split())


def _block(doc, a: int, b: int, key: str) -> str:
    """The flattened inside of the first ``key = { }`` directly in the block (a, b), or ''."""
    found = doc.blocks(a + 1, b, key)
    return _flat(doc.text[found[0][0] + 1:found[0][1]]) if found else ""


def _steer_terms(rule: str) -> str:
    var = rule_variable(rule)
    return (f"modifier = {{ add = {RULE_PREFER_ADD} check_variable = {{ {var} > 0 }} }} "
            f"modifier = {{ factor = 0 check_variable = {{ {var} < 0 }} }}")


_TERMS = (r"modifier = \{ add = \d+ check_variable = \{ (llmb_fr_\w+) > 0 \} \} "
          r"modifier = \{ factor = 0 check_variable = \{ \1 < 0 \} \}")
#: The steer terms as patch_rules writes them: on a line of their own, or after the block's last line.
_INJECTED_LINE = re.compile(rf"(?m)^\t\t{_TERMS}\n")
_INJECTED = re.compile(rf" {_TERMS}")


def _strip_injected(text: str) -> str:
    return _INJECTED.sub("", _INJECTED_LINE.sub("", text))


def _rule_files(index) -> list:
    return [p for p in S.files(index, "common/factions/rules") if p.parent.name != "groups"]


def faction_defs(index) -> dict:
    """``{"goals": {id: {category, visible, available}}, "rules": {id: {type, ai, dismiss}},
    "files": n}`` from the playset (lines this module injected left out)."""
    if index is None:
        return {"goals": {}, "rules": {}, "files": 0}
    held = _DEFS.get(id(index))
    if held is not None and held[0] is index:
        return held[1]
    goals: dict[str, dict] = {}
    rules: dict[str, dict] = {}
    count = 0
    for kind, paths in (("goals", S.files(index, "common/factions/goals")),
                        ("rules", _rule_files(index))):
        for path in paths:
            text = _strip_injected(S.read(path))
            try:
                doc = _Doc(text, strict=False)
            except ValueError:
                continue
            count += 1
            for ident, a, b in _children(doc, -1, len(text)):
                if kind == "goals":
                    goals[ident] = {"category": doc.value(a + 1, b, "category") or (
                                        "manifest" if doc.value(a + 1, b, "is_manifest") == "yes" else ""),
                                    "visible": _block(doc, a, b, "visible"),
                                    "available": _block(doc, a, b, "available")}
                else:
                    rules[ident] = {"type": doc.value(a + 1, b, "type") or "",
                                    "ai": bool(doc.blocks(a + 1, b, "ai_will_do")),
                                    "dismiss": _block(doc, a, b, "dismiss_member_trigger")}
    out = {"goals": goals, "rules": rules, "files": count}
    _DEFS[id(index)] = (index, out)
    return out


def rule_variable(rule: str) -> str:
    return f"llmb_fr_{rule}"


RULE_EFFECT = "llm_bridge_rule_"


def rule_effect(rule: str, level: str) -> str:
    return f"{RULE_EFFECT}{level}_{rule}"


@hooks.order("set_faction_rule",
             "As faction leader, change one of your faction's rules (who may join, declare war or "
             "call to war, who may be dismissed, peace conference aims, leader change, manpower "
             "contribution). Steered: the game's AI makes the change itself and pays its price "
             f"({RULE_COST:g} faction initiative) when it has the initiative and the rule is "
             "available; prefer makes it pick this rule, avoid keeps it off, clear drops the "
             "steer. The faction_detail view lists the active rules.",
             {"type": "object", "properties": {
                 "rule": {"type": "string", "description": "a rule id, e.g. joining_rule_same_ideology"},
                 "level": {"type": "string", "enum": list(RULE_LEVELS)}},
              "required": ["rule", "level"]})
def set_faction_rule(args: dict, tag: str, index) -> list[str]:
    rule = str(args.get("rule") or "")
    level = str(args.get("level") or "")
    if level not in RULE_LEVELS:
        raise hooks.OrderError(f"level is one of {', '.join(RULE_LEVELS)}, got {level!r}")
    defs = faction_defs(index if index is not None else _live_index())
    if defs["files"]:
        found = defs["rules"].get(rule)
        if found is None:
            raise hooks.OrderError(f"there is no faction rule {rule!r} in this playset")
        if not found["ai"]:
            raise hooks.OrderError(f"{rule} has no ai_will_do, so the game's AI cannot be steered to "
                                   "it, and setting it outright would skip its initiative cost")
    elif rule not in RULES_120:
        raise hooks.OrderError(f"{rule!r} is not a 1.20 faction rule the AI can be steered to")
    # No leader check: the variable is read only by the rules' ai_will_do, which the game asks of
    # the faction leader, so a country not leading now keeps the steer for when it does (and the
    # live leaf stays one line: the per-country file has a 12 MB budget, #349).
    return [f"set_variable = {{ {rule_variable(rule)} = {RULE_LEVELS[level]} }}"]


def patch_rules(text: str) -> str:
    """A rules file with every rule's ``ai_will_do`` given the steer terms, at the end of the
    block's last line (a second patch replaces them). A rule without ai_will_do is left alone:
    the game's default weight is not documented, so adding one could change every country's AI."""
    text = _strip_injected(text)
    doc = _Doc(text, strict=False)
    inserts: list[tuple[int, str]] = []
    for rule, a, b in _children(doc, -1, len(text)):
        for _open, close in doc.blocks(a + 1, b, "ai_will_do"):
            at = close
            while at > _open + 1 and text[at - 1] in " \t\r\n":
                at -= 1
            line_start = text.rfind("\n", 0, at) + 1
            if "#" in text[line_start:at] and "\n" in text[_open:close]:
                # a comment ends the block's last line (it would comment the terms out): they go
                # on a line of their own, before the closing brace's line
                inserts.append((text.rfind("\n", _open, close) + 1, f"\t\t{_steer_terms(rule)}\n"))
                continue
            inserts.append((at, " " + _steer_terms(rule)))
    for at, terms in sorted(inserts, reverse=True):
        text = text[:at] + terms + text[at:]
    return text


#: The rule files are the same for every country: owned by none, so one country's uninstall does not
#: take away another's steer (hooks.owned_files matches tag=<TAG>; the terms are inert unset).
SHARED = "ALL"


@hooks.mod_files
def rule_steer_files(index, tag: str, plan: dict, refused: list) -> dict[str, str]:
    """The faction rule files with the set_faction_rule terms. A term reads a variable only this
    order sets, so every other country's AI weighs its rules exactly as before."""
    if index is None:
        return {}
    out = {}
    for path in _rule_files(index):
        text = S.read(path)
        if text.startswith(hooks.PATCHED):
            text = text.split("\n", 1)[1] if "\n" in text else ""
        out[f"common/factions/rules/{path.name}"] = (hooks.patched_header("faction_detail", SHARED)
                                                     + patch_rules(text))
    return out


# --- the live channel (mb_ops collects LIVE_OPS) ---------------------------------------------------


def _live_initiative(tag: str, args: dict) -> str:
    return " ".join(faction_initiative_priority({**args, "value": int(args["value"])}, tag, None))


def _live_goal(tag: str, args: dict) -> str:
    goal = str(args["goal"])
    if goal not in live_goals():
        raise hooks.OrderError(f"{goal} has no live effect (llm_bridge_faction.txt says why)")
    return f"{goal_effect(goal)} = yes"


def _live_kick(tag: str, args: dict) -> str:
    target = str(args["target"]).upper()
    if target == tag.upper():
        raise hooks.OrderError("the target is your own country")
    if target not in _committed(KICK_EFFECT):
        raise hooks.OrderError(f"{target} has no live effect (a country made during the game)")
    return f"{KICK_EFFECT}{target} = yes"


def _live_dismantle(tag: str, args: dict) -> str:
    from .baked_effects import compile_order

    if args.get("confirm") not in (True, "yes"):
        raise hooks.OrderError("dismantle_faction is permanent: confirm must be true")
    return " ".join(compile_order("dismantle_faction", {"confirm": True}, tag, None))


def _live_rule(tag: str, args: dict) -> str:
    set_faction_rule(args, tag, None)                  # the same checks as the plan order
    rule, level = str(args["rule"]), str(args["level"])
    if f"{level}_{rule}" not in _committed(RULE_EFFECT):
        raise hooks.OrderError(f"{rule} has no live effect (llm_bridge_faction.txt)")
    return f"{rule_effect(rule, level)} = yes"


def _live_goal_list() -> tuple[str, ...]:
    """The goal table: the 1.20 rows first (their numbers never move), then the goals the installed
    effects file adds for the playset (bind_mod_dir)."""
    extra = sorted(g for g in live_goals() if g not in _TERM_OF)
    return (*GOALS_120, *extra)


def _live_rule_list() -> tuple[str, ...]:
    steered = {k.split("_", 1)[1] for k in _committed(RULE_EFFECT) if k.startswith("prefer_")}
    return (*RULES_120, *sorted(r for r in steered if r not in RULES_120))


class FactionListOp:
    """A LiveOp-shaped op whose goal or rule table is read when mb_ops collects the ops (install
    time, after the installed faction file is bound), not frozen at import (#1099 audit: in
    KaiserreduX 7 goals and 17 rules were plan-only)."""

    repeat = None
    routes = None
    raw = False
    tables: tuple = ()
    cost = None

    def __init__(self, name: str, arg: str, values, body, more: dict | None = None):
        self.name = self.order = name
        self._arg, self._values, self._more = arg, values, dict(more or {})
        self.effect_body = body

    @property
    def args_schema(self) -> dict:
        return {self._arg: {"type": "string", "enum": [str(v) for v in self._values()]}, **self._more}

    def __repr__(self) -> str:
        return f"FactionListOp({self.name!r})"


def _live_ops():
    from .mb_ops import Arg, LiveOp

    def enum(values) -> dict:
        return {"type": "string", "enum": [str(v) for v in values]}

    return [
        LiveOp("faction_initiative_priority",
               {"spend_on": enum(INITIATIVE_IDS), "value": enum(WEIGHTS)},
               _live_initiative, order="faction_initiative_priority"),
        # slots (#486): filled at the post from the save (goal_slots), read by the guard
        FactionListOp("add_faction_goal", "goal", _live_goal_list, _live_goal,
                      {"slots": {"type": "integer", "carried": True}}),
        # the countries the directives can name (modgen.DEFAULT_TAGS and the session's): every tag
        # of the playset made the per-country file 0.5 MB bigger
        LiveOp("kick_from_faction", (Arg("target", "ai.targets"),), _live_kick,
               order="kick_from_faction"),
        LiveOp("dismantle_faction", {"confirm": {"type": "boolean"}}, _live_dismantle,
               order="dismantle_faction"),
        FactionListOp("set_faction_rule", "rule", _live_rule_list, _live_rule,
                      {"level": enum(RULE_LEVELS)}),
    ]


LIVE_OPS = _live_ops()
