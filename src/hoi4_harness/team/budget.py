"""The resources several members draw on (docs/team-play.md, "Shared resources").

The budget decides who may press a button, not what it costs: the game still charges the real
price. Stock is the game's own number, read with its game hour; what was ordered since that reading
is taken off it, and so is what other members reserved. Call everything here under the state's
lock (the gate does), so checking and noting are one step.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from . import ledger as L
from .roster import HEAD
from .state import TeamState, date_text

#: Resource -> its name in a sentence.
RESOURCES = {
    "political_power": "political power", "command_power": "command power",
    "army_experience": "army experience", "navy_experience": "navy experience",
    "air_experience": "air experience", "fuel": "fuel", "manpower": "manpower",
    "civilian_factories": "civilian factories",
}
#: Order kinds that burn fuel while they run, or draw men and equipment: no order has a price in
#: them, so only a floor of the head's holds them back.
DRAWS = {
    "fuel": frozenset({"wing_order", "fleet_order", "air_mission", "set_region_order", "plan_raid",
                       "launch_raid"}),
    "manpower": frozenset({"set_template", "edit_template", "design_division_template"}),
}
#: A member may hold back at most this share of a stock unless the head gave it a larger one.
RESERVE_SHARE = 0.5
RESERVE_DAYS = 60
RESERVE_DAYS_MAX = 120


@dataclass(frozen=True)
class Stock:
    value: float
    hour: int | None = None


def stocks_from_save(text: str, tag: str) -> dict[str, Stock]:
    """The country's own numbers in a text save. A number that is not there is left out."""
    from ..savescan import SaveScan
    from .state import hours

    scan = SaveScan(text)
    scan._index()
    span = (scan._spans or {}).get(tag.upper())
    if not span:
        return {}
    date = re.search(r'^date="?([\d.]+)', scan.text[:4000], re.M)
    hour = hours(date.group(1)) if date else None
    body = scan.text[span[0]:span[1]]
    out: dict[str, Stock] = {}

    def block(name: str) -> str:
        at = body.find(f"\n\t\t{name}={{")
        end = body.find("\n\t\t}", at)
        return body[at:end] if at >= 0 and end >= 0 else ""

    def take(key: str, where: str, pattern: str) -> None:
        found = re.search(pattern, where)
        if found:
            out[key] = Stock(float(found.group(1)), hour)

    number = r"=(-?\d+(?:\.\d+)?)"
    take("command_power", body, r"\n\t\tcommand_power" + number)
    take("political_power", block("politics"), r"\n\t\t\tpolitical_power" + number)
    xp = block("experience_status")
    for key in ("army_experience", "navy_experience", "air_experience"):
        take(key, xp, rf"\n\t\t\t{key}" + number)
    take("fuel", block("fuel_status"), r"\n\t\t\tfuel" + number)
    return out


