import pytest

from hoi4_harness.adapters.logtail import (
    SCHEMA_VERSION,
    LogTailAdapter,
    engine_date,
    parse_date,
    parse_line,
)

STATE = (
    "[messagehandler.cpp:290]: LLMB|v5|state|date=1936.2.14|tag=SWE|pp=42|stab=63|ws=18"
    "|civ=12|mil=5|doc=4|mp=214000\n"
)
EVENT = "[messagehandler.cpp:290]: LLMB|v5|evt|tag=SWE|kind=1|detail=Germany declared war\n"
NOISE = "[graphics.cpp:12]: some unrelated engine chatter\n"


def write_log(tmp_path, *lines):
    path = tmp_path / "game.log"
    with path.open("a", encoding="utf-8") as handle:
        for line in lines:
            handle.write(line)
    return path


def test_parses_a_telemetry_line_out_of_engine_noise():
    kind, fields = parse_line(STATE)
    assert kind == "state"
    assert fields["tag"] == "SWE" and fields["pp"] == "42"
    assert parse_line(NOISE) is None


def test_a_schema_mismatch_fails_loudly():
    with pytest.raises(ValueError, match="do not run mismatched"):
        parse_line(STATE.replace(f"|v{SCHEMA_VERSION}|", f"|v{SCHEMA_VERSION + 7}|"))


@pytest.mark.parametrize(
    "raw,expected",
    [("1936.2.14", "1936-02-14"), ("1936-02-14", "1936-02-14"), ("14 February 1936", "1936-02-14")],
)
def test_date_shapes_the_game_can_emit(raw, expected):
    assert parse_date(raw) == expected


def test_an_unparseable_date_is_none_not_a_guess():
    assert parse_date("sometime in the spring") is None


def test_state_is_rebuilt_from_the_log(tmp_path):
    adapter = LogTailAdapter(write_log(tmp_path, NOISE, STATE))
    state = adapter.read_state()
    assert state.country == "SWE"
    assert state.date == "1936-02-14"
    assert state.political_power == 42
    assert state.stability == pytest.approx(0.63)
    assert state.civilian_factories == 12


def test_fields_the_mod_does_not_emit_stay_unknown(tmp_path):
    adapter = LogTailAdapter(write_log(tmp_path, STATE))
    state = adapter.read_state()
    assert "production" in state.unknown_fields
    assert "political_power" not in state.unknown_fields   # this one did arrive


def test_an_unexpanded_token_is_treated_as_missing_not_zero(tmp_path):
    broken = STATE.replace("pp=42", "pp=[?llmb_pp]")
    adapter = LogTailAdapter(write_log(tmp_path, broken))
    state = adapter.read_state()
    assert "political_power" in state.unknown_fields
    assert state.political_power == 0.0 and not state.known("political_power")


def test_only_new_lines_are_consumed_on_each_poll(tmp_path):
    path = write_log(tmp_path, STATE)
    adapter = LogTailAdapter(path)
    assert adapter.poll() == 1
    assert adapter.poll() == 0
    write_log(tmp_path, EVENT)
    assert adapter.poll() == 1


def test_a_war_declaration_arrives_as_a_critical_event(tmp_path):
    adapter = LogTailAdapter(write_log(tmp_path, STATE, EVENT))
    state = adapter.read_state()
    assert [(e.kind, e.severity) for e in state.events] == [("war_declared", "critical")]
    # Repeated, not drained (#62): the clock wait, the brief and the
    # verification polls all read, and only the loop knows when it answered.
    assert [e.kind for e in adapter.read_state().events] == ["war_declared"]


def test_an_acknowledged_event_is_not_reported_again(tmp_path):
    adapter = LogTailAdapter(write_log(tmp_path, STATE, EVENT))
    adapter.acknowledge_events(adapter.read_state().events)
    assert adapter.read_state().events == []


def test_acknowledging_keeps_what_arrived_after_the_read(tmp_path):
    adapter = LogTailAdapter(write_log(tmp_path, STATE, EVENT))
    seen = adapter.read_state().events
    write_log(tmp_path, "[x]: LLMB|v5|evt|tag=SWE|kind=2|detail=Norway capitulated\n")
    adapter.read_state()                     # a later read in the same turn sees it
    adapter.acknowledge_events(seen)
    assert [e.text for e in adapter.read_state().events] == ["Norway capitulated"]


