"""AI overhaul mods underneath an LLM country (#641): which are enabled, what they override per
control-profile domain, and how that meets the profile's levels.

An LLM country in play-ai is ``is_ai = yes``, so an AI mod (Expert AI, Better AI, Smarter AI,
...) runs it as it runs every AI country. The mod works two ways, and they meet the LLM
differently:

* **weights**: ``ai_strategy``, ``ai_strategy_plans``, ``ai_focuses``, ``ai_templates``,
  ``ai_equipment``, ``ai_will_do`` in focus and decision files. The game adds every
  ``ai_strategy`` block that is enabled, so llm_bridge's blocks (scoped to LLM countries by
  their flags) add to the mod's; under an AI mod the directives get the strong weights
  (modgen.STRONG_BOOST) because the mod's own plans weigh 500 to 50,000.
* **scripts**: scripted effects run from on_actions for every ``is_ai = yes`` country (Expert
  AI builds, changes laws, spends XP and political power, sends attaches and volunteers this
  way). Expert AI has no per-country or per-module switch for them (its modules are gated on
  ``is_ai = yes`` only, common/scripted_effects/EAI_UPDATE_effects.txt), so in a domain the LLM
  decides or commands, those scripts still act for its country. That conflict cannot be
  resolved without overriding the mod's files, which llm_bridge does not do; it is reported.

The file overlap is the other half. llm_bridge writes patched copies of focus, event, decision,
continuous focus, ability, scripted diplomatic action and strategy plan files (steer_patch). A
copy is made from the playset as the game loads it, so with the AI mod enabled the copy is the AI
mod's file plus the gates, and it must load after the mod (llm_bridge last). For a domain at
``ai`` no copy is written (control_profile.Profile.patch_kinds), so the mod's files stand.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from . import baseai

#: Descriptor names or tags that make an enabled mod an AI mod, besides the known Workshop ids.
NAME_PATTERN = re.compile(r"\b(?:expert|better|smarter|enhanced|improved|advanced)[\s_-]*ai\b|"
                          r"\bai[\s_-]*(?:overhaul|improvements?|tweaks?)\b", re.I)

#: Whole folders -> domain (whatever is in them is that domain's).
FOLDER_DOMAINS: dict[str, str] = {
    "common/national_focus": "focus", "common/ai_focuses": "focus",
    "common/continuous_focus": "focus", "common/ai_strategy_plans": "focus",
    "events": "events",
    "common/scripted_diplomatic_actions": "diplomacy", "common/opinion_modifiers": "diplomacy",
    "common/decisions": "politics", "common/ideas": "politics", "common/characters": "politics",
    "common/occupation_laws": "politics", "common/country_leader": "politics",
    "common/technologies": "research", "common/doctrines": "doctrines",
    "common/ai_equipment": "projects", "common/special_projects": "projects",
    "common/military_industrial_organization": "projects",
    "common/ai_templates": "templates",
    "common/intelligence_agency_upgrades": "intelligence",
    "common/ai_navy": "navy", "common/raids": "air",
    "common/abilities": "fronts", "common/ai_areas": "fronts", "common/unit_leader": "fronts",
    "common/buildings": "construction",
}
#: Folders whose files are sorted by name (first match wins); the rest of ai_strategy is
#: grand strategy, the rest of the script folders is general.
NAME_FOLDERS = ("common/ai_strategy", "common/scripted_effects", "common/scripted_triggers")
NAME_DOMAINS: tuple[tuple[re.Pattern, str], ...] = tuple((re.compile(p, re.I), d) for p, d in (
    (r"special_project|_MIO_|design_team", "projects"),
    (r"CONSTRUCTION|BUILDING|_PC_|airbase|antiair|_fort", "construction"),
    (r"division_limit|division_strat|TEMPLATE", "templates"),
    (r"PRODUCTION|equipment|stockpile|_trade|RESOURCE", "production"),
    (r"doctrine", "doctrines"),
    (r"RESEARCH", "research"),
    (r"ESPIONAGE|operative|_spy", "intelligence"),
    (r"naval|navy", "navy"),
    (r"aircraft|_air_", "air"),
    (r"diplomacy|attache|lend_lease|volunteer|war_justification|RELATIONS|allies|axis", "diplomacy"),
    (r"_law|pp_management|advisor|xp_management", "politics"),
    (r"FOCUS", "focus"),
    (r"MILITARY|operation|INVASION|SECTOR|PATHFINDING|front|garrison", "fronts"),
))
#: How the mod acts in a folder: by weights the game reads, or by scripts that act themselves.
SCRIPT_FOLDERS = ("common/scripted_effects",)

#: steer_patch kind -> the folder its copies are written in (steer_patch.KIND_SPECS).
PATCH_FOLDERS = {"focus": "common/national_focus", "event": "events",
                 "decision": "common/decisions", "continuous": "common/continuous_focus",
                 "ability": "common/abilities", "diplo": "common/scripted_diplomatic_actions",
                 "doctrine": "common/doctrines"}


@dataclass
class AiMod:
    entry: str
    name: str
    workshop_id: str | None
    folder: Path | None
    #: position in dlc_load.json's enabled_mods
    position: int
    supported_version: str = ""
    #: domain -> {"weights": [rel paths], "scripts": [rel paths]}
    domains: dict[str, dict[str, list[str]]] = field(default_factory=dict)
    #: every rel path the mod ships under common/ and events/
    files: set[str] = field(default_factory=set)
    #: rel paths of a folder replaced outright (replace_path)
    replace_paths: list[str] = field(default_factory=list)


def _descriptor(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _is_ai_mod(workshop_id: str | None, text: str) -> bool:
    if workshop_id in baseai.AI_MODS:
        return True
    block = re.search(r"tags\s*=\s*\{([^}]*)\}", text)
    tags = " ".join(re.findall(r'"([^"]+)"', block.group(1))) if block else ""
    return bool(NAME_PATTERN.search(baseai._field(text, "name")) or NAME_PATTERN.search(tags))


def domain_of(rel: str) -> tuple[str | None, str]:
    """``(domain or None, "weights" | "scripts")`` for one file of a mod."""
    rel = rel.replace("\\", "/")
    how = "scripts" if any(rel.startswith(f + "/") for f in SCRIPT_FOLDERS) else "weights"
    for folder in NAME_FOLDERS:
        if rel.startswith(folder + "/"):
            stem = rel.rsplit("/", 1)[-1]
            for pattern, domain in NAME_DOMAINS:
                if pattern.search(stem):
                    return domain, how
            return ("strategy" if folder == "common/ai_strategy" else None), how
    for folder, domain in FOLDER_DOMAINS.items():
        if rel == folder or rel.startswith(folder + "/"):
            return domain, how
    return None, how


def scan(folder: Path) -> tuple[dict[str, dict[str, list[str]]], set[str]]:
    """``(domains, files)`` of a mod folder (read only)."""
    domains: dict[str, dict[str, list[str]]] = {}
    files: set[str] = set()
    for top in ("common", "events"):
        root = Path(folder) / top
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*.txt")):
            rel = path.relative_to(folder).as_posix()
            files.add(rel)
            domain, how = domain_of(rel)
            if domain is not None:
                domains.setdefault(domain, {"weights": [], "scripts": []})[how].append(rel)
    return domains, files


def find(user_dir: Path | None) -> tuple[list[AiMod], int | None] | None:
    """``(AI mods in load order, llm_bridge's position or None)`` from the launcher's playset;
    None when the playset cannot be read."""
    from .playset_files import OWN

    entries = baseai.enabled_mods(user_dir)
    if entries is None:
        return None
    bridge = next((i for i, e in enumerate(entries) if OWN in e), None)
    out = []
    for position, entry in enumerate(entries):
        if OWN in entry:
            continue
        text = _descriptor(Path(user_dir) / entry)
        found = re.search(r"ugc_(\d+)\.mod$", entry)
        workshop_id = baseai._field(text, "remote_file_id") or (found.group(1) if found else None)
        if not _is_ai_mod(workshop_id, text):
            continue
        path = re.search(r'^\s*path\s*=\s*"([^"]+)"', text, re.M)
        folder = Path(path.group(1)) if path else None
        if folder is not None and not folder.is_absolute():
            folder = Path(user_dir) / folder
        mod = AiMod(entry, baseai._field(text, "name") or baseai.AI_MODS.get(workshop_id or "", entry),
                    workshop_id, folder, position, baseai._field(text, "supported_version"),
                    replace_paths=re.findall(r'^\s*replace_path\s*=\s*"([^"]+)"', text, re.M))
        if folder is not None and folder.is_dir():
            mod.domains, mod.files = scan(folder)
        out.append(mod)
    return out, bridge


def base_name(mods: list[AiMod]) -> str | None:
    """What runs underneath, for the prompt: the AI mods' names, or None (the game's AI)."""
    return " with ".join(m.name for m in mods) if mods else None


def strong_directives(mods: list[AiMod], profile) -> bool:
    """The directives and postures need the strong weights: an AI mod is underneath and the LLM
    steers strategy or fronts."""
    return bool(mods) and (profile.owns("strategy") or profile.owns("fronts"))


def report(profile, mods: list[AiMod], bridge: int | None) -> list[str]:
    """The lines a start log (and ``hoi4-harness control``) prints: per AI mod, per domain it
    touches, who decides under the profile, the copies llm_bridge layers on its files, and the
    load order."""
    from . import control_profile as CP

    if not mods:
        return ["AI mods: none enabled; the game's own AI is underneath"]
    out = []
    for mod in mods:
        head = f"AI mod: {mod.name}"
        if mod.workshop_id:
            head += f" (Workshop {mod.workshop_id})"
        out.append(head)
        if mod.folder is None or not mod.folder.is_dir():
            out.append(f"  its folder is not readable ({mod.folder}); what it overrides is unknown")
            continue
        for path in mod.replace_paths:
            out.append(f"  replace_path {path}: the game's own files there are not loaded")
        for name in CP.DOMAINS:
            found = mod.domains.get(name)
            if not found:
                continue
            level = profile.level(name)
            weights, scripts = len(found["weights"]), len(found["scripts"])
            what = ", ".join(x for x in (f"{weights} weight files" if weights else "",
                                         f"{scripts} script files" if scripts else "") if x)
            if level == CP.AI:
                verdict = "it decides (ai); llm_bridge writes no copy there"
            elif scripts and level in (CP.DECIDE, CP.COMMAND):
                verdict = (f"CONTESTED ({level}): its scripts still act for the LLM country "
                           "(is_ai = yes, no per-country switch) and may double or undo your "
                           "orders")
            elif level == CP.STEER:
                verdict = "you steer on top (llm_bridge's ai_strategy adds to its weights)"
                if scripts:
                    verdict += "; its scripts act too"
            else:
                verdict = f"you {level} (its weights are bypassed by the exact route)"
            out.append(f"  {name}: {what}: {verdict}")
        layered = {}
        for kind in profile.patch_kinds():
            folder = PATCH_FOLDERS[kind]
            n = sum(1 for f in mod.files if f.startswith(folder + "/"))
            if n:
                layered[kind] = n
        if profile.plan_copies():
            n = sum(1 for f in mod.files if f.startswith("common/ai_strategy_plans/"))
            if n:
                layered["strategy plans"] = n
        if layered:
            out.append("  llm_bridge layers its gates on copies of these of its files: "
                       + ", ".join(f"{k} {n}" for k, n in layered.items())
                       + " (made from its version, so llm_bridge must load after it)")
        if bridge is not None and mod.position > bridge:
            out.append(f"  LOAD ORDER: llm_bridge loads before {mod.name}; its files win over "
                       "llm_bridge's copies and the gates there do nothing. Put llm_bridge last")
    if len(mods) > 1:
        out.append("AI mods: more than one is enabled; they overwrite each other's AI files")
    return out
