"""#479: the command channel marshals a recipe and gates every post on the DLL reporting that its
signatures matched the running image; a stale DLL posts nothing."""

import struct
from pathlib import Path

import pytest

from hoi4_harness import cmdchannel
from hoi4_harness.cmdchannel import CommandChannel, NotReady, Recipe


class FakeTransport:
    def __init__(self, matched):
        self._matched = matched
        self.injected = False
        self.sent: list[bytes] = []
        self._acks: list[str] = []

    def inject(self, dll):
        self.injected = True

    def signatures_matched(self):
        return self._matched

    def send(self, message):
        self.sent.append(message)
        self._acks.append(f"LLMB|v5|dll|ack|ctor=0x{struct.unpack_from('<I', message, 0)[0]:x}")

    def acks(self):
        out, self._acks = self._acks, []
        return out


def test_479_recipe_packs_to_the_dll_struct_size_and_layout():
    blob = Recipe(ctor_rva=0x11d37d0, size=64, args=(5, 7)).pack()
    assert len(blob) == cmdchannel.RECIPE_BYTES == 48
    ctor, size, a0, a1, a2, a3, argc = struct.unpack("<II4QI", blob[:44])
    assert (ctor, size, a0, a1, argc) == (0x11d37d0, 64, 5, 7, 2)
    assert (a2, a3) == (0, 0)


def test_479_more_than_four_args_is_refused():
    with pytest.raises(ValueError):
        Recipe(ctor_rva=1, size=8, args=(1, 2, 3, 4, 5)).pack()


def test_479_post_sends_when_the_dll_signatures_matched():
    t = FakeTransport(matched=True)
    ch = CommandChannel(transport=t, dll=Path("llmb_cmd.dll"))
    ch.open()
    assert ch.ready() and ch.post(Recipe(0x11d37d0, 64, (5,))) == "sent"
    assert len(t.sent) == 1 and ch.deliver() == ["LLMB|v5|dll|ack|ctor=0x11d37d0"]


def test_479_negative_stale_dll_posts_nothing():
    """The DLL reports its signatures did not match (a stale build against a patched game): the
    channel refuses to post and sends nothing, so the caller falls back to the mod route."""
    t = FakeTransport(matched=False)
    ch = CommandChannel(transport=t, dll=Path("llmb_cmd.dll"))
    ch.open()
    assert not ch.ready()
    with pytest.raises(NotReady):
        ch.post(Recipe(0x11d37d0, 64, (5,)))
    assert t.sent == []


def test_479_negative_not_injected_posts_nothing():
    t = FakeTransport(matched=True)
    ch = CommandChannel(transport=t, dll=Path("llmb_cmd.dll"))
    with pytest.raises(NotReady):
        ch.post(Recipe(1, 8))
    assert t.sent == []


def test_479_not_ready_until_the_dll_reports():
    t = FakeTransport(matched=None)       # injected, no log line yet
    ch = CommandChannel(transport=t, dll=Path("llmb_cmd.dll"))
    ch.open()
    assert not ch.ready()
    with pytest.raises(NotReady):
        ch.post(Recipe(1, 8))
