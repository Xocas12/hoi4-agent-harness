"""#1612 (U1599A line 14): the grade could not quote the rule SOV's model wrote for wing 551
(rule air_fix): the log kept only "rule air_fix staged (5 order(s))". The arguments of add_rule
and drop_rule, as the model gave them, now go to the seat's log."""

from hoi4_harness import tools


def compile_ok(tag, order):
    return {"accepted": True, "pp_cost": 0.0, "lines": [f"x = {order['name']}"]}


RULE = {"id": "air_fix", "why": "fighters over the Baltic", "do": [
    {"name": "set_ai_posture", "arguments": {"posture": "offensive"}}]}


def test_1612_add_rule_and_drop_rule_log_their_arguments_whole():
    lines = []
    host = tools.ToolHost("SOV", compile_ok, live=True, channel_on=True, log=lines.append)
    assert not host.call("add_rule", RULE).is_error
    assert not host.call("mcp__hoi4__drop_rule", {"id": "air_fix"}).is_error
    given = [x for x in lines if "as the model gave it" in x]
    assert len(given) == 2, lines
    assert given[0].startswith("tool add_rule: as the model gave it: {")
    assert '"why": "fighters over the Baltic"' in given[0] and '"posture": "offensive"' in given[0]
    assert given[1].startswith("tool mcp__hoi4__drop_rule: as the model gave it: {\"id\": \"air_fix\"}")


def test_1612_a_look_does_not_log_its_arguments_and_a_long_rule_is_cut_with_its_length():
    lines = []
    host = tools.ToolHost("SOV", compile_ok, live=True, channel_on=True, log=lines.append)
    host.call("look", {"view": "now"})
    assert not any("as the model gave it" in x for x in lines)
    long = {**RULE, "id": "long", "why": "x" * (tools.ARGS_LOG_CHARS + 100)}
    host.call("add_rule", long)
    line = [x for x in lines if "as the model gave it" in x][0]
    assert line.endswith("characters in all)") and len(line) < tools.ARGS_LOG_CHARS + 200
