"""#415, rehearsal 8: attach_mio_policy acked ok=1 with its click, and no policy was attached in
the three saves that followed. The order did run: GER_focke_wulf_organization carries
``llmb_pol={ value=11 date="1942.4.5.21" }`` (row 11, mio_policy_general_ruthless_contracts) in all
three saves. Nothing attached it because nothing can: 1.20 has no effect that attaches a policy
(only add/set_mio_policy_cost and _cooldown), so the order weights the AI's own choice, and the AI
attaches a policy only when it spends political power on one. GER's political power was -24.5,
6.8 and 21.7 at the 1942-05, -06 and -09 saves, under the 25 the policy costs.

The ack is right (the order is stored). What the model was missing is the state of the order: the
mio view now says whether the ordered policy is attached and, if not, what it waits for."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness import hooks, industry_save, mio
from hoi4_harness.identifiers import Playset

ORG = """GER_works_org = {
	allowed = { tag = GER }
	trait = { token = g_one name = g_one }
}
"""
POLICIES = """mio_policy_a = {
	allowed = { always = yes }
}
mio_policy_b = {
	allowed = { always = yes }
}
"""


def _index(tmp_path):
    root = tmp_path / "game"
    folder = root / "common/military_industrial_organization"
    (folder / "organizations").mkdir(parents=True, exist_ok=True)
    (folder / "policies").mkdir(parents=True, exist_ok=True)
    (folder / "organizations" / "GER_organization.txt").write_text(ORG, encoding="utf-8")
    (folder / "policies" / "_general_policies.txt").write_text(POLICIES, encoding="utf-8")
    return SimpleNamespace(playset=Playset.from_paths(root), tags={"GER"}, states={})


def _save(pp: float, attached: str = "", cooldown: str = "") -> str:
    extra = (f"\t\t\t\t\tpolicy={attached}\n" if attached else "") + \
        (f'\t\t\t\t\tcooldown="{cooldown}"\n' if cooldown else "")
    return f"""HOI4txt
date="1942.9.1.2"
player="HAI"
countries={{
	GER={{
		production={{
			industrial_organisations={{
				GER_works_org={{
					id={{ id=16 type=79 }}
					funds=10
					size=6
					points=0
					allowed_policies={{
						mio_policy_a
						mio_policy_b
					}}
{extra}					flags={{
						llmb_pol={{
							value=2
							date="1942.4.5.21"
						}}
					}}
				}}
			}}
			policies={{
				mio_policy_a={{
					cost=25
					cooldown=180
				}}
				mio_policy_b={{
					cost=25
					cooldown=180
				}}
			}}
		}}
		politics={{
			political_power={pp}
		}}
	}}
}}
"""


def _view(tmp_path, text):
    save = tmp_path / "save.hoi4"
    save.write_text(text, encoding="utf-8")
    industry_save._CACHE.clear()
    return mio.mio_view(hooks.ViewContext(_index(tmp_path), "GER", "HAI", save, None), "GER_works_org")


def test_415_a_standing_order_short_of_political_power_says_what_it_waits_for(tmp_path):
    out = _view(tmp_path, _save(21.70316))
    assert out["policy_order"] == "mio_policy_b"
    status = out["policy_order_status"]
    assert status.startswith("standing, not attached yet")
    assert "25 political power (you have 21.7)" in status
    assert "No effect attaches a policy outright" in status


def test_415_the_cooldown_and_the_policy_held_now_are_named(tmp_path):
    out = _view(tmp_path, _save(80, attached="mio_policy_a", cooldown="1942.11.9.6"))
    status = out["policy_order_status"]
    assert "mio_policy_a is attached now" in status
    assert "cooldown, until 1942.11.9.6" in status
    # a cooldown already run out is not something it waits for
    out = _view(tmp_path, _save(80, attached="mio_policy_a", cooldown="1940.11.9.6"))
    assert "cooldown" not in out["policy_order_status"]


def test_415_an_attached_order_reads_attached(tmp_path):
    out = _view(tmp_path, _save(3, attached="mio_policy_b", cooldown="1943.1.1.1"))
    assert out["policy_order_status"] == "attached"


def test_415_the_order_text_no_longer_promises_an_attach_as_soon_as_allowed():
    hooks.load()
    text = hooks.ORDERS["attach_mio_policy"].description
    assert "as soon as the game allows" not in text
    assert "No game effect attaches a policy" in text and "policy_order_status" in text


def test_415_the_price_is_not_named_as_a_wait_once_it_is_on_hand(tmp_path):
    status = _view(tmp_path, _save(40))["policy_order_status"]
    assert "political power (you have" not in status
    assert "the AI's next political power spending on a policy" in status
