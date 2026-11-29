"""#246 item 22: for hubs in states holding divisions under 70% supply, the weakest railway on the
best path to the capital through the player's own provinces; 0 when there is none."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness import supply as SU


class _Layer:
    """A line of provinces 1-2-3-4 and a branch 2-5; states: 1 (capital) = {1}, 2 = {2, 3},
    3 = {4}, 4 = {5}."""

    adjacent = {1: [2], 2: [1, 3, 5], 3: [2, 4], 4: [3], 5: [2]}
    states = {1: SimpleNamespace(provinces=[1]), 2: SimpleNamespace(provinces=[2, 3]),
              3: SimpleNamespace(provinces=[4]), 4: SimpleNamespace(provinces=[5])}
    _state = {1: 1, 2: 2, 3: 2, 4: 3, 5: 4}

    def neighbours(self, p, straits=True):
        return self.adjacent.get(p, [])

    def state_of(self, p):
        return self._state.get(p)


def _world(controllers=None):
    # province -> (hub level, railway level)
    logistics = {1: (0, 4), 2: (0, 3), 3: (0, 1), 4: (2, 2), 5: (1, 0)}
    owner = controllers or {}
    return SimpleNamespace(logistics=logistics,
                           controller_of=lambda p, layer: owner.get(p, "GER"))


def test_widest_path_keeps_the_best_lowest_level():
    best = SU.widest(_world(), "GER", _Layer(), 1)
    assert best == {1: 4, 2: 3, 3: 1, 4: 1}          # 5 has no railway


def test_bottlenecks_only_where_divisions_are_short():
    divs = [SimpleNamespace(state=3, supply=40.0), SimpleNamespace(state=4, supply=30.0),
            SimpleNamespace(state=2, supply=95.0)]
    found = SU.bottlenecks(_world(), "GER", _Layer(), 1, divs)
    assert found == [(5, 4, 0), (4, 3, 1)]
    line = SU.brief_lines(found, lambda s: f"S{s}")[0]
    assert "S4 hub: NO railway to the capital" in line and "S3 hub: railway level 1" in line
    assert "No tool queues a railway" in line


def test_enemy_held_provinces_cut_the_line():
    world = _world({3: "POL"})
    found = SU.bottlenecks(world, "GER", _Layer(), 1, [SimpleNamespace(state=3, supply=10.0)])
    assert found == [(4, 3, 0)]


def test_nothing_without_short_divisions():
    assert SU.bottlenecks(_world(), "GER", _Layer(), 1, [SimpleNamespace(state=3, supply=90.0)]) == []
