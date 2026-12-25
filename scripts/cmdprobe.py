"""Read-only probe: does the running hoi4.exe match the command map of the file? (live probe P1,
docs/llm-control-design.md)

    python scripts/cmdprobe.py --pid <game pid> [--exe <install>/hoi4.exe] [--out report.json]

Opens the process with PROCESS_VM_READ | PROCESS_QUERY_INFORMATION only. It cannot write, it
sends the game no input, and it does not need the game in front. It finds where the image is
loaded, then compares the PE timestamp, the first bytes of the functions commands are posted
through and every command class's vtable with the file on disk. Exit 0 when all match.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hoi4_harness import cmdmap  # noqa: E402
from hoi4_harness.memchannel import WinProcess  # noqa: E402

MEM_COMMIT, MEM_IMAGE = 0x1000, 0x1000000


def image_bases(proc: WinProcess) -> list[int]:
    """Allocation bases of mapped images (VirtualQueryEx, Type == MEM_IMAGE), lowest first."""

    class MBI(ctypes.Structure):
        _fields_ = [("BaseAddress", ctypes.c_void_p), ("AllocationBase", ctypes.c_void_p),
                    ("AllocationProtect", ctypes.c_ulong), ("PartitionId", ctypes.c_ushort),
                    ("RegionSize", ctypes.c_size_t), ("State", ctypes.c_ulong),
                    ("Protect", ctypes.c_ulong), ("Type", ctypes.c_ulong)]

    out: list[int] = []
    address = 0
    mbi = MBI()
    while address < 0x7FFFFFFF0000:
        if not proc._k.VirtualQueryEx(proc._h, ctypes.c_void_p(address), ctypes.byref(mbi),
                                      ctypes.sizeof(mbi)):
            break
        base = int(mbi.AllocationBase or 0)
        if mbi.State == MEM_COMMIT and mbi.Type == MEM_IMAGE and base and base not in out:
            out.append(base)
        address = int(mbi.BaseAddress or 0) + (mbi.RegionSize or 0x1000)
    return out


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--pid", type=int, required=True)
    p.add_argument("--exe", type=Path, default=None, help="default: the process's own image path")
    p.add_argument("--out", type=Path, default=None)
    a = p.parse_args(argv)
    proc = WinProcess.open(a.pid, read_only=True)
    try:
        exe = a.exe or Path(proc.image)
        data = exe.read_bytes()
        stamp = cmdmap.read_image(data).timestamp
        report = {"ok": False, "problems": [f"no loaded image has the file's PE timestamp {stamp}"]}
        for base in image_bases(proc):
            head = proc.read(base, 0x400)
            if cmdmap.loaded_timestamp(head) == stamp:
                report = cmdmap.verify_running(data, proc.read, base)
                break
        report["pid"], report["exe"] = a.pid, str(exe)
    finally:
        proc.close()
    text = json.dumps(report, indent=1)
    print(text)
    if a.out:
        a.out.write_text(text + "\n", encoding="utf-8")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
