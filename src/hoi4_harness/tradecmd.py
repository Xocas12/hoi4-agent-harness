"""Trade by hand (#1244): buy a resource from a named country, change the amount, or end the deal,
by the command the trade screen's button posts (``CCreateTradeCommand``), through the command DLL.

**The price is the game's.** Execute works out the civilian factories a deal takes and lends them
to the seller, as for a click: one for each lot (``cic`` in common/resources, 8 units in vanilla).

**The checks are here.** The command's own check asks only that both countries and the resource
exist; what the trade screen refuses, the screen refuses (0x1d532f0, 0x1d4eb60). So before anything
is posted the route reads a save asked for now and refuses what the screen would: Automatic
Importing on, a war with the seller, an embargo either way, no route, nothing on offer, more than
is on offer, more civilian factories than are free. One check of the screen cannot be read from a
save, the seller's trade influence at or below zero (a very low opinion): the game then drops the
deal itself, and the follow-up below says so.

**What is on offer is a minimum.** A buyer with more influence can take a share others hold; the
save does not carry that share, so only what nobody has bought (and the country's own deal) is
offered.

**The game's AI reviews every import** of a country no human plays (0x139ab50, about every second
day): it ends a deal whose route delivers too little, and trims imports by whole lots while the
balance of the resource is a lot or more above the need it computes. The route does not stop it.
It keeps what was ordered in ``<run>/<TAG>_trade_orders.json``, compares it with later saves
(:meth:`TradeRoute.kept`) and tells the LLM what was cut.

Automatic Importing's own settings are not offered: the game runs them only for a country a human
plays (0x1a09510, 0x1a08050), so for an LLM country they would do nothing. Evidence and the rig
run: docs/trade-commands.md.
"""

from __future__ import annotations

import json
import math
import os
import re
import threading
from collections.abc import Callable
from pathlib import Path

from . import designers as D
from . import hooks
from . import savescan as S
from .deskcmd import SAVE, SAVE_WAIT_S, EventRoute, Refused, _Route
from .prodcmd import NotNow
from .tech_view import save_date

TRADE = "CCreateTradeCommand"
ORDER = "trade_resource"
FILE = "trade_orders.json"
#: The country variable the mod writes each day: the free civilian factories the trade screen counts.
FREE = "llmb_trade_civ"
#: tag -> the route of this process
ROUTES: dict[str, TradeRoute] = {}
_ROUTE_TYPE = {"1": "land", "2": "sea"}
_EMBARGO = re.compile(r'embargo=\{\s*first="?(\w+)"?\s*second="?(\w+)"?')
MAX_SELLERS = 12


# --- the playset and the save -----------------------------------------------------------------


def _build_resources(index) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for path in S.files(index, "common/resources"):
        for top in D.parse_script(S.read(path)):
            for node in top.val if isinstance(top.val, list) else ():
                if not node.key or not isinstance(node.val, list):
                    continue
                cic, convoys = S.num(D._get(node.val, "cic")), S.num(D._get(node.val, "convoys"))
                out[node.key] = {"lot": max(1, round(1 / cic)) if cic > 0 else 8, "convoys": convoys}
    return out


def resources(index) -> dict[str, dict]:
    """``{resource: {"lot": units a civilian factory buys, "convoys": per unit}}`` of the playset."""
    return S.cached(index, "trade_resources", _build_resources)


#: What is read of a country's ``resources`` block: it also holds a path to every country and one
#: per state (70 kB for Italy in 1942), and all of a save's parsed took 8 seconds.
_KEYS = ("auto_import_enabled", "produced", "imported", "exported", "to_use", "to_export", "export")
_CHILD = re.compile(r"\n\t\t\t(?:" + "|".join(_KEYS) + r")=(?:\{[^\n]*\}|\{\n.*?\n\t\t\t\}|[^\n{]*)", re.S)
_ROUTE = re.compile(r"\n\t\t\t\t([A-Z][A-Z0-9]{2})=\{\n\t\t\t\t\ttype=(\d)")


