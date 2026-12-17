"""install-json isolation (owner's approval 12-17): the install's launcher-settings.json names the
rig's user folder for the night and its original bytes go back on every way out. Every test uses
a fake install in tmp_path; none reads or writes the real one, and none launches HOI4.

The fake game below behaves as HOI4 1.20.2.1 was measured to (docs/overnight.md, 12-17): it
ignores -userdir and writes to the folder the install's gameDataPath names."""

from __future__ import annotations

import json
import signal
from pathlib import Path

import pytest

import test_overnight
from test_overnight import FakeGame, FakeOps, ov, passing_options, ready_rig

real_user = test_overnight.real_user        # the fixture: the person's folder, faked
no_keep_awake = test_overnight.no_keep_awake

DEFAULT = "%USER_DOCUMENTS%/Paradox Interactive/Hearts of Iron IV"
#: The shape of the Steam install's file: BOM, CRLF, tabs, key order, a list, a nested object.
ORIGINAL = ("\ufeff{\r\n\t\"gameId\": \"hoi4\",\r\n\t\"displayName\": \"Hearts of Iron IV\",\r\n"
            "\t\"version\": \"1.20.2.1\",\r\n"
            f"\t\"gameDataPath\": \"{DEFAULT}\",\r\n"
            "\t\"exePath\": \"hoi4.exe\",\r\n\t\"exeArgs\": [\r\n\t\t\"-gdpr-compliant\"\r\n\t],\r\n"
            "\t\"ingameSettingsLayoutPath\": \"launcher-assets/game-settings-layout.json\",\r\n"
            "\t\"themeFile\": {\r\n\t\t\"path\": \"launcher-assets/theme.css\"\r\n\t}\r\n}\r\n").encode()


@pytest.fixture
def install(tmp_path):
    folder = tmp_path / "steamapps" / "common" / "Hearts of Iron IV"
    folder.mkdir(parents=True)
    (folder / "launcher-settings.json").write_bytes(ORIGINAL)
    return folder


def settings(install: Path) -> Path:
    return install / "launcher-settings.json"


class SwapOps(FakeOps):
    """A fake machine with a game install. Its hoi4.exe writes where gameDataPath points."""

    def __init__(self, real_user, install, game=None, **kw):
        super().__init__(real_user, game, **kw)
        self.game_dir = install
        self.seen: list[str] = []

    def launch(self, user_dir, extra):
        pid = super().launch(user_dir, extra)
        value = json.loads(settings(self.game_dir).read_bytes().decode("utf-8-sig"))["gameDataPath"]
        self.seen.append(value)
        self.log_path = (self.real_user if value == DEFAULT else Path(value)) / "logs" / "game.log"
        return pid


def install_args(*extra):
    return ov.build_parser().parse_args(["run", "--isolation", "install-json",
                                         "--skip-probes", "--no-claude-check", "--spend-cap-usd", "5",
                                         "--baseline-minutes", "1", *extra])


def preflighted(tmp_path, real_user, install, name="rig"):
    rig = ready_rig(tmp_path / name, real_user)
    checks = {c.name: c for c in ov.preflight(rig, SwapOps(real_user, install), real_user=real_user,
                                              game_dir=install, isolation="install-json",
                                              log=lambda _: None)}
    return rig, checks


# --- the swap itself ---------------------------------------------------------------------------------

def test_1217_the_swap_changes_only_game_data_path_byte_for_byte(tmp_path, real_user, install):
    rig, checks = preflighted(tmp_path, real_user, install)
    assert checks["install_settings_snapshot"].ok and checks["install_swap_stale"].ok
    swap = ov.InstallSwap(install, rig)
    swap.swap(SwapOps(real_user, install), log=lambda _: None)
    new = settings(install).read_bytes()
    value = rig.user.as_posix()
    assert "\\" not in value
    assert new == ORIGINAL.replace(DEFAULT.encode(), value.encode())          # every other byte kept
    assert new.startswith(b"\xef\xbb\xbf") and new.count(b"\r\n") == ORIGINAL.count(b"\r\n")
    before = json.loads(ORIGINAL.decode("utf-8-sig"))
    after = json.loads(new.decode("utf-8-sig"))
    assert after.pop("gameDataPath") == value and before.pop("gameDataPath") == DEFAULT and after == before
    assert (rig.phase0 / "launcher-settings.json.orig").read_bytes() == ORIGINAL
    marker = json.loads((rig.phase0 / "install-swap.json").read_text())
    pointer = json.loads((rig.root.parent / "install-swap.json").read_text())
    assert marker["state"] == pointer["state"] == "swapped"
    assert marker["original_sha"] == ov._sha_bytes(ORIGINAL) and pointer["rig"] == str(rig.root)
    assert not list(install.glob("*.rig-tmp"))                              # the temp file is gone
    out = ov.restore_install(rig, SwapOps(real_user, install), log=lambda _: None)
    assert out["ok"] and out["restored"] and settings(install).read_bytes() == ORIGINAL
    assert not (rig.root.parent / "install-swap.json").exists()
    assert json.loads((rig.phase0 / "install-swap.json").read_text())["state"] == "restored"


