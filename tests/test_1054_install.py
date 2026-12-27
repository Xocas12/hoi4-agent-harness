"""#1054: the harness installs from a wheel, checks the PC and says when an install is broken."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import bundle, play_session, prereqs

ROOT = Path(__file__).resolve().parents[1]


def test_1054_the_parts_are_found_in_a_checkout_and_in_a_wheel(tmp_path):
    assert bundle.root() == ROOT
    package = tmp_path / "site packages" / "hoi4_harness"
    (package / "_bundle").mkdir(parents=True)
    assert bundle.root(package) == package / "_bundle"


def test_1054_the_wheel_carries_the_mod_and_live_setup():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert '"mod" = "hoi4_harness/_bundle/mod"' in text
    assert '"scripts/live_setup.py" = "hoi4_harness/_bundle/scripts/live_setup.py"' in text


@pytest.mark.parametrize("pdx, old, want", [
    ('"display_mode"={\n value="windowed"\n}', "", "windowed"),
    ('"display_mode"={\n value="borderless_fullscreen"\n}', "", "borderless"),
    ('"display_mode"={\n value="fullscreen"\n}', "", "fullscreen"),
    ("", "fullScreen=yes\n", "fullscreen"),
    ("", "", None),
])
def test_1054_display_mode(tmp_path, pdx, old, want):
    (tmp_path / "pdx_settings.txt").write_text(pdx, encoding="utf-8")
    (tmp_path / "settings.txt").write_text(old, encoding="utf-8")
    assert prereqs.display_mode(tmp_path) == want
    if want == "fullscreen":
        row = [c for c in prereqs.check_user_dir(tmp_path) if c.key == "display"][0]
        assert row.level == prereqs.WARN and "Borderless" in row.fix


@pytest.mark.parametrize("answer, level", [
    ('{"loggedIn": true, "email": "someone@example.org"}', prereqs.OK),
    ('{"loggedIn": false}', prereqs.PROBLEM),
    ("not json", prereqs.WARN),
])
def test_1054_claude_signed_in(answer, level):
    seen = {}

    def run(argv, **kw):
        seen.update(kw, argv=argv)
        return SimpleNamespace(stdout=answer)

    check = prereqs.check_claude(run=run, find=lambda explicit: "claude")
    assert check.level == level and seen["argv"] == ["claude", "auth", "status"]
    assert "ANTHROPIC_API_KEY" not in seen["env"]
    assert "example.org" not in check.text + check.fix          # the account is never repeated


def test_1054_claude_missing_and_no_game_and_low_disk(tmp_path):
    def missing(explicit):
        raise RuntimeError("no claude")

    assert prereqs.check_claude(find=missing).level == prereqs.PROBLEM
    assert prereqs.check_game(None)[0].level == prereqs.PROBLEM
    assert prereqs.check_user_dir(None)[0].fix
    for gb, level in ((1, prereqs.PROBLEM), (5, prereqs.WARN), (50, prereqs.OK)):
        got = prereqs.check_disk(tmp_path, usage=lambda p, gb=gb: SimpleNamespace(free=gb * 1024 ** 3))
        assert got.level == level


def test_1054_the_version_and_the_report(tmp_path):
    (tmp_path / "launcher-settings.json").write_text(json.dumps({"rawVersion": "1.19.4"}))
    (tmp_path / "hoi4.exe").write_bytes(b"MZ")
    checks = prereqs.check_game(tmp_path)
    assert [c for c in checks if c.key == "version"][0].level == prereqs.WARN
    assert any(line.strip().startswith("Fix:") for line in prereqs.report(checks))


@pytest.mark.skipif(sys.platform != "win32", reason="a Windows batch file")
def test_1054_the_shortcuts_launcher_says_a_deleted_install_in_words(tmp_path):
    launcher = tmp_path / "with space" / "start.cmd"
    launcher.parent.mkdir()
    gone = tmp_path / "deleted 100% folder" / "python.exe"
    launcher.write_bytes(play_session.launcher_script(str(gone)).encode("utf-8"))
    done = subprocess.run(["cmd", "/c", str(launcher)], input="\n", capture_output=True, text=True,
                          timeout=60)
    assert play_session.BROKEN in done.stdout and "Install.cmd" in done.stdout
    assert str(gone) in done.stdout


def test_1054_the_shortcut_runs_the_launcher(tmp_path):
    script = play_session.shortcut_script(tmp_path / "O'Brien.lnk", tmp_path, launcher=tmp_path / "a.cmd")
    assert f"$s.TargetPath='{tmp_path / 'a.cmd'}'" in script
    assert "O''Brien.lnk" in script
