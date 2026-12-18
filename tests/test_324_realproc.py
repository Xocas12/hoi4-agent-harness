"""#324, slow and Windows only: locate the mailbox in a real child process through WinProcess,
reading only, and record the GB/s and the time to find.

The child holds ``HOI4_REALPROC_MB`` (default 1024) MB of committed read-write memory with
thousands of copies of the names in it, a mailbox laid out as the game lays out variables
(name node + int64 x100000) for slot 1, a thread that moves the beacon and h every 0.2 s, and
a page it decommits while the parent scans.

    HOI4_SLOW_TESTS=1 PYTHONPATH=src python -m pytest tests/test_324_realproc.py -q -s
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32" or not os.environ.get("HOI4_SLOW_TESTS"),
                                reason="slow, Windows only: set HOI4_SLOW_TESTS=1")

CHILD = r'''
import ctypes, json, os, random, struct, sys, threading, time
from pathlib import Path
ctl = Path(sys.argv[1]); size = int(sys.argv[2]) << 20
k = ctypes.WinDLL("kernel32", use_last_error=True)
k.VirtualAlloc.restype = ctypes.c_void_p
k.VirtualAlloc.argtypes = (ctypes.c_void_p, ctypes.c_size_t, ctypes.c_ulong, ctypes.c_ulong)
k.VirtualFree.argtypes = (ctypes.c_void_p, ctypes.c_size_t, ctypes.c_ulong)
base = k.VirtualAlloc(None, size, 0x3000, 0x04)
ctypes.memset(base, 0x5A, size)
rng = random.Random(7)
NAMES = ["llmb_mb_" + n for n in ("beacon", "op", *(f"a{i}" for i in range(8)), "seq", "ack",
                                  "spare", "h", "slot", "on", "disc")]
def put(at, data):
    ctypes.memmove(at, data, len(data))
def header(name):
    return name.encode().ljust(16, b"\0") + struct.pack("<QQ", len(name), 15)
for _ in range(20000):                    # name copies with garbage after them
    name = rng.choice(NAMES)
    put(base + rng.randrange(0, size - 64), name.encode() + b"\0" + bytes([rng.randrange(256)]) * 7)
for _ in range(200):                      # full headers, far from the mailbox
    put(base + rng.randrange(0, size // 8 - 8) * 8, header(rng.choice(NAMES)) + struct.pack("<q", 0))
box = base + (size // 2) - (size // 2) % 8
cells = {}
for i, name in enumerate(NAMES):
    at = box + i * 112 + 8
    put(at, header(name) + struct.pack("<q", 0))
    cells[name] = at + 32
def setv(name, value):
    put(cells[name], struct.pack("<q", int(value * 100000)))
setv("llmb_mb_slot", 1); setv("llmb_mb_on", 1)
(ctl / "cells.json").write_text(json.dumps({n: a for n, a in cells.items()}))
def tick():
    h = 0
    while not (ctl / "stop").exists():
        h = (h + 1) % 1000
        setv("llmb_mb_h", h)
        setv("llmb_mb_beacon", 1001000 + h)
        if (ctl / "decommit").exists() and not (ctl / "decommitted").exists():
            k.VirtualFree(ctypes.c_void_p(base + size // 4), 4096, 0x4000)
            (ctl / "decommitted").write_text("1")
        time.sleep(0.2)
threading.Thread(target=tick, daemon=True).start()
(ctl / "ready").write_text("1")
while not (ctl / "stop").exists():
    time.sleep(0.1)
'''


def test_324_locate_in_a_real_process_reading_only(tmp_path):
    from hoi4_harness import memchannel, varnodes

    size_mb = int(os.environ.get("HOI4_REALPROC_MB", "1024"))
    script = tmp_path / "child.py"
    script.write_text(CHILD, encoding="utf-8")
    child = subprocess.Popen([sys.executable, str(script), str(tmp_path), str(size_mb)])
    try:
        deadline = time.monotonic() + 120
        while not (tmp_path / "ready").exists():
            assert child.poll() is None and time.monotonic() < deadline
            time.sleep(0.1)
        cells = json.loads((tmp_path / "cells.json").read_text())
        proc = memchannel.WinProcess.open(child.pid, read_only=True)
        (tmp_path / "decommit").write_text("1")
        started = time.perf_counter()
        report = varnodes.locate_mailboxes(proc, [1])
        seconds = time.perf_counter() - started
        assert 1 in report.cells, report.rejected
        assert report.cells[1].addrs == cells
        assert report.cells[1].scale == 100000
        b0 = varnodes.guard(proc, cells["llmb_mb_beacon"], "llmb_mb_beacon")
        time.sleep(0.6)
        assert varnodes.guard(proc, cells["llmb_mb_beacon"], "llmb_mb_beacon") != b0
        gb = report.stats.bytes_read / 1e9
        print(f"\nrealproc: {gb:.2f} GB read in {seconds:.2f} s ({gb / seconds:.2f} GB/s), lost "
              f"{report.stats.bytes_lost} bytes, passes {report.passes}")
        assert report.stats.bytes_lost <= 4096 * 2
        with pytest.raises(memchannel.ChannelError):
            proc.write(cells["llmb_mb_op"], memchannel.encode(1, 100000))
        proc.close()
    finally:
        (tmp_path / "stop").write_text("1")
        try:
            child.wait(10)
        except subprocess.TimeoutExpired:
            child.kill()
