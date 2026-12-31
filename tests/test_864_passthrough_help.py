"""#864: soak and bench-live read every word after their name, a leading flag included."""

import pytest

from hoi4_harness import cli


@pytest.mark.parametrize("command,steps", [("soak", "plan,run,report,grade"),
                                           ("bench-live", "plan,run,report")])
def test_864_help_prints_the_subcommands_own_usage_and_exits_0(command, steps, capsys):
    with pytest.raises(SystemExit) as stop:
        cli.main([command, "--help"])
    out = capsys.readouterr().out
    assert stop.value.code == 0
    assert f"usage: hoi4-harness {command}" in out
    assert "{" + steps + "}" in out


@pytest.mark.parametrize("command,module", [("soak", "soak"), ("bench-live", "bench_live")])
def test_864_a_leading_flag_reaches_the_subcommands_main_unchanged(command, module, monkeypatch):
    import importlib

    mod = importlib.import_module(f"hoi4_harness.{module}")
    seen = []
    monkeypatch.setattr(mod, "main", lambda argv=None: seen.append(argv) or 0)
    assert cli.main([command, "--rig", "C:/a rig/x", "plan", "--name", "n"]) == 0
    assert seen == [["--rig", "C:/a rig/x", "plan", "--name", "n"]]


def test_864_every_other_command_still_goes_through_the_top_level_parser(capsys):
    with pytest.raises(SystemExit) as stop:
        cli.main(["control", "--no-such-flag"])
    assert stop.value.code == 2
