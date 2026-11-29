"""Overnight unattended runs (step 5 of the plan): keep a campaign going until its end date.

A long campaign stops for reasons a person used to fix by hand in the morning: the game crashed
or leaked to its memory limit and the automatic restart failed, the run lost its game, a person
touched the keyboard. Each of those leaves the run resumable. This loops:

1. run ``play --campaign`` (``--resume`` from the second round, or when the run has state);
2. read ``campaign_state.json``: the end date reached, the budget spent, the country capitulated
   (with the stop rule on) or gone are FINAL; anything else is recoverable;
3. for a recoverable stop: wait until the keyboard and mouse have been idle for a while (a person
   at the PC is never typed over), relaunch the game on the run's newest save when no game is
   running (the memory guard's menu walk), and go round again, up to ``max_rounds``.

Everything that touches the machine is a seam, so the loop is tested without a game.
"""

from __future__ import annotations

import json
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

#: Stop reasons that end the night: words in ``stopped_reason``.
FINAL = ("budget", "capitulated", "holds no states", "no longer exists")


@dataclass
class Seams:
    run: Callable[[list[str]], int]
    idle_seconds: Callable[[], float]
    game_running: Callable[[], bool]
    relaunch: Callable[[Path], object]          # load this save in a fresh game
    sleep: Callable[[float], None] = time.sleep
    log: Callable[[str], None] = print


@dataclass
class Night:
    profile: Path
    run_dir: Path
    save_dir: Path
    game_dir: Path | None = None
    max_rounds: int = 8
    idle_needed: float = 300.0
    idle_wait_max: float = 6 * 3600.0
    rounds: list[dict] = field(default_factory=list)

    def state(self) -> dict:
        try:
            return json.loads((self.run_dir / "campaign_state.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def command(self, resume: bool) -> list[str]:
        cmd = [sys.executable, "-m", "hoi4_harness.cli", "play", "--campaign", "--profile",
               str(self.profile), "--live", "--run-dir", str(self.run_dir)]
        if self.game_dir:
            cmd += ["--game-dir", str(self.game_dir)]
        if resume:
            cmd.append("--resume")
        return cmd

    def newest_save(self) -> Path | None:
        try:
            saves = json.loads((self.run_dir / "harness_saves.json").read_text(encoding="utf-8"))["saves"]
        except (OSError, ValueError, KeyError):
            return None
        for row in reversed(saves):
            p = Path(self.save_dir) / row["name"]
            if p.exists():
                return p
        return None

    def verdict(self, code: int) -> tuple[str, str]:
        """("done" | "final" | "again", why)."""
        st = self.state()
        if st.get("reached_end_date"):
            return "done", "reached the end date"
        reason = str(st.get("stopped_reason") or "")
        low = reason.lower()
        if any(word in low for word in FINAL):
            return "final", reason
        return "again", reason or f"the run exited with code {code} and no stop reason"

    def wait_idle(self, s: Seams) -> bool:
        waited = 0.0
        while s.idle_seconds() < self.idle_needed:
            if waited >= self.idle_wait_max:
                return False
            s.sleep(60.0)
            waited += 60.0
        return True

    def go(self, s: Seams) -> str:
        resume = (self.run_dir / "campaign_state.json").exists()
        for n in range(1, self.max_rounds + 1):
            s.log(f"night: round {n}/{self.max_rounds} ({'resume' if resume else 'start'})")
            code = s.run(self.command(resume))
            kind, why = self.verdict(code)
            self.rounds.append({"round": n, "code": code, "verdict": kind, "why": why})
            s.log(f"night: round {n} ended ({kind}): {why}")
            if kind in ("done", "final"):
                return f"{kind}: {why}"
            if not self.wait_idle(s):
                return f"stopped: the PC was not idle for {self.idle_needed / 60:.0f} minutes " \
                       f"within {self.idle_wait_max / 3600:.0f} hours"
            if not s.game_running():
                save = self.newest_save()
                if save is None:
                    return "stopped: no game running and no save of this run to load"
                s.log(f"night: no game running; relaunching on {save.name}")
                try:
                    s.relaunch(save)
                except Exception as exc:  # noqa: BLE001 - the relaunch is the machine's
                    s.log(f"night: relaunch failed: {exc}")
                    continue
            resume = True
        return f"stopped: {self.max_rounds} rounds used"
