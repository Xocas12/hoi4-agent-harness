"""Rendered views, kept per save: a look at a screen already built for this save is served from
memory instead of re-reading and re-rendering it (live 12-16 the focus screen alone took seconds
and 33k characters every time it was opened).

Keys are ``(save key, view, ident)``. A save key is ``(path, mtime, size)``: the game overwrites
``autosave.hoi4`` in place, so the name alone does not tell two saves apart. At most two save keys
are kept (the one being served and the one being read). Views laid over live data (the map with
live state control) put the live sequence number into ``ident``, so a new control change is a
new entry, not a stale hit; the screens with live numbers (world_public.SAVE_ONLY lists the ones
without) put the live tick there, so they are rendered again once a game day.
"""

from __future__ import annotations

import copy
import threading
from collections import OrderedDict
from collections.abc import Hashable

SaveKey = tuple[str, float, int]

#: Save keys kept at once.
MAX_SAVES = 2


class ViewCache:
    """An LRU of rendered views per save key, safe across the watch thread and the chat thread."""

    def __init__(self, max_saves: int = MAX_SAVES) -> None:
        self.max_saves = max_saves
        self._saves: OrderedDict[SaveKey, dict[tuple[str, Hashable], dict]] = OrderedDict()
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0

    @staticmethod
    def _slot(view: str, ident: Hashable) -> tuple[str, Hashable]:
        return ((view or "").lower(), ident if ident not in ("",) else None)

    def get(self, key: SaveKey | None, view: str, ident: Hashable = None) -> dict | None:
        """The view as rendered for this save, or None. A copy: the caller may add to it."""
        if key is None:
            return None
        with self._lock:
            views = self._saves.get(key)
            found = views.get(self._slot(view, ident)) if views is not None else None
            if found is None:
                self.misses += 1
                return None
            self._saves.move_to_end(key)
            self.hits += 1
        return copy.deepcopy(found)

    def put(self, key: SaveKey | None, view: str, ident: Hashable, value: dict) -> bool:
        """Keep a rendered view. An error is never kept (the next look tries again)."""
        if key is None or not isinstance(value, dict) or "error" in value:
            return False
        with self._lock:
            views = self._saves.get(key)
            if views is None:
                views = self._saves[key] = {}
            self._saves.move_to_end(key)
            views[self._slot(view, ident)] = copy.deepcopy(value)
            while len(self._saves) > self.max_saves:
                self._saves.popitem(last=False)
        return True

    def has(self, key: SaveKey | None, view: str, ident: Hashable = None) -> bool:
        with self._lock:
            views = self._saves.get(key) if key is not None else None
            return views is not None and self._slot(view, ident) in views

    def clear_except(self, key: SaveKey | None) -> None:
        """Drop every save but ``key`` (once a new save has been read)."""
        with self._lock:
            for old in [k for k in self._saves if k != key]:
                del self._saves[old]

    def keys(self) -> list[SaveKey]:
        with self._lock:
            return list(self._saves)
