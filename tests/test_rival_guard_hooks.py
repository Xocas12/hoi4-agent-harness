"""Rival and co-op hook the key layer after the shared input guard did: both must hear our keys.

12-16, live: rival's hooks replaced the guard's, so the guard took the harness's own keys for a
person and stopped every console window at its first character."""

from types import SimpleNamespace

import pytest

from hoi4_harness.adapters.input_driver import PersonActive
from hoi4_harness.adapters.input_guard import InputGuard
from hoi4_harness.adapters.keys import ScanCodeKeys
from hoi4_harness.rival.safety import KeyWatch, hook_keys


class Clock:
    """The system's last-input stamp: every key event, ours or a person's, moves it."""

    supported = True

    def __init__(self):
        self.stamp = 1000

    def tick(self):
        return self.stamp

    def idle_seconds(self):
        return 60.0

    def touch(self):
        self.stamp += 7


class Policy:
    def __init__(self, clock):
        self.clock, self.expect = clock, None

    def begin(self):
        self.expect = self.clock.tick()

    def end(self):
        pass

    def note_own_input(self):
        self.expect = self.clock.tick()

    def interrupted(self):
        return None if self.clock.tick() == self.expect else "the person"


def _wire(clock, *, overwrite=False):
    keys = ScanCodeKeys(send=lambda code, up: clock.touch(), sleep=lambda s: None)
    guard = InputGuard(clock, sleep=lambda s: None)
    guard.attach_keys(keys)                       # what headless does when the adapter is built
    watch = KeyWatch(Policy(clock))
    driver = SimpleNamespace(input_guard=guard)
    if overwrite:                                 # the wiring before the fix
        keys.on_send, keys.before_send = watch.own_input, watch.check
    else:
        hook_keys(driver, keys, watch)
    return keys, guard, watch


def _type(keys, guard, watch, clock, person_at=None):
    watch.begin()
    with guard.sequence("type", "run llmb_turn.txt"):
        for i, char in enumerate("run llmb_turn.txt"):
            if i == person_at:
                clock.touch()                     # a key of the person's
            guard.checkpoint()
            watch.before("type", char)
            keys.type_text(char)
    watch.end()


def test_rival_hooks_keep_the_guards_own_stamp():
    clock = Clock()
    keys, guard, watch = _wire(clock)
    _type(keys, guard, watch, clock)              # no PersonActive: our own keys are ours
    assert guard.tripped is None and watch.tripped is None


def test_overwriting_the_hooks_trips_on_our_own_keys():
    clock = Clock()
    keys, guard, watch = _wire(clock, overwrite=True)
    with pytest.raises(PersonActive):
        _type(keys, guard, watch, clock)


def test_a_person_still_stops_the_window():
    clock = Clock()
    keys, guard, watch = _wire(clock)
    with pytest.raises(PersonActive):
        _type(keys, guard, watch, clock, person_at=5)


def test_no_guard_is_fine():
    clock = Clock()
    keys = ScanCodeKeys(send=lambda code, up: clock.touch(), sleep=lambda s: None)
    watch = KeyWatch(Policy(clock))
    hook_keys(SimpleNamespace(), keys, watch)
    assert keys.on_send == watch.own_input and keys.before_send == watch.check