def test_acknowledging_one_of_two_identical_events_keeps_the_other(tmp_path):
    """Two raises of the same directive on the same day are equal field for
    field. Matching by value would drop the one nobody has seen."""
    raised = "[x]: LLMB|v5|evt|tag=SWE|kind=14|detail=protect FIN\n"
    adapter = LogTailAdapter(write_log(tmp_path, STATE, raised))
    seen = adapter.read_state().events
    write_log(tmp_path, raised)
    assert len(adapter.read_state().events) == 2
    adapter.acknowledge_events(seen)
    assert [e.text for e in adapter.read_state().events] == ["directive raised: protect FIN"]


def test_the_clock_wait_does_not_swallow_the_war_that_ends_it(tmp_path):
    """#62 at adapter level: the wait's own poll used to drain the event that
    cut it short, so the loop's next read found nothing to wake for."""
    from hoi4_harness.agent.policy import Policy

    def on(day):
        return STATE.replace("1936.2.14", day)

    adapter = LogTailAdapter(write_log(tmp_path, on("1936.1.1")), poll_seconds=0)
    adapter.read_state()                                   # top of the turn
    write_log(tmp_path, on("1936.1.3"), EVENT, on("1936.1.5"))   # the game runs
    waited = adapter.advance(7)
    assert waited.date == "1936-01-05"
    assert [e.kind for e in waited.events] == ["war_declared"]

    following = adapter.read_state()                       # the loop's next read
    assert [e.kind for e in following.events] == ["war_declared"]
    decision = Policy().should_wake(following, 0)
    assert decision.wake and decision.reason == "critical event: Germany declared war"


def test_a_log_with_no_telemetry_says_so(tmp_path):
    adapter = LogTailAdapter(write_log(tmp_path, NOISE))
    with pytest.raises(RuntimeError, match="LLM Bridge"):
        adapter.read_state()


def test_it_refuses_to_act(tmp_path):
    from hoi4_harness.types import ActionCall

    adapter = LogTailAdapter(write_log(tmp_path, STATE))
    result = adapter.apply(ActionCall("set_production", {"equipment": "x", "factories": 1}))
    assert not result.ok and result.error_kind == "unsupported"


# --- finding the game, on a real Windows install ----------------------------

def test_documents_redirected_into_onedrive_is_searched(monkeypatch, tmp_path):
    r"""Checked against a real install: the only copy of the game's user
    directory was under OneDrive\Documents, which the old defaults never
    looked at."""
    from hoi4_harness import paths

    redirected = tmp_path / "OneDrive"
    game = redirected / "Documents" / paths.GAME_DIR / "logs"
    game.mkdir(parents=True)
    (game / "game.log").write_text("", encoding="utf-8")

    monkeypatch.setenv("OneDrive", str(redirected))
    monkeypatch.setattr(paths.Path, "home", classmethod(lambda cls: tmp_path / "elsewhere"))
    monkeypatch.delenv("USERPROFILE", raising=False)
    monkeypatch.delenv("HOI4_USER_DIR")           # every test starts with one (#683): this is discovery

    assert paths.find_in_game_dir("logs", "game.log") == game / "game.log"


def test_an_explicit_path_that_does_not_exist_never_falls_back(tmp_path):
    """Searching on after the operator named a path would read a different
    campaign than the one they pointed at."""
    from hoi4_harness.paths import find_in_game_dir

    assert find_in_game_dir("logs", "game.log", explicit=tmp_path / "nope.log") is None


def test_the_engine_stamps_the_game_date_on_every_line():
    """A real line from a running game. The date in the prefix is the engine's
    own, so it cannot be broken by a mod token that failed to expand."""
    line = "[17:34:20][1944.05.16.01][effectbase.cpp:1783]: checking if FF approaches someone"
    assert engine_date(line) == "1944-05-16"


def test_a_line_written_before_the_game_started_has_no_date():
    assert engine_date("[15:48:53][no_game_date][defines.cpp:270]: 4469 defines loaded") is None


def test_the_four_part_game_date_is_understood():
    """The log prefix carries Y.M.D.H; the hour is noise for a daily harness."""
    assert parse_date("1944.05.16.01") == "1944-05-16"
    assert parse_date("1936.1.1.12") == "1936-01-01"


