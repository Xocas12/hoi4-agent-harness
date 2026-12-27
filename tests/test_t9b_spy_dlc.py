"""Track 9b: the espionage and DLC pages, their alerts, the levers that used to be always refused,
the live ops, and the mod files (generated, documented keywords only)."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import (
    baked,
    dlc_page,
    domain_glue,
    espionage,
    faction_detail,
    hooks,
    mb_ops,
    mio,
    projects_raids,
    spy_page,
)
from hoi4_harness.identifiers import Playset
from test_espionage import SAVE as SPY_SAVE
from test_espionage import _index as spy_index

REPO = Path(__file__).resolve().parents[1]
GAME = Path(r"C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")


def _ctx(text: str, tag: str = "GER", **kw):
    return SimpleNamespace(tag=tag, player=kw.pop("player", "SOV"), save_text=text, public=None,
                           world=None, index=kw.pop("index", None), intel={}, **kw)


# --- glue -----------------------------------------------------------------------------------------


def test_without_track_1_every_foreign_number_is_hidden_never_exact():
    fog = domain_glue._FallbackFog
    assert fog.show("army_count", 123, "SOV", None, "1941-05-01") == "???"
    assert fog.allowed("current_focus", None) is False
    assert fog.ledger("", "GER") == {}
    try:
        import hoi4_harness.fog  # noqa: F401
    except ImportError:
        assert domain_glue.fog_module() is fog


def test_pages_register_and_a_failing_page_reports_itself():
    for path in ("espionage.md", "dlc/INDEX.md", "dlc/balance_of_power.md", "dlc/mio.md",
                 "dlc/market.md", "dlc/occupation.md", "dlc/exile.md", "dlc/decisions_missions.md",
                 "dlc/volunteers_lend_lease.md", "dlc/faction.md", "dlc/special_projects.md",
                 "dlc/raids.md", "dlc/peace.md", "dlc/claims.md", "dlc/rules.md",
                 "dlc/characters.md"):
        assert path in domain_glue.PAGES, path
    domain_glue.PAGES["broken.md"] = lambda ctx: 1 / 0
    try:
        out = domain_glue.render_all(_ctx(""))
    finally:
        del domain_glue.PAGES["broken.md"]
    assert "page failed: ZeroDivisionError" in out["broken.md"]
    assert "No save" in out["espionage.md"]


# --- espionage page and alerts ------------------------------------------------------------------


def test_the_espionage_page_shows_own_agency_and_never_anothers():
    page = spy_page.render(_ctx(SPY_SAVE))
    assert "# Espionage and intelligence: GER" in page
    assert "Name: Abwehr" in page and "Heinz Kister" in page
    assert "operation_collaboration_government against SOV" in page
    assert "FRA: progress 6000 (selected)" in page and "SOV: fully decrypted on 1938.11.4" in page
    assert "NKVD" not in page                       # SOV's agency is not on any screen of GER's
    # What each kind shows comes from Track 1's fog table (the installed defines), not a fixed
    # word: at 54.5% civilian the defines may already give the exact factory count.
    from hoi4_harness import intel as I
    shows = ", ".join(f"{k} {I.band(v / 100.0, kind)}" for k, v, kind in
                      (("civ", 54.5, "civilian"), ("army", 26.4, "army"), ("navy", 76, "navy"),
                       ("air", 25.3, "air")))
    assert f"- SOV: civ 54.5 army 26.4 navy 76 air 25.3 -> {shows}" in page
    assert "recruit_operative" in page


def _spy_save(**changes) -> str:
    text = SPY_SAVE
    for old, new in changes.items():
        text = text.replace(old, new)
    return text


def test_save_diff_alerts_lost_operatives_finished_operations_ciphers_and_slots():
    before = _ctx(SPY_SAVE)
    after = _ctx(_spy_save(**{
        'name="Heinz Kister"': 'name="Heinz Kister"\n\t\t\t\tstate=captured',
        "finished={ operation_collaboration_government={ FRA 4 } }":
            "finished={ operation_collaboration_government={ FRA 5 } }",
        '{ target="FRA" decryption=yes amount=6000 }':
            '{ target="FRA" decryption=yes amount=9000 date="1939.9.1.1" }',
        "usable_operative_slots=3": "usable_operative_slots=4",
        'date="1939.10.1.2"': 'date="1939.11.1.2"'}))
    kinds = {a.kind: a for a in spy_page.detect_save(before, after)}
    assert {"operation_done", "cipher_decrypted", "operative_slot"} <= set(kinds)
    assert kinds["operation_done"].severity == 2 and "FRA" in kinds["operation_done"].text
    assert spy_page.detect_save(before, before) == []
    gone = _ctx(_spy_save(**{'name="Heinz Kister"': 'name="Someone Else"'}))
    lost = [a for a in spy_page.detect_save(before, gone) if a.kind == "operative_lost"]
    assert lost and "Heinz Kister" in lost[0].text and lost[0].severity == 2


def test_the_spy_lines_become_alerts_and_news():
    lines = ["LLMB|v5|spy|date=1941.5.2|tag=GER|k=spotted|other=SOV",
             "LLMB|v5|spy|date=1941.5.2|tag=GER|k=ops|n=7|was=8",
             "LLMB|v5|spy|date=1941.5.2|tag=GER|k=recruited|left=1",
             "LLMB|v5|spy|date=1941.5.2|tag=SOV|k=caught|other=GER",
             "LLMB|v5|state|tag=GER"]
    alerts = spy_page.detect_lines(lines, "GER")
    assert [a.kind for a in alerts] == ["spy_spotted", "spy_ops", "spy_recruited"]
    assert alerts[0].severity == 2 and "SOV" in alerts[0].text
    assert alerts[1].severity == 2                 # fewer operatives than before: one was lost
    assert spy_page.news(lines[0], "GER") == alerts[0].text
    assert spy_page.news(lines[2], "GER") is None   # severity 1 is not worth a chat note


def test_an_own_operative_captured_alerts_from_the_save_and_the_mod_line():
    # The save keeps a captured operative in its agency with state=on_capture ("on capture").
    before = {"date": "1943.10.11", "operatives": {"Elizabeth Grenfell": "on mission"}}
    after = {"date": "1943.10.12", "operatives": {"Elizabeth Grenfell": "on capture"}}
    lost = spy_page.compare(before, after, "ENG")
    assert [a.kind for a in lost] == ["operative_lost"] and "on capture" in lost[0].text
    assert spy_page.compare(after, after, "ENG") == []
    # The mod logs the harness's own operative taken (FROM = the harness on on_operative_captured).
    on_actions = spy_page.mod_texts()["common/on_actions/llm_bridge_spy_on_actions.txt"]
    block = on_actions.split("on_operative_captured = {", 1)[1].split("\n\t}\n", 1)[0]
    assert ("limit = { FROM = { llm_bridge_is_harness = yes } }" in block
            and "|tag=[FROM.GetTag]|k=own_caught|other=[ROOT.GetTag]" in block)
    line = "LLMB|v5|spy|date=1943.10.12|tag=ENG|k=own_caught|other=GER"
    alerts = spy_page.detect_lines([line], "ENG")
    assert [(a.kind, a.severity) for a in alerts] == [("spy_own_caught", 3)]
    assert alerts[0].text == "GER captured one of your operatives"
    assert spy_page.detect_lines([line], "GER") == []


# --- the levers that used to be refused -----------------------------------------------------


def test_the_three_former_refusals_now_compile_into_a_plan(tmp_path):
    index = _mio_index(tmp_path)
    channel = SimpleNamespace(index=index)
    plan = {"rules": [{"id": "r1", "do": [
        {"name": "recruit_operative", "arguments": {"count": 1}},
        {"name": "unlock_mio_trait", "arguments": {"mio": "SOV_tank_org", "trait": "t_deep"}},
        {"name": "attach_mio_policy", "arguments": {"mio": "SOV_tank_org", "policy": "mio_policy_b"}}]}]}
    compiled = baked.compile_plan(plan, "SOV", channel)
    assert not compiled.refused, compiled.refused
    effects = compiled.files[baked.effects_file("SOV")]
    assert "llm_bridge_spy_recruit_tick = yes" in effects
    assert "set_mio_flag = { flag = llmb_pref_t_deep value = 1 }" in effects
    b = 2       # mio_policy_b's row in the sorted policy table (mio_policy_a, mio_policy_b)
    assert ("if = { limit = { any_military_industrial_organization = { is_military_industrial_organization "
            "= SOV_tank_org is_mio_available = yes has_mio_policy = mio_policy_b } } "
            "every_military_industrial_organization = { limit = { is_military_industrial_organization = "
            f"SOV_tank_org }} set_mio_flag = {{ flag = llmb_pol value = {b} }} }}") in effects
    policy_rel = "common/military_industrial_organization/policies/_general_policies.txt"
    text = compiled.files[policy_rel]
    assert text.startswith(hooks.patched_header("mio", "SOV"))
    is_b = (f"has_mio_flag = {{ flag = llmb_pol value < {b + 1} }} NOT = {{ has_mio_flag = "
            f"{{ flag = llmb_pol value < {b} }} }}")
    assert (f"modifier = {{ add = 100 {is_b} }}" in text
            and f"modifier = {{ factor = 0 has_mio_flag = llmb_pol NOT = {{ AND = {{ {is_b} }} }} }}"
            in text)
    # The policy that had an ai_will_do keeps it, with the weights added inside.
    assert "ai_will_do = { base = 3  modifier = { factor = 0" in text
    # The organisation file is patched for the trait (prefer and unlock share the flag).
    assert "common/military_industrial_organization/organizations/SOV_organization.txt" in compiled.files


def test_policy_orders_check_the_playset_and_clear(tmp_path):
    index = _mio_index(tmp_path)
    with pytest.raises(hooks.OrderError, match="no MIO policy mio_policy_zz"):
        mio.attach_mio_policy({"mio": "SOV_tank_org", "policy": "mio_policy_zz"}, "SOV", index)
    with pytest.raises(hooks.OrderError, match="no MIO GER_x"):
        mio.attach_mio_policy({"mio": "GER_x", "policy": "mio_policy_a"}, "SOV", index)
    # clear drops the MIO's standing policy order (one flag per MIO, whatever policy it names).
    line, = mio.attach_mio_policy({"mio": "SOV_tank_org", "policy": "mio_policy_a", "clear": True},
                                  "SOV", index)
    assert ("every_military_industrial_organization = { limit = { is_military_industrial_organization = "
            "SOV_tank_org } clr_mio_flag = llmb_pol }") in line
    with pytest.raises(hooks.OrderError, match="needs the playset"):
        mio.attach_mio_policy({"mio": "SOV_tank_org", "policy": "mio_policy_a"}, "SOV", None)
    # Without the order in the plan no policy file is overridden.
    assert not any("policies" in k for k in mio.organisation_files(index, "SOV", {"rules": []}, []))


def test_live_mod_files_weight_every_trait_and_policy(tmp_path):
    index = _mio_index(tmp_path)
    files = mio.live_mod_files(index, "SOV")
    org = files["common/military_industrial_organization/organizations/SOV_organization.txt"]
    assert mio.trait_table(mio.library(index)) == ("t_deep", "t_left", "t_right", "t_root")
    # t_root and t_left lead to t_deep (row 1): boosted on its live flag; t_right does not.
    deep = (f"modifier = {{ factor = 1000 {mio.flag_is('llmb_live', 1)} NOT = {{ "
            "is_mio_trait_completed = t_deep } }")
    assert org.count(deep) == 3
    assert mio.flag_is("llmb_live", 3) in org                       # t_right's row
    assert "common/military_industrial_organization/policies/_general_policies.txt" in files


def test_a_second_live_mio_order_replaces_the_first(tmp_path):
    """One flag per MIO, its value the policy's (or trait's) row: a second order sets the same
    flag to another row, so the first stops weighing. The row is the op's loop count."""
    index = _mio_index(tmp_path)
    mio.bind_index(index)
    try:
        ops = mb_ops.collect_domain_ops(["mio"])
        tables = mb_ops.with_op_tables(mb_ops.Tables(), ops)
        first = mb_ops.encode("mio.attach_mio_policy", {"mio": "SOV_tank_org", "policy": "mio_policy_a"},
                              ops, tables)
        second = mb_ops.encode("mio.attach_mio_policy", {"mio": "SOV_tank_org", "policy": "mio_policy_b"},
                               ops, tables)
    finally:
        mio.bind_index(None)
    assert first[0] == second[0] and first[1][0] == second[1][0]     # same op, same MIO leaf
    assert (first[1][1], second[1][1]) == (1, 2)                     # the loop count: the rows
    text = mio.policy_patch("mio_policy_a = {\n\tallowed = { always = yes }\n}\nmio_policy_b = {\n}\n",
                            ("mio_policy_a", "mio_policy_b"))
    assert "value < 2 } NOT = { has_mio_flag = { flag = llmb_pol value < 1 }" in text
    assert "value < 3 } NOT = { has_mio_flag = { flag = llmb_pol value < 2 }" in text
    assert "llmb_pol_" not in text                                   # no per-policy flag to pile up


