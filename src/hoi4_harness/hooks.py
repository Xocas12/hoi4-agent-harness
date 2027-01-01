"""Extension points of the baked AI player: what it can see and do, added from separate modules.

A feature module (listed in ``PLUGINS``) registers, at import:

* a **view** (``@view(name, description)``): a screen the model opens before it answers,
  ``fn(ctx, ident) -> dict``. ``ctx`` (``ViewContext``) holds the playset index, the country, the
  other player, the newest save's path, its public picture (world_public.PublicWorld) and, on
  demand, the save's text (``ctx.text()``).
* a **plan order** (``@order(name, description, parameters)``): ``fn(args, tag, index) -> list of
  effect lines`` in the country's scope; raise ``OrderError`` to refuse. The baked compiler puts
  the lines behind the rule's done-flag like any order. An order must be faithful
  (policy_effects.DIPLOMACY_REFUSALS): no effect that skips the other side's consent, or time or
  cost a player pays; charge in the effect what the game charges, behind the game's own condition.
* a **news parser** (``@news``): ``fn(line, tag) -> str | None`` for each new game.log line; a
  string is a note the chat hears (as GameNews does for wars and volunteers).
* **mod files** (``@mod_files``): ``fn(index, tag, plan, refused) -> {relative path: text}``,
  written with the plan at install. A file that overrides a game file of the same name must start
  with ``patched_header(plugin, tag)`` so uninstall can find it; a file of its own must be named
  ``llmb_<TAG>_*.txt``.
* **government lines** (``@government``): ``fn(ctx) -> list[str]``, short lines added to the header
  the model always reads first. Keep them few: everything else belongs in a view.

Nothing here runs until ``load()`` imports the plugins.
"""

from __future__ import annotations

import importlib
import io
import threading
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

#: Feature modules under hoi4_harness, imported by load(). One line per feature.
PLUGINS: tuple[str, ...] = (
    "diplomacy_claims",
    "peace",
    "production",
    "construction_rules",  # the construction screen's checks and their refusals (#1356)
    "mio",
    "designs",
    "template_designer",
    "air_navy",
    "airnavy_cmd",         # wing_order / fleet_order through the command DLL (#1084)
    "espionage",
    "faction_detail",
    "politics_live",       # the occupation law files a plan's set_occupation_law needs (#416)
    "game_rules_info",
    "leader_info",
    "projects_raids",
    "diplo_live",
    "person_requests",     # answer_request: a person's requests, by the DLL (#1028, #1042)
    "send_request",        # a request sent by the diplomacy screen's command (#1401)
    "likely_answer",       # whether they would agree, and why, before it is sent (#1475)
    "world_file_view",
    "surface_probe",
    "surface_page",
    "surface_ops",
    "mod_systems",         # you/systems.md: what the loaded mods add, in their own words (#655)
    "world_extras_view",
    "armies_view",
    "training_view",
    "officer_view",
    "tech_view",
    "linecmd",             # set_line_factories, move_line, close_line, by the DLL (#1348)
    "doctrine_view",       # the doctrine screen: costs, effects, rewards (#1318)
    "researchcmd",         # set_research: a technology in a research slot, by the DLL (#1089)
    "templatecmd",         # set_template: a division template made or changed, by the DLL (#1233)
    "tradecmd",            # trade_resource: a deal made, changed or ended, by the DLL (#1244)
    "coast_reserve",       # coasts with no division, divisions off the line, thin fronts (#577)
    "country_screens",     # modifier totals, research days left, officer corps, attaches (#847)
    "picks",               # laws, advisors, officer-corps spirits the country can take (#851)
    "idea_slots",          # offices held by ideas: a mod's ministers, chiefs, manufacturers
    "army_cards",          # the army cards live: planning, entrenchment, combat progress (#838)
    "country_watch",       # energy, invasions landing, trains, mines, production totals (#935)
    "division_honours",    # the unit medals each division holds, from the save (F29)
    "party_watch",         # other countries' party popularity and elections, live (G1)
    "fleet_details",       # task force orders, refits, pride of the fleet (F33, F37, F34)
    "trade_treaty",        # Automatic Importing, the naval treaty's members (G54, G56)
    "hq_admiral_alert",    # a naval headquarters without an admiral, the alert (A59)
    "outdated_alert",      # a production line on an outdated design, the alert (A44)
    "air_idle_alert",      # planes in reserve and idle wings, the alerts (A34, A35)
    "generals_watch",      # generals wounded, ill, captured; the captured generals window (B31)
    "naval_hq",            # the naval headquarters roster and the repair queue (F31, F32)
    "strategic_locations", # the map's strategic locations (D23)
    "state_facts",         # state category, building slots, demilitarised zones (#939)
    "production_templates",  # production lines no division template uses (#963)
    "guide_view",          # the play guide, by level and section (#1032)
    "focus_stall",         # a focus that stops progressing, live (#964)
    "steer_make",          # every steer variable made at once, so posts do not move the mailbox (#929)
    "unassigned_alert",    # divisions in no army, the alert (A36)
    "autonomy_watch",      # the autonomy on_action from the playset's autonomy states (A47, #1052)
    "wing_watch",          # planes delivered, a daily on_action line (B16)
    "construction_watch",  # the state a building finished in, a daily on_action line (B15)
)


