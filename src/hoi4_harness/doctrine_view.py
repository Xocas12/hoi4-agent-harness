"""The doctrine screen (view ``doctrines``, #1318): each folder's grand doctrines, the tracks a
grand doctrine opens, the sub-doctrines each track may take and the mastery rewards of each, with
their experience cost and what they do in words; the ones held are marked.

A player reads this on the officer corps screen's doctrine tabs: a grand doctrine's tooltip shows
its effects and its milestones, a sub-doctrine's its effects and its rewards in order, with the
mastery each needs. Everything here is read from the playset's ``common/doctrines`` (grand
doctrines, subdoctrines, tracks and folders) and its localisation; what the country holds, and the
mastery on each track, from the save (``doctrine.countries``). Another country's doctrine screen
is on none of your screens, so ``id=TAG`` is refused.

Costs are the ``xp_cost`` in the files: the cost reductions a country has (``<folder>_doctrine_
cost_factor``) are not applied, so the screen may show less. ``visible``/``available`` conditions
other than ``always = yes`` are shown in words and not checked against the country.
"""

from __future__ import annotations

import re

from . import hooks
from . import savescan as S

#: Keys of a doctrine, track or reward body that are no effect.
META = frozenset({"folder", "name", "description", "icon", "available", "visible", "xp_cost",
                  "xp_type", "ai_will_do", "tracks", "track", "max_track_rows",
                  "max_track_columns", "milestones", "rewards", "xor", "mastery",
                  "allow_in_multiple_tracks", "reward_gfx", "background", "background_offset",
                  "frame", "icon_frame"})
#: NDefines.NDoctrines.DEFAULT_REWARD_MASTERY (1.20): a reward with no ``mastery`` of its own.
DEFAULT_REWARD_MASTERY = 100.0
_MASTERY_DEFINE = re.compile(r"DEFAULT_REWARD_MASTERY\s*=\s*(-?[\d.]+)")
OTHER = "another country's doctrine screen is on none of your screens: only your own is shown"
COST_NOTE = ("cost: the xp_cost in the files; your doctrine cost reductions are not applied, so "
             "the screen may ask less")


def _read(index) -> dict:
    """{"folders": {id: {name, allowed}}, "grand": {id: {...}}, "sub": {id: {...}},
    "tracks": {id: {name}}, "mastery_needed": float} from the playset's common/doctrines."""
    from .modcontext import script as P

    def nodes_of(folder: str):
        for path in S.files(index, folder):
            if path.name.startswith("_"):
                continue
            try:
                yield from P.parse(S.read(path) or "")
            except Exception:  # noqa: BLE001 - an unreadable file adds nothing
                continue

    out: dict = {"folders": {}, "grand": {}, "sub": {}, "tracks": {},
                 "mastery_needed": DEFAULT_REWARD_MASTERY}
    for ident, _op, body in nodes_of("common/doctrines/folders"):
        if ident and isinstance(body, list):
            out["folders"][ident] = {"name": P.text(body, "name") or ident,
                                     "allowed": P.block(body, "allowed") or []}
    for ident, _op, body in nodes_of("common/doctrines/tracks"):
        if ident and isinstance(body, list):
            out["tracks"][ident] = {"name": P.text(body, "name") or ident}
    for kind, folder in (("grand", "common/doctrines/grand_doctrines"),
                         ("sub", "common/doctrines/subdoctrines")):
        for ident, _op, body in nodes_of(folder):
            if not ident or not isinstance(body, list):
                continue
            cost = P.number(P.text(body, "xp_cost"))
            if cost is None:
                continue
            one = {"name": P.text(body, "name") or ident, "cost": float(cost),
                   "xp": P.text(body, "xp_type") or "army",
                   "visible": P.block(body, "visible") or [],
                   "available": P.block(body, "available") or [],
                   "effects": [n for n in body if n[0] not in META], "order": len(out[kind])}
            if kind == "grand":
                tracks = P.block(body, "tracks") or []
                one["folder"] = P.text(body, "folder") or ""
                one["tracks"] = P.bare(tracks)
                one["milestones"] = [v for k, _o, v in (P.block(body, "milestones") or [])
                                     if isinstance(v, list)]
            else:
                track = P.get(body, "track")
                one["tracks"] = P.bare(track) if isinstance(track, list) else ([track] if track else [])
                one["xor"] = P.bare(P.block(body, "xor") or [])
                one["rewards"] = [(k, v) for k, _o, v in (P.block(body, "rewards") or [])
                                  if isinstance(v, list)]
            out[kind][ident] = one
    try:
        defines = index.playset.layered("common/defines", "*.lua")
    except (AttributeError, OSError):
        defines = []
    for path in defines:          # load order: a later file (a mod's) wins
        m = _MASTERY_DEFINE.search(S.read(path) or "")
        if m:
            out["mastery_needed"] = float(m.group(1))
    return out


