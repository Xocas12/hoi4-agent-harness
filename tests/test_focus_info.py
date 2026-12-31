from types import SimpleNamespace

from hoi4_harness import focus_info
from hoi4_harness.identifiers import _focus
from hoi4_harness.world_public import WorldWatch


def _index(*blocks):
    focuses = {f.id: f for f in (_focus(b) for b in blocks)}
    return SimpleNamespace(focuses_for=lambda tag: focuses,
                           focus_name=lambda fid: fid.replace("_", " ").title())


ROOT = {"id": "a_root", "cost": "5", "completion_reward": {"add_political_power": "120"}}
LEFT = {"id": "b_left", "cost": "10", "prerequisite": {"focus": "a_root"},
        "mutually_exclusive": {"focus": "c_right"},
        "completion_reward": {"any_owned_state": {"_items": ["industrial_complex", ">", "0"]}}}
RIGHT = {"id": "c_right", "cost": "10", "prerequisite": {"focus": "a_root"},
         "mutually_exclusive": {"focus": "b_left"}}


def test_focus_reads_days_exclusives_and_reward():
    focus = _focus(LEFT)
    assert focus_info.days(focus) == 70
    assert focus.exclusive == ["c_right"]
    assert focus_info.line(focus, "Left") == "b_left (Left) <- a_root [70d] x c_right"
    assert focus_info.script(focus.reward) == "any_owned_state = { industrial_complex > 0 }"


def test_focus_view_lists_what_can_start_now_and_drops_closed_branches():
    index = _index(ROOT, LEFT, RIGHT)
    # The full listing moved to id=all; no id is one line per focus (test_focus_compact.py).
    assert [f["id"] for f in focus_info.view(index, "SOV", "all", [])["prerequisites_met"]] == ["a_root"]
    now = focus_info.view(index, "SOV", "all", ["a_root"])["prerequisites_met"]
    assert [f["id"] for f in now] == ["b_left", "c_right"]
    # #1314: the reward in the tooltip's words
    assert now[0]["reward"] == "any owned state: industrial_complex > 0"
    assert focus_info.view(index, "SOV", "all", ["a_root", "b_left"])["prerequisites_met"] == []
    short = focus_info.view(index, "SOV", None, ["a_root"])["can_start"]
    assert [line.split(" ", 1)[0] for line in short] == ["b_left", "c_right"]
    assert focus_info.view(index, "SOV", None, ["a_root", "b_left"])["can_start"] == []
    one = focus_info.view(index, "SOV", "c_right", ["a_root", "b_left"])
    assert one["status"].startswith("closed") and one["days"] == 70
    assert focus_info.view(index, "SOV", "a_root", [])["leads_to"] == ["b_left", "c_right"]
    assert "error" in focus_info.view(index, "SOV", "nope", [])


def test_watch_answers_the_focus_view_with_the_saves_completed_focuses(tmp_path):
    seen = []
    watch = WorldWatch(tmp_path, None, "GER", me="SOV",
                       focus_view=lambda ident, done, now: seen.append((ident, done, now)) or {"ok": 1})
    watch._completed, watch._current = ["a_root"], "b_left"
    assert watch.query("focus", "b_left") == {"ok": 1}
    assert seen == [("b_left", ["a_root"], "b_left")]


def test_the_focus_in_progress_and_what_it_closes_are_not_listed():
    index = _index(ROOT, LEFT, RIGHT)
    now = focus_info.view(index, "SOV", "all", ["a_root"], current="b_left")
    assert now["prerequisites_met"] == [] and now["in_progress"] == "b_left"
    assert focus_info.view(index, "SOV", None, ["a_root"], current="b_left")["can_start"] == []
    assert focus_info.view(index, "SOV", "b_left", ["a_root"], current="b_left")["status"] == "in progress"


FILE = """@tier_2 = 20
focus_tree = {
	id = t
	focus = {
		id = a_root
		cost = @tier_2
		available = { has_war = yes }
		completion_reward = {
			if = { limit = { has_government = communism } add_political_power = 50 }
			else = { add_stability = 0.1 }
			custom_effect_tooltip = tt
			if = { limit = { 217 = { is_controlled_by = ROOT } } add_manpower = 10 }
		}
	}
}
"""


def test_rewards_are_read_in_source_order_with_conditions_and_named_costs(tmp_path):
    path = tmp_path / "t.txt"
    path.write_text(FILE, encoding="utf-8")
    index = _index(ROOT)
    index.playset = SimpleNamespace(layered=lambda folder: [path])
    info = focus_info.raw(index)["a_root"]
    assert info.days == 140 and info.available == "has_war = yes"
    # the else stays after the first if (the parsed form moved it after the second)
    assert info.reward.index("else") < info.reward.index("custom_effect_tooltip") < info.reward.index("217")
    one = focus_info.view(index, "SOV", "a_root", [])
    assert one["days"] == 140 and one["condition"] == "has_war = yes"
    assert focus_info.line(index.focuses_for("SOV")["a_root"], None, info).endswith("[140d] (if)")