class OrderError(ValueError):
    """A plan order that cannot compile: the message says why, for the model to fix."""


class NeedsSave(OrderError):
    """An order read from the newest save, when none has been read yet (#1223): it can be compiled
    later, unchanged."""


@dataclass
class ViewContext:
    index: object = None
    tag: str = ""
    player: str = ""
    save_path: Path | None = None
    #: world_public.PublicWorld of the newest save, or None before one was read.
    world: object = None
    _text: str | None = field(default=None, repr=False)
    #: world.WorldObserver that already read this save for the own country (baked.OwnView), so a
    #: plugin can use its picture instead of reading the save again; None outside a WorldWatch.
    observer: object = None
    #: ``(path, mtime, size)`` of the read ``text()`` came from, when the maker of the context
    #: knows it (the save watch, the world tree): what save_stamp answers with. None: the file.
    save_key: tuple | None = None

    def text(self) -> str:
        """The newest save as text ('' without one); a zipped save is opened."""
        if self._text is None:
            self._text = save_text(self.save_path) if self.save_path else ""
        return self._text


def save_stamp(ctx) -> tuple | None:
    """What names the save a context's text is: the key of the read the text came from when the
    context carries one (``save_key``), else the save file as it is on disk now; None with no
    save. A reader that keeps a save's facts keeps them under this and never under the file's
    stat alone (#905): the game writes the next autosave over the same file while the watch
    still holds the last one, and facts parsed from the old text were kept under the new
    file's stat, where they answered for a month."""
    key = getattr(ctx, "save_key", None)
    if key:
        return tuple(key)
    path = getattr(ctx, "save_path", None)
    if not path:
        return None
    try:
        stat = Path(path).stat()
    except OSError:
        return None
    return (str(path), stat.st_mtime, stat.st_size)


#: How many saves a reader keeps the facts of: the one the watch holds and the one the game
#: wrote after it. Until the watch has read that one (and for as long as a busy watch is behind
#: a save the own reader has caught up with, #612) the world tree's pages are the new save's
#: while the looks are still the old one's. With room for one save, each side parsed its save
#: again at every turn (2.7 s of CPU a turn on a 75 MB save).
SAVES_KEPT = 2
#: The caches registered with per_save, each with the function that gives a key's save.
_PER_SAVE: list[tuple[dict, object]] = []
_ROOM = threading.Lock()


def per_save(cache: dict, of=None) -> dict:
    """Register a reader's cache of facts per save and return it. Its keys are save stamps
    (save_stamp), or ``of(key)`` is the stamp of a key. make_room keeps SAVES_KEPT saves in it;
    settle lets the saves before the current one go."""
    _PER_SAVE.append((cache, of))
    return cache


def make_room(cache: dict, stamp, of=None) -> None:
    """Before a reader stores the facts of the save ``stamp`` in ``cache``: the entries of the
    saves stored longest ago go until, with this one, SAVES_KEPT saves are left."""
    with _ROOM:
        others: list = []
        for key in list(cache):
            save = of(key) if of is not None else key
            if save != stamp and save not in others:
                others.append(save)
        gone = others[:len(others) - (SAVES_KEPT - 1)] if len(others) >= SAVES_KEPT else []
        for key in [k for k in list(cache) if (of(k) if of is not None else k) in gone]:
            cache.pop(key, None)


def settle(stamp) -> None:
    """The save ``stamp`` is the one the looks answer from now (the watch has read it; a world
    tree with no watch beside it has): every registered reader lets go of the saves before it,
    and of the text some of them hold with the facts. A save written after it (the same file,
    a later time: the tree's own reader can be ahead of a busy watch) stays."""
    def before(save) -> bool:
        try:
            return not (len(save) == 3 and save[0] == stamp[0] and save[1] >= stamp[1])
        except (TypeError, IndexError):
            return True

    with _ROOM:
        for cache, of in _PER_SAVE:
            for key in list(cache):
                if before(of(key) if of is not None else key):
                    cache.pop(key, None)


#: ``forget(texts)`` of each reader that keeps something under a save's text itself, by
#: identity (by_text).
_BY_TEXT: list = []


def by_text(forget):
    """Register ``forget(texts)`` of a reader that keeps something under a save's text itself
    (the last text it was asked about, or the last two): it lets go of what it keeps for any
    text that is none of ``texts``. settle_texts calls it."""
    _BY_TEXT.append(forget)
    return forget


def drop_oldest(cache: dict) -> None:
    """Take the entry stored first out of ``cache``. Another thread may empty or change it
    between the look and the removal (a build from the log beside a build from a save, a
    release by settle_texts): that is no error, there is then nothing of this caller's to
    remove."""
    try:
        cache.pop(next(iter(cache)), None)
    except (StopIteration, RuntimeError):
        pass


