"""#790 Production ratios name only equipment the playset defines (measured on Cold War Iron Curtain
and The Great War Redux, which have no anti_air_equipment_1 and no artillery_equipment_1)."""

from __future__ import annotations

from hoi4_harness.auto.base import AutoContext
from hoi4_harness.auto.production import DEFAULT_RATIOS, ProductionScript
from hoi4_harness.config import HarnessConfig
from hoi4_harness.types import GameState, ProductionLine


class _Index:
    def __init__(self, equipment):
        self._eq = set(equipment)

    def equipment_types(self):
        return self._eq


def _script(equipment=None, **options) -> ProductionScript:
    index = None if equipment is None else _Index(equipment)
    return ProductionScript(AutoContext(config=HarnessConfig(country="SWE"), index=index, options=options))


def _state(**fields) -> GameState:
    base = dict(country="SWE", date="1950-03-01", national_focus="x", civilian_factories=10,
                military_factories=10, production=[ProductionLine("infantry_equipment_1", 4)])
    base.update(fields)
    return GameState(**base)


def _by(script):
    return {c.arguments["equipment"]: c.arguments["factories"] for c in script.decide(_state(), "", None)}


def test_790_an_equipment_the_playset_lacks_gets_no_line_and_its_share_goes_to_the_rest():
    cwic = set(DEFAULT_RATIOS) - {"anti_air_equipment_1"} | {"sam_equipment_1"}
    script = _script(cwic)
    assert script.unknown == ["anti_air_equipment_1"]
    by = _by(script)
    assert "anti_air_equipment_1" not in by
    assert abs(sum(script.ratios.values()) - sum(DEFAULT_RATIOS.values())) < 1e-9
    assert sum(by.values()) - 4 == 6 and by["infantry_equipment_1"] >= 6


def test_790_without_an_index_or_with_every_id_known_the_ratios_are_unchanged():
    # negative controls: the vanilla behaviour stays as it was
    for script in (_script(None), _script(set(DEFAULT_RATIOS) | {"x"})):
        assert script.ratios == DEFAULT_RATIOS and script.unknown == []
        assert _by(script)["anti_air_equipment_1"] == 1


def test_790_when_no_ratio_id_is_known_they_are_kept_for_the_game_to_refuse():
    script = _script({"field_gun_equipment_1"}, production={"ratios": {"a": 0.5, "b": 0.5}})
    assert script.ratios == {"a": 0.5, "b": 0.5} and script.unknown == []
