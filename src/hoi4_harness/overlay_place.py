"""Where the chat overlay sits on the game window, and how big it is (#1011, #1017).

Pure: no window is touched here. The panel (chat_overlay.Overlay) asks ``Places`` for its spot on
the game window, moves it while the person drags the title bar or the grip, and stores the result
back. A spot is kept per monitor and relative to the game window: its top-left corner as a
fraction of the game window, its size in 96-DPI pixels (so a panel moved to a monitor at another
scale keeps its look). The file is ``overlay_place.json``, beside ``overlay_seen.json``.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

#: The size presets the title bar's size button cycles through, in 96-DPI pixels.
PRESETS = {"small": (480, 240), "medium": (600, 300), "large": (780, 440)}
PRESET_ORDER = ("small", "medium", "large")
DEFAULT_SIZE = PRESETS["medium"]
#: The smallest panel the grip allows, in 96-DPI pixels: the channel column and a few lines.
MIN_SIZE = (420, 200)
#: The default spot, from the game window's left edge and above its bottom edge, in 96-DPI pixels
#: (clear of the game's bottom-left army and event bars at 1080p and below).
MARGIN_X, MARGIN_BOTTOM = 14, 190
#: How far below the game window's top the default spot may go at most (its top bar).
TOP_CLEAR = 40
FILE_NAME = "overlay_place.json"


@dataclass(frozen=True)
class Box:
    """A rectangle in screen pixels: left, top, width, height."""
    x: int
    y: int
    w: int
    h: int

    @property
    def right(self) -> int:
        return self.x + self.w

    @property
    def bottom(self) -> int:
        return self.y + self.h


def scale(value: int, dpi: int) -> int:
    """``value`` 96-DPI pixels at ``dpi``."""
    return round(value * (dpi or 96) / 96)


def unscale(value: int, dpi: int) -> int:
    return round(value * 96 / (dpi or 96))


def bounds(game: Box, monitor: Box | None) -> Box:
    """Where the panel may be: the part of the game window that is on its monitor (all of the
    game window when the monitor is not known, or when the two do not meet)."""
    if monitor is None:
        return game
    x0, y0 = max(game.x, monitor.x), max(game.y, monitor.y)
    x1, y1 = min(game.right, monitor.right), min(game.bottom, monitor.bottom)
    if x1 <= x0 or y1 <= y0:
        return game
    return Box(x0, y0, x1 - x0, y1 - y0)


def clamp(box: Box, area: Box, min_w: int = 1, min_h: int = 1) -> Box:
    """``box`` moved (and shrunk only when it is bigger than ``area``, never below the minimum)
    so that it lies inside ``area``."""
    w = max(min(box.w, area.w), min(min_w, area.w))
    h = max(min(box.h, area.h), min(min_h, area.h))
    x = min(max(box.x, area.x), area.right - w)
    y = min(max(box.y, area.y), area.bottom - h)
    return Box(x, y, w, h)


def default_box(game: Box, dpi: int = 96, size: tuple[int, int] = DEFAULT_SIZE) -> Box:
    """The panel's spot before the person has moved it: the game window's lower left."""
    w, h = scale(size[0], dpi), scale(size[1], dpi)
    x = game.x + scale(MARGIN_X, dpi)
    y = max(game.y + scale(TOP_CLEAR, dpi), game.bottom - scale(MARGIN_BOTTOM, dpi) - h)
    return Box(x, y, w, h)


def dragged(start: Box, press: tuple[int, int], now: tuple[int, int], area: Box) -> Box:
    """The panel after the pointer went from ``press`` to ``now`` while holding the title bar."""
    moved = Box(start.x + now[0] - press[0], start.y + now[1] - press[1], start.w, start.h)
    return clamp(moved, area)


def resized(start: Box, press: tuple[int, int], now: tuple[int, int], area: Box,
            dpi: int = 96) -> Box:
    """The panel after the pointer went from ``press`` to ``now`` while holding the grip at its
    lower right: the top-left corner stays, the size follows, never under MIN_SIZE or past
    ``area``."""
    min_w, min_h = scale(MIN_SIZE[0], dpi), scale(MIN_SIZE[1], dpi)
    w = max(min_w, start.w + now[0] - press[0])
    h = max(min_h, start.h + now[1] - press[1])
    w, h = min(w, max(min_w, area.right - start.x)), min(h, max(min_h, area.bottom - start.y))
    return clamp(Box(start.x, start.y, w, h), area, min_w, min_h)


def next_preset(box: Box, dpi: int = 96) -> str:
    """The preset after the one ``box`` is closest to (small, medium, large, small...)."""
    w, h = unscale(box.w, dpi), unscale(box.h, dpi)
    near = min(PRESET_ORDER, key=lambda n: abs(PRESETS[n][0] - w) + abs(PRESETS[n][1] - h))
    return PRESET_ORDER[(PRESET_ORDER.index(near) + 1) % len(PRESET_ORDER)]


@dataclass(frozen=True)
class Spot:
    """A remembered panel: top-left as a fraction of the game window, size at 96 DPI."""
    fx: float
    fy: float
    w: int
    h: int

    @classmethod
    def of(cls, box: Box, game: Box, dpi: int = 96) -> Spot:
        gw, gh = max(1, game.w), max(1, game.h)
        return cls(round((box.x - game.x) / gw, 4), round((box.y - game.y) / gh, 4),
                   unscale(box.w, dpi), unscale(box.h, dpi))

    def box(self, game: Box, area: Box, dpi: int = 96) -> Box:
        """This spot on the game window ``game``, kept inside ``area``."""
        raw = Box(game.x + round(self.fx * game.w), game.y + round(self.fy * game.h),
                  scale(self.w, dpi), scale(self.h, dpi))
        return clamp(raw, area, scale(MIN_SIZE[0], dpi), scale(MIN_SIZE[1], dpi))


class Places:
    """The remembered spots, one per monitor (``key``: the monitor's device name and size).
    ``path`` None: kept in memory only (a model without a read-marker file, the tests)."""

    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else None
        self.spots: dict[str, Spot] = self._load()

    def _load(self) -> dict[str, Spot]:
        if not self.path:
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        out = {}
        for key, row in (data.get("monitors") or {}).items() if isinstance(data, dict) else ():
            try:
                out[str(key)] = Spot(float(row["fx"]), float(row["fy"]), int(row["w"]), int(row["h"]))
            except (KeyError, TypeError, ValueError):
                continue
        return out

    def get(self, key: str) -> Spot | None:
        return self.spots.get(key)

    def put(self, key: str, spot: Spot) -> None:
        self.spots[key] = spot
        if not self.path:
            return
        data = {"monitors": {k: {"fx": s.fx, "fy": s.fy, "w": s.w, "h": s.h}
                             for k, s in sorted(self.spots.items())}}
        tmp = self.path.with_name(self.path.name + ".tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            pass                      # a remembered spot is a convenience, never a reason to fail
