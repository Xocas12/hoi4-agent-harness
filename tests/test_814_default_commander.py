"""#814: with no flag, file or environment, the LLM controls everything (the commander preset)."""
from hoi4_harness import control_profile as CP


def test_814_default_is_commander():
    p = CP.resolve(environ={})
    assert p.preset == "commander"
    # every domain at the highest level it has, micro included
    for name, d in CP.DOMAINS.items():
        assert p.level(name) == d.levels[-1], name
    assert p.level("micro") == "command"
    assert p.level("diplomacy") == CP.DOMAINS["diplomacy"].levels[-1]
    assert p.level("production") == CP.DOMAINS["production"].levels[-1]


def test_814_standard_still_available_by_name():
    assert CP.resolve("standard", environ={}).preset == "standard"
