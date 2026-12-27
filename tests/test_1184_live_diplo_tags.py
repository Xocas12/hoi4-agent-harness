"""#1184: the live diplomacy orders name the playset's countries, and a post numbered from one
table can never act in a game that numbers its countries from another.

:class:`Game` runs the generated script itself (the index file and the op's leaf) on a few made-up
countries, so what is checked is which country the game would have touched."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import baked, decisions, diplo_live, mb_ops, memchannel
from hoi4_harness.modcontext import script

ROOT = Path(__file__).resolve().parents[1]
MOD = ROOT / "mod" / "llm_bridge"
GAME = Path(os.environ.get("HOI4_GAME_DIR")
            or "C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
KX = Path("C:/Program Files (x86)/Steam/steamapps/workshop/content/394360/2076426030")
LAND = ("GER", "FRA", "MUS", "NAF")
#: FOR is defined, and holds no land at the start.
ONE = ("GER", "FRA", "ENG", "MUS", "NAF", "FOR")
#: The same mod after an update that added AAA: every added country moves up by one.
TWO = (*ONE, "AAA")


def _index(tags, vanilla=False):
    states = {str(i): SimpleNamespace(owner=t, owner_changes=()) for i, t in enumerate(LAND, 1)}
    return SimpleNamespace(playset=SimpleNamespace(is_vanilla=vanilla), tags=set(tags), states=states)


VANILLA = _index(diplo_live.base_table().tags, vanilla=True)


class Game:
    """The countries of a running game whose loaded mod was written for ``index``."""

    def __init__(self, index, me="GER"):
        self.me, self.log, self.hit = me, [], []
        diplo_live.bind(diplo_live.table_for(index))
        self.table = diplo_live.bound()
        tags = None if index is VANILLA else index.tags
        self.effects = dict((k, v) for k, _o, v in script.parse(diplo_live.index_text(tags, self.table)))
        self.leaves = _leaves(me)
        self.vars = {t: {} for t in {*index.tags, me} if not t.startswith("D0")}

    def _value(self, scope, raw):
        who, _, name = str(raw).rpartition(".")
        try:
            return float(raw)
        except ValueError:
            return self.vars[who or scope].get(name, 0.0)

    def _true(self, scope, nodes) -> bool:
        for key, _op, value in nodes:
            if key == "country_exists":
                ok = value in self.vars
            elif key == "check_variable":
                name, op, right = value[0]
                left, right = self._value(scope, name), self._value(scope, right)
                ok = {"=": left == right, ">": left > right, "<": left < right}[op]
            elif key in self.vars and isinstance(value, list):
                ok = self._true(key, value)
            else:
                ok = True               # the click's own condition: the game's, taken as met
            if not ok:
                return False
        return True

    def run(self, scope, nodes) -> None:
        done = False
        for key, _op, value in nodes:
            if key in ("if", "else_if", "else"):
                if key == "if":
                    done = False
                if not done and self._true(scope, script.get(value, "limit") or []):
                    done = True
                    self.run(scope, [n for n in value if n[0] != "limit"])
            elif key == "set_variable":
                name, _o, right = value[0]
                self.vars[scope][name] = self._value(scope, right)
            elif key in ("every_country", "every_other_country"):
                for t in sorted(self.vars):
                    if (key == "every_country" or t != scope) \
                            and self._true(t, script.get(value, "limit") or []):
                        self.run(t, [n for n in value if n[0] != "limit"])
            elif key in self.effects:
                self.run(scope, self.effects[key])
            elif key in self.vars:
                self.run(key, value)
            elif key == "log":
                self.log.append(value)
                if "|click|" in value:
                    self.hit.append(scope)

    def post(self, op, cells) -> int:
        self.vars[self.me].update({f"llmb_mb_a{i}": float(c) for i, c in enumerate(cells)})
        self.run(self.me, script.parse(self.leaves[op]))
        return int(self.vars[self.me]["llmb_mb_ok"])


def _ops():
    return [op for op in mb_ops.all_ops() if op.name.startswith("diplo_live.")]


def _leaves(tag):
    ops = _ops()
    tables = mb_ops.with_op_tables(mb_ops.Tables(), ops)
    return {op.op: "\n".join(mb_ops.op_tree(op, tag, tables)) for op in ops}


def _encode(index, kind, **args):
    """The numbers a session of ``index``'s playset posts."""
    diplo_live.bind(diplo_live.table_for(index))
    ops = _ops()
    return mb_ops.encode(f"diplo_live.{kind}", args, ops, mb_ops.with_op_tables(mb_ops.Tables(), ops))


CLICKS = [("trade_embargo", {}), ("trade_embargo", {"lift": True}), ("recall_volunteers", {}),
          ("recall_attache", {}), ("revoke_guarantee", {}), ("grant_license", {}),
          ("diplomacy_steer", {"action": "improve_relation", "answer": "send"})]