def test_the_engine_date_wins_over_a_mod_field(tmp_path):
    """If the mod's date token did not expand, the prefix still has the truth."""
    path = tmp_path / "game.log"
    path.write_text(
        "[08:00:00][1937.03.09.12][messagehandler.cpp:290]: "
        "LLMB|v5|state|date=[?broken]|tag=SWE|pp=10\n",
        encoding="utf-8",
    )
    assert LogTailAdapter(path).read_state().date == "1937-03-09"


def test_the_date_text_the_game_really_prints_parses():
    # Verified on 1.19.5.0: hour prefix, commas and a leading space.
    assert parse_date(" 12:00, 1 January, 1936") == "1936-01-01"
    assert parse_date(" 21:00, 2 January, 1936") == "1936-01-02"


def test_the_engine_prefix_still_wins_over_the_mod_date(tmp_path):
    line = ("[10:52:52][1936.03.05.12]: LLMB|v5|state|date= 12:00, 1 January, 1936|tag=SWE|pp=1.9\n")
    assert LogTailAdapter(write_log(tmp_path, line)).read_state().date == "1936-03-05"


def test_a_target_selection_reads_as_a_target_not_a_bare_zero(tmp_path):
    selected = "[10:52:52][1936.01.01.12]: LLMB|v5|evt|tag=SWE|kind=13|detail=POL\n"
    unset = "[10:52:52][1936.01.01.12]: LLMB|v5|evt|tag=SWE|kind=13|detail=0\n"
    state = LogTailAdapter(write_log(tmp_path, STATE, selected, unset)).read_state()
    texts = [e.text for e in state.events]
    assert texts == ["target selected: POL", "directive target selected"]
    assert "0" not in texts


def test_a_raised_directive_reads_with_its_target(tmp_path):
    raised = "[10:52:52][1936.01.01.12]: LLMB|v5|evt|tag=SWE|kind=14|detail=protect POL\n"
    state = LogTailAdapter(write_log(tmp_path, STATE, raised)).read_state()
    assert state.events[0].text == "directive raised: protect POL"


# --- #2: the completion codes, from the lines the 1.19.5/1.20 game wrote -------
# The game has no completion on_action, so the reader derives focus_complete (3),
# research_done (4) and construction_complete (5) from the daily state line and the
# probe lines. Each case below is the shape the live game printed.

def _day(day, techs=32, built_civ=0, focus=None):
    lines = [
        f"[20:00:00][1938.01.{day:02d}.21]: LLMB|v{SCHEMA_VERSION}|state|date= 21:00, {day} January, "
        f"1938|tag=SWE|pp=900|stab=87|ws=0|civ=21|mil=3|doc=4|mp=33000|techs={techs}"
        f"|built_civ={built_civ}|built_mil=0|built_dock=0|built_infra=0\n",
    ]
    if focus:
        lines.append(f"[20:00:00][1938.01.{day:02d}.21]: LLMB|v{SCHEMA_VERSION}|focus|tag=SWE"
                     f"|id={focus}\n")
    return lines


def _events(tmp_path, *days):
    adapter = LogTailAdapter(write_log(tmp_path, *[line for d in days for line in d]),
                             country="SWE")
    adapter.read_state()
    return [(e.kind, e.severity) for e in adapter._pending]


def test_2_a_focus_that_stops_running_is_a_notable_focus_complete(tmp_path):
    got = _events(tmp_path, _day(1, focus="SWE_defense_act"), _day(2, focus="SWE_defense_act"),
                  _day(3), _day(4))
    assert ("focus_complete", "notable") in got


def test_2_a_rise_in_researched_techs_is_a_notable_research_done(tmp_path):
    got = _events(tmp_path, _day(1, techs=32), _day(2, techs=33))
    assert ("research_done", "notable") in got


def test_2_a_built_factory_is_a_notable_construction_complete(tmp_path):
    got = _events(tmp_path, _day(1, built_civ=0), _day(2, built_civ=1))
    assert ("construction_complete", "notable") in got


def test_2_nothing_finishing_is_no_event(tmp_path):
    got = _events(tmp_path, _day(1, focus="SWE_x"), _day(2, focus="SWE_x"), _day(3, focus="SWE_x"))
    assert not [k for k, _ in got if k.endswith(("_complete", "_done"))]
