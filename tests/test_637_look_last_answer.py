"""#637: a look the bound stops while the harness reads a save answers with the same look's
last answer, marked as such, instead of only "not ready".

Rehearsal 10 leg 2: `look economy` was refused at the 20 s bound twice ("the harness is still
reading the save or building the tree") while the tree build read a 75 MB save.
"""

from __future__ import annotations

import threading

from hoi4_harness import tools


def _host(look_fn):
    host = tools.ToolHost("GER", lambda tag, order: {"accepted": True}, look_fn=look_fn)
    return host


def test_637_a_stopped_look_answers_with_its_last_answer_marked():
    slow, calls = threading.Event(), []

    def look_fn(view, ident):
        calls.append(view)
        if len(calls) > 1:
            slow.wait(5)                       # the second read waits on a save parse
        return {"view": view, "as_of": "1941-12-01", "text": f"{view} page"}

    host = _host(look_fn)
    host.look_bound_s = 0.05
    try:
        first = host.call("look", {"view": "economy"})
        assert not first.is_error and "economy page" in first.text
        again = host.call("look", {"view": "economy"})
    finally:
        slow.set()
    assert not again.is_error
    assert again.text.startswith("look economy: the harness is reading a newer save")
    assert "last answer" in again.text and "1941-12-01" in again.text


def test_637_a_stopped_look_with_no_earlier_answer_is_still_not_ready():
    slow = threading.Event()

    def look_fn(view, ident):
        slow.wait(5)
        return "page"

    host = _host(look_fn)
    host.look_bound_s = 0.05
    try:
        out = host.call("look", {"view": "economy"})
    finally:
        slow.set()
    assert out.is_error and "not ready after 0.05 s" in out.text


def test_637_an_error_answer_is_not_kept_as_a_last_answer():
    slow, calls = threading.Event(), []

    def look_fn(view, ident):
        calls.append(view)
        if len(calls) > 1:
            slow.wait(5)
        return {"error": "no such state"}

    host = _host(look_fn)
    host.look_bound_s = 0.05
    try:
        assert host.call("look", {"view": "state", "id": "9999"}).is_error
        out = host.call("look", {"view": "state", "id": "9999"})
    finally:
        slow.set()
    assert out.is_error and "not ready" in out.text


def test_637_the_last_answers_kept_are_bounded():
    host = _host(lambda view, ident: f"{view} {ident}")
    for i in range(tools.LAST_LOOKS + 10):
        host.call("look", {"view": "state", "id": str(i)})
    assert len(host._last_looks) == tools.LAST_LOOKS
