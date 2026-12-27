"""#991 on real game.log files: read whole and read in steps, the new reader applies the same
lines as the one before it and holds the same state at the same offset.

test_991_log_first_poll.py holds the two to each other on small logs, with every way a line can
end and at every cut, on every machine. This file does it on the logs of real sessions (0.2 to
19 MB each), which CI does not have. It is skipped unless a folder of them is named:

    HOI4_REAL_LOGS   a folder with copies of at least six real game.log files (*.log)

and then run as ``python -m pytest tests/test_991_real_logs.py -q``. The reader before the change
takes 15 s of CPU for a 19 MB log and each log is read by it six times, so allow some minutes.
"""

from __future__ import annotations

import os
import random
from pathlib import Path

import pytest

from hoi4_harness.adapters.logtail import LogTailAdapter
from test_991_log_first_poll import before, held, whole

LOGS = os.environ.get("HOI4_REAL_LOGS", "")
TAGS = ("GER", "SOV", "ENG")
#: Where a text file's reads ended (it took 8192 bytes at a time).
CHUNK = 8192


def real_logs() -> list[Path]:
    return sorted(Path(LOGS).glob("*.log")) if LOGS and Path(LOGS).is_dir() else []


pytestmark = pytest.mark.skipif(len(real_logs()) < 6,
                                reason="needs HOI4_REAL_LOGS (see the module's docstring)")
CASES = [pytest.param(log, tag, id=f"{log.stem}-{tag}") for log in real_logs() for tag in TAGS]


def cuts(data: bytes, name: str) -> list[int]:
    """Where a log is cut for the steps: at random bytes, around the edges of a text file's
    chunks, and between the two bytes of a line's end."""
    rng = random.Random(name)
    at = {rng.randrange(1, len(data)) for _ in range(24)}
    for _ in range(4):
        edge = rng.randrange(1, max(2, len(data) // CHUNK)) * CHUNK
        at.update((edge - 1, edge, edge + 1))
    for _ in range(6):
        end = data.find(b"\r\n", rng.randrange(0, len(data)))
        if end >= 0:
            at.update((end + 1, end + 2))                        # after the \r, and after the \n
    return sorted(c for c in at if 0 < c < len(data)) + [len(data)]


@pytest.mark.parametrize("log,tag", CASES)
def test_991_a_real_log_read_whole_leaves_the_same_state_and_offset(log, tag):
    data = log.read_bytes()
    a = LogTailAdapter(log, country=tag)
    n = a.poll()
    b = LogTailAdapter(log, country=tag)
    m = before(b)
    assert n == m and n > 0
    assert a._offset == b._offset == whole(data)
    assert held(a) == held(b)


@pytest.mark.parametrize("log,tag", CASES)
def test_991_a_real_log_read_in_steps_applies_the_same_lines_at_each(log, tag, tmp_path):
    data = log.read_bytes()
    grown = tmp_path / "game.log"
    grown.write_bytes(b"")
    a, b = LogTailAdapter(grown, country=tag), LogTailAdapter(grown, country=tag)
    done = 0
    for step, cut in enumerate(cuts(data, log.name)):
        with grown.open("ab") as handle:
            handle.write(data[done:cut])
        done = cut
        assert (a.poll(), a._offset) == (before(b), b._offset), (step, cut)
        assert a._offset == whole(data[:cut]), (step, cut)
        if step % 8 == 0:
            assert held(a) == held(b), (step, cut)
    assert held(a) == held(b)
    once = LogTailAdapter(log, country=tag)
    once.poll()
    assert held(a) == held(once)                                # as one read of the whole log
