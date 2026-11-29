"""Step 2: per-country playbooks in the system prompt (vanilla only) and their switch date in the
economy check."""

from __future__ import annotations

from hoi4_harness import economy_check as EC
from hoi4_harness import playbook as PB
from hoi4_harness.agent.prompts import build_system


def test_every_playbook_has_a_switch_date_and_the_sections():
    assert {"GER", "SOV", "ENG", "FRA", "ITA", "JAP", "USA", "SPR", "CHI"} <= set(PB.available())
    for tag in PB.available():
        text, meta = PB.load(tag)
        assert len(meta["switch_to_military"]) == 10, tag
        for head in ("**Plan.**", "**Economy.**", "**Templates.**", "**Production.**",
                     "**Sequence.**", "**Watch.**"):
            assert head in text, (tag, head)


def test_in_a_campaign_prompt_for_the_country_on_vanilla_only():
    ger = build_system(guidance=None, campaign=True, country="GER")
    assert "# Playbook: Germany" in ger and "not an order" in ger
    assert "# Playbook" not in build_system(guidance=None, campaign=True, country="GER",
                                            playset="Kaiserreich")
    assert "# Playbook" not in build_system(guidance=None, campaign=True, country="BHU")
    assert "# Playbook" not in build_system(guidance=None, country="GER")


def test_the_switch_date_drives_the_economy_check():
    assert PB.switch_date("GER") == "1938-01-01"
    found = EC.checks([], {}, 1, ["civilian_economy"], False, "1938-02-01", PB.switch_date("GER"))
    assert found == ["still on civilian_economy past the playbook's switch to military factories "
                     "(1938-01-01)"]
    assert EC.checks([], {}, 1, ["civilian_economy"], False, "1937-12-01", "1938-01-01") == []
