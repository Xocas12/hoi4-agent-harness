"""#1334: a cipher keeps the date it was first broken for good, and using its bonus halves what was
decrypted. Whether it is fully decrypted is the game's sum: 12000 and 4250 more for every point of
crypto_strength its country's agency upgrades give (0x149ce10)."""

from __future__ import annotations

import pytest

import test_1075_intelligence_orders as base
from hoi4_harness import espionage, spy_plan
from hoi4_harness.identifiers import IdentifierIndex, Playset
from test_1075_intelligence_orders import Game, order, remember, route  # noqa: F401

UPGRADES = """branch_crypto = {
\tupgrade_form_department = {
\t\tlevel = { modifier = { crypto_department_enabled = 1 crypto_strength = 1 } }
\t}
\tupgrade_crypto_strength = {
\t\tlevel = { modifier = { crypto_strength = 1 } }
\t\tlevel = { modifier = { crypto_strength = 1 } }
\t}
\tupgrade_crypto_strength_2 = {
\t\tlevel = { modifier = { crypto_strength = 2 } }
\t\tlevel = { modifier = { crypto_strength = 2 } }
\t}
}
"""
ENG = {"upgrade_form_department": "1", "upgrade_crypto_strength": "2"}


@pytest.fixture(scope="module")
def index(tmp_path_factory):
    root = tmp_path_factory.mktemp("game")
    (root / "common" / "intelligence_agency_upgrades").mkdir(parents=True)
    (root / "common" / "intelligence_agency_upgrades" / "u.txt").write_text(UPGRADES, encoding="utf-8")
    return IdentifierIndex.build(Playset.from_paths(root))


@pytest.fixture(autouse=True)
def england(monkeypatch):
    """ENG has an agency with three points of crypto_strength."""
    plain = base.make_save
    ups = "".join(f"\t\t\t\t{k}={v}\n" for k, v in ENG.items())
    monkeypatch.setattr(base, "make_save", lambda a: plain(a).replace(
        "\tENG={\n", "\tENG={\n\t\tintelligence_agency={\n\t\t\tis_created=yes\n"
        f"\t\t\tupgrades={{\n{ups}\t\t\t}}\n\t\t}}\n", 1))


def give(tmp_path, index, action, how, amount, target="ENG"):
    game = Game(tmp_path, ciphers={target: how}, amounts={target: amount})
    return route(game, index)(order("run_decryption", target=target, action=action)), game


@pytest.mark.parametrize("upgrades,need", [
    (None, 12000), ({}, 12000), (ENG, 24750),
    ({**ENG, "upgrade_crypto_strength_2": "1"}, 33250), ({"upgrade_of_a_mod": "3"}, 12000)])
def test_1334_what_a_cipher_takes_is_the_games_own_sum(index, upgrades, need):
    assert espionage.cipher_need(index, upgrades) == need


def test_1334_a_cipher_used_before_is_refused_with_both_numbers(tmp_path, index):
    got, game = give(tmp_path, index, "use", "broken", 12375)
    assert not got.ok and "12375 of 24750" in got.text and not game.posted


def test_1334_and_the_work_on_it_can_go_on(tmp_path, index):
    got, game = give(tmp_path, index, "start", "broken", 12375)
    assert game.posted == [("CStartStopDecryptionCommand", {"country": 1, "target": 2, "start": 1})]


def test_1334_a_whole_one_is_used_and_not_started(tmp_path, index):
    got, game = give(tmp_path, index, "use", "broken", 24750)
    assert game.posted and game.posted[0][0] == "CActivateActiveDecryptionBonuses"
    (tmp_path / "b").mkdir()
    got, game = give(tmp_path / "b", index, "start", "broken", 24750)
    assert not got.ok and "fully decrypted already" in got.text and not game.posted


@pytest.mark.parametrize("action", ["use", "start"])
def test_1334_nothing_is_done_with_one_whose_bonus_runs(tmp_path, index, action):
    got, game = give(tmp_path, index, action, "used", 12375)
    assert not got.ok and "active already" in got.text and not game.posted


def test_1334_the_view_shows_the_progress_and_what_is_needed(index):
    text = base.make_save(base.agency(ciphers={"ENG": "broken", "FRA": "broken"},
                                      amounts={"ENG": 12375}))
    from hoi4_harness.savescan import SaveScan

    block = {"intelligence_agency": SaveScan(text).country("GER", "intelligence_agency")}
    seen = {c["target"]: c for c in espionage.read_agency(
        block, espionage.cipher_needs(text, index))["ciphers"]}
    assert (seen["ENG"]["decrypted"], seen["ENG"]["progress"], seen["ENG"]["needed"]) == (
        False, 12375, 24750)
    assert seen["FRA"]["decrypted"] is True
    assert spy_plan.world(text, "GER").ciphers["ENG"].need(index) == 24750
