"""#641 (e, f): no patched copy for a domain the game's AI keeps, and AI mods such as Expert AI
reported against the control profile (made up playsets, nothing read from a real install)."""

from __future__ import annotations

import json
from pathlib import Path

from hoi4_harness import ai_mods, baked, cli, modgen
from hoi4_harness import control_profile as CP
from hoi4_harness import steer_patch as sp
from hoi4_harness.identifiers import IdentifierIndex, Playset


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _game(tmp_path: Path) -> Path:
    g = tmp_path / "game"
    _write(g, "common/national_focus/germany.txt",
           "focus_tree = { id = german_focus country = { factor = 0 modifier = { add = 10 tag = GER } }\n"
           " focus = { id = GER_a ai_will_do = { factor = 1 } }\n focus = { id = GER_b }\n}\n")
    _write(g, "events/ger.txt", "add_namespace = ger\ncountry_event = { id = ger.1 option = { name = a "
           "ai_chance = { factor = 1 } } option = { name = b } }\n")
    _write(g, "common/abilities/ab.txt", "ability = { rally = { ai_will_do = { factor = 1 } } }\n")
    _write(g, "common/scripted_diplomatic_actions/d.txt",
           "scripted_diplomatic_actions = { act = { ai_desire = { base = 1 } } }\n")
    _write(g, "common/ai_strategy_plans/ger.txt", "GER_plan = { allowed = { original_tag = GER } "
           "enable = { always = yes } ai_national_focuses = { GER_a } }\n")
    return g


# --- (e) no patched copy for a domain at ai ------------------------------------------------------


def test_641e_steer_patch_writes_no_copy_for_a_domain_at_ai(tmp_path):
    index = IdentifierIndex.build(Playset(_game(tmp_path), []))
    every = set(sp.generate_files(index, ["GER"]))
    assert {"common/national_focus/germany.txt", "events/ger.txt", "common/abilities/ab.txt",
            "common/scripted_diplomatic_actions/d.txt", "common/ai_strategy_plans/ger.txt"} <= every

    def copies(spec):
        p = CP.parse(spec)
        return set(sp.generate_files(index, ["GER"], p.patch_kinds(), plans=p.plan_copies()))

    assert copies("advisor") == {sp.DISPATCH_FILE}
    assert copies("general") == {sp.DISPATCH_FILE, "common/abilities/ab.txt"}
    # the focus weights at steer, the strategy plan copies only for the pick (decide)
    assert copies("advisor,focus=steer") == {sp.DISPATCH_FILE, "common/national_focus/germany.txt"}
    assert "common/ai_strategy_plans/ger.txt" in copies("advisor,focus=decide")
    assert copies("standard") == every


def test_641e_install_drops_the_copies_of_a_domain_handed_back_to_the_ai(tmp_path):
    index = IdentifierIndex.build(Playset(_game(tmp_path), []))
    mod = tmp_path / "mod"
    sp.install(mod, index, ["GER"])
    assert (mod / "events/ger.txt").exists()
    p = CP.parse("standard,events=ai,focus=ai")
    sp.install(mod, index, ["GER"], kinds=p.patch_kinds(), plans=p.plan_copies())
    assert not (mod / "events/ger.txt").exists()
    assert not (mod / "common/national_focus/germany.txt").exists()
    assert not (mod / "common/ai_strategy_plans/ger.txt").exists()
    assert (mod / "common/abilities/ab.txt").exists()


def test_641e_the_live_install_passes_the_profile_to_steer_patch(tmp_path, monkeypatch):
    seen = {}

    def install(mod_dir, index, tags, refused=None, **kw):
        seen.update(kw)
        return []

    monkeypatch.setattr(sp, "install", install)
    index = type("I", (), {"playset": object()})()
    baked._install_steer(tmp_path, "GER", index, CP.parse("general"))
    assert seen == {"kinds": ("ability",), "plans": False}
    seen.clear()
    baked._install_steer(tmp_path, "GER", index)
    assert seen == {}


# --- (f) AI mods against the profile -----------------------------------------------------------


def _user(tmp_path: Path, order=("eai", "llm")) -> Path:
    user = tmp_path / "user"
    eai = tmp_path / "workshop" / "741805475"
    _write(eai, "descriptor.mod", 'name="Expert AI 5.0"\nsupported_version="1.20.1.0"\n')
    for rel in ("common/national_focus/germany.txt", "common/ai_strategy/GER_EAI.txt",
                "common/ai_strategy/EAI_PRODUCTION_equipment_strategies.txt",
                "common/scripted_effects/EAI_COUNTRY_law_effects.txt",
                "common/scripted_effects/EAI_CONSTRUCTION_NORMAL_effects.txt",
                "common/ai_templates/EAI_infantry_role.txt", "events/Germany.txt",
                "common/abilities/generic_leader_abilities.txt"):
        _write(eai, rel, "# x\n")
    _write(user, "mod/ugc_741805475.mod", f'name="Expert AI 5.0"\npath="{eai.as_posix()}"\n'
           'remote_file_id="741805475"\nsupported_version="1.20.1.0"\n')
    _write(user, "mod/llm_bridge.mod", 'name="LLM Bridge"\npath="mod/llm_bridge"\n')
    _write(user, "mod/ugc_1.mod", 'name="Map Tweaks"\npath="nowhere"\n')
    entries = {"eai": "mod/ugc_741805475.mod", "llm": "mod/llm_bridge.mod"}
    _write(user, "dlc_load.json", json.dumps({"enabled_mods": ["mod/ugc_1.mod",
                                                                *(entries[o] for o in order)]}))
    return user