def test_1217_the_substitution_refuses_anything_but_one_top_level_field():
    with pytest.raises(ov.InstallSwapRefused, match="2 gameDataPath"):
        ov.swap_game_data_path(b'{"gameDataPath": "a", "x": {"gameDataPath": "b"}}', "C:/rig")
    with pytest.raises(ov.InstallSwapRefused, match="more than gameDataPath"):
        ov.swap_game_data_path(b'{"x": {"gameDataPath": "a"}}', "C:/rig")
    with pytest.raises(ov.InstallSwapRefused, match="0 gameDataPath"):
        ov.swap_game_data_path(b'{"x": 1}', "C:/rig")


def test_1217_the_swap_refuses_a_running_game_a_changed_file_or_a_non_default_path(tmp_path, real_user,
                                                                                  install):
    rig, _ = preflighted(tmp_path, real_user, install)
    ops = SwapOps(real_user, install)
    ops._spawn("hoi4.exe")
    with pytest.raises(ov.InstallSwapRefused, match="hoi4.exe is running"):
        ov.InstallSwap(install, rig).swap(ops, log=lambda _: None)
    assert settings(install).read_bytes() == ORIGINAL

    changed = ORIGINAL.replace(b"1.20.2.1", b"1.20.2.2")                     # a Steam update since preflight
    settings(install).write_bytes(changed)
    with pytest.raises(ov.InstallSwapRefused, match="changed since preflight"):
        ov.InstallSwap(install, rig).swap(SwapOps(real_user, install), log=lambda _: None)
    assert settings(install).read_bytes() == changed

    other = ORIGINAL.replace(DEFAULT.encode(), b"D:/Games/HOI4")             # the person's own choice
    settings(install).write_bytes(other)
    _, checks = preflighted(tmp_path, real_user, install, name="rig2")
    assert not checks["install_settings_snapshot"].ok
    assert "not the default" in checks["install_settings_snapshot"].detail
    assert settings(install).read_bytes() == other


def test_1217_no_swap_without_a_preflight_hash(tmp_path, real_user, install):
    rig = ready_rig(tmp_path, real_user)
    with pytest.raises(ov.InstallSwapRefused, match="preflight"):
        ov.InstallSwap(install, rig).swap(SwapOps(real_user, install), log=lambda _: None)
    assert settings(install).read_bytes() == ORIGINAL


def test_1217_a_failed_write_leaves_the_install_alone_and_no_pointer(tmp_path, real_user, install,
                                                                     monkeypatch):
    rig, _ = preflighted(tmp_path, real_user, install)

    real_replace = ov.os.replace

    def denied(src, dst):
        if Path(dst) == settings(install):                                  # Program Files, not writable
            raise PermissionError("Access is denied")
        return real_replace(src, dst)

    monkeypatch.setattr(ov.os, "replace", denied)
    with pytest.raises(ov.InstallSwapRefused, match="could not write"):
        ov.InstallSwap(install, rig).swap(SwapOps(real_user, install), log=lambda _: None)
    assert settings(install).read_bytes() == ORIGINAL
    assert not (rig.root.parent / "install-swap.json").exists() and not list(install.glob("*.rig-tmp"))


# --- the night: restored on every way out -----------------------------------------------------------------

def test_1217_p1_passes_only_with_the_swap_and_the_install_goes_back(tmp_path, real_user, install,
                                                                     no_keep_awake):
    rig = ov.Rig(tmp_path / "rig")
    ops = SwapOps(real_user, install, FakeGame())
    args = ov.build_parser().parse_args(["run", "--isolation", "install-json",
                                         "--no-claude-check", "--spend-cap-usd", "5", "--probes", "p1",
                                         "--baseline-minutes", "1"])
    assert ov.run_night(rig, ops, args, real_user=real_user, log=lambda _: None) == 2    # no P2: stops
    assert json.loads(rig.options.read_text())["P1"]["result"] == "PASS"
    assert ops.seen == [rig.user.as_posix()]                                 # P1 launched while swapped
    assert any(a.startswith("-userdir=") for a in ops.launches[0])          # -userdir still passed
    assert settings(install).read_bytes() == ORIGINAL
    report = (rig.root / "report.md").read_text()
    assert "install launcher-settings.json: put back" in report and "NOT PUT BACK" not in report

    plain = ov.Rig(tmp_path / "plain")                                       # the same fake, -userdir only
    ops = SwapOps(real_user, install, FakeGame())
    args = ov.build_parser().parse_args(["run", "--isolation", "install-json",
                                         "--no-claude-check", "--spend-cap-usd", "5", "--probes", "p1",
                                         "--baseline-minutes", "1", "--isolation", "userdir"])
    assert ov.run_night(plain, ops, args, real_user=real_user, log=lambda _: None) == 2
    assert json.loads(plain.options.read_text())["P1"]["result"] == "FAIL" and ops.seen == [DEFAULT]


