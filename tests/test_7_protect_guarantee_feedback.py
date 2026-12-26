"""#7: what protect did, read from the save. Live 11-29 Sweden held protect FIN for four months
and every brief said "effect not observable" while the save showed no guarantee."""

from types import SimpleNamespace

from hoi4_harness.observation.directives import DirectiveTracker
from hoi4_harness.types import GameState
from hoi4_harness.world import WorldObserver

LOGTAIL = ["fronts", "wars"]   # what the log-tail reader cannot see


def _state(date):
    return GameState(date=date, country="SWE", unknown_fields=LOGTAIL)


def test_7_protect_with_no_guarantee_says_so_instead_of_not_observable():
    tracker = DirectiveTracker(guarantees=lambda state: set())
    tracker.raised("protect", "FIN", 150, _state("1936-01-01"))
    line = tracker.render(_state("1936-04-30"))[1].strip()
    # 119 game days: the game has no 1936-02-29 (#706)
    assert line == "protect FIN, raised 119d ago: no guarantee of FIN yet (the newest save)"


def test_7_a_guarantee_given_after_the_directive_is_reported_as_its_effect():
    given = set()
    tracker = DirectiveTracker(guarantees=lambda state: set(given))
    tracker.raised("protect", "POL", 150, _state("1936-05-01"))
    given.add("POL")
    line = tracker.render(_state("1936-07-01"))[1].strip()
    assert line == "protect POL, raised 61d ago: now guarantees POL (fronts and wars unknown)"


def test_7_the_guarantee_follows_the_target_named_not_another():
    tracker = DirectiveTracker(guarantees=lambda state: {"FIN"})
    tracker.raised("protect", "POL", 150, _state("1936-05-01"))
    line = tracker.render(_state("1936-07-01"))[1].strip()
    assert line == "protect POL, raised 61d ago: no guarantee of POL yet (the newest save)"


def test_7_a_guarantee_already_standing_when_raised_is_not_credited_to_the_directive():
    tracker = DirectiveTracker(guarantees=lambda state: {"FIN"})
    tracker.raised("protect", "FIN", 150, _state("1936-01-01"))
    line = tracker.render(_state("1936-02-01"))[1].strip()
    assert line == "protect FIN, raised 31d ago: guarantees FIN (already did when raised)"


def test_without_a_save_reader_the_line_stays_not_observable():
    tracker = DirectiveTracker(guarantees=lambda state: None)
    tracker.raised("protect", "FIN", 150, _state("1936-01-01"))
    assert "effect not observable with this reader" in tracker.render(_state("1936-02-01"))[1]
    broken = DirectiveTracker(guarantees=lambda state: 1 / 0)
    broken.raised("protect", "FIN", 150, _state("1936-01-01"))
    assert "effect not observable with this reader" in broken.render(_state("1936-02-01"))[1]


def test_the_observer_reads_guarantees_given_not_received():
    observer = WorldObserver("SWE", None)
    own = SimpleNamespace(relations={
        "FIN": {"guarantee": {"direction": "to"}},
        "NOR": {"guarantee": {"direction": "from"}},
        "DEN": {"opinion": 10},
    })
    world = SimpleNamespace(full=SimpleNamespace(countries={"SWE": own}))
    observer.refresh = lambda state: world
    assert observer.guarantees(GameState(country="SWE")) == {"FIN"}
    observer.refresh = lambda state: None
    assert observer.guarantees(GameState(country="SWE")) is None


def test_attach_world_wires_the_reader_into_the_directive_feedback():
    from hoi4_harness.adapters.mock import MockAdapter
    from hoi4_harness.config import HarnessConfig
    from hoi4_harness.env import HOI4Env

    env = HOI4Env(MockAdapter(country="SWE"), HarnessConfig())
    observer = SimpleNamespace(brief_lines=lambda state: [], guarantees=lambda state: {"FIN"})
    env.attach_world(observer)
    assert env.directives.guarantees(GameState()) == {"FIN"}
