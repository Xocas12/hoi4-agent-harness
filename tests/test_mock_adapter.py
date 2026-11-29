from hoi4_harness.adapters.mock import MockAdapter
from hoi4_harness.types import ActionCall


def test_same_seed_same_run():
    a, b = MockAdapter(seed=7), MockAdapter(seed=7)
    for adapter in (a, b):
        adapter.apply(ActionCall("queue_construction",
                                 {"building": "civilian_factory", "state": "capital", "count": 3}))
        adapter.advance(200)
    assert a.read_state().to_dict() == b.read_state().to_dict()


def test_construction_completes_and_adds_a_factory():
    adapter = MockAdapter(seed=1)
    before = adapter.read_state().civilian_factories
    adapter.apply(ActionCall("queue_construction",
                             {"building": "civilian_factory", "state": "capital"}))
    adapter.advance(365)
    assert adapter.read_state().civilian_factories > before


def test_advance_stops_early_on_a_critical_event():
    adapter = MockAdapter(seed=1, start="1939-08-25")
    state = adapter.advance(90)
    assert state.date == "1939-09-01"
    assert any(event.severity == "critical" for event in state.events)


def test_production_cannot_exceed_military_factories():
    adapter = MockAdapter(seed=1)
    result = adapter.apply(ActionCall("set_production",
                                      {"equipment": "artillery", "factories": 99}))
    assert not result.ok
    assert "military factories" in result.message


def test_unsupported_action_is_refused_not_faked():
    adapter = MockAdapter(seed=1)
    result = adapter.apply(ActionCall("set_air_mission",
                                      {"wing": "1", "region": "Baltic", "mission": "patrol"}))
    assert not result.ok
    assert result.error_kind == "unsupported"


def test_the_mock_economy_runs_on_the_games_rates():
    a = MockAdapter(variance=0.0)
    pp = a.state.political_power
    a._tick_one_day()
    assert a.state.political_power == pp + 2.0

    line = a.state.production[0]
    line.efficiency = 0.30
    for _ in range(200):
        a._tick_one_day()
    assert line.efficiency == 0.50  # the cap, not 100%

    a.apply(ActionCall(name="change_production_equipment",
                       arguments={"from_equipment": "infantry_equipment_1",
                                  "to_equipment": "infantry_equipment_2"}))
    assert abs(line.efficiency - 0.45) < 1e-9  # a variant keeps 90%
    a.apply(ActionCall(name="change_production_equipment",
                       arguments={"from_equipment": "infantry_equipment_2",
                                  "to_equipment": "tank_equipment_1"}))
    assert line.efficiency == 0.10  # anything else starts again


def test_a_construction_project_takes_at_most_fifteen_factories():
    a = MockAdapter(variance=0.0)
    a.state.civilian_factories = 40
    a.apply(ActionCall(name="queue_construction", arguments={
        "building": "civilian_factory", "state": "Stockholm",
        "count": 3}))
    a._tick_one_day()
    # 15 + 15 + 10 factories, each over 120 days * 5 points
    got = [round(i.progress * 600) for i in a.state.construction]
    assert got == [15, 15, 10]


def test_manpower_refills_toward_a_ceiling_it_never_passes():
    a = MockAdapter(variance=0.0)
    a.state.manpower = 100_000
    for _ in range(30):
        a._tick_one_day()
    assert 100_000 < a.state.manpower < 180_001
    for _ in range(2000):
        a._tick_one_day()
    assert a.state.manpower == 180_000