def block(scan: S.SaveScan, tag: str) -> dict:
    """The parts of ``countries.<tag>.resources`` the trade screen shows, with ``routes``:
    ``{country: route type}``. {} when the save has none."""
    held = scan._parsed.setdefault(("trade",), {})      # noqa: SLF001 - goes when the scan goes
    if tag in held:
        return held[tag]
    scan._index()                                       # noqa: SLF001
    span = (scan._spans or {}).get(tag)                 # noqa: SLF001
    start = scan.text.find("\n\t\tresources={", *span) if span else -1
    out: dict = {}
    if start >= 0:
        end = scan.text.find("\n\t\t}", start, span[1])
        text = scan.text[start:end + 1 if end >= 0 else span[1]]
        kept = "".join(m.group(0) for m in _CHILD.finditer(text))
        got = S.sg.parse_clausewitz(kept)
        out = got if isinstance(got, dict) else {}
        at = text.find("\n\t\t\tdelivery_routes={")
        out["routes"] = dict(_ROUTE.findall(text, at, text.find("\n\t\t\t}", at))) if at >= 0 else {}
    held[tag] = out
    return out


def _amounts(res: dict, key: str) -> dict:
    got = res.get(key)
    return got if isinstance(got, dict) else {}


def balances(res: dict) -> dict[str, dict]:
    """Per resource what the bar shows: produced, imported, exported, needed and the balance
    (what is left after exports and imports, less the need; below 0 is a shortage)."""
    use = res.get("to_use")
    parts = [p for p in S.items(use.get("_items") if isinstance(use, dict) else None)
             if isinstance(p, dict)]
    names = dict.fromkeys(k for d in (_amounts(res, "produced"), _amounts(res, "imported"), *parts)
                          for k in d)
    out = {}
    for name in names:
        have = [S.num(p.get(name)) for p in parts]
        row = {key: round(S.num(_amounts(res, key).get(name)), 1)
               for key in ("produced", "imported", "exported")}
        row["needed"] = round(-sum((v for v in have if v < 0), 0.0), 1) or 0.0
        row["balance"] = round(sum(have), 1)
        out[name] = row
    return out


def deals(res: dict, buyer: str | None = None, resource: str | None = None) -> list[dict]:
    """The export deals of a seller's block."""
    got = res.get("export")
    rows = [got] if isinstance(got, dict) else [d for d in S.items(got) if isinstance(d, dict)]
    return [d for d in rows if (buyer is None or d.get("country") == buyer)
            and (resource is None or d.get("resource") == resource)]


def offer(res: dict, buyer: str, resource: str, lot: int) -> dict:
    """What a seller has for ``buyer``: ``units`` at least on offer (their own deal counted in),
    ``mine`` the units of that deal, ``factories`` it holds, ``delivered`` now."""
    rows = deals(res, resource=resource)
    own = [d for d in rows if d.get("country") == buyer]
    given = sum(S.num(d.get("delivered")) for d in own)
    factories = round(sum(S.num(d.get("required_cic")) for d in own))
    exported = S.num(_amounts(res, "exported").get(resource))
    mine = given
    if own and all(S.num(d.get("efficiency"), 1.0) >= 1 for d in rows if d not in own):
        # ``exported`` counts what was ordered: what is not delivered is then all this buyer's
        mine = max(given, min(exported - sum(S.num(d.get("delivered")) for d in rows) + given,
                              factories * lot))
    left = S.num(_amounts(res, "to_export").get(resource)) - exported + mine
    return {"units": max(0, math.floor(left + 1e-6)), "mine": round(mine, 1), "factories": factories,
            "delivered": round(given, 1), "running": bool(own)}


def way(res: dict, buyer: str) -> str | None:
    """"land", "sea", or None: the seller's route to ``buyer``."""
    return _ROUTE_TYPE.get(str(_amounts(res, "routes").get(buyer)))


def enemies(text: str, tag: str) -> set[str]:
    from .world_full import read_wars

    return set(read_wars(text).get(tag, {}))


def embargoes(text: str, tag: str) -> dict[str, str]:
    """``{country: who embargoes whom}`` for every embargo ``tag`` is in."""
    out, at = {}, -1
    while (at := text.find("embargo={", at + 1)) >= 0:      # a search by the pattern took 12 s
        found = _EMBARGO.match(text, at)
        if found is None or text[at - 1] not in "\t {\n":
            continue
        first, second = found.groups()
        if tag in (first, second) and first != second:
            out[second if first == tag else first] = f"{first} has an embargo on {second}"
    return out


def convoys(scan: S.SaveScan, tag: str) -> int | None:
    got = scan.country(tag, "convoys")
    if not isinstance(got, dict):
        return None
    inner = got.get("equipment")
    rows = inner.get("equipment") if isinstance(inner, dict) else None
    rows = [rows] if isinstance(rows, dict) else S.items(rows)
    return round(sum(S.num(e.get("amount")) for e in rows if isinstance(e, dict)))


