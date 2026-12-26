"""#790 Peace Deals (Workshop 2412445347): the adapter for its negotiated peace, which the mod's own
AI script offers in the name of the country the LLM plays."""

from __future__ import annotations

from pathlib import Path

from hoi4_harness.identifiers import Mod, Playset
from hoi4_harness.modcontext import adapters

HERE = Path(__file__).parent
GAME = HERE / "fixtures" / "modctx" / "game"


def _peace_deals_copy(root: Path) -> Path:
    """The few lines of Peace Deals the adapter relies on, written from scratch (not the mod's text)."""
    diplo = root / "common/scripted_diplomatic_actions/pd_scripted_diplomatic_actions.txt"
    diplo.parent.mkdir(parents=True)
    diplo.write_text("scripted_diplomatic_actions = { offer_peace_deal = {\n"
                     "  send_scripted_gui   =  pd_offer_peace_deal\n"
                     "  receive_scripted_gui = pd_offer_peace_deal_receive\n"
                     "  ai_desire = { modifier = { ROOT = { has_country_flag = pd_ai_want_peace } } }\n"
                     "  ai_acceptance = { x = { base = 0 } } } }\n", encoding="utf-8")
    weekly = root / "common/on_actions/pd_on_action.txt"
    weekly.parent.mkdir(parents=True)
    weekly.write_text("on_actions = { on_weekly = { effect = { if = { limit = { is_ai = yes }\n"
                      " pd_ai_prepare_peace_deal = yes set_country_flag = pd_ai_want_peace } } } }\n",
                      encoding="utf-8")
    return root


def test_790_peace_deals_adapter_checks_hold_on_a_copy_and_fail_when_it_changes(tmp_path):
    pd = next(a for a in adapters.load_all() if a.workshop_id == "2412445347")
    mod = _peace_deals_copy(tmp_path / "pd")
    assert pd.run_checks(mod) == []
    # negative control: the AI no longer composes offers on its own
    weekly = mod / "common/on_actions/pd_on_action.txt"
    weekly.write_text("on_actions = { on_weekly = { } }", encoding="utf-8")
    assert pd.run_checks(mod) and all("pd_on_action" in f for f in pd.run_checks(mod))
    assert pd.run_checks(tmp_path / "gone")


def test_790_peace_deals_notes_show_only_when_the_mod_is_loaded(tmp_path):
    assert adapters.notes_for(Playset(GAME, [Mod(path=tmp_path, name="Peace Conferences Plus")])) == []
    by_id = adapters.notes_for(Playset(GAME, [Mod(path=tmp_path, name="x", remote_file_id="2412445347")]))
    by_name = adapters.notes_for(Playset(GAME, [Mod(path=tmp_path, name="Peace Deals")]))
    assert len(by_id) == len(by_name) == 2 and all(n.startswith("Peace Deals: ") for n in by_name)
    assert any("offer_peace_deal" in n for n in by_id)
