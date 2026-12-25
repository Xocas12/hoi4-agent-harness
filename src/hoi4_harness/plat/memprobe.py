"""``hoi4-harness mem-probe``: which node layout a running game's mailbox has (#470). Read-only.

The live channel finds the mod's mailbox cells by the names their nodes carry (varnodes.py). How
a node is laid out depends on the C++ library the game was built with, and only the Windows
build was measured. This probe is the measurement for another build: it opens the game
read-only, runs the same locate under every known layout, and says which one finds a mailbox
that passes the self-check (``slot`` equals the slot, the switch is on, ``h`` agrees with the
beacon). ``--save`` records the answer for the live channel (plat.memory.layout_for).

When no layout passes, ``--dump`` prints the bytes around the first raw copies of the beacon's
name that sit in writable memory, with the 8-byte words around them decoded: enough to write a
new layout as JSON (varnodes.NodeLayout.to_json) and name it in ``HOI4_NODE_LAYOUT``, without a
change to the code.

It needs a game that is running a save with the AI mod loaded and the clock moved at least one
hour: the mailbox nodes do not exist before that.
"""

from __future__ import annotations

import struct
from collections.abc import Callable, Iterable

from .. import varnodes

RAW = varnodes.BEACON.encode("ascii") + b"\0"
DUMP_BEFORE, DUMP_AFTER = 48, 64


def probe(proc, layouts: Iterable[varnodes.NodeLayout] | None = None, *,
          locate: Callable[..., varnodes.LocateReport] = varnodes.locate_mailboxes,
          move_wait_s: float = 6.0) -> dict:
    """The locate under each layout: ``{"layouts": {name: {...}}, "passing": [names]}``.
    ``proc`` is read only; its own ``layout`` attribute is put back afterwards."""
    had = getattr(proc, "layout", None)
    rows: dict[str, dict] = {}
    passing = []
    try:
        known = list(layouts or varnodes.LAYOUTS.values())
        if layouts is None and had is not None and had not in known:
            known.append(had)                    # a described layout (HOI4_NODE_LAYOUT) is tried too
        tried: dict[str, varnodes.NodeLayout] = {}
        for layout in known:
            tried[layout.name] = layout
            proc.layout = layout
            report = locate(proc, move_wait_s=move_wait_s)
            rows[layout.name] = {
                "beacon_nodes": report.beacons, "slots_found": sorted(report.cells),
                "scales": sorted({c.scale for c in report.cells.values()}),
                "rejected": {str(k): v for k, v in report.rejected.items()},
                "scan_s": round(report.scan_s, 2), "gb_read": round(report.stats.bytes_read / 1e9, 3)}
            if report.cells:
                passing.append(layout.name)
    finally:
        if had is None:
            try:
                del proc.layout
            except AttributeError:
                pass
        else:
            proc.layout = had
    return {"layouts": rows, "passing": passing, "tried": tried}


def dump(proc, limit: int = 8, chunk: int = 4 << 20) -> list[dict]:
    """The first ``limit`` raw copies of the beacon's name in writable memory, each with the
    bytes around it: for deriving a layout no known one matches."""
    out: list[dict] = []
    for base, size in proc.regions():
        offset = 0
        while offset < size and len(out) < limit:
            n = min(chunk, size - offset)
            data = proc.read(base + offset, n + min(DUMP_AFTER, size - offset - n)) or b""
            i = data.find(RAW)
            while i != -1 and i < n and len(out) < limit:
                lo = max(0, i - DUMP_BEFORE)
                piece = data[lo:i + DUMP_AFTER]
                at = base + offset + i
                words = []
                start = lo + (-(base + offset + lo)) % 8          # the first 8-aligned byte
                for w in range(start, min(len(data) - 8, i + DUMP_AFTER - 8) + 1, 8):
                    value = struct.unpack_from("<q", data, w)[0]
                    words.append({"offset": w - i, "hex": f"{value & (2**64 - 1):#018x}", "int": value,
                                  "points_at_name": value == at,
                                  "beacon_at": (varnodes.classify_beacon(value) or (0, None))[1]})
                out.append({"name_at": hex(at), "aligned": at % 8, "bytes_from": lo - i,
                            "hex": piece.hex(), "words": words})
                i = data.find(RAW, i + 1)
            offset += n
        if len(out) >= limit:
            break
    return out


def render(result: dict, default: str) -> list[str]:
    lines = []
    for name, row in result["layouts"].items():
        mark = "PASS" if name in result["passing"] else "no  "
        lines.append(f"{mark} {name:<11} beacon nodes {row['beacon_nodes']:>4}  mailboxes for slots "
                     f"{row['slots_found'] or '-'}  ({row['gb_read']} GB in {row['scan_s']} s)"
                     + (f"  {'; '.join(row['rejected'].values())}" if row["rejected"] else ""))
    passing = result["passing"]
    if len(passing) == 1:
        lines.append(f"layout: {passing[0]}"
                     + ("  (the platform default)" if passing[0] == default
                        else f"  (NOT the platform default, {default}: use --save, and report it)"))
    elif not passing:
        lines.append("no known layout finds a mailbox. Is a save loaded with the AI mod, and has "
                     "the clock moved an hour? If so, run again with --dump and report the output.")
    else:
        lines.append(f"more than one layout passes ({', '.join(passing)}): report this output.")
    return lines
