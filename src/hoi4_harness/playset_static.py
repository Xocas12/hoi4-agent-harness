"""The bridge mod's static files that name the playset's countries, ideologies or strategic regions,
written for the session's playset when the mod is installed (#1099).

The committed mod/llm_bridge is generated from vanilla 1.20. In a conversion mod such as
KaiserreduX (its own country_tags, ideologies, strategic regions and faction goals, each under
replace_path) every vanilla name in those files is a script error: 5,256 lines in the P0 live
test. :func:`texts` builds each such file from the resolved playset (base game plus enabled mods,
replace_path respected by identifiers.Playset.layered); for the vanilla playset every file comes
out byte-identical to the committed one (tests/test_1099_playset_lists.py).

The files and their lists:

* diplomacy index (llm_bridge_diplo.txt): country tags (diplo_live.index_text);
* raid ladder (llm_bridge_raid_ladder.txt): country tags (projects_raids.mod_texts);
* politics (llm_bridge_politics.txt and its triggers): advisors, ideologies, doctrines
  (politics_live.mod_texts with the playset's index);
* factions (llm_bridge_faction.txt, llm_bridge_faction_triggers.txt): faction goals, rules and the
  kick targets (faction_detail.mod_texts with the playset);
* navy and air steering (llm_bridge_navy_steer.txt, llm_bridge_air_regions.txt and the two
  hourly effects): strategic regions (air_navy.static_files);
* guarantee price (llm_bridge_guarantee.txt): GUARANTEE_COST (policy_effects.guarantee_text, #1160);
* party watch (llm_bridge_party_watch.txt): ideologies (party_watch.mod_text).

The playset files modgen.write_probe already wrote per playset (probe, slots, targets, regions,
steering regions, project picks) keep their own writers.
"""

from __future__ import annotations

from pathlib import Path

from . import bundle

REPO_MOD = bundle.root() / "mod" / "llm_bridge"


def texts(index, game_dir: Path | None = None, committed: Path = REPO_MOD) -> dict[str, str]:
    """Every playset-dependent static file of the bridge mod, relative to mod/llm_bridge."""
    from . import (
        air_navy,
        diplo_live,
        faction_detail,
        party_watch,
        playset_text,
        playset_vocab,
        policy_effects,
        politics_live,
        projects_raids,
    )

    playset = index.playset
    game_dir = Path(game_dir) if game_dir is not None else Path(playset.game_dir)
    tags = sorted(index.tags or playset_vocab.tags(playset))
    out: dict[str, str] = {
        diplo_live.INDEX_PATH: diplo_live.index_text(tags, diplo_live.table_for(index))}
    out[projects_raids.RAID_LADDER_FILE] = projects_raids.raid_ladder_text(
        projects_raids.laddered(index, tags))
    out.update(politics_live.mod_texts(game_dir, index))
    out.update(faction_detail.mod_texts(game_dir, playset))
    out.update(air_navy.static_files(playset))
    out[policy_effects.GUARANTEE_FILE] = policy_effects.guarantee_text(
        playset_text.Fitter(playset).define("GUARANTEE_COST"))
    pw = committed / party_watch.EFFECT_FILE
    out[party_watch.EFFECT_FILE] = party_watch.mod_text(
        playset_vocab.ideologies(playset), pw.read_text(encoding="utf-8"))
    return out


def write(mod_dir: Path, index, game_dir: Path | None = None) -> list[Path]:
    """Write :func:`texts` into the installed mod, and point the live leaves at it."""
    from . import diplo_live, faction_detail, politics_live
    from .modgen import use_playset_tags

    use_playset_tags(index.tags or None)
    written = []
    diplo_live.install(mod_dir, index)      # its number table, beside the index file below (#1184)
    for rel, text in texts(index, game_dir).items():
        path = Path(mod_dir) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists() or path.read_text(encoding="utf-8") != text:
            path.write_text(text, encoding="utf-8", newline="\n")
        written.append(path)
    if index.tags:
        # the pick file calls the ladder of each raid target: the committed one names vanilla's,
        # and a launch with no session files read it (P9: 28 lines for AFA, JOR, ... in KX). The
        # session rewrites it the same way (projects_raids.live_mod_files).
        from . import projects_raids as R

        path = Path(mod_dir) / R.PICK_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(R.pick_text(*R._live_lists(index), R.raid_targets(index), index), encoding="utf-8",
                        newline="\n")
        written.append(path)
    faction_detail.bind_mod_dir(mod_dir)
    politics_live.bind_mod_dir(mod_dir)
    return written
