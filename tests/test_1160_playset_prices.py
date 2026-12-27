"""#1160: what the harness itself charges or waits by on the diplomacy screen is the playset's own
define, in the plan, the live op, the installed file and the text; vanilla's stay as they were."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import (
    baked_effects,
    diplo_live,
    env,
    faction_detail,
    playset_static,
    playset_text,
    policy_effects,
    tools,
)
from hoi4_harness.identifiers import Playset

GAME = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
KX = Path("C:/Program Files (x86)/Steam/steamapps/workshop/content/394360/2076426030")
MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"
PRICES = {"EMBARGO_COST": 50, "EMBARGO_THREAT_THRESHOLD": 12, "REVOKE_EMBARGO_COST": 7, "GUARANTEE_COST": 21,
          "REVOKE_GUARANTEE_COST": 33, "NUM_DAYS_TO_ENABLE_KICKING_NEW_MEMBERS_OF_FACTION": 45,
          "ASSUME_FACTION_LEADERSHIP_PP_COST": 80, "FACTION_INITIATIVE_CHANGE_RULE_COST": 3,
          "NAVAL_INVASION_PREPARE_DAYS": 40, "BASE_NAVAL_INVASION_DIVISION_CAP": 6,
          "NAVAL_INVASION_PLAN_CAP": 2}


def _modded(tmp_path, **prices) -> Playset:
    root = tmp_path / "mod"
    (root / "common/defines").mkdir(parents=True)
    (root / "descriptor.mod").write_text('name = "Prices"\n', encoding="utf-8")
    (root / "common/defines/z.lua").write_text("".join(
        f"NDefines.NDiplomacy.{k} = {v} -- was other\n" for k, v in prices.items()), encoding="utf-8")
    game = tmp_path / "game"
    (game / "common").mkdir(parents=True)
    return Playset.from_paths(game, [root])


@pytest.fixture
def modded(tmp_path):
    playset = _modded(tmp_path, **PRICES)
    playset_text.use(playset)
    return playset


def _both(kind: str, **args) -> list[str]:
    """The order as the plan writes it and as the live op's leaf writes it."""
    return [" ".join(diplo_live.plan_lines(kind, {"target": "GER", **args}, "FRA")),
            diplo_live.live_body(kind, 0)("FRA", {"target": "GER", **args})]


def test_1160_an_embargo_waits_for_and_charges_the_playsets_own_numbers(modded):
    for script in _both("trade_embargo"):
        assert "multiply_variable = { llmb_em_c = 50 }" in script
        assert "multiply_variable = { llmb_em_t = 12 }" in script
        assert " = 100 " not in script and " = 30 " not in script
    for script in _both("trade_embargo", lift=True):
        assert "has_political_power > 6.99" in script
        assert "add_political_power = -7 break_embargo" in script


def test_1160_the_guarantee_and_its_end_cost_what_the_playset_asks(modded):
    for script in _both("revoke_guarantee"):
        assert "has_political_power > 32.99" in script and "add_political_power = -33" in script
    assert policy_effects.plan_diplomacy("guarantee", "GER", "FRA").cost == 21
    assert "for each guarantee held" in policy_effects.guarantee_refused()
    assert "price (21 for each" in policy_effects.guarantee_refused()
    text = policy_effects.guarantee_text(21)
    assert "= 21 }" in text and "= 15 }" not in text


def test_1160_the_kick_and_the_faction_terms_are_the_playsets(modded, tmp_path):
    assert faction_detail.kick_days(tmp_path / "game", modded) == 45
    trigger = faction_detail.mod_texts(tmp_path / "game", modded)[faction_detail.TRIGGERS_FILE]
    assert "days < 45 }" in trigger and "days < 90 }" not in trigger
    assert faction_detail.take_lead_also()[0] == "80 political power"


