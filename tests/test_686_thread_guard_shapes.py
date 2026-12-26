"""#686: the thread guard sees harness code behind a functools.partial, a threading.Timer's
``function``, a lambda over a harness object, and a harness callable passed as an argument.
The threads here are made and never started: harness_thread reads only their fields."""

from __future__ import annotations

import functools
import threading

import thread_guard
from hoi4_harness import session_pids
from hoi4_harness.session_pids import GamePids


def _book(tmp_path):
    return GamePids(tmp_path / "pids.json", since=0, find=lambda: [])


def test_686_a_partial_over_a_harness_method_is_seen(tmp_path):
    book = _book(tmp_path)
    thread = threading.Thread(target=functools.partial(book.refresh), daemon=True)
    assert thread_guard.harness_thread(thread)


def test_686_a_timer_over_a_partial_is_seen_as_the_clock_hold_uses(tmp_path):
    book = _book(tmp_path)
    timer = threading.Timer(60, functools.partial(book.refresh))
    assert thread_guard.harness_thread(timer)
    assert thread_guard.harness_thread(threading.Timer(60, session_pids.list_processes))


def test_686_a_lambda_over_a_harness_object_is_seen(tmp_path):
    book = _book(tmp_path)
    thread = threading.Thread(target=lambda: book.refresh(), daemon=True)
    assert thread_guard.harness_thread(thread)


def test_686_a_harness_callable_among_the_arguments_is_seen(tmp_path):
    book = _book(tmp_path)

    def run(fn):
        fn()

    assert thread_guard.harness_thread(threading.Thread(target=run, args=(book.refresh,)))


def test_686_plain_threads_and_timers_are_not_harness_threads():
    stop = threading.Event()
    assert not thread_guard.harness_thread(threading.Thread(target=stop.wait))
    assert not thread_guard.harness_thread(threading.Timer(60, functools.partial(stop.set)))
    assert not thread_guard.harness_thread(threading.Thread(target=lambda: stop.wait(1)))