class Screen:
    """The doctrine screen of one country, from the files and the save."""

    def __init__(self, index, held: dict | None, mastery: dict | None, tag: str = ""):
        from .effect_words import words_for

        self.index = index
        self.tag = tag
        #: the playset's active DLCs; None when unknown (then nothing is ruled out).
        self.dlcs = getattr(getattr(index, "playset", None), "dlcs", None)
        self.files = S.cached(index, "doctrine_screen", _read)
        self.words = words_for(index)
        #: folder -> (grand doctrine, [sub-doctrine or None per track]) (country_screens).
        self.held = held or {}
        #: (folder, sub-doctrine) -> {"mastery", "rewards"} from the save.
        self.mastery = mastery or {}
        self.have = ({g for g, _t in self.held.values()}
                     | {s for _g, t in self.held.values() for s in t if s})

    # --- words --------------------------------------------------------------------------------

    def name(self, key: str, fallback: str | None = None) -> str:
        shown = self.words.name(key)
        return shown if shown != key else (fallback or key)

    def does(self, nodes, *, full: bool) -> str:
        """Activation effects (doctrine, milestone or reward body) in words."""
        from .effect_words import SHORT_CHARS, _cut, visible

        w = self.words
        parts: list[str] = []
        for key, _op, value in nodes or []:
            if key is None or key in META:
                continue
            if key == "enable_tactic" and isinstance(value, str):
                parts.append(f"tactic {self.name(value)}")
            elif key == "modifiers" and isinstance(value, list):
                parts += w.modifiers(value)
            elif key == "equipment_bonus" and isinstance(value, list):
                for kind, _o, stats in value:
                    if kind and isinstance(stats, list):
                        shown = [w.modifier(s, x) for s, _o2, x in stats
                                 if s and s != "instant" and isinstance(x, str)]
                        if shown:
                            parts.append(f"{self._unit(kind)} equipment: " + ", ".join(shown))
            elif key == "effect" and isinstance(value, list):
                parts += [p for p in w.effects(visible(value)) if p]
            elif isinstance(value, list):
                shown = [w.modifier(s, x) for s, _o2, x in value if s and isinstance(x, str)]
                if shown:
                    parts.append(f"{self._unit(key)}: " + ", ".join(shown))
            elif isinstance(value, str):
                parts.append(w.modifier(key, value))
        return _cut("; ".join(parts), None if full else SHORT_CHARS)

    def _unit(self, key: str) -> str:
        shown = self.name(key)
        if shown == key and key.startswith("category_"):
            return key[len("category_"):].replace("_", " ")
        return shown

    def holds(self, block) -> bool | None:
        """Whether a ``visible``/``available``/``allowed`` block holds for the country, from
        its tag and DLC tests alone; None when anything else could decide it."""
        from .modcontext import script as P

        if not block:
            return True
        verdict = P.tag_truth(block, self.tag, self.dlcs)
        if verdict is not None:
            return verdict
        return True if P.dlc_truth(block, self.dlcs) is True else None

    def shown(self, ident: str) -> bool:
        """Whether the screen lists ``ident``: its ``visible`` is not ruled out (the game hides
        a doctrine whose ``visible`` fails, the DLC variants among them)."""
        d = self.files["grand"].get(ident) or self.files["sub"].get(ident) or {}
        return self.holds(d.get("visible")) is not False

    def needs(self, d: dict) -> str | None:
        """What the screen asks beyond experience: "not available to you" when the tag or DLC
        tests rule it out, the conditions in words when they cannot be told from the files."""
        from .modcontext import script as P

        verdict = self.holds(d.get("available"))
        if verdict is False:
            return "not available to you"
        shown = [P.readable(b) for b in (d.get("visible"), d.get("available"))
                 if b and self.holds(b) is None]
        shown = [s for s in shown if s]
        return ("; ".join(shown) + " (not checked against you)") if shown else None

    # --- rows ---------------------------------------------------------------------------------

    def grand(self, ident: str, *, full: bool) -> dict:
        d = self.files["grand"][ident]
        row: dict = {"id": ident, "name": self.name(d["name"], ident),
                     "cost": f"{d['cost']:g} {d['xp']} experience"}
        if ident in self.have:
            row["held"] = True
        does = self.does(d["effects"], full=full)
        if does:
            row["does"] = does
        need = self.needs(d)
        if need:
            row["needs"] = need
        tracks = [self.track_name(t) for t in d["tracks"]]
        row["tracks"] = tracks
        if full:
            row["milestones"] = {
                tracks[i] if i < len(tracks) else str(i + 1): self.does(m, full=True) or "nothing shown"
                for i, m in enumerate(d["milestones"])}
        return row

    def track_name(self, track: str) -> str:
        key = (self.files["tracks"].get(track) or {}).get("name") or track
        return self.name(key, track.replace("_", " "))

    def sub(self, ident: str, *, full: bool, folder: str | None = None) -> dict:
        from .modcontext import script as P

        d = self.files["sub"][ident]
        row: dict = {"id": ident, "name": self.name(d["name"], ident),
                     "cost": f"{d['cost']:g} {d['xp']} experience"}
        held = self.mastery.get((folder, ident)) if folder else None
        if held is None:
            held = next((v for (_f, s), v in self.mastery.items() if s == ident), None)
        if ident in self.have:
            row["held"] = True
            if held:
                row["mastery"] = held.get("mastery")
                row["rewards_unlocked"] = f"{held.get('rewards', 0)} of {len(d['rewards'])}"
        does = self.does(d["effects"], full=full)
        if does:
            row["does"] = does
        need = self.needs(d)
        if need:
            row["needs"] = need
        if d["xor"]:
            row["not_with"] = [self.name(self.files["sub"].get(x, {}).get("name", x), x)
                               for x in d["xor"]]
        if full:
            rewards = []
            needed = self.files["mastery_needed"]
            for n, (key, body) in enumerate(d["rewards"], 1):
                own = P.number(P.text(body, "mastery"))
                rewards.append({"reward": n, "name": self.name(f"{ident}_{key}", key),
                                "mastery": own if own is not None else needed,
                                "does": self.does(body, full=True) or "nothing shown"})
            row["rewards"] = rewards
        else:
            row["rewards"] = len(d["rewards"])
        return row

    # --- the screen ---------------------------------------------------------------------------

    def folder_grands(self, folder: str) -> list[str]:
        g = self.files["grand"]
        return sorted((i for i, d in g.items() if d["folder"] == folder and self.shown(i)),
                      key=lambda i: g[i]["order"])

    def track_subs(self, track: str) -> list[str]:
        s = self.files["sub"]
        return sorted((i for i, d in s.items() if track in d["tracks"] and self.shown(i)),
                      key=lambda i: s[i]["order"])

    def folder(self, folder: str, *, full: bool) -> dict:
        spec = self.files["folders"].get(folder) or {}
        out: dict = {"folder": folder, "name": self.name(spec.get("name") or folder, folder)}
        need = self.needs({"available": spec.get("allowed")})
        if need:
            out["needs"] = need
        grand, slots = self.held.get(folder, (None, []))
        out["grand_doctrine"] = self.name(self.files["grand"].get(grand, {}).get("name", grand), grand) \
            if grand else "none taken"
        out["grand_doctrines"] = [self.grand(g, full=full) for g in self.folder_grands(folder)]
        tracks_of = (self.files["grand"].get(grand) or {}).get("tracks") if grand else None
        if full:
            tracks_of = tracks_of or sorted({t for g in self.folder_grands(folder)
                                             for t in self.files["grand"][g]["tracks"]})
        if tracks_of:
            out["tracks"] = []
            for i, track in enumerate(tracks_of):
                slot = slots[i] if grand and i < len(slots) else None
                held = self.name(self.files["sub"].get(slot, {}).get("name", slot), slot) if slot else "empty"
                row: dict = {"track": self.track_name(track), "sub_doctrine": held}
                subs = [self.sub(s, full=full, folder=folder) for s in self.track_subs(track)]
                if not full:
                    subs = [_line(s) for s in subs]
                row["sub_doctrines"] = subs
                out["tracks"].append(row)
        return out

    def one(self, ident: str) -> dict | None:
        if ident in self.files["grand"] or ident in self.files["sub"]:
            if not self.shown(ident):
                return {"error": f"{ident!r} is not on your doctrine screen: its visible "
                                 "conditions (DLC or country) rule it out"}
        if ident in self.files["grand"]:
            return {"grand_doctrine": self.grand(ident, full=True)}
        if ident in self.files["sub"]:
            return {"sub_doctrine": self.sub(ident, full=True)}
        return None


