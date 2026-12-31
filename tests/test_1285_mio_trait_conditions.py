"""#1285: unlock_mio_trait was acked ok=1 for traits whose own conditions did not hold, so nothing
happened and the model heard "delivered". V1-B, SOV: 13 merge-plant orders never applied. 11
need SOV_merge_tank_and_materiel_plants or SOV_merge_naval_plants, which SOV never completed. The
two Ilyushin merge_plant_no_28 orders came before SOV_merge_aircraft_plants was done, and then
MiG's standing order took the trait first, which sets SOV_merge_plant_no_28_flag and closes it
everywhere else.

The organisation file below copies the shape of the game's SOV_organization.txt: the trait's
visible and available blocks as vanilla writes them (FROM = { ... }, one block per condition)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import baked, live_routes, memchannel, mio
from hoi4_harness.identifiers import Playset

GAME = Path(r"C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
V1B = Path("C:/dev/hoi4-rehearse/start-saves/v1b")

_MERGE_28 = """
	add_trait = {
		token = SOV_mio_trait_merge_plant_no_28
		name = SOV_merge_aircraft_plant_1
		visible = { FROM = { original_tag = SOV } }
		available = {
			FROM = { has_full_control_of_state = 251 }
			FROM = { has_completed_focus = SOV_merge_aircraft_plants }
			FROM = { NOT = { has_country_flag = SOV_merge_plant_no_28_flag } }
		}
		on_complete = { FROM = { set_country_flag = SOV_merge_plant_no_28_flag } }
	}"""

ORGS = """SOV_grabin_design_bureau_organization = {
	allowed = { original_tag = SOV }
	trait = { token = g_root name = g_root }
	add_trait = {
		token = SOV_mio_trait_merge_plant_no_172
		name = SOV_merge_materiel_plant_1_artillery
		visible = { FROM = { original_tag = SOV } }
		available = {
			FROM = { has_full_control_of_state = 398 }
			FROM = { has_completed_focus = SOV_merge_tank_and_materiel_plants }
		}
	}
	trait = { token = g_after any_parent = { SOV_mio_trait_merge_plant_no_172 } }
}
SOV_mig_design_bureau_organization = {
	allowed = { original_tag = SOV }
	trait = { token = m_root name = m_root }""" + _MERGE_28 + """
}
SOV_ilyushin_design_bureau_organization = {
	allowed = { original_tag = SOV }
	trait = { token = i_root name = i_root }""" + _MERGE_28 + """
}
"""

GRABIN, MIG, ILYUSHIN = ("SOV_grabin_design_bureau_organization", "SOV_mig_design_bureau_organization",
                         "SOV_ilyushin_design_bureau_organization")
P172, P28 = "SOV_mio_trait_merge_plant_no_172", "SOV_mio_trait_merge_plant_no_28"


@pytest.fixture
def index(tmp_path):
    folder = tmp_path / "game/common/military_industrial_organization"
    (folder / "organizations").mkdir(parents=True)
    (folder / "policies").mkdir(parents=True)
    (folder / "organizations" / "SOV_organization.txt").write_text(ORGS, encoding="utf-8")
    (folder / "policies" / "_general_policies.txt").write_text("p_a = { allowed = { always = yes } }\n",
                                                                encoding="utf-8")
    out = SimpleNamespace(playset=Playset.from_paths(tmp_path / "game"), tags={"SOV"}, states={})
    mio.bind_index(out)
    getattr(mio, "_FACTS", {}).clear()
    yield out
    mio.bind_index(None)
    getattr(mio, "_FACTS", {}).clear()


def _mios(**traits):
    """The save's MIO picture: token -> {traits, points, flag_values}."""
    return {token: {"traits": list(t), "points": 0, "flag_values": {}}
            for token, t in {GRABIN: (), MIG: (), ILYUSHIN: (), **traits}.items()}


def _facts(focuses=(), flags=(), mios=None, date="1941.7.4.2"):
    return mio.Facts("SOV", date, set(focuses), set(flags), mios if mios is not None else _mios())


def test_1285_the_live_guard_carries_the_traits_own_conditions_in_mio_scope(index):
    triggers = mio.live_script_files(index, "SOV")["common/scripted_triggers/llmb_mio_live_SOV.txt"]
    # FROM is the owner in the game's own block; from the leaf the guard says owner
    assert ("owner = { has_completed_focus = SOV_merge_tank_and_materiel_plants }" in triggers)
    assert "owner = { NOT = { has_country_flag = SOV_merge_plant_no_28_flag } }" in triggers
    assert "FROM" not in triggers
    plan = " ".join(mio.unlock_mio_trait({"mio": GRABIN, "trait": P172}, "SOV", index))
    assert "owner = { has_full_control_of_state = 398 }" in plan


def test_1285_an_order_for_a_trait_whose_focus_is_not_done_is_refused_naming_it(index):
    mio.remember(_facts(focuses={"SOV_merge_aircraft_plants"}))
    why = mio.trait_refusal("SOV", {"mio": GRABIN, "trait": P172}, index)
    assert why == (f"{P172} is not available in the 1941.7.4.2 save: needs focus "
                   "SOV_merge_tank_and_materiel_plants completed")
    # a child of it is refused for the same reason (no parent can be taken)
    assert "needs focus SOV_merge_tank_and_materiel_plants" in mio.trait_refusal(
        "SOV", {"mio": GRABIN, "trait": "g_after"}, index)
    # the focus done: nothing known against it (state control is left to the game's guard)
    mio.remember(_facts(focuses={"SOV_merge_tank_and_materiel_plants"}))
    assert mio.trait_refusal("SOV", {"mio": GRABIN, "trait": P172}, index) is None
    assert mio.trait_refusal("SOV", {"mio": GRABIN, "trait": P172, "clear": True}, index) is None


