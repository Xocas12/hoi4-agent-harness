"""#1456: the save worker child lets a save go before it reads another version of the file.

The child (#930) kept a save between its two reads, the public world and the own country, and
let it go after the second. That rule needs both reads to be of one version of the file. In the
full game of 2027-01-01 the harness had the game write a save every few seconds, the two reads
were seldom of one version, and each child held up to three saves: 0.91 to 0.99 GB where one is
0.33 GB, 2.4 GB more for four responders.

Here the child is run on a pair of pipes in this process (as in test_930), so what it holds can
be looked at: the file is rewritten between its reads.
"""

from __future__ import annotations

import io
import os
import pickle
import threading

import pytest

from hoi4_harness import save_worker
from hoi4_harness.adapters import savegame as sg
from hoi4_harness.adapters import saveindex
from test_930_save_worker import (  # noqa: F401 - fixtures
    big_save,
    diff,
    fresh,
    game,
    own_globals,
    read_here,
    worker,
)


class Child:
    """save_worker._serve on two pipes."""

    def __enter__(self):
        ask_r, ask_w = os.pipe()
        answer_r, answer_w = os.pipe()
        self.asks, self.answers = os.fdopen(ask_w, "wb"), os.fdopen(answer_r, "rb")
        self.served = threading.Thread(
            target=save_worker._serve,
            args=(os.fdopen(ask_r, "rb"), os.fdopen(answer_w, "wb")), daemon=True)
        self.served.start()
        return self

    def __exit__(self, *exc):
        self.asks.close()
        self.served.join(30)
        self.answers.close()

    def ask(self, kind: str, meta: dict, blobs=()):
        save_worker._send(self.asks, kind, meta, list(blobs))
        return save_worker._recv(self.answers)

    def settled(self) -> None:
        """The child has finished with the last answer (its trim comes after the answer)."""
        assert self.ask("hello", {})[0] == "ok"


def held_saves() -> list:
    """The byte buffers of every save this process holds, each once."""
    found = []
    for data in ([sg.held_bytes()[1]] if sg.held_bytes() else []) \
            + [entry[0] for entry in saveindex._BYTES] + [held.data for held in saveindex._HELD]:
        if data is not None and not any(data is other for other in found):
            found.append(data)
    return found


def context(game) -> bytes:                                                    # noqa: F811
    return pickle.dumps((game["layer"], None), protocol=pickle.HIGHEST_PROTOCOL)


def test_1456_a_child_asked_about_a_rewritten_file_holds_only_the_new_save(game):   # noqa: F811
    """The public read of one version, then the own read after the game wrote the file again,
    then a public read of a third version: after each the child holds that save and no other."""
    pytest.importorskip("numpy")                 # without it there is no index to be left behind
    path = game["save"]
    with Child() as child:
        assert child.ask("context", {"number": 1}, [context(game)])[0] == "ok"
        kind, meta, blobs = child.ask("public", {"path": str(path), "have": None})
        assert kind == "ok" and meta["index"] is True
        first = sg.held_bytes()[1]
        assert first == path.read_bytes() and len(held_saves()) == 1

        path.write_bytes(big_save("1936.4.1.12"))                # the game wrote a newer save
        kind, meta, blobs = child.ask("own", {"path": str(path), "me": "SWE", "also": ("GER",),
                                              "context": 1, "have": None})
        assert kind == "ok" and meta["data"] is True
        child.settled()
        second = sg.held_bytes()[1]
        assert second == path.read_bytes() and second != first
        assert [data is second for data in held_saves()] == [True], \
            "the child still holds the save of the version it read before"

        path.write_bytes(big_save("1936.5.1.12"))
        kind, meta, blobs = child.ask("public", {"path": str(path), "have": None})
        assert kind == "ok"
        child.settled()
        third = sg.held_bytes()[1]
        assert third == path.read_bytes()
        assert [data is third for data in held_saves()] == [True]
        assert sg.held_text() is None or sg.held_text()[0] == sg.held_bytes()[0]
    assert not child.served.is_alive()