def test_plan_and_live_organisation_files_agree(tmp_path):
    """Both channels write the same organisation file paths: the plan's copy keeps the live
    weights, and the live copy built with the plan keeps the plan's, so neither install order
    drops the other's modifiers."""
    index = _mio_index(tmp_path)
    plan = {"rules": [{"do": [{"name": "prefer_mio_trait",
                               "arguments": {"mio": "SOV_tank_org", "trait": "t_deep"}}]}]}
    rel = "common/military_industrial_organization/organizations/SOV_organization.txt"
    planned = mio.organisation_files(index, "SOV", plan, [])[rel]
    assert "has_mio_flag = llmb_pref_t_deep" in planned            # the plan's weights
    assert mio.flag_is("llmb_live", 1) in planned                  # and the live ones (t_deep: row 1)
    assert mio.live_mod_files(index, "SOV", plan)[rel] == planned
    live_only = mio.live_mod_files(index, "SOV")[rel]
    assert "llmb_pref_" not in live_only and mio.flag_is("llmb_live", 1) in live_only


def test_scope_errors_find_mio_flag_checks_in_the_wrong_scope():
    log = "\n".join([
        "[01:02:03][1939.01.01.12]: common/military_industrial_organization/policies/"
        "_general_policies.txt:12: has_mio_flag: Invalid Scope, supported: Military Industrial "
        "Organisation, provided: Country",
        "[01:02:03][1939.01.01.12]: common/scripted_effects/TUR_scripted_effects.txt:595: has_idea: "
        "Invalid Scope, supported: Country, provided: State",
        "[01:02:04][1939.01.01.12]: common/military_industrial_organization/organizations/"
        "GER_organization.txt:40: is_mio_trait_completed: Invalid Scope, supported: Military "
        "Industrial Organisation, provided: Country"])
    found = mio.scope_errors(log)
    assert len(found) == 2 and "_general_policies.txt:12: has_mio_flag" in found[0]
    assert mio.scope_errors("") == []