def free_factories(scan: S.SaveScan, tag: str) -> int | None:
    """The civilian factories free for trade, as the mod wrote them that day; None: not in the save."""
    got = scan.country(tag, "variables")
    value = got.get(FREE) if isinstance(got, dict) else None
    if isinstance(value, dict):
        value = value.get("value")
    try:
        return math.floor(float(value) + 1e-6)
    except (TypeError, ValueError):
        return None


def _auto(res: dict) -> bool:
    return str(res.get("auto_import_enabled")).lower() in ("yes", "1", "true")


def _when(date: str | None) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", date or ""))


def _full_date(text: str) -> tuple[int, ...]:
    """The save's date with its hour."""
    found = re.search(r'(?m)^date\s*=\s*"?([\d.]+)', text[:4096])
    return _when(found.group(1) if found else "")


def why_not(seller: str, res: dict, tag: str, at_war: set[str], embargo: dict[str, str]) -> str | None:
    """Why the trade screen would let ``tag`` buy nothing from ``seller``, or None."""
    if seller in at_war:
        return f"you are at war with {seller}"
    if seller in embargo:
        return embargo[seller]
    if way(res, tag) is None:
        return f"there is no land or sea route from {seller} to you"
    return None


# --- the order ----------------------------------------------------------------------------------


def _amount(args: dict) -> int:
    got = args.get("amount")
    if isinstance(got, bool) or not isinstance(got, (int, float)) or got != int(got) or got < 0:
        raise Refused(f"amount is a whole number of units, 0 to end the deal, not {got!r}")
    return int(got)


def plan(args: dict, text: str, tag: str, specs: dict[str, dict], spent: int = 0) -> tuple[dict, str]:
    """``(what to post, what it does in words)`` for an order against a save's ``text``;
    :class:`Refused` when the trade screen would not do it. ``spent``: factories that orders of the
    same day took since the mod last counted the free ones."""
    resource = str(args.get("resource") or "").strip().lower()
    seller = str(args.get("country") or "").strip().upper()
    amount = _amount(args)
    if resource not in specs:
        raise Refused(f"there is no resource {resource!r}; there are {', '.join(specs) or 'none'}")
    if seller == tag:
        raise Refused("a country cannot buy from itself")
    scan = S.SaveScan(text)
    if not scan.has_country(seller):
        raise Refused(f"there is no country {seller!r} in the save")
    own, theirs = block(scan, tag), block(scan, seller)
    if not own:
        raise Refused(f"the save shows no resources for {tag}")
    if _auto(own):
        raise Refused("Automatic Importing is on for your country, and the trade screen takes no trade "
                      "by hand while it is")
    lot = specs[resource]["lot"]
    have = offer(theirs, tag, resource, lot)
    was = have["factories"]
    out = {"resource": resource, "seller": seller, "amount": amount, "was": was, "lot": lot}
    if amount == 0:
        if not have["running"]:
            raise Refused(f"you buy no {resource} from {seller}")
        return {**out, "factories": 0}, (f"the deal for {have['mine']:g} {resource} from {seller} ends; "
                                         f"{was} civilian factories come back")
    row = balances(own).get(resource) or {"balance": 0.0, "needed": 0.0}
    factories = math.ceil(amount / lot)
    said = ""
    if not (have["running"] and factories <= was and amount <= have["mine"]):
        reason = why_not(seller, theirs, tag, enemies(text, tag), embargoes(text, tag))
        if reason:
            raise Refused(reason)
        if have["units"] <= 0:
            raise Refused(f"{seller} has no {resource} left to sell")
        if amount > have["units"]:
            raise Refused(f"{seller} has {have['units']} {resource} for you, your own deal counted in "
                          "(at least: the screen may offer more to a country with much influence there)")
        full = min(factories * lot, have["units"])
        if full != amount:
            said = f" (rounded up from {amount}: a civilian factory buys {lot})"
            amount = full
    elif amount % lot:
        said = f" (rounded up from {amount}: a civilian factory buys {lot})"
        amount = factories * lot
    if have["running"] and factories == was and abs(amount - have["mine"]) < 1:
        raise Refused(f"you buy {have['mine']:g} {resource} from {seller} already")
    extra = factories - was
    if extra > 0:
        free = free_factories(scan, tag)
        if free is None:
            raise Refused("the save does not say yet how many civilian factories are free (the mod "
                          "writes it once a day): order it again tomorrow")
        if extra > free - spent:
            took = f", {spent} of them taken by your orders of today" if spent else ""
            raise Refused(f"it takes {extra} more civilian factories and {max(free, 0)} are free{took}")
    by = way(theirs, tag)
    after = row["balance"] + amount - have["delivered"]
    words = (f"{amount} {resource} from {seller}{said}, {factories} civilian factories"
             + (f" (was {have['mine']:g} for {was})" if have["running"] else "") + f", by {by}")
    if by == "sea" and extra > 0:
        ships, least = convoys(scan, tag), math.ceil(amount * specs[resource]["convoys"])
        if ships is not None and ships < least:
            raise Refused(f"it goes by sea and takes at least {least} convoys; you have {ships}")
        words += (f", at least {least} convoys, more for a long way"
                  + (f" (you have {ships} in all)" if ships is not None else ""))
    words += f"; your {resource} balance goes from {row['balance']:g} to about {round(after, 1):g}"
    if amount > have["mine"] and after >= lot:
        words += (f". That is {lot} or more above the need: the game's own trade review will probably "
                  "cut it back within days" + (" (it also counts fuel for oil)" if resource == "oil" else ""))
    return {**out, "amount": amount, "factories": factories}, words


