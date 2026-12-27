"""#814: with no flag, file or environment, the LLM controls everything (the commander preset);
#1046: but unit micro, which the game's AI keeps by default."""
from hoi4_harness import control_profile as CP


def test_814_default_is_commander():
    p = CP.resolve(environ={})
    assert p.preset == "commander"
    # every domain at the highest level it has, but unit micro, which #1046 left to the game's AI
    for name, d in CP.DOMAINS.items():
        assert p.level(name) == (d.levels[-1] if name != "micro" else "ai"), name
    assert p.level("micro") == "ai"
    assert CP.resolve("commander", environ={}).level("micro") == "command"
    assert p.level("diplomacy") == CP.DOMAINS["diplomacy"].levels[-1]
    assert p.level("production") == CP.DOMAINS["production"].levels[-1]


def test_814_standard_still_available_by_name():
    assert CP.resolve("standard", environ={}).preset == "standard"
