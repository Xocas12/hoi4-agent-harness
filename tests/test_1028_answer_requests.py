"""#1028: the LLM answers other countries' requests exactly, as a standing answer set ahead.

Every request kind's AI answer is ``acceptance sum >= threshold`` (0x118de90 in 1.20.2.1, shared
by every request action's vtable), so a standing acceptance value beyond every other reason makes
the answer the LLM's (diplo_live.DECISIVE). A person's request is its own case: the sum's strategy
line is on the person's diplomacy screen, so no standing value is ever on for a sender the AI does
not run, and the model is told so."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from hoi4_harness import decisions, diplo_live, mb_ops, modgen

INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
needs_install = pytest.mark.skipif(not INSTALL.exists(), reason="needs the HOI4 1.20 install")
OWNER = ("military_access", "docking_rights", "air_base_access", "call_allies", "alliance",
         "lend_lease", "offer_join_faction", "request_licensed_production")


def _blocks(tag: str = "SOV", tags=("GER", "SOV", "POL")) -> dict[str, str]:
    text = diplo_live.strategy_text(tag, tags)
    return dict(re.findall(r"^(llmb_dl_\w+) = \{\n(.*?)\n\}", text, re.M | re.S))


def _leaf(tag: str = "SOV") -> str:
    ops = [op for op in mb_ops.all_ops() if op.name.startswith("diplo_live.")]
    tables = mb_ops.with_op_tables(mb_ops.Tables(tags=tuple(modgen.DEFAULT_TAGS)), ops)
    op = next(o for o in ops if o.name == "diplo_live.diplomacy_steer")
    return "\n".join(mb_ops.op_tree(op, tag, tables))


def test_1028_every_request_the_owner_named_can_be_answered():
    enum = diplo_live.STEER_SCHEMA["properties"]["action"]["enum"]
    for action in OWNER:
        assert action in enum, action
        assert action in decisions.ANSWERABLE, action        # the desk asks for it
        assert diplo_live.their_request(action).startswith(("they ", "as your overlord"))
    for action in diplo_live.REQUESTS:
        assert action in enum and action in decisions.ANSWERABLE, action


def test_1028_a_request_only_kind_cannot_be_sent():
    with pytest.raises(diplo_live.DiploError, match="their request"):
        diplo_live.steer_inner("SOV", "call_allies", "send")
    blocks = _blocks()
    assert not [a for a in diplo_live.REQUESTS if f"llmb_dl_SOV_s_{a}_GER" in blocks]
    assert "llmb_dl_SOV_a_call_allies_GER" in blocks


def test_1028_a_standing_answer_is_decisive_for_a_sender_the_ai_runs():
    blocks = _blocks()
    accept = blocks["llmb_dl_SOV_a_military_access_GER"]
    refuse = blocks["llmb_dl_SOV_r_military_access_GER"]
    assert f"target = military_access value = {diplo_live.DECISIVE} }}" in accept
    assert f"target = military_access value = -{diplo_live.DECISIVE} }}" in refuse
    assert "type = diplo_action_acceptance" in accept and "type = diplo_action_acceptance" in refuse
    # the same for the answers to what we also send (their pact, their invitation)
    assert f"value = {diplo_live.DECISIVE} }}" in blocks["llmb_dl_SOV_a_offer_join_faction_GER"]


def test_1028_a_persons_request_is_never_answered_by_a_standing_value():
    """The person case, separately: every accept and refuse block is off unless the sender is run
    by the AI, while the send blocks (towards a person) stay as they were."""
    blocks = _blocks()
    answers = {k: v for k, v in blocks.items() if re.match(r"llmb_dl_SOV_[ar]_", k)}
    assert len(answers) == 2 * 2 * len(diplo_live.ANSWERABLE)
    for name, body in answers.items():
        sender = name.rsplit("_", 1)[1]
        enable = re.search(r"enable = \{(.*)\}\n", body + "\n").group(1)
        assert re.search(rf"{sender} = \{{[^{{}}]*\{{[^{{}}]*\}} is_ai = yes \}}", enable), name
    for name, body in blocks.items():
        if name.startswith("llmb_dl_SOV_s_"):
            assert "is_ai" not in body, name
    desc = _description()
    assert "human-played country" in desc and "would show" in desc


def _description() -> str:
    from hoi4_harness import tools

    spec = next(s for s in tools.order_specs("SOV") if s.name == "diplomacy_steer")
    return spec.description


def test_1028_an_acceptance_is_spent_once_the_request_is_in_force():
    blocks = _blocks()
    spent = {"military_access": "gives_military_access_to = GER",
             "call_allies": "has_war_together_with = GER",
             "alliance": "is_in_faction_with = GER",
             "offer_join_faction": "is_in_faction_with = GER",
             "non_aggression_pact": "has_non_aggression_pact_with = GER",
             "offer_military_access": "has_military_access_to = GER"}
    for action, trigger in spent.items():
        assert f"NOT = {{ {trigger} }}" in blocks[f"llmb_dl_SOV_a_{action}_GER"], action
        assert "NOT =" not in blocks[f"llmb_dl_SOV_r_{action}_GER"], action


def test_1028_a_new_answer_replaces_the_last_and_stop_clears_it():
    leaf = _leaf()
    for action in diplo_live.REQUESTS:
        # the live op copies the answer's number into one variable per (country, action)
        assert f"set_variable = {{ {diplo_live.var('SOV', action)} = SOV.llmb_mb_a" in leaf, action
    stop = diplo_live.code("stop")
    blocks = _blocks()
    assert not [k for k, v in blocks.items() if f"_SOV_military_access = {stop} }}" in v]
    a, r = diplo_live.code("accept"), diplo_live.code("refuse")
    assert f"llmb_dl_SOV_military_access = {a} }}" in blocks["llmb_dl_SOV_a_military_access_GER"]
    assert f"llmb_dl_SOV_military_access = {r} }}" in blocks["llmb_dl_SOV_r_military_access_GER"]


def test_1028_the_desk_asks_for_requests_and_names_the_person_case():
    src = Path(decisions.__file__).read_text(encoding="utf-8")
    assert "human-played country is not covered" in re.sub(r'"\s*\n\s*"', "", src)


@needs_install
def test_1028_the_request_names_and_triggers_are_the_games():
    exe = (INSTALL / "hoi4.exe").read_bytes()
    for action in diplo_live.REQUESTS:
        assert re.search(rb"\x00" + action.encode() + rb"\x00", exe), action
    vanilla = "\n".join(p.read_text(encoding="utf-8", errors="replace")
                        for p in (INSTALL / "common" / "ai_strategy").glob("*.txt"))
    used = set(re.findall(r"target\s*=\s*([a-z_]+)", vanilla))
    for action, (_what, proven, _held) in diplo_live.REQUESTS.items():
        assert (action in used) == proven, action
    docs = (INSTALL / "documentation" / "triggers_documentation.md").read_text(encoding="utf-8")
    for trigger in ("is_ai", "gives_military_access_to", "has_military_access_to",
                    "has_war_together_with", "is_in_faction_with", "has_non_aggression_pact_with"):
        assert f"\n## {trigger}\n" in docs, trigger


@needs_install
def test_1028_decisive_is_beyond_every_vanilla_acceptance_value():
    vanilla = "\n".join(p.read_text(encoding="utf-8", errors="replace")
                        for p in (INSTALL / "common").rglob("*.txt"))
    values = [abs(int(v)) for v in re.findall(
        r"type\s*=\s*diplo_action_acceptance[^}]*?value\s*=\s*(-?\d+)", vanilla)]
    assert values and max(values) * 10 <= diplo_live.DECISIVE