def test_1217_an_exception_midway_still_puts_the_install_back(tmp_path, real_user, install, no_keep_awake):
    rig = ov.Rig(tmp_path / "rig")
    passing_options(rig)
    ops = SwapOps(real_user, install, FakeGame(hours_per_tick=24), raise_after=30)
    assert ov.run_night(rig, ops, install_args(), real_user=real_user, log=lambda _: None) == 1
    assert ops.seen == [rig.user.as_posix()]
    assert settings(install).read_bytes() == ORIGINAL
    report = (rig.root / "report.md").read_text()
    assert "the fake game fell over midway" in report and "install launcher-settings.json: put back" in report


def test_1217_sigterm_ends_the_night_through_the_teardown(tmp_path, real_user, install, no_keep_awake):
    rig = ov.Rig(tmp_path / "rig")
    passing_options(rig)
    ops = SwapOps(real_user, install, FakeGame(hours_per_tick=24))
    before = signal.getsignal(signal.SIGTERM)

    def terminated(seconds):
        ops.t += seconds
        if ops.procs:
            signal.raise_signal(signal.SIGTERM)

    ops.sleep = terminated
    assert ov.run_night(rig, ops, install_args(), real_user=real_user, log=lambda _: None) == 130
    assert settings(install).read_bytes() == ORIGINAL and ops.killed
    assert f"signal {int(signal.SIGTERM)}" in (rig.root / "report.md").read_text()
    assert signal.getsignal(signal.SIGTERM) == before                       # the handler is handed back


def test_1217_a_restore_that_cannot_happen_is_loud_and_exits_3(tmp_path, real_user, install, no_keep_awake):
    rig = ov.Rig(tmp_path / "rig")
    passing_options(rig)
    ops = SwapOps(real_user, install, FakeGame(hours_per_tick=24))
    ops.kill = lambda pid, tree=False: ops.killed.append(pid) or True       # the game will not die
    fell: list[bool] = []

    def falls_over_once(seconds):
        ops.t += seconds
        if ops.t > 30 and ops.procs and not fell:
            fell.append(True)
            raise RuntimeError("the fake game fell over midway")

    ops.sleep = falls_over_once
    logs: list[str] = []
    assert ov.run_night(rig, ops, install_args(), real_user=real_user, log=logs.append) == 3
    assert settings(install).read_bytes() != ORIGINAL                      # never written while it runs
    report = (rig.root / "report.md").read_text()
    assert "WAS NOT PUT BACK" in report and "launcher-settings.json.orig" in report
    assert any("WAS NOT PUT BACK" in line for line in logs)
    assert not json.loads(rig.state.read_text())["clean_teardown"]
    ops.procs.clear()                                                       # it finally exits
    lines: list[str] = []
    base = ["--rig", str(rig.root), "--real-user-dir", str(real_user)]
    assert ov.main([*base, "teardown"], ops=ops, out=lines.append) == 0
    assert settings(install).read_bytes() == ORIGINAL
    ov.atexit.unregister(ov._last_chance_restore)


def test_1217_teardown_on_its_own_puts_the_install_back(tmp_path, real_user, install):
    rig, _ = preflighted(tmp_path, real_user, install)
    ops = SwapOps(real_user, install)
    ov.InstallSwap(install, rig).swap(ops, log=lambda _: None)
    game = ops._spawn("hoi4.exe")
    ov.PidBook(rig.pids).add(game, "game", "hoi4.exe")
    lines: list[str] = []
    code = ov.main(["--rig", str(rig.root), "--real-user-dir", str(real_user), "teardown"], ops=ops,
                   out=lines.append)
    assert code == 0 and game in ops.killed                                # killed first, then restored
    assert settings(install).read_bytes() == ORIGINAL
    assert "install launcher-settings.json: put back" in (rig.root / "report.md").read_text()


def test_1217_the_atexit_net_puts_a_swapped_install_back(tmp_path, real_user, install):
    rig, _ = preflighted(tmp_path, real_user, install)
    ops = SwapOps(real_user, install)
    ov.InstallSwap(install, rig).swap(ops, log=lambda _: None)
    ov._last_chance_restore(rig, ops)
    assert settings(install).read_bytes() == ORIGINAL