def _line(row: dict) -> str:
    """A sub-doctrine in one line, for the screen without an id: ``Mobile Infantry
    (mobile_infantry): 100 army experience; held, mastery 464, rewards 4 of 5``."""
    text = f"{row['name']} ({row['id']}): {row['cost']}"
    if row.get("needs") == "not available to you":
        text += "; not available to you"
    elif row.get("needs"):
        from .effect_words import _cut

        text += "; needs " + _cut(row["needs"], 140)
    if row.get("held"):
        text += "; held"
        if row.get("mastery") is not None:
            text += f", mastery {row['mastery']}, rewards {row.get('rewards_unlocked')}"
    return text


def _save_side(scan: S.SaveScan, tag: str) -> tuple[dict | None, dict]:
    from .country_screens import _held_folders
    from .world_full import read_doctrines

    held = _held_folders(scan, tag) if scan.text else None
    mastery: dict = {}
    if scan.text:
        try:
            position = scan.order().index(tag) + 1
        except ValueError:
            position = None
        for folder in read_doctrines(scan.top("doctrine"), position):
            for t in folder["tracks"]:
                mastery[(str(folder.get("folder")), str(t["sub_doctrine"]))] = t
    return held, mastery


def view(scan: S.SaveScan, index, me: str, ident: str | None) -> dict:
    me = me.upper()
    if ident and len(ident.strip()) == 3 and ident.strip().isupper() and ident.strip() != me:
        return {"error": OTHER}
    held, mastery = _save_side(scan, me)
    screen = Screen(index, held, mastery, me)
    if not screen.files["grand"]:
        return {"error": "the playset has no doctrines in common/doctrines"}
    from .country_screens import experience
    from .effect_words import NUMBERS_NOTE

    out: dict = {"view": "doctrines", "country": me}
    xp = experience(scan, me)
    if xp:
        out["experience"] = xp
    order = list(screen.files["folders"])
    folders = sorted({d["folder"] for d in screen.files["grand"].values() if d["folder"]},
                     key=lambda f: (order.index(f) if f in order else len(order), f))
    key = (ident or "").strip()
    if key and key != me:
        if key in folders:
            out["folder"] = screen.folder(key, full=True)
        else:
            found = screen.one(key)
            if found is None:
                return {"error": f"{key!r} is no doctrine folder or doctrine id; folders: "
                                 + ", ".join(folders)}
            if "error" in found:
                return found
            out.update(found)
    else:
        out["folders"] = [screen.folder(f, full=False) for f in folders]
    if held is None:
        out["held_note"] = "no save read yet: what you hold is not marked"
    out["note"] = (COST_NOTE + ". id=<folder> (" + ", ".join(folders) + ") for every grand "
                   "doctrine's milestones and every sub-doctrine's rewards with the mastery each "
                   "needs; id=<doctrine id> for one. set_doctrine takes an id.")
    out["numbers"] = NUMBERS_NOTE
    return out


@hooks.view("doctrines", "your doctrine screen: each folder's grand doctrines and the sub-doctrines "
                         "of each track, with experience cost, what each does, held ones and their "
                         "mastery; id=<folder> for milestones and mastery rewards, id=<doctrine id>")
def doctrines_view(ctx: hooks.ViewContext, ident: str | None) -> dict:
    return view(S.of(ctx), ctx.index, str(ctx.tag), ident)
