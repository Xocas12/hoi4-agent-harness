"""A small front for Track 8's tests: a 3 x 4 grid of one-province states, SOV in the two west
columns and GER in the two east ones, with a save picture, a live front and a fog that marks
every number it is given."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness.live_front import ControlChange, EnemyLine, FrontState, LiveFront, StateControl
from hoi4_harness.world import CountryPicture, Division, StatePicture

ROWS, COLS = 3, 4


def sid(r: int, c: int) -> int:
    return r * COLS + c + 1


class GridLayer:
    """MapLayer's shape: one province per state (province = 10 x state)."""

    def __init__(self, rows=ROWS, cols=COLS):
        self.provinces = {}
        self._adj = {}
        for r in range(rows):
            for c in range(cols):
                p = sid(r, c) * 10
                self.provinces[p] = SimpleNamespace(terrain="plains", kind="land")
                nbrs = []
                for dr, dc in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    rr, cc = r + dr, c + dc
                    if 0 <= rr < rows and 0 <= cc < cols:
                        nbrs.append(sid(rr, cc) * 10)
                self._adj[p] = nbrs
        self.states = {p // 10: SimpleNamespace(provinces=[p], name_key=f"STATE_{p // 10}")
                       for p in self.provinces}

    def neighbours(self, p, straits=True):
        return list(self._adj.get(p, ()))

    def state_of(self, p):
        return p // 10 if p in self.provinces else None


def control(overrides: dict[int, str] | None = None) -> dict[int, str]:
    out = {sid(r, c): ("SOV" if c < 2 else "GER") for r in range(ROWS) for c in range(COLS)}
    out.update(overrides or {})
    return out


def regions() -> dict[int, tuple[int, str]]:
    return {sid(r, c): (r + 1, f"Region {r + 1}") for r in range(ROWS) for c in range(COLS)}


def _div(country, state, n, **kw):
    return Division(id=f"{country}{state}_{n}", country=country, template="Infantry",
                    province=state * 10, state=state, **kw)


def cond(state, strength=1.0, org=1.0, supply=1.0, oos=0, dig=5.0):
    return SimpleNamespace(state=state, strength_share=strength, org_share=org, supply_share=supply,
                           out_of_supply_days=oos, dig_in=dig)


def picture(own: dict[int, int], foe: dict[int, int], date="1941.6.22.12", conds=None,
            ctl: dict[int, str] | None = None, ger_total=None):
    own_divs = [_div("SOV", st, i) for st, n in own.items() for i in range(n)]
    foe_divs = [_div("GER", st, i) for st, n in foe.items() for i in range(n)]
    ctl = ctl or control()
    states = {s: StatePicture(s, "SOV" if (s - 1) % COLS < 2 else "GER",
                              controller=ctl[s]) for s in ctl}
    total = foe_divs + [_div("GER", 4, 100 + i) for i in range((ger_total or len(foe_divs)) - len(foe_divs))]
    world = SimpleNamespace(states=states, enemies={"GER"},
                            countries={"GER": CountryPicture("GER", divisions=total),
                                       "SOV": CountryPicture("SOV", divisions=own_divs)})
    if conds is None:
        conds = [cond(d.state) for d in own_divs]
    return SimpleNamespace(me="SOV", date=date, own=own_divs, contact={"GER": foe_divs} if foe_divs else {},
                           conditions=conds, world=world)


def live(date="1941-06-23", ctl=None, front=(), changes=(), enemy_divs=180, seq=1):
    ctl = ctl or control()
    hist = tuple(ControlChange(i + 1, d, st, to, frm, None) for i, (d, st, to, frm) in enumerate(changes))
    return LiveFront(tag="SOV", date=date, numbers=None,
                     enemies=(EnemyLine("GER", enemy_divs, True, 0.0),),
                     front=tuple(front), control={s: StateControl(s, c, None, "live", date)
                                                 for s, c in ctl.items()},
                     seed_date="1941-06-01", sweep_date=None, seq=seq, _history=hist)


def fs(state, controller, own=0, own_weak=0, foe=0, foe_weak=0):
    return FrontState(state, controller, None, None, None, own, own_weak, foe, foe_weak)


class MarkFog:
    """A fog that shows every number it is given wrapped in a marker, to prove it went through."""

    available = True
    calls: list = []

    @classmethod
    def show(cls, item, true_value, tag, intel, seed_date):
        cls.calls.append((item, true_value, tag, seed_date))
        return f"<fog:{item}:{tag}:{true_value}>"

    @staticmethod
    def allowed(item, intel):
        return True
