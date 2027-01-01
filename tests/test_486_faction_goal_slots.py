"""#486: a faction given extra goal slots (add_faction_goal_slot) may hold 1 +
goal_status.extra_goal_slots.<term> unfinished goals of a term. No 1.20 trigger reads the count, so
the post carries it from the newest save and the mod's guard counts against it."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import faction_detail as F
from hoi4_harness import mb_ops, modgen
from hoi4_harness.fakememgame import FakeGame
from memgame_helpers import session, session_ready
from test_baked_chat import World

MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"
#: Goals whose only conditions are the leader, the free slot and not holding it already.
FIRST, SECOND, THIRD = ("faction_goal_air_superiority", "faction_goal_airborne_corps",
                        "faction_goal_marine_corps")


def save_text(extra: str) -> str:
    slots = f"\t\textra_goal_slots={{\n\t\t\t{extra}\n\t\t}}\n" if extra else ""
    return ('HOI4txt\ndate="1942.5.1.1"\ncountries={\n\tGER={\n\t}\n}\n'
            'faction={\n\tmembers={ "GER" "ITA" }\n\tgoal_status={\n' + slots + "\t}\n}\n")


@pytest.fixture(autouse=True)
def _unbound():
    yield
    F.bind_save("GER", None)


def _game(tmp_path):
    ops = mb_ops.collect_domain_ops(["faction_detail"])
    tables = mb_ops.with_op_tables(mb_ops.Tables(tags=("GER", "ITA"), extra={
        "ai.targets": tuple(modgen.DEFAULT_TAGS)}), ops)
    mod = tmp_path / "mod"
    mb_ops.install(mod, ["GER"], tables, ops, states=[])
    extra = [(mod / rel).read_text(encoding="utf-8")
             for rel in (mb_ops.ops_file("GER"), mb_ops.DISPATCH_TAGS_FILE)]
    extra.append((MOD / F.EFFECTS_FILE).read_text(encoding="utf-8"))
    game = FakeGame(("GER",), seed=7, extra_texts=extra, rate=2.0)
    game.vm.load((MOD / F.TRIGGERS_FILE).read_text(encoding="utf-8"), triggers=True)
    game.advance(2)
    s = session(game, ("GER",), tmp_path / "run", mod_dir=mod)
    session_ready(game, s)
    ger = game.vm.countries["GER"]
    ger.faction_leader = True

    def post(goal):
        return s.deliver_order("GER", {"name": "add_faction_goal", "arguments": {"goal": goal}}).ok

    return game, ger, post


def test_486_an_extra_slot_takes_a_second_goal_and_the_full_term_refuses(tmp_path):
    save = tmp_path / "autosave.hoi4"
    save.write_text(save_text("medium_term=1"), encoding="utf-8")
    F.bind_save("GER", lambda: save)
    game, ger, post = _game(tmp_path)
    ger.faction_goals.add(FIRST)
    assert post(SECOND) == 1 and SECOND in ger.faction_goals
    assert post(THIRD) == 2 and THIRD not in ger.faction_goals          # 2 of 2
    ger.completed_faction_goals.add(FIRST)                              # a done one frees its slot
    assert post(THIRD) == 1
    assert game.vm.unknown == []


def test_486_without_the_extra_slot_or_a_save_the_term_holds_one(tmp_path):
    save = tmp_path / "autosave.hoi4"
    save.write_text(save_text("short_term=1"), encoding="utf-8")       # another term's slot
    F.bind_save("GER", lambda: save)
    _game_, ger, post = _game(tmp_path)
    ger.faction_goals.add(FIRST)
    assert post(SECOND) == 2
    F.bind_save("GER", None)
    assert post(SECOND) == 2
    ger.faction_goals.clear()
    assert post(SECOND) == 1


def test_486_the_responder_binds_the_newest_save(tmp_path, monkeypatch):
    saves = tmp_path / "saves"
    saves.mkdir()
    (saves / "autosave.hoi4").write_text(save_text("medium_term=1"), encoding="utf-8")
    sight = SimpleNamespace(watch=SimpleNamespace(save_dir=saves))
    World(tmp_path, monkeypatch, person="ENG", llm=("GER",)).responder("GER", sight=sight)
    assert F.goal_slots("GER", FIRST) == 2