def test_1285_the_ilyushin_order_is_refused_once_mig_took_the_trait(index):
    mio.remember(_facts(focuses={"SOV_merge_aircraft_plants"}, flags={"SOV_merge_plant_no_28_flag"},
                        mios=_mios(**{MIG: (P28,)})))
    why = mio.trait_refusal("SOV", {"mio": ILYUSHIN, "trait": P28}, index)
    assert why.endswith("needs NOT country flag SOV_merge_plant_no_28_flag set")
    assert mio.trait_refusal("SOV", {"mio": MIG, "trait": P28}, index) == f"{MIG} has already taken {P28}"


def test_1285_delivery_refuses_before_posting_and_never_calls_an_ack_done(index, monkeypatch):
    mio.remember(_facts())
    posted = []
    delivery = SimpleNamespace(tag="SOV", index=index, enabled=True, queue=object(),
                               _enqueue=lambda order, rule: posted.append(order) or "queued",
                               _done=lambda order, out, why: out, _plan=baked.Delivery._plan,
                               session=None)
    monkeypatch.setattr(live_routes, "route_order", lambda name, args: object())
    order = {"name": "unlock_mio_trait", "arguments": {"mio": GRABIN, "trait": P172}}
    out = baked.Delivery.deliver_mod(delivery, order)
    assert posted == [] and not out.ok
    assert "refused" in out.text and "SOV_merge_tank_and_materiel_plants" in out.text
    # a trait nothing is known against goes out; its ack says it is set, not taken
    ok = {"name": "unlock_mio_trait", "arguments": {"mio": MIG, "trait": "m_root"}}
    assert baked.Delivery.deliver_mod(delivery, ok) == "queued" and posted == [ok]
    ack = memchannel.Ack(seq=1, op=127, args=(1,), ok=1, wall_s=0.5, game_hours=1)
    out, _why, _final = baked.Delivery._outcome(delivery, "unlock_mio_trait", ack, ok)
    assert out.ok and "NOT taken yet" in out.text and "the game ran it" not in out.text
    # an ok=2 names the condition the save shows failing
    refused = memchannel.Ack(seq=2, op=127, args=(1,), ok=2, wall_s=0.5, game_hours=1)
    out, why, _final = baked.Delivery._outcome(delivery, "unlock_mio_trait", refused, order)
    assert "SOV_merge_tank_and_materiel_plants" in why and why in out.text


def test_1285_the_trait_list_marks_what_can_be_taken_and_what_is_missing(index):
    tree = mio.library(index).tree(GRABIN)
    facts = _facts()
    assert mio.status(tree["g_root"], set(), tree, facts) == "can be taken"
    assert mio.status(tree[P172], set(), tree, facts) == ("not available: needs focus "
                                                         "SOV_merge_tank_and_materiel_plants completed")
    facts = _facts(focuses={"SOV_merge_tank_and_materiel_plants"})
    # what cannot be read offline is named, not passed as "can be taken"
    assert mio.status(tree[P172], set(), tree, facts).startswith("can be taken if ")
    assert "398" in mio.status(tree[P172], set(), tree, facts)


def test_1285_a_standing_order_the_save_shows_untaken_is_reported_not_applied(index):
    lib = mio.library(index)
    row = mio.row(mio.trait_table(lib), P172)
    mios = _mios()
    mios[GRABIN]["flag_values"] = {mio.LIVE_FLAG: row}
    pending = mio.unapplied(_facts(mios=mios), lib, index)
    assert pending == [(GRABIN, P172, f"{P172} is not available in the 1941.7.4.2 save: needs focus "
                                      "SOV_merge_tank_and_materiel_plants completed")]
    # conditions met, no point yet: it says it waits for one
    mios[GRABIN]["traits"] = []
    pending = mio.unapplied(_facts(focuses={"SOV_merge_tank_and_materiel_plants"}, mios=mios), lib, index)
    assert pending[0][2].startswith("waits for a trait point")
    # taken: nothing to report
    mios[GRABIN]["traits"] = [P172]
    assert mio.unapplied(_facts(mios=mios), lib, index) == []


@pytest.mark.skipif(not (GAME / "common").is_dir() or not (V1B / "V1B_1945-01-03.hoi4").is_file(),
                    reason="needs the HOI4 install and V1-B's saves")
def test_1285_v1b_every_unapplied_sov_merge_order_is_explained():
    """Read-only: V1-B's 1945 save, the game's own organisation files."""
    from hoi4_harness import industry_save
    from hoi4_harness import savescan as SC

    index = SimpleNamespace(playset=Playset.from_paths(GAME), tags=set(), states={})
    text = (V1B / "V1B_1945-01-03.hoi4").read_text(encoding="utf-8", errors="replace")
    scan = SC.SaveScan(text)
    focus = scan.country("SOV", "focus") or {}
    done = focus.get("completed") or []
    facts = mio.Facts("SOV", "1945.1.1.2", set(done if isinstance(done, list) else [done]),
                      set(scan.country("SOV", "flags") or {}), mio._state(industry_save.read(text, "SOV")))
    pending = {(m, t): why for m, t, why in mio.unapplied(facts, mio.library(index), index)}
    merge = {k: v for k, v in pending.items() if "_merge_" in k[1]}
    assert merge, pending
    for (m, t), why in merge.items():
        assert ("SOV_merge_tank_and_materiel_plants" in why or "SOV_merge_naval_plants" in why
                or "SOV_merge_plant_no_28_flag" in why), (m, t, why)
    assert "SOV_merge_plant_no_28_flag" in merge[(ILYUSHIN, P28)]
