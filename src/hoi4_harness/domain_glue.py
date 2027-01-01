"""Glue the Track 9b modules (espionage, mio, projects_raids, faction_detail, spy_page, dlc_page)
share with Tracks 1, 3 and 5, so they compose on a base where those tracks have not landed yet.

* ``fog_module()``: Track 1's ``fog`` (``show``, ``allowed``, ``ledger``), else a fallback that
  shows "???" for every foreign number and allows nothing foreign: never the exact value.
* ``register_page(path, render)``: Track 1's ``world_file.register_page`` when it exists; the page
  is always kept in ``PAGES`` too, so ``render_all(ctx)`` works on any base.
* ``Alert`` / ``register_detector``: Track 1's ``alerts`` when it exists, else local equivalents;
  ``detector`` registers with both and keeps the function in ``LOCAL_DETECTORS``.
* ``LiveOp``: the shape Track 5's ``mb_ops`` collects from each domain module's ``LIVE_OPS``.
* ``view_context(ctx)`` / ``open_view``: a plugin ``hooks.ViewContext`` over a page context's save
  text, so a page opens the plugin views (``mio``, ``faction_detail`` ...) without a second read.
"""

from __future__ import annotations

import re
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import hooks
from .adapters import savegame as sg

# --- -----------------------------------------------------------


class _FallbackFog:
    """Used only while Track 1's fog.py is not on this base: every foreign number is '???'."""

    @staticmethod
    def show(item, true_value, tag, intel, seed_date) -> str:  # noqa: ARG004 - same signature
        return "???"

    @staticmethod
    def allowed(item, intel) -> bool:  # noqa: ARG004
        return False

    @staticmethod
    def ledger(save_text_or_world, me) -> dict:  # noqa: ARG004
        return {}


def fog_module():
    """Track 1's fog module, or the never-exact fallback."""
    try:
        from . import fog  # type: ignore[attr-defined]
    except ImportError:
        return _FallbackFog
    if not all(hasattr(fog, name) for name in ("show", "allowed")):
        return _FallbackFog
    return fog


#: path -> render(ctx) -> str: every page this track renders, whatever the base.
PAGES: dict[str, Callable] = {}


def register_page(path: str, render: Callable) -> None:
    PAGES[path] = render
    try:
        from . import world_file
    except ImportError:  # pragma: no cover - world_file is on every base
        return
    hook = getattr(world_file, "register_page", None)
    if callable(hook):
        hook(path, render)


def render_all(ctx) -> dict[str, str]:
    """Every registered page of this track for one context (a failing page reports itself)."""
    out = {}
    for path, fn in PAGES.items():
        try:
            out[path] = fn(ctx)
        except Exception as exc:  # noqa: BLE001 - one page must never stop the tree
            out[path] = f"# {path}\n\n(page failed: {type(exc).__name__}: {exc})\n"
    return out


try:
    from .alerts import Alert, register_detector  # type: ignore[attr-defined]
except ImportError:
    @dataclass
    class Alert:  # type: ignore[no-redef]
        kind: str
        severity: int
        tag: str
        text: str
        game_date: str = ""
        key: str = ""

    DETECTORS: list[Callable] = []

    def register_detector(fn):  # type: ignore[no-redef]
        DETECTORS.append(fn)
        return fn


#: Every detector of this track, whatever the base (tests and the overnight checks call them).
LOCAL_DETECTORS: list[Callable] = []


def detector(fn):
    LOCAL_DETECTORS.append(fn)
    register_detector(fn)
    return fn


try:
    from .mb_ops import LiveOp  # type: ignore[attr-defined]
except ImportError:
    @dataclass
    class LiveOp:  # type: ignore[no-redef]
        """One live-channel op: ``effect_body(tag, args)`` is effect script in the country's
        scope, the same lines a plan order compiles to (Track 5 turns it into an op body)."""
        name: str
        args_schema: dict
        effect_body: Callable[[str, dict], str]
        description: str = ""
        branches: Callable | None = None