def test_every_live_op_compiles_to_the_plan_orders_lines():
    ops = {m.__name__.rsplit(".", 1)[1]: {o.name: o for o in m.LIVE_OPS}
           for m in (espionage, mio, projects_raids, faction_detail)}
    assert set(ops["espionage"]) == {"recruit_operative", "agency_branch", "spy_mission", "spy_operation",
                                     "decrypt_cipher", "agency_upgrade", "spy_tables"}
    assert set(ops["mio"]) == {"unlock_mio_trait", "attach_mio_policy"}
    assert ops["mio"]["unlock_mio_trait"].routes == ("unlock_mio_trait", "prefer_mio_trait")
    assert ops["espionage"]["recruit_operative"].effect_body("GER", {"count": 2}) == \
        " ".join(espionage.recruit_operative({"count": 2}, "GER", None))
    # the live raid leaf is one call; the pick file and the ladder read the target and weight cells
    assert ops["projects_raids"]["raid_priority"].effect_body("GER", {"target": "SOV"}) == \
        "llm_bridge_raid_pick = yes"
    assert "spent_faction_initiative_priority" in ops["faction_detail"]["faction_initiative_priority"] \
        .effect_body("GER", {"spend_on": "program", "value": 10})
    body = ops["espionage"]["agency_branch"].effect_body("GER", {"branch": "branch_crypto",
                                                                 "level": "more"})
    assert body.endswith("set_country_flag = llmb_esp_live_branch_crypto_more")
    # Every flag a live op sets has its ai_strategy block in the committed strategy file.
    strategy = spy_page.mod_texts()["common/ai_strategy/llm_bridge_spy_strategy.txt"]
    for branch in espionage.BRANCHES:
        for level in espionage.LEVELS:
            assert f"enable = {{ has_country_flag = llmb_esp_live_{branch}_{level} }}" in strategy
    with pytest.raises(hooks.OrderError):
        ops["espionage"]["agency_branch"].effect_body("GER", {"branch": "nope"})


