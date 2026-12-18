"""Findings of the 12-17 live run against live_check.py and the hook helper:

(a) the install waited out its whole ready time (580 s) on responders that had died at once:
    it now ends as soon as every responder is ready or gone (overnight #322's wait, through
    live_check's own install path);
(b) a failed install says where each responder's output is and shows its last lines;
(c) the hook helper and live_check run the code of the checkout that launched them, whatever
    the working directory, PYTHONPATH or installed copy.

No test launches HOI4, imports frida or asks a model."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import test_1217_live_check
import test_overnight
from hoi4_harness import docs_hook
from test_1217_live_check import LiveOps, args_for, put_save
from test_overnight import FakeGame, ov, ready_rig

real_user = test_overnight.real_user
lc = test_1217_live_check.lc                                  # the fixture loading scripts/live_check.py

DIED = "Usage: python -m hoi4_harness.cli [OPTIONS] COMMAND\nError: No such command 'baked'.\n"


class DyingOps(LiveOps):
    """Responders that print a usage error and exit at once, as on 12-17 (an older installed copy
    with no ``baked`` command)."""

    def start_child(self, argv, env, cwd, log):
        self.children.append((argv, env))
        Path(log).parent.mkdir(parents=True, exist_ok=True)
        Path(log).write_text(DIED, encoding="utf-8")
        pid = self._spawn(Path(sys.executable).name)
        self.procs.pop(pid)                                                   # gone at once
        return pid


class SlowOps(LiveOps):
    """Responders that run but never open their chat (no "chat open:", no plan installed)."""

    def start_child(self, argv, env, cwd, log):
        self.children.append((argv, env))
        tag = argv[argv.index("--tag") + 1]
        Path(log).parent.mkdir(parents=True, exist_ok=True)
        Path(log).write_text(f"{tag}: loading the world tree\n{tag}: waiting for the first save\n",
                             encoding="utf-8")
        return self._spawn(Path(sys.executable).name)


def installed_rig(lc, tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user, p1=None)
    put_save(rig)
    lc.use_save(rig, "ger_pol_1939", log=lambda _: None)
    return rig


# --- (a) no long wait on dead responders ---------------------------------------------------------


def test_1217_install_ends_at_once_when_every_responder_died(lc, tmp_path, real_user):
    rig = installed_rig(lc, tmp_path, real_user)
    ops = DyingOps(real_user)
    args = args_for(lc, "--rig", str(rig.root), "install", "--ready-s", "580")
    lines: list[str] = []
    assert lc.install(rig, ops, args, real_user=real_user, log=lines.append) == 2
    assert len(ops.children) == 2
    # The fake clock moves only while the rig sleeps: the 12-17 install slept the whole 580 s.
    assert ops.t < 2 * ov.WATCH_EVERY_S, ops.t
    assert "responders not ready ['GER', 'POL']" in lines[-1] and ops.hook_argv == []


# --- (b) where the output is, and its tail ---------------------------------------------------------


def test_1217_failed_install_names_each_responders_output_and_its_last_lines(lc, tmp_path, real_user):
    rig = installed_rig(lc, tmp_path, real_user)
    ops = DyingOps(real_user)
    args = args_for(lc, "--rig", str(rig.root), "install", "--ready-s", "580")
    lines: list[str] = []
    assert lc.install(rig, ops, args, real_user=real_user, log=lines.append) == 2
    text = "\n".join(lines)
    for tag in ("GER", "POL"):
        out = rig.evidence / f"baked-{tag}.out"
        assert str(out) in text
    assert text.count("No such command 'baked'") == 2                     # each tail shown once


def test_1217_install_timeout_shows_the_tail_of_responders_still_running(lc, tmp_path, real_user):
    rig = installed_rig(lc, tmp_path, real_user)
    ops = SlowOps(real_user)
    args = args_for(lc, "--rig", str(rig.root), "install", "--ready-s", "60")
    lines: list[str] = []
    assert lc.install(rig, ops, args, real_user=real_user, log=lines.append) == 2
    text = "\n".join(lines)
    for tag in ("GER", "POL"):
        assert f"responder {tag} output {rig.evidence / f'baked-{tag}.out'}" in text
        assert f"{tag}: waiting for the first save" in text
    assert not ops.procs                                                      # stopped
    # Where the output goes is said when the responders start, before any wait.
    assert any(line.startswith("live-check: responder output in ") and "baked-GER.out" in line
               for line in lines)


# --- (c) the launching checkout's code ---------------------------------------------------------------


def _package(root: Path, docs_hook_body: str, init: str = "") -> Path:
    pkg = root / "hoi4_harness"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text(init, encoding="utf-8")
    (pkg / "docs_hook.py").write_text(docs_hook_body, encoding="utf-8")
    return root


def test_1217_the_hook_helper_imports_the_src_it_is_given(tmp_path):
    """The helper's command line runs the given checkout's docs_hook even when the working
    directory is elsewhere and PYTHONPATH points at another copy (an editable install of an
    older checkout, on 12-17, came first on the path)."""
    good = _package(tmp_path / "worktree" / "src", "import json, sys\n"
                    "if __name__ == '__main__':\n"
                    "    print(json.dumps({'file': __file__, 'argv': sys.argv[1:]}))\n")
    other = _package(tmp_path / "old-checkout" / "src", "raise SystemExit('the other copy ran')\n",
                     init="raise ImportError('the other copy was imported')\n")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    argv = docs_hook.helper_argv(sys.executable, docs=tmp_path / "docs", status=tmp_path / "s.jsonl",
                                 game_dir=tmp_path / "game", args=["-continuelastsave"], src=good)
    env = dict(os.environ, PYTHONPATH=str(other))
    out = subprocess.run(argv, cwd=str(elsewhere), env=env, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    seen = json.loads(out.stdout)
    assert Path(seen["file"]).resolve() == (good / "hoi4_harness" / "docs_hook.py").resolve()
    assert seen["argv"][0] == "run" and seen["argv"][-2:] == ["--", "-continuelastsave"]


def test_1217_the_rig_starts_the_hook_helper_on_this_checkouts_src(tmp_path, real_user):
    from test_1217_hook_isolation import HookOps, hook_rig

    rig = hook_rig(tmp_path, real_user, p1=None)
    ops = HookOps(real_user, FakeGame())
    result = ov.run_probe("p1", rig, ops, real_user=real_user, cap_s=60, poll_s=5, log=lambda _: None)
    assert result.result == "PASS", result.reason
    argv = ops.hook_argv[0]
    assert argv[1] == "-c" and argv[2] == docs_hook.HELPER_BOOT
    assert Path(argv[3]).resolve() == (ov.REPO / "src").resolve()


def test_1217_live_check_imports_its_own_checkout_from_anywhere(tmp_path):
    """live_check.py run by path from another directory, with another copy on PYTHONPATH, still
    imports this checkout's harness (and so its responders, through Rig.env, run it too)."""
    other = _package(tmp_path / "old-checkout" / "src", "",
                     init="raise ImportError('the other copy was imported')\n")
    script = Path(__file__).resolve().parents[1] / "scripts" / "live_check.py"
    env = dict(os.environ, PYTHONPATH=str(other))
    out = subprocess.run([sys.executable, str(script), "--help"], cwd=str(tmp_path), env=env,
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    assert "use-save" in out.stdout


def test_1217_install_responders_run_this_checkouts_src(lc, tmp_path, real_user):
    rig = installed_rig(lc, tmp_path, real_user)
    ops = LiveOps(real_user)
    args = args_for(lc, "--rig", str(rig.root), "install", "--chat-model", "sonnet")
    assert lc.install(rig, ops, args, real_user=real_user, log=lambda _: None) == 0
    for argv, env in ops.children:
        first = env["PYTHONPATH"].split(os.pathsep)[0]
        assert Path(first).resolve() == (ov.REPO / "src").resolve()
        assert argv[argv.index("--chat-model") + 1] == "sonnet"               # passed through
        assert argv[argv.index("--plan-model") + 1] == ov.PLAN_MODEL
