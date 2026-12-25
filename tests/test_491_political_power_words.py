"""#491: "PP" in model-facing text read as production ("trucks can wait, my pp is 6")."""

import re

from hoi4_harness import tiers
from hoi4_harness.live_front import KeyNumbers
from hoi4_harness.observation.delta import pp_spend_text, render_delta
from hoi4_harness.observation.render import render_full
from hoi4_harness.perception import TRACKED
from hoi4_harness.review import _NOW
from hoi4_harness.types import GameState

BARE = re.compile(r"\bPP\b")


def _state(pp: float) -> GameState:
    return GameState(country="GER", date="1942-12-17", political_power=pp, civilian_factories=120,
                     military_factories=140, dockyards=20)


def test_491_the_full_brief_says_political_power():
    text = render_full(_state(6.0))
    assert "political power 6 | stability" in text and not BARE.search(text)


def test_491_the_delta_brief_and_the_spend_line_say_political_power():
    before, after = _state(60.0), _state(6.0)
    after.pp_spends = [("1942-12-10", 50)]
    text = render_delta(before, after) + "\n" + pp_spend_text(after)
    assert "political power 6" in text and "Political power spent in one go" in text
    assert not BARE.search(text)


def test_491_the_alert_numbers_and_the_tier_a_top_bar_say_political_power():
    assert TRACKED[0][1] == "political power"
    numbers = KeyNumbers("1942-12-17", "GER", 6.0, 85.0, 30.0, 120, 140, 0, 1100.0, 500.0, 900.0,
                         700, 0.4, 3000.0, 17.0, 300, 96, 62)
    bar = tiers.top_bar(numbers)
    assert bar.startswith("political power 6") and not BARE.search(bar)


def test_491_review_still_reads_the_now_line_old_and_new():
    assert _NOW.search("political power 6 | stability 85%").group(0).startswith("political power")
    assert _NOW.search("PP 6 | stability 85%")


def test_491_cost_lines_and_the_guidance_say_political_power():
    from pathlib import Path
    from types import SimpleNamespace

    import hoi4_harness
    from hoi4_harness.surface_page import _cost_text

    cost = SimpleNamespace(political_power=50, command_power=0, daily_political_power=0.5, raw="",
                           paid_by_effect=False)
    text = _cost_text(SimpleNamespace(cost=cost))
    assert "50 political power" in text and "0.5 political power a day" in text and not BARE.search(text)
    guidance = Path(hoi4_harness.__file__).parent / "guidance"
    for page in guidance.glob("*.md"):
        assert not BARE.search(page.read_text(encoding="utf-8")), page.name


def test_491_now_md_and_the_index_now_block_render_the_top_bar_without_pp():
    # now.md and INDEX's Now block are render_full's lines (world_file.now_section).
    text = render_full(_state(42.0))
    assert text.splitlines()[1].startswith("political power 42")


def test_491_no_string_the_harness_writes_says_a_bare_pp():
    """Every string literal in the package (docstrings aside): the model-facing text is built from
    them, so a bare "PP" anywhere is one a prompt can carry. review.py's pattern reads old briefs."""
    import ast
    from pathlib import Path

    import hoi4_harness

    found = []
    for path in Path(hoi4_harness.__file__).parent.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        docs = {id(n.body[0].value) for n in ast.walk(tree)
                if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                and n.body and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
        found += [f"{path.name}:{n.lineno}" for n in ast.walk(tree)
                  if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs
                  and BARE.search(n.value) and path.name != "review.py"]
    assert found == []