# --- the mod files ---------------------------------------------------------------------------


def _committed(rel: str) -> str:
    return (REPO / "mod" / "llm_bridge" / rel).read_text(encoding="utf-8").replace("\r\n", "\n")


def test_the_committed_spy_files_are_the_generators_output():
    for rel, text in spy_page.mod_texts().items():
        assert _committed(rel) == text, rel


@pytest.mark.skipif(not (GAME / "common" / "bop").is_dir(), reason="needs the HOI4 install")
def test_the_committed_dlc_files_are_the_generators_output_for_the_install():
    for rel, text in dlc_page.mod_texts(GAME).items():
        assert _committed(rel) == text, rel


#: Script words that are structure, scopes, or the mod's own scripted effects and triggers.
_STRUCTURE = {"if", "else_if", "else", "limit", "NOT", "OR", "AND", "effect", "on_actions", "ROOT",
              "FROM", "THIS", "OWNER", "yes", "no", "always", "allowed", "enable",
              "abort_when_not_enabled", "ai_strategy", "type", "id", "value", "var", "min", "max",
              "range", "flag", "llm_bridge_is_harness", "llm_bridge_spy_recruit_tick",
              "bypass_recruitment"}


def _keywords(text: str) -> set[str]:
    text = re.sub(r"#[^\n]*", "", re.sub(r'"[^"]*"', '""', text))
    words = set(re.findall(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*(?:=|>|<)", text))
    # block names a file defines itself (scripted effects, ai_strategy plans)
    own = set(re.findall(r"(?m)^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*\{", text))
    return {w for w in words - own - _STRUCTURE if not w.startswith("llmb_")}


@pytest.mark.skipif(not (GAME / "documentation").is_dir(), reason="needs the HOI4 install")
def test_every_keyword_of_the_track_9b_mod_files_is_documented():
    docs = "\n".join(p.read_text(encoding="utf-8", errors="replace")
                     for p in (GAME / "documentation").glob("*.md"))
    docs += (GAME / "common" / "on_actions" / "_documentation.md").read_text(encoding="utf-8")
    docs += (GAME / "common" / "ai_strategy" / "_documentation.md").read_text(encoding="utf-8")
    files = {**spy_page.mod_texts(), **dlc_page.mod_texts(GAME)}
    missing = {}
    for rel, text in files.items():
        for word in sorted(_keywords(text)):
            if not re.search(rf"(?:^#+ |`|\b){re.escape(word)}\b", docs, re.M):
                missing.setdefault(rel, []).append(word)
    assert not missing, missing
    # and the dynamic values read with set_temp_variable are documented dynamic variables
    dyn = (GAME / "documentation" / "dynamic_variables_documentation.md").read_text(encoding="utf-8")
    for var in ("num_of_operatives", "num_free_operative_slots"):
        assert f"### {var}" in dyn


BOP = """TST_balance = {
	initial_value = 0
	left_side = TST_left
	right_side = TST_right
	decision_category = TST_bop_category
	range = { id = TST_mid min = -0.1 max = 0.1 modifier = { stability_factor = 0.05 } }
	side = {
		id = TST_left
		range = { id = TST_left_strong min = -1 max = -0.5 }
		range = { id = TST_left_weak min = -0.5 max = -0.1 modifier = { political_power_factor = 0.1 } }
	}
	side = {
		id = TST_right
		range = { id = TST_right_any min = 0.1 max = 1 }
	}
}
"""


def test_the_hourly_bop_effect_reports_one_range_per_balance(tmp_path):
    (tmp_path / "common" / "bop").mkdir(parents=True)
    (tmp_path / "common" / "bop" / "TST.txt").write_text(BOP, encoding="utf-8")
    text = dlc_page.mod_texts(tmp_path)["common/scripted_effects/llm_bridge_dlc.txt"]
    chain = text[text.index("has_power_balance = { id = TST_balance }"):]
    # narrowest first, then else_if: a value on a shared bound matches one range only
    order = re.findall(r"(if|else_if) = \{\n\t+limit = \{ is_power_balance_in_range = \{ id = "
                       r"TST_balance range = (\w+)", chain)
    assert order[0] == ("if", "TST_mid") and all(k == "else_if" for k, _ in order[1:])
    assert {r for _, r in order} == {"TST_mid", "TST_left_strong", "TST_left_weak", "TST_right_any"}
    assert 'k=bop|id=TST_balance|range=TST_left_weak"' in chain
    assert text.count("{") == text.count("}")


# --- DLC readers on synthetic saves ----------------------------------------------------------

DLC_SAVE = """HOI4txt
date="1941.5.1.1"
power_balance={
	power_balances={
		{
			template="TST_balance"
			value=-0.3
			left_side="TST_left"
			right_side="TST_right"
			trending_side="TST_left"
			countries={
				"TST"
			}
		}
		{
			template="OTH_balance"
			value=0.9
			countries={
				"OTH"
			}
		}
	}
}
equipment_market={
	contracts={
		purchase_contract={
			contract_definition={
				contract_draft={
					seller="OTH"
					buyer="TST"
					equipments={
						equipment={
							id={ id=3 type=70 }
							amount=500
						}
					}
				}
			}
			days=12
			contract_meta={
				completed=0
				convoys=2
			}
		}
		purchase_contract={
			contract_definition={
				contract_draft={
					seller="OTH"
					buyer="THR"
					equipments={
						equipment={
							id={ id=3 type=70 }
							amount=99
						}
					}
				}
			}
		}
	}
}
countries={
	TST={
		equipment_market={
			market_stockpile={
				equipments={
					equipment={
						id={ id=3 type=70 }
						amount=20
					}
				}
			}
		}
		diplomacy={
			active_relations={
				OTH={
					lend_lease={
						first="TST"
						second="OTH"
						start_date="1941.2.1.1"
					}
					lend_lease_to_allies_history={
						ic_given=120
						ic_received=0
					}
				}
				THR={
					lend_lease={
						first="THR"
						second="TST"
						start_date="1940.2.1.1"
					}
				}
			}
			hosting_our_government_in_exile="THR"
			legitimacy=64.5
		}
		incoming_diplomatic_action={
			0={
				id={ id=1 type=4713 }
				lend_lease={
					actor="OTH"
					recipient="TST"
					date="1941.4.14.2"
					equipment={
						equipment={
							id={ id=3 type=70 }
							amount=24
						}
					}
				}
			}
		}
		decision_status={
			decisions_taken={
				a b
			}
			decision_to_re_enable={
				decision="some_decision"
				days=12
			}
			active_timed_decision={
				decision="TST_war_mission"
				days=20
				state=active
			}
			active_timed_decision={
				decision="TST_timed"
				days=100
				state=active
			}
		}
		occupation_status={
			occupation={
				OTH={
					states={
						1 2 3
					}
					resistance=55.5
					compliance=12
					state_garrison_data={
						1={
							strength_ratio=0.5
							garrison_required=0.7
						}
						2={
							strength_ratio=1
							garrison_required=0.3
						}
					}
				}
			}
		}
		collaboration={
			OTH=0.42
		}
	}
	OTH={
		equipment_market={
			market_stockpile={
				equipments={
					equipment={
						id={ id=3 type=70 }
						amount=700
					}
				}
			}
		}
		diplomacy={
			hosting_our_government_in_exile="TST"
			legitimacy=88.1
		}
	}
	THR={
		capital=1
	}
}
equipments={
	infantry_equipment_1={
		id={ id=3 type=70 }
		max_version=0
	}
}
"""


@pytest.fixture
def bop_dir(tmp_path):
    (tmp_path / "common" / "bop").mkdir(parents=True)
    (tmp_path / "common" / "bop" / "TST.txt").write_text(BOP, encoding="utf-8")
    return tmp_path


def test_balance_of_power_own_only_with_active_range(bop_dir):
    page = dlc_page.bop_page(_ctx(DLC_SAVE, "TST", game_dir=bop_dir))
    assert "Value -0.300" in page and "Active range: TST_left_weak (-0.5 to -0.1)" in page
    assert "political_power_factor 0.1" in page and "TST_bop_category" in page
    assert "OTH_balance" not in page
    assert "no balance of power" in dlc_page.bop_page(_ctx(DLC_SAVE, "THR", game_dir=bop_dir))


def test_market_lists_own_contracts_and_every_sellers_offers_only():
    m = dlc_page.read_market(DLC_SAVE, "TST")
    assert m["offers"] == ["infantry_equipment_1 x20"]
    [c] = m["contracts"]                       # OTH -> THR is not TST's business
    assert c["seller"] == "OTH" and c["equipment"] == ["infantry_equipment_1 x500"]
    assert m["others"] == {"OTH": ["infantry_equipment_1 x700"]}


def test_exile_lend_lease_occupation_and_missions():
    ex = dlc_page.read_exile(DLC_SAVE, "TST")
    assert ex["exiled_in"] == "THR" and ex["legitimacy"] == 64.5
    assert {"exile": "OTH", "host": "TST", "legitimacy": 88.1} in ex["exiles"]
    ll = dlc_page.read_lend_lease(DLC_SAVE, "TST")
    assert ll["sent"] == [{"to": "OTH", "since": "1941.2.1", "ic_given": 120.0}]
    assert ll["received"][0]["from"] == "THR"
    assert ll["incoming"][0]["from"] == "OTH" and ll["incoming"][0]["equipment"] == \
        ["infantry_equipment_1 x24"]
    occ = dlc_page.read_occupation(DLC_SAVE, "TST")
    assert occ["areas"][0]["from"] == "OTH" and occ["areas"][0]["resistance"] == 55.5
    assert occ["areas"][0]["garrison_fill"] == 0.75 and occ["collaboration"] == {"OTH": 42.0}
    dec = dlc_page.read_decisions(DLC_SAVE, "TST")
    assert dec["missions"] == [{"id": "TST_war_mission", "days_left": 20, "due": "1941-05-21"}]
    assert dec["timed"][0]["id"] == "TST_timed" and dec["cooldowns"] == [{"id": "some_decision",
                                                                          "days": 12}]


def test_dlc_alerts_from_a_save_diff_and_standing_deadlines(bop_dir):
    after = _ctx(DLC_SAVE, "TST", game_dir=bop_dir)
    before = _ctx(DLC_SAVE.replace("value=-0.3", "value=0.05").replace("resistance=55.5",
                                                                      "resistance=20"),
                  "TST", game_dir=bop_dir)
    kinds = {a.kind: a for a in dlc_page.detect_save(before, after)}
    assert kinds["bop_range"].text.endswith("entered TST_left_weak (was TST_mid)")
    assert kinds["resistance"].severity == 2
    assert kinds["mission_due"].severity == 2       # 20 days left
    # Two weeks after the save, the same mission has 6 days: severity 3.
    after.game_date = "1941-05-15"
    due = [a for a in dlc_page.detect_save(None, after) if a.kind == "mission_due"]
    assert due[0].severity == 3 and "6 days" in due[0].text


def test_the_dlc_lines_become_alerts():
    lines = ["LLMB|v5|dlc|date=1941.5.2|tag=TST|k=bop|id=TST_balance|range=TST_left_weak",
             "LLMB|v5|dlc|date=1941.5.2|tag=TST|k=exiled|other=THR",
             "LLMB|v5|dlc|date=1941.5.2|tag=OTH|k=exiled|other=THR"]
    alerts = dlc_page.detect_lines(lines, "TST")
    assert [a.kind for a in alerts] == ["dlc_bop", "dlc_exiled"]
    assert alerts[1].severity == 3 and "THR" in alerts[1].text
    assert dlc_page.news(lines[0], "TST") == "balance of power TST_balance entered TST_left_weak"


def test_every_dlc_on_action_line_is_stamped_with_the_harness_tag():
    """A line fires only when the harness is in it, and its tag= is the harness's scope, so
    detect_lines(lines, harness) keeps it (autonomy as overlord, faction_lead as an ally, coup in
    a neighbour were stamped with the other country's tag)."""
    text = dlc_page._on_actions_text()
    lines = text.splitlines()
    checked = 0
    for n, line in enumerate(lines):
        if "limit = {" not in line or "llm_bridge_is_harness" not in line:
            continue
        found = re.fullmatch(r"\s*limit = \{ (?:(ROOT|FROM) = \{ )?llm_bridge_is_harness = yes(?: \})? \}",
                             line)
        assert found, line                      # no OR, no OWNER, no any_<x> = { harness }
        scope = found.group(1) or ("THIS" if "every_" in lines[n - 1] else "ROOT")
        log = lines[n + 1]
        assert f"|tag=[{scope}.GetTag]|" in log, (line, log)
        checked += 1
    assert checked == text.count("log = ")
    assert "OWNER" not in text and "on_mio_size_increased" not in text
    assert "every_allied_country = {" in text and "every_neighbor_country = {" in text
    # The lines the three cases now write for GER reach GER.
    ger = ["LLMB|v5|dlc|date=1941.5.2|tag=GER|k=faction_lead|new=ITA|other=GER",
           "LLMB|v5|dlc|date=1941.5.2|tag=GER|k=autonomy|other=SLO",
           "LLMB|v5|dlc|date=1941.5.2|tag=GER|k=coup|who=YUG",
           "LLMB|v5|dlc|date=1941.5.2|tag=GER|k=volunteers_out|other=ITA"]
    assert [a.kind for a in dlc_page.detect_lines(ger, "GER")] == \
        ["dlc_faction_lead", "dlc_coup", "dlc_volunteers_out"]   # autonomy: autonomy_watch (#1052)


def test_volunteer_recall_is_hooked_as_the_documentation_lists_it():
    text = dlc_page._on_actions_text()
    assert text.count("on_recall_volunteers = {") == 2
    assert "|tag=[ROOT.GetTag]|k=volunteers_recalled|other=[FROM.GetTag]" in text
    assert "|tag=[FROM.GetTag]|k=volunteers_out|other=[ROOT.GetTag]" in text


def test_the_pages_render_without_an_index_or_a_save():
    for path, fn in dlc_page.PAGES.items():
        out = fn(_ctx(""))
        assert out.startswith("# "), path
    out = dlc_page.PAGES["dlc/market.md"](_ctx(DLC_SAVE, "TST"))
    assert "bought from OTH" in out and "- OTH: infantry_equipment_1 x700" in out



def test_enemies_come_from_war_relations_and_volunteers_from_the_count():
    from hoi4_harness.world_public import Country, PublicWorld
    world = PublicWorld()
    world.relations[("war_relation", "GER", "POL")] = "1939.9.1"
    world.relations[("war_relation", "ENG", "GER")] = "1939.9.3"
    world.relations[("guarantee", "ENG", "POL")] = "1939.3.31"
    world.relations[("war_relation", "JAP", "CHI")] = "1937.7.7"
    assert spy_page._enemies(SimpleNamespace(tag="GER", public=world)) == ["ENG", "POL"]
    assert spy_page._enemies(SimpleNamespace(tag="GER", public=None)) == []
    world.countries["GER"] = Country(tag="GER", volunteers_sent=3, volunteer_theatres={"spain"})
    world.countries["ITA"] = Country(tag="ITA", volunteers_sent=0)
    ctx = _ctx(DLC_SAVE, "TST")
    ctx.public = world
    world.countries["TST"] = world.countries.pop("GER")
    world.countries["TST"].tag = "TST"
    out = dlc_page.PAGES["dlc/volunteers_lend_lease.md"](ctx)
    assert "- you send 3 volunteer division(s) (spain)" in out and "ITA" not in out


# --- helpers ----------------------------------------------------------------------------------

ORG = """SOV_tank_org = {
	allowed = { original_tag = SOV }
	equipment_type = { mio_cat_eq_all_light_tank }
	trait = { token = t_root name = t_root }
	trait = { token = t_left any_parent = { t_root } mutually_exclusive = { t_right } }
	trait = { token = t_right any_parent = { t_root } mutually_exclusive = { t_left } }
	trait = { token = t_deep any_parent = { t_left } }
}
"""

POLICIES = """mio_policy_a = {
	allowed = { always = yes }
	organization_modifier = { military_industrial_organization_funds_gain = 0.1 }
}
mio_policy_b = {
	allowed = { always = yes }
	ai_will_do = { base = 3 }
}
"""


def _mio_index(tmp_path):
    root = tmp_path / "game"
    for rel, text in (("common/military_industrial_organization/organizations/SOV_organization.txt", ORG),
                      ("common/military_industrial_organization/policies/_general_policies.txt",
                       POLICIES)):
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return SimpleNamespace(playset=Playset.from_paths(root), tags={"SOV", "GER"}, states={})


def test_the_espionage_catalogue_still_reads_with_the_new_orders(tmp_path):
    index = spy_index(tmp_path)
    assert "operation_coup_government" in espionage.catalog(index).operations


PROJECTS = """sp_test_tank = {
	specialization = specialization_land
	ai_will_do = {
		base = 1
	}
}
sp_test_rocket = {
	specialization = specialization_rocket
}
"""


def test_prefer_special_project_weights_the_ai_with_a_plan_independent_patch(tmp_path):
    root = tmp_path / "game"
    path = root / "common/special_projects/projects/test_projects.txt"
    path.parent.mkdir(parents=True)
    path.write_text(PROJECTS, encoding="utf-8")
    index = SimpleNamespace(playset=Playset.from_paths(root), tags={"GER"}, states={})
    # guarded since rehearsal 8 (#419): a completed or running project is not steered
    assert projects_raids.prefer_special_project({"project": "sp_test_tank"}, "GER", index) == \
        [f"if = {{ limit = {{ {projects_raids.startable('sp_test_tank')} }} "
         "set_country_flag = llmb_sp_sp_test_tank }"]
    assert projects_raids.prefer_special_project({"project": "sp_test_tank", "clear": True}, "GER",
                                                 index) == ["clr_country_flag = llmb_sp_sp_test_tank"]
    with pytest.raises(hooks.OrderError, match="no special project sp_nope"):
        projects_raids.prefer_special_project({"project": "sp_nope"}, "GER", index)
    plan = {"rules": [{"do": [{"name": "prefer_special_project", "arguments": {"project": "sp_test_tank"}}]}]}
    files = projects_raids.special_project_files(index, "GER", plan, [])
    text = files["common/special_projects/projects/test_projects.txt"]
    assert "base = 1\n\t modifier = { add = 1000 ROOT = { has_country_flag = llmb_sp_sp_test_tank } }" in text
    assert "ai_will_do = { base = 1 modifier = { add = 1000 ROOT = { has_country_flag = " \
           "llmb_sp_sp_test_rocket } } }" in text
    assert projects_raids.special_project_files(index, "GER", {"rules": []}, []) == {}
    live = projects_raids.live_mod_files(index, "GER")
    assert {k: v for k, v in live.items() if k != projects_raids.PICK_FILE} == files
    # live: the project rides in the cell; the shared pick file sets the plan's flag (#419)
    op = {o.name: o for o in projects_raids.LIVE_OPS}["prefer_special_project"]
    assert op.effect_body("GER", {"project": "sp_test_tank"}) == "llm_bridge_sp_pick_prefer = yes"
    picked = "set_country_flag = llmb_sp_sp_test_tank set_variable = { llmb_mb_ok = 1 } }"   # #419
    assert picked in live[projects_raids.PICK_FILE]


def test_the_dlc_save_readers_scan_a_save_once_not_once_per_log_pass(monkeypatch):
    """Every log pass renders the pages again and alerts.run takes a snapshot: the market and
    exile scans of the 88 MB save were ~0.2 s of a 0.5 s log-pass budget. Same save text: one
    scan; a new save: a new scan."""
    from hoi4_harness import dlc_page

    calls = []
    real = dlc_page.read_exile.__wrapped__

    def counting(text, tag):
        calls.append(tag)
        return real(text, tag)

    monkeypatch.setattr(dlc_page, "_PER_SAVE", {"key": None, "v": {}})
    wrapped = dlc_page._per_save(counting)
    text = '\ncountries={\n\tFRA={\n\t\tdiplomacy={\n\t\t\thosting_our_government_in_exile="ENG"\n'
    first = wrapped(text, "FRA")
    assert wrapped(text, "fra") is first and calls == ["FRA"]
    assert wrapped(text + "\n", "FRA") == first and calls == ["FRA", "FRA"]


def test_a_sellers_offers_of_one_equipment_are_one_entry():
    from hoi4_harness import dlc_page

    assert dlc_page._merged(["infantry_equipment_0 x2203", "convoy_1 x20", "infantry_equipment_0 x672",
                             "odd entry"]) == [
        "infantry_equipment_0 x2875 (2 offers)", "convoy_1 x20", "odd entry"]