@pytest.mark.parametrize("kind,more", CLICKS)
def test_1184_an_order_reaches_the_mods_own_country_and_no_other(kind, more):
    for target in ("MUS", "NAF", "FRA"):
        post = _encode(_index(ONE), kind, target=target, **more)
        game = Game(_index(ONE))
        assert game.post(*post) == mb_ops.OK_RAN
        assert game.hit == [target]


@pytest.mark.parametrize("kind,more", CLICKS)
@pytest.mark.parametrize("session,loaded", [(ONE, TWO), (TWO, ONE)])
def test_1184_a_game_with_another_table_touches_no_country(kind, more, session, loaded):
    """The session numbered MUS from one table; the running game loaded the other, where that
    number is another country."""
    a, b = (diplo_live.table_for(_index(t)) for t in (session, loaded))
    number = a.tags.index("MUS")
    assert number >= len(b.tags) or b.tags[number] != "MUS"
    post = _encode(_index(session), kind, target="MUS", **more)
    game = Game(_index(loaded))
    assert game.post(*post) == mb_ops.OK_TABLE
    assert game.hit == [] and "|refused|table=" in game.log[-1]


def test_1184_without_the_check_number_the_wrong_country_would_be_hit():
    """What the check is for: the same post, with the game's own check number put in it."""
    op, cells = _encode(_index(TWO), "trade_embargo", target="MUS")
    game = Game(_index(ONE))
    cells[2] = game.table.check
    assert game.post(op, cells) == mb_ops.OK_RAN and game.hit == ["NAF"]


def test_1184_vanilla_and_a_mod_never_mix():
    game = Game(_index(ONE))
    assert game.post(*_encode(VANILLA, "trade_embargo", target="FRA")) == mb_ops.OK_TABLE
    assert game.hit == []
    # vanilla's file has no check: the shared numbers name the same country, the rest name none
    for target, hit in (("FRA", ["FRA"]), ("MUS", [])):
        post = _encode(_index(ONE), "trade_embargo", target=target)
        game = Game(VANILLA)
        game.post(*post)
        assert game.hit == hit


def test_1184_a_save_from_another_table_is_renumbered_and_its_waiting_post_refused():
    """The save keeps its variables (the numbers, the check, a post not yet run); the game that
    loads it has the other table."""
    old = Game(_index(ONE))
    op, cells = _encode(_index(ONE), "trade_embargo", target="MUS")
    assert old.post(op, cells) == mb_ops.OK_RAN
    new = Game(_index(TWO))
    for tag, saved in old.vars.items():
        new.vars[tag].update(saved)
    assert new.post(op, cells) == mb_ops.OK_TABLE and new.hit == []
    assert new.post(*_encode(_index(TWO), "trade_embargo", target="MUS")) == mb_ops.OK_RAN
    assert new.hit == ["MUS"]
    # a mod save loaded with vanilla's index file, which sets no check of its own: the check the
    # save remembers must not stand in for it
    plain = Game(_index(ONE))
    plain.effects = Game(VANILLA).effects
    plain.vars["GER"].update(old.vars["GER"])
    assert plain.post(op, cells) == mb_ops.OK_TABLE and plain.hit == []


def test_1184_vanilla_keeps_its_numbers_files_and_ops():
    base = diplo_live.base_table()
    assert diplo_live.table_for(VANILLA) == base == diplo_live.table_for(None)
    assert diplo_live.table_for(_index({*base.tags, "BAY"}, vanilla=True)) == base
    assert diplo_live.index_text() == (MOD / diplo_live.INDEX_PATH).read_text(encoding="utf-8")
    assert diplo_live.table_for(_index(ONE)).tags[:len(base.tags)] == base.tags
    diplo_live.bind(base)
    for op in _ops():
        assert mb_ops.CHECK_ARG not in [a.name for a in op.args_schema]
    assert all(diplo_live.CHECK_VAR not in text for text in _leaves("GER").values())


def test_1184_the_session_refuses_when_its_tables_and_the_installed_mod_disagree(tmp_path):
    def session(index):
        diplo_live.install(tmp_path, index)
        ops = _ops()
        s = memchannel.Session.__new__(memchannel.Session)
        s.mod_dir, s.op_table = tmp_path, mb_ops.op_table(ops)
        s.tables = mb_ops.with_op_tables(mb_ops.Tables(), ops)
        return s

    one = session(_index(ONE))
    order = ("GER", "diplo_live.trade_embargo", {"target": "MUS"})
    assert one.encode(*order)[1][0] == diplo_live.targets().index("MUS") + 1
    two = session(_index(TWO))
    with pytest.raises(mb_ops.OpError, match="number the countries differently"):
        one.encode(*order)
    assert two.encode(*order)
    plain = session(VANILLA)                     # and the mod's files are gone again
    assert not (tmp_path / diplo_live.TABLE_FILE).exists()
    assert plain.encode("GER", "diplo_live.trade_embargo", {"target": "FRA"})
    with pytest.raises(mb_ops.OpError, match="number the countries differently"):
        two.encode(*order)


