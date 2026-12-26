"""#681: post_wait's "no ack in time" is a distinct Pending result carrying the sequence number,
not None read as "not sent": the DLL drains its queue on the next frame, so the command still
runs. Posting the same command again asks late(seq) first, so a late ack yields one post."""

from __future__ import annotations

import struct

from hoi4_harness import cmdchannel
from hoi4_harness.cmdchannel import CommandChannel, Pending, Recipe


class LateDll:
    """A DLL that takes every command but logs its ack only after ``frames`` more looks."""

    def __init__(self):
        self.sent: list[int] = []
        self.queued: list[int] = []
        self.logged: list[str] = []
        self.hitch = True

    def inject(self, dll):
        pass

    def signatures_matched(self):
        return True

    def send(self, message):
        seq = struct.unpack_from("<I", message, 4)[0]
        self.sent.append(seq)
        self.queued.append(seq)

    def acks(self):
        if self.hitch:                              # no frame drawn: nothing drained
            return []
        out = [f"LLMB|v5|dll|ack|seq={seq}|ctor=0x1|posted=1" for seq in self.queued]
        self.queued = []
        self.logged += out
        return out


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += max(seconds, 0.01)


def _channel():
    dll = LateDll()
    channel = CommandChannel(dll, dll="x.dll")
    channel.open()
    return channel, dll


RECIPE = Recipe(0x11d37d0, 64, (5, 7), name="CDiplomacyCommand")


def test_681_an_ack_that_comes_late_is_pending_and_the_retry_finds_it_with_one_post():
    channel, dll = _channel()
    clock = Clock()
    first = channel.post_wait(RECIPE, 1.0, sleep=clock.sleep, clock=clock)
    assert isinstance(first, Pending) and not first and first.seq == dll.sent[0]
    again = channel.post_wait(RECIPE, 1.0, sleep=clock.sleep, clock=clock)
    assert isinstance(again, Pending) and again.repeat and len(dll.sent) == 1   # not posted twice
    dll.hitch = False                               # a frame is drawn: the DLL drains its queue
    late = channel.post_wait(RECIPE, 1.0, sleep=clock.sleep, clock=clock)
    assert isinstance(late, cmdchannel.Ack) and late.seq == first.seq
    assert len(dll.sent) == 1 and len(dll.logged) == 1                          # one post, one ack
    assert channel.post_wait(RECIPE, 1.0, sleep=clock.sleep, clock=clock).seq != first.seq


def test_681_a_command_pending_past_its_time_is_posted_again():
    channel, dll = _channel()
    clock = Clock()
    channel.post_wait(RECIPE, 1.0, sleep=clock.sleep, clock=clock)
    clock.now += cmdchannel.PENDING_S + 1
    channel.post_wait(RECIPE, 1.0, sleep=clock.sleep, clock=clock)
    assert len(dll.sent) == 2


def test_681_another_command_is_not_held_by_a_pending_one():
    channel, dll = _channel()
    clock = Clock()
    channel.post_wait(RECIPE, 1.0, sleep=clock.sleep, clock=clock)
    other = Recipe(0x11d37d0, 64, (6, 7), name="CDiplomacyCommand")
    assert isinstance(channel.post_wait(other, 1.0, sleep=clock.sleep, clock=clock), Pending)
    assert len(dll.sent) == 2


def test_681_the_production_route_says_sent_not_no_answer():
    import pytest

    from hoi4_harness import prodcmd

    pending = Pending(7)
    assert "not acknowledged yet" in pending.text and "seq 7" in pending.text

    class Ch:
        def post_wait(self, recipe, ack_s):
            return pending

    route = prodcmd.ProductionRoute.__new__(prodcmd.ProductionRoute)
    route.layouts, route.ack_s = None, 1.0
    with pytest.raises(prodcmd.NotNow) as err:
        route._post(Ch(), "CAutosave", flag=1)
    assert "not acknowledged yet" in str(err.value) and "no answer" not in str(err.value)