def loaded(blob: bytes):
    """The own world of an answer, with stand-ins for what the asker holds (its text, its map)."""
    stand_ins = {"text": lambda: "the text", "layer": lambda: None, "names": lambda: None}
    return save_worker._In(io.BytesIO(blob), stand_ins).load()


def test_1456_the_answer_for_a_file_is_the_same_whatever_the_child_held_before(game):   # noqa: F811
    """The own read of a version, asked of a child that held another version and of one that
    held nothing: the save's bytes and its index come back byte for byte, and the world field
    by field (all but ``seconds``, how long the read took, which no two reads share)."""
    path = game["save"]
    newer = big_save("1936.4.1.12")
    own = {"path": str(path), "me": "SWE", "also": ("GER",), "context": 1, "have": None}

    with Child() as child:
        assert child.ask("context", {"number": 1}, [context(game)])[0] == "ok"
        assert child.ask("public", {"path": str(path), "have": None})[0] == "ok"
        path.write_bytes(newer)
        kind, meta, after_another = child.ask("own", own)
        assert kind == "ok"
        shape = {k: v for k, v in meta.items() if k not in ("took", "cpu")}
    sg.forget()
    saveindex.forget()
    with Child() as child:
        assert child.ask("context", {"number": 1}, [context(game)])[0] == "ok"
        kind, meta, alone = child.ask("own", own)
        assert kind == "ok"
    assert {k: v for k, v in meta.items() if k not in ("took", "cpu")} == shape
    assert len(alone) == len(after_another) == 3
    assert alone[1] == after_another[1] == newer                 # the save's bytes
    assert alone[2] == after_another[2]                          # the index of its braces
    assert diff(loaded(alone[0]), loaded(after_another[0]), "own") == []


def test_1456_a_real_child_that_held_another_version_gives_what_the_read_here_gives(
        game, worker):                                                          # noqa: F811
    """Through the child process itself: it has read one version, the game writes the file
    again, and both reads of the new version are what this process reads."""
    assert worker.public(game["save"]) is not None               # the child holds this version
    game["save"].write_bytes(big_save("1936.4.1.12"))
    public_here, data_here, own_here = read_here(game)
    fresh()
    own = worker.own(game["save"], "SWE", layer=game["layer"], also=("GER",), division_names=None)
    public = worker.public(game["save"])
    assert own is not None and public is not None, worker.stats()
    assert public.__dict__.pop("_bytes") == data_here
    assert diff(public, public_here, "public") == []
    assert diff(own, own_here, "own") == []
    assert worker.stats()["fallback"] == 0


def test_1456_a_file_that_was_not_rewritten_is_still_read_once_for_its_two_reads(game):   # noqa: F811
    """The rule of #930 stands: the save is kept for its second read and goes after it."""
    path = game["save"]
    with Child() as child:
        assert child.ask("context", {"number": 1}, [context(game)])[0] == "ok"
        kind, meta, _blobs = child.ask("public", {"path": str(path), "have": None})
        assert kind == "ok"
        disk = sg.DISK_READS
        kind, meta, _blobs = child.ask("own", {"path": str(path), "me": "SWE", "also": ("GER",),
                                               "context": 1, "have": meta["key"]})
        assert kind == "ok" and meta["data"] is False and sg.DISK_READS == disk
        child.settled()
        assert held_saves() == [] and sg.held_text() is None


def test_1456_a_file_that_cannot_be_looked_at_leaves_the_held_save_alone(game, tmp_path):   # noqa: F811
    """A path that is not there: nothing is let go, and the read says why as it did."""
    path = game["save"]
    with Child() as child:
        assert child.ask("public", {"path": str(path), "have": None})[0] == "ok"
        held = sg.held_bytes()[1]
        kind, meta, _blobs = child.ask("public", {"path": str(tmp_path / "gone.hoi4"), "have": None})
        assert kind == "error"
        assert sg.held_bytes()[1] is held
