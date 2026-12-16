"""Map hoi4.exe's console command table, read-only, for the DLL fallback (docs/dll-channel.md).

Reads a copy of (or the installed) hoi4.exe and prints, as JSON:

* the RVA of the strings ``run``, ``eval_effect``, ``effect``, ``Unknown command``;
* every RIP-relative ``lea`` in .text that points at them;
* the .pdata function each reference sits in (start, end), so the command table's builder and
  the dispatcher that prints "Unknown command" are named by address;
* the command table: for each command name string the table builder loads, the handler pointer
  it stores next (``lea rax, [rip + handler]``), with the handler's first 24 bytes as a
  signature to find it again after a patch.

Standard library only; it decodes just the 7-byte ``lea r64, [rip + disp32]`` form, which is all
the table builder uses. Nothing is written anywhere.

    python scripts/hoi4_console_map.py \
        "C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV/hoi4.exe"
"""

from __future__ import annotations

import bisect
import json
import re
import struct
import sys
from pathlib import Path

WANTED = ("run", "eval_effect", "effect", "help")


def sections(data: bytes) -> dict[str, tuple[int, int, int]]:
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    count = struct.unpack_from("<H", data, pe + 6)[0]
    optional = struct.unpack_from("<H", data, pe + 20)[0]
    out = {}
    for i in range(count):
        name, vsize, va, _rsize, ptr = struct.unpack_from("<8sIIII", data, pe + 24 + optional + 40 * i)
        out[name.rstrip(b"\0").decode()] = (va, vsize, ptr)
    return out


def main(path: str) -> dict:
    data = Path(path).read_bytes()
    sec = sections(data)
    text_va, text_size, text_ptr = sec[".text"]
    rd_va, rd_size, rd_ptr = sec[".rdata"]
    pd_va, pd_size, pd_ptr = sec[".pdata"]

    def rva_of(offset: int, base) -> int:
        va, _, ptr = base
        return offset - ptr + va

    def cstr(rva: int) -> str | None:
        off = rva - rd_va + rd_ptr
        if not rd_ptr <= off < rd_ptr + rd_size:
            return None
        end = data.find(b"\0", off, off + 100)
        raw = data[off:end]
        return raw.decode("latin1") if end > off and all(32 <= c < 127 for c in raw) else None

    funcs = sorted(e for e in (struct.unpack_from("<III", data, pd_ptr + 12 * i)
                               for i in range(pd_size // 12)) if e[0])
    starts = [f[0] for f in funcs]

    def function(rva: int):
        i = bisect.bisect_right(starts, rva) - 1
        return funcs[i][:2] if i >= 0 and funcs[i][0] <= rva < funcs[i][1] else None

    text = data[text_ptr:text_ptr + text_size]
    leas = []
    for m in re.finditer(rb"[\x48\x4c]\x8d[\x05\x0d\x15\x1d\x25\x2d\x35\x3d]", text):
        i = m.start()
        disp = struct.unpack_from("<i", text, i + 3)[0]
        reg = (m.group()[2] >> 3) & 7 | (8 if m.group()[0] == 0x4C else 0)
        leas.append((text_va + i, text_va + i + 7 + disp, reg))

    strings = {}
    for s in ("run", "eval_effect", "effect", "Unknown command"):
        for m in re.finditer(re.escape(s.encode()) + b"\0", data[rd_ptr:rd_ptr + rd_size]):
            if data[rd_ptr + m.start() - 1] == 0:
                strings.setdefault(s, []).append(rva_of(rd_ptr + m.start(), sec[".rdata"]))
    refs = {s: [(hex(at), [hex(x) for x in (function(at) or ())]) for at, tgt, _ in leas if tgt in rvas]
            for s, rvas in strings.items()}

    table_fn = function(next(at for at, tgt, _ in leas if tgt in strings.get("run", [])))
    table = {}
    last_name = None
    for at, tgt, reg in leas:
        if not table_fn[0] <= at < table_fn[1]:
            continue
        name = cstr(tgt) if reg == 2 else None            # rdx: a string argument
        if name is not None and last_name is None and re.fullmatch(r"[a-z_.0-9]+", name):
            last_name = name
        elif reg == 0 and text_va <= tgt < text_va + text_size and last_name:   # rax: handler
            if last_name in WANTED and last_name not in table:
                off = tgt - text_va + text_ptr
                table[last_name] = {"handler": hex(tgt), "lea_at": hex(at),
                                    "signature": data[off:off + 24].hex(" ")}
            last_name = None
    unknown = refs.get("Unknown command", [])
    return {"image": Path(path).name, "size": len(data),
            "strings": {k: [hex(v) for v in vs] for k, vs in strings.items()},
            "references": refs, "command_table_builder": [hex(x) for x in table_fn],
            "dispatcher_candidate": unknown[0][1] if unknown else None, "commands": table}


if __name__ == "__main__":
    print(json.dumps(main(sys.argv[1]), indent=1))
