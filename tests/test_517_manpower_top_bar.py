"""#517: the state line, the perception numbers and the chat report the top bar's manpower (the
free figure, the mod's mpf_k from has_manpower), labelled as such, with the pool beside it; without
mpf_k the pool is never called plain "manpower".

Rehearsal 8, 1943-07-23: the person read 261k off the top bar, the mod's mp_k said 1,057k, and the
model told the person "over a million"."""

from __future__ import annotations

import re
import types
from pathlib import Path

from hoi4_harness import tiers
from hoi4_harness.adapters.logtail import LogTailAdapter
from hoi4_harness.live_front import KeyNumbers
from hoi4_harness.observation.render import render_full
from hoi4_harness.perception import Perception
from hoi4_harness.responder import Responder

TELEMETRY = (Path(__file__).parent.parent / "mod" / "llm_bridge" / "common" / "scripted_effects"
             / "llm_bridge_telemetry.txt")
#: GER's state line of 1943-07-23 in rehearsal 8, cut to the manpower fields, with the free figure
#: the person read.
R8 = ("LLMB|v5|state|date= 24:00, 23 July, 1943|tag=GER|pp=3.54|stab=85.058|ws=28.147|civ=166|mil=160|"
      "doc=26|owned=466|mp=1057396|ai=1|mp_k=1057.396|mpdep_k=103.94|dep_k=2321.851")
FREE = "|mpf_k=261.4|mpf_over=0"


def _state(tmp_path, line):
    log = tmp_path / "game.log"
    log.write_text(f"[x][1943.7.23.24]: {line}\n", encoding="utf-8")
    reader = LogTailAdapter(log, country="GER")
    reader.poll()
    return reader.read_state()


def test_517_the_mod_logs_the_free_figure_from_has_manpower_guarded_against_overflow():
    text = TELEMETRY.read_text(encoding="utf-8")
    body = text.split("llm_bridge_emit_state = {")[1]
    assert re.search(r"limit = \{ has_manpower > 2000000 \}\s*set_variable = \{ llmb_mpf_k = 2000 \}"
                     r"\s*set_variable = \{ llmb_mpf_over = 1 \}", body)
    assert re.search(r"else = \{\s*set_variable = \{ llmb_mpf_k = has_manpower \}\s*divide_variable = "
                     r"\{ llmb_mpf_k = 1000 \}\s*set_variable = \{ llmb_mpf_over = 0 \}", body)
    line = re.search(r'log = "LLMB\|v5\|state\|[^"]*"', body).group(0)
    assert line.endswith('|mpf_k=[?llmb_mpf_k]|mpf_over=[?llmb_mpf_over]'
                         '|mpa_k=[?llmb_mpa_k]|mpm_k=[?llmb_mpm_k]"')


def test_517_the_state_line_reports_the_top_bar_figure_with_the_pool_beside_it(tmp_path):
    state = _state(tmp_path, R8 + FREE)
    assert state.manpower == 261400 and state.manpower_source == "free"
    assert state.manpower_pool == 1057396
    top = render_full(state).splitlines()[1]
    assert "manpower 261k (free, as on the top bar; pool 1,057k; 103,940 in training/deployment; " \
        "2,321,851 in the army)" in top
    assert "1,057,396" not in top


def test_517_past_two_million_it_says_over(tmp_path):
    state = _state(tmp_path, R8.replace("tag=GER", "tag=GER") + "|mpf_k=2000|mpf_over=1")
    assert state.manpower_source == "free_over"
    assert "manpower over 2,000k (free, as on the top bar" in render_full(state)


def test_517_without_mpf_k_the_pool_is_never_plain_manpower(tmp_path):
    state = _state(tmp_path, R8)
    assert state.manpower_source == "pool" and state.manpower == 1057396
    top = render_full(state).splitlines()[1]
    assert "manpower pool 1,057k (the top bar shows what garrisons and training leave of it" in top
    assert not re.search(r"manpower [0-9]", top)


def test_517_perception_follows_the_free_figure_by_the_game_s_name():
    p = Perception(None, "GER")
    p.feed([f"[x][1943.07.22.24]: {R8.replace('1057.396', '1060.259')}|mpf_k=270.1|mpf_over=0"])
    p.mark("chat")
    p.feed([f"[x][1943.07.23.24]: {R8}{FREE}"])
    text = p.situation_text("chat")
    assert "manpower (free, as on the top bar) 270k -> 261k" in text
    assert "manpower pool 1,060k -> 1,057k" in text


def test_517_the_live_top_bar_names_both():
    n = KeyNumbers("1943-07-23", "GER", 3.5, 85.0, 28.1, 166, 160, 0, 1057.4, None, None, None, None,
                   None, None, None, None, None, manpower_free_k=261.4)
    assert "manpower 261k (free, as on the top bar; pool 1,057k)" in tiers.top_bar(n)
    old = KeyNumbers("1943-07-23", "GER", 3.5, 85.0, 28.1, 166, 160, 0, 1057.4, None, None, None, None,
                     None, None, None, None, None)
    assert "manpower pool 1,057k (the top bar shows" in tiers.top_bar(old)


def test_517_the_chat_fallback_states_the_top_bar_figure(tmp_path):
    state = _state(tmp_path, R8 + FREE)
    me = types.SimpleNamespace(tag="GER")
    text = Responder._own_facts(me, state)
    assert "manpower 261k (free, as on the top bar; pool 1,057k)" in text
    assert "1,057,396 manpower" not in text


def test_517_the_delta_brief_names_the_figure_too(tmp_path):
    from hoi4_harness.observation.delta import render_delta

    before = _state(tmp_path, R8 + FREE)
    after = _state(tmp_path, R8.replace("23 July", "24 July") + "|mpf_k=250.0|mpf_over=0")
    text = render_delta(before, after)
    assert "manpower (free, as on the top bar) 250,000" in text
    assert "manpower (free, as on the top bar): now 250,000 (was 261,400)" in text
    old = render_delta(_state(tmp_path, R8), _state(tmp_path, R8))
    assert "manpower pool 1,057,396" in old and not re.search(r"\| manpower [0-9]", old)


def test_517_a_free_figure_equal_to_the_pool_while_divisions_train_is_taken_for_the_pool(tmp_path):
    """If has_manpower turns out to read the pool, the harness must not call it the top bar."""
    state = _state(tmp_path, R8 + "|mpf_k=1057.396|mpf_over=0")
    assert state.manpower_source == "pool" and state.manpower == 1057396


def test_517_the_garrison_line_does_not_set_the_need_against_the_free_figure(tmp_path):
    from hoi4_harness.observation import mechanics

    log = tmp_path / "game.log"
    log.write_text(f"[x][1943.7.23.24]: {R8}{FREE}\n"
                   "[x][1943.7.24.1]: LLMB|v5|garrison|tag=GER|need=566075|foreign=0|occupied=62\n",
                   encoding="utf-8")
    reader = LogTailAdapter(log, country="GER")
    reader.poll()
    world = " ".join(mechanics.lines(reader.read_state()))
    assert "garrison need 566,075 manpower in 62 occupied states, already drawn from the pool " \
        "(261,400 free manpower left)" in world
    assert "SHORT" not in world
