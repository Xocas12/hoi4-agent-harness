"""take_focus says True only when the game IS in front afterwards, and retries a refused request
with SwitchToThisWindow. Live 11-30 the overnight bench waited half an hour on a load walk while
SetForegroundWindow was refused and take_focus said True after every request."""

from __future__ import annotations

from hoi4_harness.adapters.window import take_focus

GAME, EDITOR = 101, 202


class _User32:
    def __init__(self, set_works: bool, switch_works: bool):
        self.front = EDITOR
        self.set_works, self.switch_works = set_works, switch_works
        self.calls = []

    def IsIconic(self, h):
        return False

    def GetForegroundWindow(self):
        return self.front

    def GetWindowThreadProcessId(self, h, _):
        return 7

    def AttachThreadInput(self, a, b, on):
        return True

    def SetForegroundWindow(self, h):
        self.calls.append("set")
        if self.set_works:
            self.front = h

    def SwitchToThisWindow(self, h, alt_tab):
        self.calls.append("switch")
        if self.switch_works:
            self.front = h


def _take(u):
    return take_focus("Hearts of Iron IV", user32=u, find=lambda _t: GAME, pause=lambda _s: None,
                      thread_id=lambda: 1)


def test_a_granted_request_is_true_without_the_fallback():
    u = _User32(set_works=True, switch_works=True)
    assert _take(u) is True and u.calls == ["set"]


def test_a_refused_request_falls_back_to_a_task_switch():
    u = _User32(set_works=False, switch_works=True)
    assert _take(u) is True and u.calls == ["set", "switch"]


def test_refused_both_ways_is_false_not_true():
    u = _User32(set_works=False, switch_works=False)
    assert _take(u) is False and u.front == EDITOR


def test_no_window_is_false():
    assert take_focus("x", user32=_User32(True, True), find=lambda _t: None) is False