def save_text_of(ctx) -> str:
    text = getattr(ctx, "save_text", None)
    if text:
        return text
    fn = getattr(ctx, "text", None)
    if callable(fn):
        return fn() or ""
    return ""


def _pseudo_path(text: str) -> Path:
    """An empty marker file named after this save's text: the plugin caches key on the path's
    name, size and mtime, so they hit for the same save and never serve one save for another.
    The views read the text from the context, never from this file."""
    import tempfile

    name = f"save-{zlib.crc32(text[:262144].encode('utf-8', 'replace')):08x}-{len(text)}.marker"
    folder = Path(tempfile.gettempdir()) / "hoi4_harness_pages"
    path = folder / name
    try:
        if not path.exists():
            folder.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"")
    except OSError:
        return Path(f"<{name}>")
    return path


def view_context(ctx) -> hooks.ViewContext:
    """A plugin ViewContext over the page context's save text (no second read of the file)."""
    if isinstance(ctx, hooks.ViewContext):
        return ctx
    text = save_text_of(ctx)
    path = getattr(ctx, "save_path", None) or (_pseudo_path(text) if text else None)
    out = hooks.ViewContext(index=getattr(ctx, "index", None), tag=str(ctx.tag).upper(),
                            player=str(getattr(ctx, "player", "") or "").upper(),
                            save_path=Path(path) if path else None,
                            world=getattr(ctx, "public", None) or getattr(ctx, "world", None),
                            observer=getattr(ctx, "observer", None),
                            # the save ``text`` is (the tree's: the picture's save), which the
                            # readers keep its facts under (hooks.save_stamp, #905)
                            save_key=getattr(ctx, "save_key", None))
    out._text = text
    return out


def open_view(ctx, name: str, ident: str | None = None) -> dict:
    """A plugin view's answer for the page context ({'error': ...} when it cannot open)."""
    hooks.load()
    view = hooks.VIEWS.get(name)
    if view is None:
        return {"error": f"no view {name}"}
    try:
        return view.fn(view_context(ctx), ident)
    except Exception as exc:  # noqa: BLE001 - a page shows the failure, it does not stop
        return {"error": f"{type(exc).__name__}: {exc}"}


def md(value, cap: int = 40) -> str:
    from .world_file import render

    return "\n".join(render(value, 0, cap))


def save_date(text: str) -> str:
    found = re.search(r'(?m)^date\s*=\s*"?([0-9.]+)', text[:4096])
    if not found:
        return ""
    y, m, d = (found.group(1).split(".") + ["1", "1"])[:3]
    return f"{int(y):04d}-{int(m):02d}-{int(d):02d}"




# --- the save, read once per (save, country) ------------------------------------------------------

_BLOCKS: dict[tuple, dict] = {}


#: (the text object, its key) of the last save keyed: every page asks again for the same string,
#: and the checksum of its first 256 kB cost 0.4 ms a call, ~900 calls a log pass (dlc market).
_LAST_KEY: tuple | None = None


def _key(text: str) -> tuple:
    global _LAST_KEY
    last = _LAST_KEY                  # read once: another thread may swap it, never half of it
    if last is not None and last[0] is text:
        return last[1]
    key = (zlib.crc32(text[:262144].encode("utf-8", "replace")), len(text))
    _LAST_KEY = (text, key)
    return key


@hooks.by_text
def _keep_key(texts) -> None:
    """The key of a text that is none of ``texts`` goes, with the text (hooks.settle_texts,
    #1418)."""
    global _LAST_KEY
    last = _LAST_KEY
    if last is not None and not any(last[0] is text for text in texts):
        _LAST_KEY = None


def own_block(text: str, tag: str) -> dict:
    """The country's parsed save block, cached per save (one parse for every page and for
    espionage.picture)."""
    key = (*_key(text), tag.upper())
    if key not in _BLOCKS:
        if len(_BLOCKS) > 8:
            _BLOCKS.clear()
        _BLOCKS[key] = sg.country_block(text, tag.upper()) or {}
    return _BLOCKS[key]