class Budget:
    def __init__(self, state: TeamState, ledger: L.Ledger,
                 stock: Callable[[], dict[str, Stock]] | None = None):
        self.state, self.ledger = state, ledger
        self.stock_fn = stock or (dict)

    def stock(self) -> dict[str, Stock]:
        try:
            return self.stock_fn() or {}
        except Exception:  # noqa: BLE001 - an unread stock is an unknown one, never a crash
            return {}

    # --- what is spoken for ----------------------------------------------------------------------

    def _on_the_way(self, resource: str, since: int | None, member: str | None = None) -> float:
        """What orders of this timeline take that the reading of hour ``since`` does not show."""
        total = 0.0
        for row in self.ledger.rows(*L.SPENDS, timeline=self.state.timeline):
            price = (row.get("cost") or {}).get(resource)
            if not price or (member is not None and row.get("member") != member):
                continue
            posted = row.get("posted_hour") if row.get("posted_hour") is not None else row.get("hour")
            settled = row["state"] not in L.OPEN
            if settled and since is not None and posted is not None and posted < since:
                continue                                  # the reading is newer: it is in the stock
            total += float(price)
        return total

    def open_reservations(self, resource: str, *, but: str | None = None) -> list[dict]:
        now = self.state.hour
        return [r for r in self.state.data["reservations"]
                if r["state"] == "open" and r["resource"] == resource and r["member"] != but
                and (r["until"] is None or now is None or r["until"] > now)]

    @staticmethod
    def _left(row: dict) -> float:
        return max(0.0, float(row["amount"]) - float(row.get("used") or 0.0))

    def free(self, member: str, resource: str) -> tuple[float | None, str]:
        """What ``member`` may still spend, and where the rest is. None: the stock is not known."""
        stock = self.stock().get(resource)
        if stock is None:
            return None, "the stock is not known yet"
        way = self._on_the_way(resource, stock.hour)
        held = [(r["member"], self._left(r)) for r in self.open_reservations(resource, but=member)]
        floor = (self.state.setting("floors").get(resource) or {}).get("amount") or 0.0
        except_ = (self.state.setting("floors").get(resource) or {}).get("except") or []
        floor = 0.0 if member in except_ else float(floor)
        free = stock.value - way - sum(a for _m, a in held) - floor
        parts = [f"stock {stock.value:g}" + (f" on {date_text(stock.hour)}" if stock.hour else "")]
        if way:
            parts.append(f"{way:g} already ordered")
        for who in dict.fromkeys(m for m, _a in held):
            parts.append(f"{sum(a for m, a in held if m == who):g} reserved by {who}")
        if floor:
            parts.append(f"{floor:g} kept by the head's floor")
        share = (self.state.setting("shares").get(resource) or {}).get(member)
        if share is not None:
            mine = stock.value * float(share) / 100.0 - self._on_the_way(resource, stock.hour, member)
            if mine < free:
                free = mine
                parts.append(f"{member}'s share is {float(share):g} percent")
        return free, ", ".join(parts)

    # --- the check -------------------------------------------------------------------------------

    def refusal(self, member: str, kind: str, cost: dict[str, float]) -> str | None:
        """Why ``member`` may not spend ``cost`` now. An unknown stock refuses nothing: the
        game's own price check is still there."""
        for resource, price in cost.items():
            if price <= 0:
                continue
            free, where = self.free(member, resource)
            if free is not None and price > free + 1e-6:
                name = RESOURCES.get(resource, resource)
                return (f"it costs {price:g} {name} and {max(0.0, free):g} is free for {member} "
                        f"({where})")
        for resource, kinds in DRAWS.items():
            if kind not in kinds:
                continue
            row = self.state.setting("floors").get(resource)
            stock = self.stock().get(resource)
            if row and row.get("amount") and stock is not None and stock.value < float(row["amount"]) \
                    and member != HEAD and member not in (row.get("except") or []):
                return (f"{RESOURCES[resource]} is at {stock.value:g}, under the head's floor of "
                        f"{float(row['amount']):g}")
        return None

    def use(self, member: str, cost: dict[str, float]) -> None:
        """Inside a change: an admitted order takes from the member's own reservations first."""
        for resource, price in cost.items():
            left = float(price)
            for row in self.state.data["reservations"]:
                if left <= 0:
                    break
                if row["state"] == "open" and row["member"] == member and row["resource"] == resource:
                    take = min(left, self._left(row))
                    row["used"] = float(row.get("used") or 0.0) + take
                    left -= take
                    if self._left(row) <= 1e-6:
                        row["state"] = "used"

    # --- reservations ----------------------------------------------------------------------------

    def reserve(self, member: str, resource: str, amount: float, why: str,
                days: int = RESERVE_DAYS) -> tuple[dict | None, str]:
        """Inside a change. ``(row, words)``; no row: it does not fit, and why."""
        if resource not in RESOURCES:
            return None, f"{resource!r} is not a shared resource ({', '.join(RESOURCES)})"
        if not amount > 0:
            return None, "the amount is a number above 0"
        now = self.state.hour
        days = max(1, min(int(days), RESERVE_DAYS_MAX))
        free, where = self.free(member, resource)
        stock = self.stock().get(resource)
        mine = sum(self._left(r) for r in self.state.data["reservations"]
                   if r["state"] == "open" and r["member"] == member and r["resource"] == resource)
        if free is None or stock is None:
            return None, f"the stock of {RESOURCES[resource]} is not known yet, so nothing can be reserved"
        if amount + mine > free + 1e-6:
            return None, (f"only {max(0.0, free - mine):g} {RESOURCES[resource]} can be reserved "
                          f"({where}{f', {mine:g} already reserved by you' if mine else ''})")
        share = (self.state.setting("shares").get(resource) or {}).get(member)
        cap = stock.value * max(RESERVE_SHARE, float(share or 0) / 100.0)
        if member != HEAD and amount + mine > cap + 1e-6:
            return None, (f"a member may hold back at most half of the stock ({cap:g}); the head can "
                          "give a larger share")
        row = {"id": self.state.number("r"), "member": member, "resource": resource,
               "amount": float(amount), "used": 0.0, "why": why, "hour": now,
               "until": now + days * 24 if now is not None else None, "state": "open"}
        self.state.data["reservations"].append(row)
        return row, (f"{amount:g} {RESOURCES[resource]} reserved for you until "
                     f"{date_text(row['until'])} ({row['id']})")

    def expire(self) -> list[dict]:
        """Inside a change: reservations past their date end."""
        now, out = self.state.hour, []
        for row in self.state.data["reservations"]:
            if row["state"] == "open" and row["until"] is not None and now is not None \
                    and row["until"] <= now:
                row["state"] = "expired"
                out.append(row)
        return out

    def lines(self, member: str) -> list[str]:
        """What ``member`` may spend, for its prompt."""
        out = []
        for resource in RESOURCES:
            free, where = self.free(member, resource)
            if free is not None:
                own = sum(self._left(r) for r in self.state.data["reservations"] if r["state"] == "open"
                          and r["member"] == member and r["resource"] == resource)
                out.append(f"- {RESOURCES[resource]}: {max(0.0, free):g} free for you ({where}"
                           + (f"; {own:g} of it reserved by you" if own else "") + ")")
        return out
