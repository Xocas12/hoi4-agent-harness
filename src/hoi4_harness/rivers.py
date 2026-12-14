"""River crossings between provinces, from ``map/rivers.bmp``.

An attack across a river loses ``RIVER_CROSSING_PENALTY`` (small, -30% in vanilla) or
``RIVER_CROSSING_PENALTY_LARGE`` (-60%) for the divisions that cross it. The save names no river
(battles.py: the combat block has no modifier field for it), and no map file lists crossings: the
game works them out from the river picture. So does this.

``rivers.bmp`` is an 8-bit paletted picture the size of ``provinces.bmp``. Palette indices up to
``RIVER_SMALL_STOP_INDEX`` (6) are small rivers, up to ``RIVER_LARGE_STOP_INDEX`` (11) large ones,
anything above (254, 255) land or sea without a river (combat_rules.py reads both indices from the
playset's defines). Where two neighbouring pixels belong to different provinces they are a border
contact; a river pixel on either side makes it a river contact. A river that ends just inside a
province touches its border for a few pixels, so a pair counts as a crossing only when at least
``MIN_SHARE`` of its contacts, and ``MIN_PIXELS`` of them, are river. Large when at least half of
the river contacts are large-river pixels.

The method is Clausewitz-MCP's (github.com/smerss/Clausewitz-MCP, MIT, ``calling/mapdata.py``,
whose author settled on the same conservative share because a false crossing cancels attacks for
nothing). It is a reading of the picture, not the game's own crossing table, which no file holds.

One pass over the whole picture takes some seconds in pure Python, so the result is cached next to
the map cache, keyed by the map's own key, the river picture's size and time, and the thresholds.
"""

from __future__ import annotations

import hashlib
import json
import os
import struct
from pathlib import Path

from .mapdata import default_cache_dir, resolve_file

MIN_SHARE = 0.30
MIN_PIXELS = 3
CACHE_VERSION = 1

NONE, SMALL, LARGE = 0, 1, 2


class RiverPicture:
    """``map/rivers.bmp``: 8-bit paletted, rows read top-down whatever the file's order."""

    def __init__(self, data: bytes):
        if data[:2] != b"BM":
            raise ValueError("rivers picture is not a BMP")
        self.offset = struct.unpack_from("<I", data, 10)[0]
        width, height, _planes, bpp = struct.unpack_from("<iiHH", data, 18)
        if bpp != 8:
            raise ValueError(f"rivers picture is {bpp}-bit; an 8-bit paletted one is expected")
        self.width, self.height = abs(width), abs(height)
        self.bottom_up = height > 0
        self.stride = (self.width + 3) & ~3
        self.data = data

    @classmethod
    def open(cls, path: Path) -> RiverPicture:
        return cls(Path(path).read_bytes())

    def row(self, y: int) -> bytes:
        r = self.height - 1 - y if self.bottom_up else y
        start = self.offset + r * self.stride
        return self.data[start:start + self.width]


def rivers_file(playset) -> Path | None:
    """The playset's river picture: ``default.map``'s ``rivers`` entry, ``rivers.bmp`` by default."""
    name = "rivers.bmp"
    path = resolve_file(playset, "map/default.map")
    if path is not None:
        for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            line = line.split("#", 1)[0]
            if "=" in line:
                key, value = (s.strip() for s in line.split("=", 1))
                if key == "rivers":
                    name = value.strip('"')
    return resolve_file(playset, f"map/{name}")


def count_contacts(layer, rivers: RiverPicture, small_stop: int = 6, large_stop: int = 11
                   ) -> dict[tuple[int, int], list[int]]:
    """``{(a, b): [border contacts, river contacts, large-river contacts]}`` for every pair of
    land provinces that touch, ``a < b``."""
    bmp = layer.picture()
    if (bmp.width, bmp.height) != (rivers.width, rivers.height):
        raise ValueError(f"rivers picture is {rivers.width}x{rivers.height}, the province picture "
                         f"{bmp.width}x{bmp.height}")
    land = {p.colour: p.id for p in layer.provinces.values() if p.kind == "land" and p.id}
    counts: dict[tuple[int, int], list[int]] = {}

    def note(ca: int, cb: int, ra: int, rb: int) -> None:
        a, b = land.get(ca), land.get(cb)
        if a is None or b is None:
            return
        key = (a, b) if a < b else (b, a)
        c = counts.get(key)
        if c is None:
            c = counts[key] = [0, 0, 0]
        c[0] += 1
        r = min(ra, rb)
        if r <= large_stop:
            c[1] += 1
            if r > small_stop:
                c[2] += 1

    prev = prev_r = None
    w = bmp.width
    for y in range(bmp.height):
        cur = bmp.row(y).tolist()
        cur_r = rivers.row(y)
        for x in [x for x in range(w - 1) if cur[x] != cur[x + 1]]:
            note(cur[x], cur[x + 1], cur_r[x], cur_r[x + 1])
        if prev is not None:
            for x in [x for x in range(w) if cur[x] != prev[x]]:
                note(cur[x], prev[x], cur_r[x], prev_r[x])
        prev, prev_r = cur, cur_r
    return counts


def classify(counts: dict[tuple[int, int], list[int]]) -> dict[tuple[int, int], int]:
    """SMALL or LARGE for each pair whose border is enough river to be a crossing."""
    out = {}
    for key, (border, river, large) in counts.items():
        if river >= MIN_PIXELS and river >= MIN_SHARE * border:
            out[key] = LARGE if 2 * large >= river else SMALL
    return out


class Crossings:
    """River crossings by province pair. ``between(a, b)`` is NONE, SMALL or LARGE."""

    def __init__(self, pairs: dict[tuple[int, int], int]):
        self.pairs = pairs

    def between(self, a: int, b: int) -> int:
        return self.pairs.get((a, b) if a < b else (b, a), NONE)

    def __len__(self) -> int:
        return len(self.pairs)

    @classmethod
    def load(cls, layer, playset, rules=None, cache_dir: Path | None | bool = None) -> Crossings:
        """The playset's crossings, from the cache when it matches. An empty set when the playset
        has no river picture (every attack is then read as river-free, which the brief says)."""
        path = rivers_file(playset)
        if path is None:
            return cls({})
        small = int(rules["RIVER_SMALL_STOP_INDEX"]) if rules is not None else 6
        large = int(rules["RIVER_LARGE_STOP_INDEX"]) if rules is not None else 11
        st = path.stat()
        key = hashlib.sha1(f"v{CACHE_VERSION}:{layer.cache_key}:{path.name}:{st.st_size}:"
                           f"{st.st_mtime_ns}:{small}:{large}:{MIN_SHARE}:{MIN_PIXELS}".encode()).hexdigest()[:16]
        cache = None
        if cache_dir is not False:
            cache = (Path(cache_dir) if cache_dir else default_cache_dir()) / f"rivers-{key}.json"
            try:
                data = json.loads(cache.read_text(encoding="utf-8"))
                return cls({(a, b): r for a, b, r in data["pairs"]})
            except (OSError, ValueError, KeyError, TypeError):
                pass
        pairs = classify(count_contacts(layer, RiverPicture.open(path), small, large))
        if cache is not None:
            try:
                cache.parent.mkdir(parents=True, exist_ok=True)
                tmp = cache.with_suffix(".tmp")
                tmp.write_text(json.dumps({"version": CACHE_VERSION,
                                           "pairs": [[a, b, r] for (a, b), r in sorted(pairs.items())]}),
                               encoding="utf-8")
                os.replace(tmp, cache)
            except OSError:
                pass  # only slower next time
        return cls(pairs)