def test_1217_the_cli_probe_swaps_around_one_probe(tmp_path, real_user, install):
    rig, _ = preflighted(tmp_path, real_user, install)
    ops = SwapOps(real_user, install, FakeGame())
    lines: list[str] = []
    code = ov.main(["--rig", str(rig.root), "--real-user-dir", str(real_user), "probe", "p1", "--cap", "60",
                    "--isolation", "install-json"],
                   ops=ops, out=lines.append)
    assert code == 0 and ops.seen == [rig.user.as_posix()]
    assert settings(install).read_bytes() == ORIGINAL


# --- a crashed run: found and undone by the next preflight -----------------------------------------------

def test_1217_preflight_restores_a_swap_left_by_a_crashed_run(tmp_path, real_user, install):
    crashed, _ = preflighted(tmp_path, real_user, install, name="crashed")
    ov.InstallSwap(install, crashed).swap(SwapOps(real_user, install), log=lambda _: None)
    pointer = crashed.root.parent / "install-swap.json"
    assert pointer.is_file()                                                # the process died here
    logs: list[str] = []
    fresh = ov.Rig(crashed.root.parent / "next")
    checks = {c.name: c for c in ov.preflight(fresh, SwapOps(real_user, install), real_user=real_user,
                                              game_dir=install, isolation="install-json", log=logs.append)}
    assert checks["install_swap_stale"].ok and "restored" in checks["install_swap_stale"].detail
    assert checks["install_settings_snapshot"].ok                           # the default again
    assert settings(install).read_bytes() == ORIGINAL and not pointer.exists()
    assert any("left swapped" in line for line in logs)


def test_1217_preflight_finds_the_crashed_rig_from_the_file_without_a_pointer(tmp_path, real_user, install):
    crashed, _ = preflighted(tmp_path, real_user, install, name="crashed")
    ov.InstallSwap(install, crashed).swap(SwapOps(real_user, install), log=lambda _: None)
    (crashed.root.parent / "install-swap.json").unlink()                     # e.g. a --rig elsewhere
    elsewhere = ov.Rig(tmp_path / "elsewhere" / "rig")
    ok, detail = ov.recover_stale_swap(install, elsewhere, SwapOps(real_user, install), log=lambda _: None)
    assert ok and "restored" in detail and settings(install).read_bytes() == ORIGINAL


def test_1217_a_stale_swap_is_not_undone_while_a_game_runs(tmp_path, real_user, install):
    crashed, _ = preflighted(tmp_path, real_user, install, name="crashed")
    ov.InstallSwap(install, crashed).swap(SwapOps(real_user, install), log=lambda _: None)
    ops = SwapOps(real_user, install)
    ops._spawn("hoi4.exe")
    ok, detail = ov.recover_stale_swap(install, ov.Rig(crashed.root.parent / "next"), ops, log=lambda _: None)
    assert not ok and "hoi4.exe runs" in detail
    assert settings(install).read_bytes() != ORIGINAL


def test_1217_a_file_changed_by_someone_else_is_reported_not_overwritten(tmp_path, real_user, install):
    rig, _ = preflighted(tmp_path, real_user, install)
    ov.InstallSwap(install, rig).swap(SwapOps(real_user, install), log=lambda _: None)
    third = settings(install).read_bytes().replace(b"1.20.2.1", b"1.20.3.0")     # Steam, mid-night
    settings(install).write_bytes(third)
    out = ov.restore_install(rig, SwapOps(real_user, install), log=lambda _: None)
    assert not out["ok"] and "neither the original" in out["detail"] and ".orig" in out["detail"]
    assert settings(install).read_bytes() == third


# --- launches refuse when the swap is no longer in force ----------------------------------------------------

def test_1217_no_launch_once_the_swap_was_undone_behind_the_rigs_back(tmp_path, real_user, install):
    rig, _ = preflighted(tmp_path, real_user, install)
    ops = SwapOps(real_user, install, FakeGame())
    ov.InstallSwap(install, rig).swap(ops, log=lambda _: None)
    assert ov.swap_problem(rig) is None
    settings(install).write_bytes(ORIGINAL)                                 # e.g. Steam "verify files"
    assert "person's folder" in ov.swap_problem(rig)
    result = ov.run_probe("p2", rig, ops, real_user=real_user, cap_s=60, poll_s=5, log=lambda _: None)
    assert "person's folder" in result.reason and not ops.launches
    night = ov.Night(rig, ops, install_args(), ["-continuelastsave"], log=lambda _: None)
    with pytest.raises(RuntimeError, match="not launching"):
        night.launch()
    assert not ops.launches