def test_1184_a_later_session_reads_the_installed_table(tmp_path):
    diplo_live.install(tmp_path, _index(ONE))
    table = diplo_live.bound()
    diplo_live.bind(diplo_live.base_table())
    diplo_live.load(tmp_path)
    assert diplo_live.bound() == table and "MUS" in diplo_live.targets()
    diplo_live.load(tmp_path / "none")
    assert diplo_live.bound() == diplo_live.base_table()


def test_1184_the_model_is_told_why():
    delivery = baked.Delivery.__new__(baked.Delivery)
    delivery._plan = lambda name, why: baked.Delivered("plan", False, text=why)
    ack = memchannel.Ack(1, 100, (0,) * 8, mb_ops.OK_TABLE, 0.1, 1)
    out, why, final = delivery._outcome("trade_embargo", ack, {})
    assert final and "running game number the countries differently" in why and why in out.text


def test_1184_steers_cover_the_countries_with_land_and_say_so_for_the_rest():
    index = _index(ONE)
    text = diplo_live.files(index, "GER", None, [])[diplo_live.strategy_file("GER")]
    assert "llmb_dl_GER_a_military_access_MUS = {" in text and "_NAF = {" in text
    assert "_FOR = {" not in text and "_SOV = {" not in text       # no land; not this playset's
    assert _encode(index, "trade_embargo", target="FOR")
    with pytest.raises(mb_ops.OpError, match="SOV is not a country of this playset"):
        _encode(index, "trade_embargo", target="SOV")
    assert "SOV" not in diplo_live.steer_targets(index)
    with pytest.raises(diplo_live.DiploError, match="SOV is not a country of this playset"):
        diplo_live.plan_lines("grant_license", {"target": "SOV"}, "GER", index)
    with pytest.raises(mb_ops.OpError, match="holds no land at the start"):
        _encode(index, "grant_license", target="FOR")
    with pytest.raises(diplo_live.DiploError, match="holds no land at the start"):
        diplo_live.plan_lines("grant_license", {"target": "FOR"}, "GER", index)
    assert diplo_live.plan_lines("grant_license", {"target": "MUS"}, "GER", index)


def test_1184_the_diplomacy_question_asks_about_the_mods_majors(monkeypatch):
    from hoi4_harness import playset_countries

    monkeypatch.setattr(playset_countries, "majors", lambda vanilla, live=True: ("NAF", "MUS", "GER"))
    desk = SimpleNamespace(tag="GER", others=["FRA"], index=_index(ONE))
    assert decisions.Desk._diplo_countries(desk) == ["FRA", "NAF", "MUS", "ENG"]


@pytest.mark.skipif(not (KX.is_dir() and os.environ.get("HOI4_REAL_FILES") == "1"),
                    reason="needs the installed KaiserreduX and HOI4_REAL_FILES=1")
def test_1184_the_installed_kaiserredux():
    from hoi4_harness.identifiers import IdentifierIndex, Playset

    index = IdentifierIndex.build(Playset.from_paths(GAME, [KX]))
    table = diplo_live.table_for(index)
    assert {"RUS", "NFA", "QIE"} <= table.steer and "SOV" in table.absent
    assert index.tags - set(table.tags) <= {t for t in index.tags if not diplo_live._TAG.match(t)}
    game = Game(index)
    assert game.post(*_encode(index, "trade_embargo", target="RUS")) == 1 and game.hit == ["RUS"]
    leaf = max(len(t) for t in game.leaves.values())
    assert leaf < 6000
    print({"countries": len(table.tags), "steer": len(table.steer), "check": table.check,
           "RUS": table.tags.index("RUS") + 1, "NFA": table.tags.index("NFA") + 1,
           "leaves": {op.name: len(game.leaves[op.op]) for op in _ops()},
           "index": len(diplo_live.index_text(index.tags, table)),
           "steer file": len(diplo_live.strategy_text("GER", None, index.tags, table)),
           "steer file before": len(diplo_live.strategy_text("GER", None, index.tags,
                                                             diplo_live.base_table()))})


def test_1184_the_rig_probe_posts_a_right_and_a_wrong_check_number(tmp_path):
    import contextlib
    import importlib.util

    spec = importlib.util.spec_from_file_location("probe", ROOT / "scripts" / "diplo_tag_probe.py")
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)
    game = Game(_index(ONE))
    ops = _ops()
    channel = SimpleNamespace(ready=lambda: True, post=lambda op, cells: memchannel.Ack(
        1, op, tuple(cells), game.post(op, cells), 0.1, 1))
    tables = mb_ops.with_op_tables(mb_ops.Tables(), ops)
    session = SimpleNamespace(channels={"GER": channel}, lock=contextlib.nullcontext(),
                              poll=lambda: None, tables_for=lambda tag: (tables, mb_ops.op_table(ops)),
                              encode=lambda tag, name, args: mb_ops.encode(name, args, ops, tables))
    out = probe.probe(session, "GER", "MUS")
    assert out["passed"], out
    assert game.hit == ["MUS"] and game.vars["MUS"]["llmb_dl_GER_improve_relation"] == 4
    assert "LLMB|v5|dtable|tag=GER|diplomacy_steer|target=[THIS.GetTag]" in game.log