def test_1160_the_texts_state_the_playsets_numbers(modded):
    embargo = playset_text.fit(baked_effects.ORDERS["trade_embargo"].description)
    assert "costs 50 political power" in embargo and "generated 12 world tension" in embargo
    assert "lifting it costs 7 political power" in embargo
    texts = " ".join(s.description for s in tools.order_specs("FRA", live=True))
    assert "33 political power. Runs only while you guarantee it" in texts
    assert "a member for at least 45 days" in texts and "(3 faction initiative)" in texts


def test_1160_no_threshold_means_no_wait_is_named(tmp_path):
    playset_text.use(_modded(tmp_path, EMBARGO_COST=50, EMBARGO_THREAT_THRESHOLD=-1))
    text = playset_text.fit(baked_effects.ORDERS["trade_embargo"].description)
    assert "costs 50 political power" in text and "world tension" not in text and "both hold" not in text


def test_1160_vanilla_scripts_are_the_same_bytes():
    embargo, lift, revoke = (_both(*a, **k) for a, k in (
        (("trade_embargo",), {}), (("trade_embargo",), {"lift": True}), (("revoke_guarantee",), {})))
    for script in embargo:
        assert "llmb_em_c = 100 }" in script and "llmb_em_t = 30 }" in script
    for script in lift:
        assert "is_embargoed_by = FRA } " in script and "FRA = { break_embargo = PREV }" in script
    for script in revoke:
        assert "has_political_power > 14.99" in script and "add_political_power = -15 " in script
    committed = (MOD / policy_effects.GUARANTEE_FILE).read_text(encoding="utf-8")
    assert policy_effects.guarantee_text() == committed
    assert faction_detail.take_lead_also() == list(faction_detail.TAKE_LEAD_ALSO)


def test_1160_an_install_writes_the_playsets_guarantee_price(modded, monkeypatch):
    """playset_static.texts, with the writers that need a whole install left out."""
    from hoi4_harness import air_navy, party_watch, politics_live, projects_raids

    monkeypatch.setattr(projects_raids, "mod_texts", lambda tags: {projects_raids.RAID_LADDER_FILE: ""})
    monkeypatch.setattr(politics_live, "mod_texts", lambda *a: {})
    monkeypatch.setattr(faction_detail, "mod_texts", lambda *a: {})
    monkeypatch.setattr(air_navy, "static_files", lambda p: {})
    monkeypatch.setattr(party_watch, "mod_text", lambda *a: "")
    index = SimpleNamespace(playset=modded, tags={"FRA", "GER"})
    assert playset_static.texts(index)[policy_effects.GUARANTEE_FILE] == policy_effects.guarantee_text(21)


def test_1183_the_invasion_note_states_the_playsets_caps(modded):
    e = SimpleNamespace(adapter=SimpleNamespace(read_state=lambda: SimpleNamespace(known=lambda k: False)),
                        world=None, _state_id=lambda i: None, index=SimpleNamespace(playset=modded))
    text = env.HOI4Env._invasion_preflight(e, "7")
    assert "about 40 days to prepare, at most 6 divisions and 2 invasions planned" in text
    e.index = None
    assert ("about 60 days to prepare, at most 4 divisions and one invasion planned at a time"
            in env.HOI4Env._invasion_preflight(e, "7"))


@pytest.mark.skipif(not (KX.is_dir() and GAME.is_dir()), reason="needs KaiserreduX and the game")
def test_1160_the_installed_kaiserredux_prices():
    def value(name: str) -> float:
        """The define as the game loads it: the base file, then the mod's lines."""
        found = [re.sub(r"--[^\n]*", "", p.read_text(encoding="utf-8-sig", errors="replace"))
                 for root in (GAME, KX) for p in sorted((root / "common/defines").glob("*.lua"))]
        return float(re.findall(rf"\b{name}\s*=\s*(-?[\d.]+)", "\n".join(found))[-1])

    playset_text.use(Playset.from_paths(GAME, [KX]))
    assert {n: playset_text.define(n) for n in playset_text.DEFINES} \
        == {n: value(n) for n in playset_text.DEFINES}
    assert playset_text.define("EMBARGO_COST") == 50
