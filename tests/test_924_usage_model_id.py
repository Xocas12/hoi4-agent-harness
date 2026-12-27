"""#924: the usage row names the model the call asked for, not a helper the CLI also ran."""

from hoi4_harness.agent.llm.claude_cli import ClaudeCliClient, _main_model

TWO = {"claude-haiku-5-5": {"outputTokens": 40}, "claude-sonnet-5-6": {"outputTokens": 3400}}


def _seen(model, by_model):
    client = ClaudeCliClient(model=model)
    got = []
    client.on_usage = lambda usage, cost, model_id: got.append(model_id)
    client._usage({"usage": {"output_tokens": 10}, "total_cost_usd": 0.0, "modelUsage": by_model})
    return got[0]


def test_924_the_asked_family_wins_over_a_helper_listed_first():
    assert _seen("sonnet", TWO) == "claude-sonnet-5-6"


def test_924_a_haiku_call_is_still_haiku():
    assert _seen("haiku", TWO) == "claude-haiku-5-5"


def test_924_an_unknown_name_takes_the_entry_with_most_output():
    assert _main_model(TWO, "claude-x") == "claude-sonnet-5-6"


def test_924_one_model_and_none_are_unchanged():
    assert _seen("sonnet", {"claude-sonnet-5-6": {"outputTokens": 1}}) == "claude-sonnet-5-6"
    assert _seen("sonnet", {}) == ""
