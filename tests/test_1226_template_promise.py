"""#1226: the prompt does not promise template changes that no order can make in a running game."""
from pathlib import Path

from hoi4_harness import control_profile, live_routes, template_designer, templates

ORDERS = ("edit_template", "design_division_template")


def test_1226_no_template_order_is_live():
    """The premise: both template orders are hidden while the game runs. When one gets a live
    route this fails, and the words below are what to change with it."""
    assert all(o in live_routes.HIDDEN for o in ORDERS)


def test_1226_the_control_table_says_templates_change_only_before_launch():
    said = control_profile.DOMAINS["templates"].does[control_profile.DECIDE]
    assert "before launch" in said and "no order changes a template in a running game" in said
    assert "yourself" not in said


def test_1226_the_templates_page_says_the_same():
    text = Path(template_designer.__file__).read_text(encoding="utf-8")
    assert "Templates change only through the plan written before" in text


def test_1226_the_experience_line_names_only_real_orders():
    lines = templates.brief_lines([], {"army": 500.0})
    assert "unspent" in lines[-1] and "steer_spending" in lines[-1]
    assert "design_template" not in lines[-1]