class TradeRoute(_Route):
    """``route(order, rule) -> Delivered`` for ``trade_resource`` (Delivery.command_routes). No mod
    effect makes a deal at a player's cost, so an order that cannot be posted is refused."""

    kind = "trade"
    needed = (TRADE, SAVE)

    def __init__(self, tag: str, channel: Callable, autosave: Path, indexes: Callable[[], dict[str, int]],
                 index, run_dir: Path, *, save_wait_s: float = SAVE_WAIT_S, **kw):
        super().__init__(tag, lambda order, rule=None: None, channel, indexes, **kw)
        self.autosave, self.index, self.save_wait_s = Path(autosave), index, save_wait_s
        self.path = Path(run_dir) / f"{self.tag}_{FILE}"
        self._lock = threading.RLock()
        self._seen: object = None
        self.orders: list[dict] = self._read()

    _stamp = EventRoute._stamp
    _save = EventRoute._save

    def _read(self) -> list[dict]:
        try:
            got = json.loads(self.path.read_text(encoding="utf-8"))
            return [r for r in got["orders"] if isinstance(r, dict) and r.get("seller")]
        except FileNotFoundError:
            return []
        except (OSError, ValueError, KeyError, TypeError) as exc:
            # only the follow-up is lost: the deals are the game's
            self._log(f"trade {self.tag}: {self.path.name} cannot be read ({exc}): earlier purchases "
                      "are not followed")
            return []

    def _write(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        part = self.path.with_suffix(".tmp")
        part.write_text(json.dumps({"orders": self.orders[-200:]}, indent=1), encoding="utf-8")
        os.replace(part, self.path)

    def _spent(self, text: str) -> int:
        """Factories this day's orders took: the mod counts the free ones once a day."""
        day = _full_date(text)[:3]
        return sum(max(0, r["factories"] - r["was"]) for r in self.orders
                   if tuple(r["date"][:3]) == day)

    def __call__(self, order: dict, rule: str | None = None):
        from .baked import Delivered

        args = dict((order or {}).get("arguments") or {})
        what = f"{ORDER} {args.get('resource')} from {args.get('country')}"
        try:
            with self._lock:
                channel = self._ready()
                text = self._save(channel)
                deal, words = plan(args, text, self.tag, resources(self.index), self._spent(text))
                ack = self._post(channel, TRADE, buyer=self._index(self.tag),
                                 seller=self._index(deal["seller"]), resource=deal["resource"],
                                 amount=deal["amount"])
                if ack.posted and not ack.refused:
                    self._keep(deal, text)
        except Refused as exc:
            self._log(f"trade {self.tag}: {what}: {exc}; nothing posted")
            return Delivered("live", False, text=f"{what} refused: {exc}")
        except NotNow as exc:
            if exc.later:
                self._log(f"trade {self.tag}: {what}: {exc}")
            else:
                self._once(str(exc))
            return Delivered("live", False, guard=exc.later, text=f"{what} not carried: {exc}")
        except Exception as exc:  # noqa: BLE001 - said, and nothing else carries it
            self._log(f"trade {self.tag}: {what} failed: {type(exc).__name__}: {exc}")
            return Delivered("live", False, text=f"{what} not carried: {type(exc).__name__}: {exc}")
        if ack.refused or not ack.posted:
            why = ack.refused or "refused by the game's own check"
            self._log(f"trade {self.tag}: {what} not posted: {why}")
            return Delivered("live", False, guard=not ack.refused, text=f"{what}: {why}")
        self._log(f"trade {self.tag}: posted: {words}")
        return Delivered("live", True, text=f"{words}. Posted as the trade screen's own command; the "
                                             "next save shows it (view trade)")

    # what became of them

    def _keep(self, deal: dict, text: str) -> None:
        """One row per order; the last one of a seller and resource is the one followed."""
        for r in self.orders:
            if (r["seller"], r["resource"]) == (deal["seller"], deal["resource"]):
                r["open"] = False
        self.orders.append({**deal, "date": list(_full_date(text)), "open": deal["amount"] > 0})
        self._write()

    def new_timeline(self) -> None:
        """An earlier save was loaded: an order made after it never happened there, and that is no
        cut. The next save says which stand, without news."""
        with self._lock:
            for r in self.orders:
                r["date"] = []              # nothing was spent in this timeline's day either
                r["unsure"] = r["open"]
            self._seen = None
            if self.orders:
                self._write()

    def kept(self) -> list[str]:
        """What a newer save says of the purchases still followed, as news: one that is smaller or
        gone, once. Quiet while they stand."""
        from .designs import own_save

        if not any(r["open"] for r in self.orders) or not self._lock.acquire(blocking=False):
            return []
        try:
            own = own_save(self.tag)
            if own is None or own is self._seen:
                return []
            self._seen = own
            news = self.compare(own.text)
        finally:
            self._lock.release()
        for line in news:
            self._log(f"trade {self.tag}: {line}")
        return news

    def compare(self, text: str) -> list[str]:
        at, scan, news = _full_date(text), S.SaveScan(text), []
        at_war = embargo = None
        changed = False
        for r in self.orders:
            if not r["open"] or (r["date"] and tuple(r["date"]) >= at):
                continue
            seller, resource = r["seller"], r["resource"]
            theirs = block(scan, seller)
            have = offer(theirs, self.tag, resource, r["lot"])
            unsure = r.pop("unsure", False)
            changed = changed or unsure
            if have["running"] and (have["factories"] >= r["factories"]
                                    or have["mine"] >= r["amount"] - 0.5):
                if r["factories"] != have["factories"]:     # what the game itself charged
                    r["factories"], changed = have["factories"], True
                continue
            changed = True
            if unsure:                      # the loaded save's own state, not a cut
                r["open"], r["factories"] = have["running"], have["factories"]
                continue
            if at_war is None:
                at_war, embargo = enemies(text, self.tag), embargoes(text, self.tag)
            why = why_not(seller, theirs, self.tag, at_war, embargo) or (
                "the game's own trade review ends deals that deliver too little and trims imports "
                "above the need it computes; ordering the same again will probably end the same way")
            left = (f"now {have['factories'] * r['lot']} at most for {have['factories']} civilian factories"
                    if have["running"] else "gone")
            news.append(f"your purchase of {r['amount']} {resource} from {seller} "
                        f"({r['factories']} civilian factories) is {left} in the save of "
                        f"{save_date(text)}: {why}")
            r["open"] = have["running"]
            r["factories"], r["amount"] = have["factories"], have["factories"] * r["lot"]
        if changed:
            self._write()
        return news


def tick(tag: str) -> list[str]:
    route = ROUTES.get(tag.upper())
    return route.kept() if route is not None else []


def new_timeline(tag: str) -> None:
    route = ROUTES.get(tag.upper())
    if route is not None:
        route.new_timeline()


# --- the view -------------------------------------------------------------------------------------


def sellers(scan: S.SaveScan, tag: str, resource: str, lot: int, at_war: set[str],
            embargo: dict[str, str]) -> tuple[list[dict], list[str]]:
    """``(who can sell, most first; who has some and cannot, with the reason)``."""
    out, no = [], []
    for seller in scan.order():
        if seller == tag:
            continue
        res = block(scan, seller)
        if S.num(_amounts(res, "to_export").get(resource)) < 1:
            continue
        have = offer(res, tag, resource, lot)
        reason = why_not(seller, res, tag, at_war, embargo)
        if reason:
            no.append((have["units"], f"{seller}: {reason}"))
        elif have["units"] > 0:
            row = {"country": seller, "units_at_least": have["units"],
                   "civilian_factories_for_all": math.ceil(have["units"] / lot), "by": way(res, tag)}
            if have["running"]:
                row["you_buy_now"] = have["mine"]
            out.append(row)
    out.sort(key=lambda r: -r["units_at_least"])
    no.sort(key=lambda r: -r[0])
    return out, [text for _n, text in no]


def _running(scan: S.SaveScan, tag: str) -> dict[str, list[dict]]:
    buy, sell = [], []
    for seller in scan.order():
        for d in deals(block(scan, seller), None if seller == tag else tag):
            row = {"country": d.get("country") if seller == tag else seller, "resource": d.get("resource"),
                   "delivered": round(S.num(d.get("delivered")), 1),
                   "civilian_factories": round(S.num(d.get("required_cic"))),
                   "since": ".".join(str(d.get("start_date") or "").split(".")[:3])}
            if isinstance(d.get("convoys_subscriber"), dict):
                row["convoys"] = round(S.num(d["convoys_subscriber"].get("total")))
            (sell if seller == tag else buy).append(row)
    return {"you_buy": buy, "you_sell": sell}


@hooks.view("trade", "the trade screen: per resource your production, imports, exports, need and "
                     "balance, the deals running, your free civilian factories and who can sell what "
                     "you lack; id=<resource> lists every seller of it (from the save)")
def trade(ctx: hooks.ViewContext, ident: str | None) -> dict:
    me = str(ctx.tag).upper()
    scan = S.of(ctx)
    if not scan.text:
        return {"error": "no save has been read yet (the game autosaves monthly)"}
    own, specs = block(scan, me), resources(getattr(ctx, "index", None))
    if not own:
        return {"error": f"this save shows no resources for {me}"}
    rows = balances(own)
    want = str(ident or "").strip().lower()
    if want and want not in specs and want not in rows:
        return {"error": f"there is no resource {want!r}; there are {', '.join(specs or rows)}"}
    at_war, embargo = enemies(scan.text, me), embargoes(scan.text, me)
    out = {"view": "trade", "country": me, "date": save_date(scan.text)}
    free, ships = free_factories(scan, me), convoys(scan, me)
    out["free_civilian_factories"] = free if free is not None else "not in this save"
    if ships is not None:
        out["convoys_in_all"] = ships
    note = ["units_at_least is what nobody has bought yet: the trade screen may offer a little more"]
    if want:
        lot = specs.get(want, {}).get("lot", 8)
        found, no = sellers(scan, me, want, lot, at_war, embargo)
        out.update(resource=want, **rows.get(want, {}), units_for_one_civilian_factory=lot,
                   sellers=found[:MAX_SELLERS] or "nobody can sell it to you now")
        if len(found) > MAX_SELLERS:
            out["sellers_not_shown"] = len(found) - MAX_SELLERS
        if no:
            out["cannot_sell_to_you"] = no[:MAX_SELLERS]
    else:
        out["resources"] = rows
        out.update(_running(scan, me))
        short = {}
        for name in (n for n, r in rows.items() if r["balance"] < 0):
            found, _no = sellers(scan, me, name, specs.get(name, {}).get("lot", 8), at_war, embargo)
            short[name] = found[:4] or "nobody can sell it to you now"
        if short:
            out["who_sells_what_you_lack"] = short
    out["notes"] = note
    return out


@hooks.order(
    ORDER,
    "Buy a resource from another country, change how much, or end the deal, as the trade screen's button "
    "does (DLL). amount is the units the deal is to have in all, not a difference; 0 ends it. The game "
    "lends the seller civilian factories while the deal runs: one buys 8 units in the base game (view trade "
    "id=<resource> says how many, who sells, and how much at least), so the amount is rounded up to whole "
    "factories. Refused with the reason when the trade screen would not take it: at war, an embargo, no "
    "route, nothing left to sell, too few free civilian factories or convoys. The risk: the game's own "
    "trade review looks at your imports about every two days, trims what is above the need it computes "
    "and ends deals that deliver too little. Buy to cover a shortage (a balance below 0), not a reserve; "
    "a purchase that was cut is told to you after the next save.",
    {"type": "object", "properties": {
        "resource": {"type": "string", "description": "oil, rubber, steel, ... (view trade)."},
        "country": {"type": "string", "description": "The seller's tag."},
        "amount": {"type": "integer", "minimum": 0, "description": "Units in all; 0 ends the deal."}},
     "required": ["resource", "country", "amount"]})
def trade_resource(args: dict, tag: str, index) -> list[str]:
    # TradeRoute carries the order; this body is reached only without it.
    raise hooks.OrderError(
        "trade_resource goes only through the trade screen's own command (the command DLL, "
        "trade=command; its layout is not confirmed, so also unproven=trade), and this game has no "
        "such route: the game's AI buys what the country lacks")