def test_641f_expert_ai_is_found_and_its_domains_reported_against_the_profile(tmp_path):
    mods, bridge = ai_mods.find(_user(tmp_path))
    assert [m.name for m in mods] == ["Expert AI 5.0"] and bridge == 2
    eai = mods[0]
    assert {"focus", "strategy", "production", "politics", "construction", "templates", "events",
            "fronts"} <= set(eai.domains)
    assert eai.domains["politics"]["scripts"] == ["common/scripted_effects/EAI_COUNTRY_law_effects.txt"]
    lines = ai_mods.report(CP.parse("general,politics=decide,construction=steer"), mods, bridge)
    text = "\n".join(lines)
    assert "AI mod: Expert AI 5.0 (Workshop 741805475)" in text
    assert "focus: 1 weight files: it decides (ai)" in text
    assert "strategy: 1 weight files: you steer on top" in text
    assert "politics: 1 script files: CONTESTED (decide)" in text
    assert "construction: 1 script files: you steer on top" in text and "its scripts act too" in text
    assert "ability 1" in text and "LOAD ORDER" not in text
    assert ai_mods.base_name(mods) == "Expert AI 5.0"
    assert ai_mods.strong_directives(mods, CP.parse("general"))
    assert not ai_mods.strong_directives([], CP.parse("general"))


def test_641f_llm_bridge_before_the_ai_mod_is_flagged(tmp_path):
    mods, bridge = ai_mods.find(_user(tmp_path, order=("llm", "eai")))
    text = "\n".join(ai_mods.report(CP.parse("standard"), mods, bridge))
    assert "LOAD ORDER: llm_bridge loads before Expert AI 5.0" in text


def test_641f_an_ai_mod_is_found_by_its_descriptor_too(tmp_path):
    user = tmp_path / "user"
    _write(user, "mod/ugc_9.mod", 'name="Smarter AI Overhaul"\npath="x"\n')
    _write(user, "mod/ugc_8.mod", 'name="Big Map"\ntags={\n\t"Map"\n}\npath="x"\n')
    _write(user, "mod/ugc_7.mod", 'name="Kaiserredux Tweaks"\ntags={\n\t"Expert AI"\n}\npath="x"\n')
    _write(user, "dlc_load.json", json.dumps({"enabled_mods": ["mod/ugc_9.mod", "mod/ugc_8.mod",
                                                               "mod/ugc_7.mod"]}))
    mods, bridge = ai_mods.find(user)
    assert [m.name for m in mods] == ["Smarter AI Overhaul", "Kaiserredux Tweaks"] and bridge is None
    text = "\n".join(ai_mods.report(CP.parse("standard"), mods, bridge))
    assert "what it overrides is unknown" in text and "more than one is enabled" in text
    assert ai_mods.find(tmp_path / "nobody") is None


def test_641f_the_strong_weights_are_set_daily_and_kept_across_rewrites(tmp_path):
    assert f"set_global_flag = {modgen.STRONG_FLAG}" in modgen.mailbox_config(True, True)
    assert "global_flag" not in modgen.mailbox_config(True)
    modgen.write_live_config(tmp_path, True, strong=True)
    modgen.write_live_config(tmp_path, False)          # another install, no word on it
    text = (tmp_path / modgen.MAILBOX_CONFIG_PATH).read_text(encoding="utf-8")
    assert f"set_global_flag = {modgen.STRONG_FLAG}" in text and "llmb_mb_on = 0" in text
    modgen.write_live_config(tmp_path, True, strong=False)
    assert f"clr_global_flag = {modgen.STRONG_FLAG}" in (
        tmp_path / modgen.MAILBOX_CONFIG_PATH).read_text(encoding="utf-8")


def test_641f_the_control_command_prints_the_profile_and_the_report(tmp_path, capsys):
    user = _user(tmp_path)
    code = cli.main(["control", "--control", "general", "--user-dir", str(user)])
    out = capsys.readouterr().out
    assert code == 0
    assert "control profile: general" in out and "AI mod: Expert AI 5.0" in out
    assert "strong directive weights on" in out
    assert cli.main(["control", "--control", "research=command"]) == 2
    assert cli.main(["control", "--decide", "events=game_ai", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["levels"]["events"] == "steer" and data["decide"]["events"] == "game_ai"
