"""A country with a team, on scripted model sessions: shared by the team tests and the offline
rehearsal (not a test file)."""

from __future__ import annotations

from hoi4_harness import alerts, baked, memchannel
from hoi4_harness.responder import Responder
from hoi4_harness.team.budget import Stock
from hoi4_harness.team.roster import HEAD, parse
from hoi4_harness.team.state import hours
from test_baked_chat import World

START = hours("1939.9.1")
PRICES = {"change_law": 150, "take_decision": 50}


def compile_any(self, tag, order):
    """Every order that passes its schema compiles; a law costs 150 political power."""
    cost = PRICES.get(order["name"], 0)
    pay = f" add_political_power = -{cost}" if cost else ""
    return {"accepted": True, "pp_cost": cost, "lines": [f"{order['name']} = yes{pay}"]}


class Game:
    """The live channel's end: what reached the game, in order."""

    def __init__(self):
        self.got: list[dict] = []
        self.answer = lambda order: memchannel.Ack(1, 101, (), 1, 0.3, 1)

    def ready(self, tag):
        return True

    def deliver_order(self, tag, order, timeout_s=30.0):
        self.got.append(order)
        return self.answer(order)

    def names(self):
        return [o["name"] for o in self.got]


def wing(n, mission="cas"):
    return {"name": "wing_order", "arguments": {"action": "mission", "wings": [n], "mission": mission}}


def fleet(n, mission="patrol"):
    return {"name": "fleet_order", "arguments": {"action": "mission", "task_forces": [n], "mission": mission}}


def law(name="war_economy"):
    return {"name": "change_law", "arguments": {"law": name}}


def directive(target="FIN", weight=100):
    return {"name": "set_ai_directive", "arguments": {"directive": "protect", "target": target,
                                                      "weight": weight}}


def rule(rid, *orders, **more):
    return {"id": rid, "do": list(orders), **more}


def alert(ident, text="", severity=alerts.WAKE, kind=""):
    return alerts.Alert(kind or "x", severity, "GER", text or ident, "1939-09-01", ident)


BOMBED = alert("bomb|6", "bombs on the Ruhr", kind="bombed")
WAR = alert("evt|1|GER|SOV", "war: GER declared war on SOV", alerts.URGENT, "relations")


class TeamWorld:
    """``scripts``: member (or ``head``) -> ``fn(prompt, session) -> answer``."""

    def __init__(self, tmp_path, monkeypatch, scripts=None, spec="full", seat="llm", *, pp=300.0,
                 threaded=False, person=None, options=None, live=None, **kw):
        self.tmp, self.scripts, self.spec, self.seat = tmp_path, dict(scripts or {}), spec, seat
        self.monkeypatch, self.pp, self.threaded, self.options = monkeypatch, pp, threaded, options or {}
        monkeypatch.setattr(Responder, "_compile", compile_any)
        self.world = World(tmp_path, monkeypatch, person=person, llm=())
        self.game = Game()
        self.now = [1000.0]
        self.hour = START
        self.kw, self.asked, self.pid = kw, [], 1
        self.start()

    def script(self, text, session, **_):
        name = {"plan": HEAD}.get(session.role, session.role.removeprefix("team_"))
        self.asked.append(name)
        fn = self.scripts.get(name)
        return fn(text, session) if fn is not None else {"rules": [], "summary": f"{name} is fine"}

    def dll_route(self, order, rule):
        """A command route (deskcmd): straight to the game."""
        ack = self.game.deliver_order("GER", order)
        ok = getattr(ack, "ok", 0) == 1
        return baked.Delivered("live", ok, text="the command was accepted" if ok else "refused")

    def start(self):
        """A harness process (a second call is a restart on the same folder)."""
        options = {"wall": lambda: self.now[0], "mono": lambda: self.now[0], "campaign": "c1",
                   "process": {"pid": self.pid, "alive": lambda pid: False}, **self.options}
        self.pid += 1
        self.r = self.world.responder("GER", plan=self.script, live=self.game, mod=False,
                                      team=parse(self.spec, self.seat), team_options=options, **self.kw)
        self.crew = self.r.crew
        self.crew.threaded = self.threaded
        for name in ("wing_order", "fleet_order", "set_research", "set_template"):
            self.r.delivery.command_routes[name] = self.dll_route
        self.crew.hour = lambda: self.hour
        self.crew.stocks = {"political_power": Stock(self.pp, START)}
        self.crew.budget.stock_fn = lambda: self.crew.stocks
        self.crew.state.clock_at(self.hour)
        self.crew.at_war = lambda: True
        return self.r

    def restart(self):
        """The process died (nothing was closed) and another one starts."""
        plan = self.r.plan
        self.start()
        self.r.plan = plan
        return self.r

    def host(self, name):
        return self.r.plan_host if name == HEAD else self.crew.lanes[name].host

    def tick(self, days=0, seconds=1.0):
        self.hour += int(days * 24)
        self.now[0] += seconds
        self.crew.tick()
        self.r.run_pending_job()

    def told(self):
        return [a.text for a in self.world.feed.alerts() if a.kind == "team"]

    def journal(self, what=None):
        import json

        path = self.r.run_dir / "team.jsonl"
        rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]
        return [r for r in rows if what is None or r["what"] == what]
