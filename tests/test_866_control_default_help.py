"""#866: the help names the control default the code uses (commander since #814)."""

from hoi4_harness import cli, control_profile


def _help(command):
    parser = cli.build_parser()
    sub = next(a for a in parser._actions if a.__class__.__name__ == "_SubParsersAction")
    action = next(a for a in sub.choices[command]._actions if "--control" in a.option_strings)
    return " ".join(action.help.split())


def test_866_play_ai_and_baked_help_name_the_default_preset():
    for command in ("play-ai", "baked"):
        text = _help(command)
        assert f"else {control_profile.DEFAULT_PRESET}" in text, text
        assert "else standard" not in text
        assert "alone apply over standard" in text


def test_866_parse_docstring_matches_the_code():
    assert control_profile.parse(None).preset == control_profile.DEFAULT_PRESET == "commander"
    # #1046: None is the default spec, commander with micro left to the AI
    assert control_profile.DEFAULT_SPEC == "commander,micro=ai"
    assert "None (:data:`DEFAULT_SPEC`)" in control_profile.parse.__doc__