def settle_texts(*texts: str | None) -> None:
    """Nothing reads any text of a save but ``texts`` from now on: every reader that keeps
    something under a text by identity lets go of the others, and of those texts with them
    (#1418). Such a reader keeps the last text it was asked about, and after a save pass that
    is the save before, because the world tree's detectors compare the two saves and read the
    old one last: 150 MB a text, kept until the next question about the new one (the armies
    scan's two texts until the save after). A text wrongly let go costs its reader one more
    computation, never another answer."""
    from .adapters import savegame as sg

    kept = tuple(text for text in texts if text is not None)
    sg.keep_memos_of(*kept)
    for forget in list(_BY_TEXT):
        try:
            forget(kept)
        except Exception:  # noqa: BLE001 - one reader's cache must not cost the others
            continue


def save_text(path: Path) -> str:
    """The save at ``path`` as text. The bytes come from the read every reader of a save shares
    (savegame.save_bytes), which refuses a save cut short (#891)."""
    from .adapters.savegame import SaveCutShort, cut_short, save_bytes

    data = save_bytes(Path(path))
    if data[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = [n for n in archive.namelist() if not n.endswith("meta")] or archive.namelist()
            data = archive.read(names[0])
        why = cut_short(data)
        if why:
            raise SaveCutShort(Path(path).name, why)
    return data.decode("utf-8", errors="replace")


@dataclass
class View:
    name: str
    description: str
    fn: Callable[[ViewContext, str | None], dict]


@dataclass
class PlanOrder:
    name: str
    description: str
    parameters: dict
    fn: Callable[[dict, str, object], list[str]]


VIEWS: dict[str, View] = {}
#: Names a model reaches for that a view answers under another name (#1217: V1-B asked for
#: "decisions" 13 times and "decision" 7, which the surfaces view shows).
VIEW_ALIASES: dict[str, str] = {"decisions": "surfaces", "decision": "surfaces"}
ORDERS: dict[str, PlanOrder] = {}
NEWS: list[Callable[[str, str], str | None]] = []
MOD_FILES: list[Callable[[object, str, dict, list], dict[str, str]]] = []
GOVERNMENT: list[Callable[[ViewContext], list[str]]] = []

PATCHED = "# PATCHED by hoi4-harness (hooks:"


def patched_header(plugin: str, tag: str) -> str:
    return f"{PATCHED}{plugin}) tag={tag.upper()}\n"


def view(name: str, description: str):
    def register(fn):
        VIEWS[name] = View(name, description, fn)
        return fn
    return register


def order(name: str, description: str, parameters: dict):
    def register(fn):
        ORDERS[name] = PlanOrder(name, description, parameters, fn)
        return fn
    return register


def news(fn):
    NEWS.append(fn)
    return fn


def mod_files(fn):
    MOD_FILES.append(fn)
    return fn


def government(fn):
    GOVERNMENT.append(fn)
    return fn


_loaded = False
_loading = False
_LOAD_LOCK = threading.RLock()


def load() -> None:
    """Import every plugin once (their decorators fill the registries). Thread-safe: another
    thread waits until every plugin is in, rather than read half-filled registries (planning
    reads saves in parallel threads, #406); a plugin that calls load() while importing (the same
    thread) returns at once. A plugin that fails to import fails this call only, as before."""
    global _loaded, _loading
    if _loaded:
        return
    with _LOAD_LOCK:
        if _loaded or _loading:
            return
        _loading = True
        try:
            for name in PLUGINS:
                importlib.import_module(f"{__package__}.{name}")
        finally:
            _loading = False
            _loaded = True


def view_descriptions() -> str:
    from .playset_text import fit

    load()
    return ", ".join(f"{v.name} ({fit(v.description)})" for v in VIEWS.values())


def notes(line: str, tag: str) -> list[str]:
    """The notes the news parsers make of one game.log line (a failing parser is skipped)."""
    load()
    out = []
    for fn in NEWS:
        try:
            note = fn(line, tag)
        except Exception:  # noqa: BLE001 - one parser must never stop the chat's news
            continue
        if note:
            out.append(note)
    return out


def owned_files(mod_dir: Path, tag: str | None) -> list[Path]:
    """Files the plugins wrote for ``tag`` (every country's without a tag)."""
    out = []
    mod_dir = Path(mod_dir)
    if not mod_dir.exists():
        return out
    pattern = f"llmb_{tag.upper()}_*.txt" if tag else "llmb_*_*.txt"
    out += [p for p in mod_dir.rglob(pattern) if p.is_file()]
    for path in mod_dir.rglob("*.txt"):
        try:
            with path.open(encoding="utf-8", errors="replace") as handle:
                first = handle.readline()
        except OSError:
            continue
        if first.startswith(PATCHED) and (not tag or first.rstrip().endswith(f"tag={tag.upper()}")):
            out.append(path)
    return sorted(set(out))
