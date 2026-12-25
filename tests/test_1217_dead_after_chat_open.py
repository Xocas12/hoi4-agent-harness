"""Review findings on the 12-17 live_check install (PR #320):

(1) a responder that printed "chat open:" and then exited counted as ready: the install returned 0
    and ``launch`` started HOI4 with no LLM attached; with responders already running, launch
    never checked that every LLM country had one;
(2) a failed install dropped the output of a responder that opened its chat and then died, the
    traceback that explains the failure.

No test launches HOI4, imports frida or asks a model."""

from __future__ import annotations

import sys
from pathlib import Path

import test_1217_live_check
import test_overnight
from test_1217_live_check import LiveOps, args_for, hook_p1, put_save
from test_overnight import FakeGame, ready_rig

real_user = test_overnight.real_user
lc = test_1217_live_check.lc
no_frida_needed = test_1217_live_check.no_frida_needed


class OpenThenDieOps(LiveOps):
    """Responders that install their plan, print "chat open:", then crash (``install=False``:
    they crash before the live op table is in, so the install also has problems)."""

    def __init__(self, real_user, game=None, *, dying=("GER", "POL"), **kw):
        super().__init__(real_user, game, **kw)
        self.dying = {t.upper() for t in dying}

    def start_child(self, argv, env, cwd, log):
        pid = super().start_child(argv, env, cwd, log)
        tag = argv[argv.index("--tag") + 1].upper()
        if tag in self.dying:
            Path(log).write_text(f"chat open: hoi4-harness chat-overlay\nTraceback: CRASH_{tag}\n",
                                 encoding="utf-8")
            self.procs.pop(pid)
        return pid


def installed_rig(lc, tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user, p1=None)
    put_save(rig)
    lc.use_save(rig, "ger_pol_1939", log=lambda _: None)
    return rig


def test_1217_install_fails_when_a_responder_died_after_its_chat_opened(lc, tmp_path, real_user):
    rig = installed_rig(lc, tmp_path, real_user)
    ops = OpenThenDieOps(real_user, dying=("POL",))
    args = args_for(lc, "--rig", str(rig.root), "install", "--ready-s", "60")
    lines: list[str] = []
    assert lc.install(rig, ops, args, real_user=real_user, log=lines.append) == 2, lines
    text = "\n".join(lines)
    assert "exited after their chat opened ['POL']" in lines[-1]
    assert "CRASH_POL" in text and "installed for" not in text
    assert not ops.procs                                                      # GER stopped too


def test_1217_launch_starts_no_game_when_a_responder_died_after_its_chat_opened(
        lc, tmp_path, real_user, no_frida_needed):
    rig = installed_rig(lc, tmp_path, real_user)
    hook_p1(rig)
    ops = OpenThenDieOps(real_user, FakeGame(start=(1939, 1, 1, 12)), dying=("GER",))
    args = args_for(lc, "--rig", str(rig.root), "launch", "--speed", "3", "--ready-s", "60")
    lines: list[str] = []
    assert lc.launch(rig, ops, args, real_user=real_user, log=lines.append) == 2, lines
    assert [e[0] for e in ops.events] == ["responder", "responder"]           # no game launched


def test_1217_failed_install_shows_the_traceback_of_a_responder_dead_after_chat_open(
        lc, tmp_path, real_user):
    rig = installed_rig(lc, tmp_path, real_user)
    ops = OpenThenDieOps(real_user, install=False)
    args = args_for(lc, "--rig", str(rig.root), "install", "--ready-s", "60")
    lines: list[str] = []
    assert lc.install(rig, ops, args, real_user=real_user, log=lines.append) == 2
    text = "\n".join(lines)
    assert "no live op table" in lines[-1]
    assert text.count("CRASH_GER") == 1 and text.count("CRASH_POL") == 1


def test_1217_launch_with_running_responders_needs_one_per_llm_country(lc, tmp_path, real_user,
                                                                       no_frida_needed):
    rig = installed_rig(lc, tmp_path, real_user)
    hook_p1(rig)
    ops = LiveOps(real_user, FakeGame(start=(1939, 1, 1, 12)))
    install = args_for(lc, "--rig", str(rig.root), "install", "--ready-s", "60")
    assert lc.install(rig, ops, install, real_user=real_user, log=lambda _: None) == 0
    pol = [pid for pid, img in ops.procs.items() if img == Path(sys.executable).name][-1]
    ops.procs.pop(pol)                                                        # POL's responder dies
    lines: list[str] = []
    args = args_for(lc, "--rig", str(rig.root), "launch", "--speed", "3")
    assert lc.launch(rig, ops, args, real_user=real_user, log=lines.append) == 2, lines
    assert "only 1 of 2 responders run" in lines[-1]
    assert [e[0] for e in ops.events] == ["responder", "responder"]           # no game launched
