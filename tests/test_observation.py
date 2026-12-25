from hoi4_harness.adapters.mock import MockAdapter
from hoi4_harness.env import HOI4Env
from hoi4_harness.observation import ObservationBuilder, render_delta, render_full
from hoi4_harness.types import ActionCall, GameState


def test_unobservable_fields_render_as_unknown_not_zero():
    state = GameState(country="FRA", unknown_fields=["political_power", "manpower"])
    brief = render_full(state)
    assert "political power unknown" in brief
    assert "manpower unknown" in brief


def test_full_brief_flags_the_things_that_need_a_decision():
    brief = render_full(MockAdapter().read_state())
    assert "NONE SELECTED" in brief      # no focus running
    assert "SLOT(S) FREE" in brief       # idle research
    assert "QUEUE EMPTY" in brief        # nothing being built


def test_delta_is_much_shorter_than_a_full_brief():
    adapter = MockAdapter()
    before = adapter.read_state()
    builder = ObservationBuilder(full_brief_every=8)
    first = builder.build(before, turn=0)

    adapter.advance(7)
    second = builder.build(adapter.read_state(), turn=1)

    assert not first.is_delta and second.is_delta
    assert len(second.brief) < len(first.brief)


def test_delta_reports_a_new_war_and_a_finished_focus():
    previous = GameState(country="SWE", national_focus="industrial_effort")
    current = GameState(country="SWE", national_focus=None)
    text = render_delta(previous, current)
    assert "NONE SELECTED" in text


def test_a_critical_event_forces_a_full_brief():
    adapter = MockAdapter(start="1939-08-30")
    builder = ObservationBuilder(full_brief_every=8)
    builder.build(adapter.read_state(), turn=0)          # first is always full
    adapter.apply(ActionCall("advance_time", {"days": 1}))
    builder.build(adapter.read_state(), turn=1)          # would normally be a delta
    adapter.advance(7)                                    # war breaks out here
    observation = builder.build(adapter.read_state(), turn=2)
    assert not observation.is_delta


def test_reset_does_not_consume_the_first_full_brief():
    """Issue #40: reset() used to observe() internally, so the guaranteed first
    full brief only set the diff baseline and the loop's opening view was the
    empty delta '(nothing material changed)'."""
    env = HOI4Env(MockAdapter())
    env.reset()
    observation = env.observe()
    assert observation.is_delta is False
    assert "(nothing material changed)" not in observation.brief


def test_reset_returns_a_real_brief_with_numbers_not_a_diff():
    """reset()'s observation is a real brief -- the observe CLI subcommand prints
    it -- so it must still render the full state, not a diff against nothing."""
    env = HOI4Env(MockAdapter())
    brief = env.reset().brief
    assert "Sweden (SWE)" in brief        # full-brief header, not the delta one
    assert "political power 25" in brief               # real numbers, not a diff
    assert "(nothing material changed)" not in brief


def test_deltas_on_later_turns_are_unchanged():
    """The fix must not break delta mode: after the opening full brief, a quiet
    turn diffs again and reports what moved."""
    env = HOI4Env(MockAdapter())
    env.reset()
    env.observe()
    env.advance()                         # 7 quiet days in early 1936
    observation = env.observe()
    assert observation.is_delta is True
    assert "political power: now 39 (was 25)" in observation.brief


def test_183_a_change_line_puts_the_current_value_first():
    """Live 11-28: the model read 'PP: 59 -> 19' and wrote '59 PP' for a country holding 19."""
    from hoi4_harness.observation.delta import render_delta
    from hoi4_harness.types import GameState

    before = GameState(country="GER", date="1936-05-10", political_power=59.0)
    after = GameState(country="GER", date="1936-07-10", political_power=19.0)
    text = render_delta(before, after)
    assert "political power: now 19 (was 59)" in text and "59 ->" not in text


def test_183_a_delta_brief_always_states_the_key_numbers():
    """Live 11-28: war support moved under the 2-point threshold, the delta left it out, and the
    model wrote 'war support unknown' in its plan."""
    from hoi4_harness.observation.delta import render_delta
    from hoi4_harness.types import GameState

    before = GameState(country="GER", date="1936-09-09", political_power=18.0, war_support=0.49,
                       stability=0.86, manpower=1130848)
    after = GameState(country="GER", date="1936-10-09", political_power=71.0, war_support=0.49,
                      stability=0.86, manpower=1123990)
    lines = render_delta(before, after).splitlines()
    assert lines[1] == "Now: political power 71 | stability 86% | war support 49% | manpower 1,123,990"
    assert "war support: now" not in "\n".join(lines)           # unchanged: not a change line
