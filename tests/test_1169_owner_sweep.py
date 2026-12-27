"""#1169: one owner sweep per game session, asked for by the harness.

The game side is the op's own leaf (owner_sweep._SweepOp.effect_body), run by a small evaluator
of the four tokens it uses; the mod's sweep effect then prints once per flag (llm_bridge_live.txt,
test_mod_live_lines). Responders are owner_sweep.Requester objects posting through a fake
delivery straight into one shared game, as several responder processes do into one hoi4.exe.
"""

from __future__ import annotations

import copy
from types import SimpleNamespace

from hoi4_harness import mb_ops
from hoi4_harness import owner_sweep as OS
from hoi4_harness.modcontext import script as S


class Game:
    """The globals the leaf reads and writes, and the sweeps the flag causes (one per tick in
    which it is set: llm_bridge_emit_owner_sweep clears it as it prints)."""

    def __init__(self, pid=4242, created=133_000_000_000_000_000):
        self.mem = SimpleNamespace(pid=pid, create_time=created)
        self.vars: dict[str, float] = {}
        self.flags: set[str] = set()
        self.sweeps = 0

    def run_leaf(self, token: int) -> None:
        cells = {"llmb_mb_a0": float(token)}
        self._run(S.parse(OS._SweepOp.effect_body("GER", {"token": token})), cells)

    def _value(self, name, cells):
        return cells.get(name, self.vars.get(name, 0.0))

    def _holds(self, nodes, cells) -> bool:
        for key, _op, value in nodes:
            if key == "NOT":
                if self._holds(value, cells):
                    return False
            elif key == "check_variable":
                [(left, _o, right)] = value
                if self._value(left, cells) != self._value(right, cells):
                    return False
            else:
                raise AssertionError(f"trigger the evaluator does not know: {key}")
        return True

    def _run(self, nodes, cells) -> None:
        for key, _op, value in nodes:
            if key == "if":
                limit = next(v for k, _o, v in value if k == "limit")
                if self._holds(limit, cells):
                    self._run([n for n in value if n[0] != "limit"], cells)
            elif key == "set_variable":
                [(name, _o, src)] = value
                self.vars[name] = self._value(src, cells)
            elif key == "set_global_flag":
                self.flags.add(value)
            else:
                raise AssertionError(f"effect the evaluator does not know: {key}")

    def tick(self) -> None:
        if "llmb_owner_sweep" in self.flags:
            self.flags.discard("llmb_owner_sweep")
            self.sweeps += 1

    def save(self) -> dict:
        return copy.deepcopy({"vars": self.vars, "flags": self.flags})

    def load(self, saved: dict) -> None:
        self.vars, self.flags = copy.deepcopy(saved["vars"]), copy.deepcopy(saved["flags"])


class Delivery:
    """A responder's delivery: its probes go into the shared game at once."""

    def __init__(self, game: Game, attached: bool = True):
        self.game = game
        self.session = SimpleNamespace(mem=game.mem) if attached else None
        self.posted: list = []

    def probe(self, op, args, key, rule=None):
        assert op == OS.OP
        self.posted.append((op, args, key))
        self.game.run_leaf(args["token"])
        return SimpleNamespace(op=op, args=args)


def test_1169_several_responders_in_one_game_make_one_sweep():
    game = Game()
    responders = [(OS.Requester(), Delivery(game)) for _tag in ("GER", "FRA", "RUS")]
    for _ in range(3):                        # ticks: each posts once, the game sweeps once
        for req, delivery in responders:
            req.tick(delivery)
        game.tick()
    assert game.sweeps == 1
    assert [len(d.posted) for _r, d in responders] == [1, 1, 1]
    assert len({d.posted[0][1]["token"] for _r, d in responders}) == 1


def test_1169_a_restarted_responder_does_not_sweep_again():
    game = Game()
    first = Delivery(game)
    OS.Requester().tick(first)
    game.tick()
    again = Delivery(game)                    # the process restarted: a new Requester
    assert OS.Requester().tick(again) is True
    game.tick()
    assert game.sweeps == 1 and len(again.posted) == 1


def test_1169_a_prepared_save_is_swept_once_and_a_reload_only_when_it_needs_it():
    old = Game(pid=1, created=1)
    OS.Requester().tick(Delivery(old))
    old.tick()
    prepared = old.save()                     # KX_1936_HAI: swept by an earlier session
    game = Game()
    game.load(prepared)
    reqs = [(OS.Requester(), Delivery(game)) for _ in range(2)]
    for req, d in reqs:
        req.tick(d)
    game.tick()
    assert game.sweeps == 1                   # the case P9 missed, swept once
    after = game.save()                       # a save written after this session's sweep
    # reload of the prepared save (its older token comes back): one more sweep, not two
    game.load(prepared)
    for req, d in reqs:
        req.tick(d, rewinds=1)
    game.tick()
    assert game.sweeps == 2
    # reload of a save from this session after its sweep: the reader keeps the save, no sweep
    game.load(after)
    for req, d in reqs:
        req.tick(d, rewinds=2)
    game.tick()
    assert game.sweeps == 2
    # nothing new: no post at all
    assert not any(req.tick(d, rewinds=2) for req, d in reqs)


def test_1169_nothing_is_posted_before_a_channel_is_attached():
    game = Game()
    req, d = OS.Requester(), Delivery(game, attached=False)
    assert req.tick(d) is False and d.posted == []
    d.session = SimpleNamespace(mem=game.mem)
    assert req.tick(d) is True


def test_1169_the_op_is_installed_under_the_name_the_responder_posts():
    ops = mb_ops.collect_domain_ops(["owner_sweep"])
    assert [op.name for op in ops] == [OS.OP]
    table = mb_ops.op_table(ops)
    token = OS.token(SimpleNamespace(mem=SimpleNamespace(pid=4242, create_time=7)))
    assert 1 <= token <= OS.TOKEN_MAX <= mb_ops.MAX_VALUE
    op, numbers = mb_ops.encode_installed(OS.OP, {"token": token}, mb_ops.Tables(), table)
    assert op == ops[0].op and numbers[0] == token
    assert OS.token(SimpleNamespace(mem=SimpleNamespace(pid=4242, create_time=7))) == token
    assert OS.token(SimpleNamespace(mem=SimpleNamespace(pid=4243, create_time=7))) != token
    assert OS.token(None) is None


def test_1169_the_responder_asks_from_its_tick():
    from hoi4_harness import responder as R

    game = Game()
    fake = SimpleNamespace(live=True, tag="GER", delivery=Delivery(game), _log=lambda *_a: None,
                           marks=[])
    fake.mark = lambda name, **kw: fake.marks.append((name, kw))
    assert R.Responder.ask_owner_sweep(fake) is True
    assert R.Responder.ask_owner_sweep(fake) is False
    assert fake.marks[0][0] == "owner_sweep_asked"
    fake.live = False
    assert R.Responder.ask_owner_sweep(fake) is False
