"""Post commands into a rig game through llmb_cmd.dll, for the #479/#502 rig probes.

    python scripts/cmdpost.py --pid N --pids <pids.json> --save <text save> --dll <dir>/llmb_cmd.dll inject
    python scripts/cmdpost.py ... layout CRemoveProductionLineCommand line_type=56 line_id=141
    python scripts/cmdpost.py ... burst 200 CPauseGame
    python scripts/cmdpost.py ... clock status | pause | resume | speed 3 | save
    python scripts/cmdpost.py ... --allow-static layout CMoveCommand unit_type=51 unit_id=256 province=2493
    python scripts/cmdpost.py ... state
    python scripts/cmdpost.py ... --need-wrapper layout CStrategicRedeploymentCommand unit_type=53 ^
        unit_id=15318 province=1594
    python scripts/cmdpost.py ... --allow-static layout CDiplomaticActionCommand ^
        action=non_aggression_pact actor=1 target=4
    python scripts/cmdpost.py ... --allow-static group <text save> HAI 1 276,277

``inject`` loads the DLL (once per game) and prints its verdict. ``layout`` posts one command from
``cmd_layouts.json`` (``--allow-static`` for a layout the rig has not confirmed) and prints its ack.
``burst`` posts N, each after the last one's ack, and prints the ack count and the latency
percentiles. ``clock`` reads or sets the clock of a rig game nobody is playing (#481): the state,
pause, resume, speed 1 to 5, and ``save`` (an autosave now, also while paused); it loads the DLL if
the game does not have it yet. Every run goes through the memchannel gate (a live ``game`` row of
the pids file, a text non-ironman save). ``state`` prints the DLL's answer to a state read: the
clock, and ``check=wrapper|raw``, the validation path a post would take now (#542).
``--need-wrapper`` makes ``layout`` and ``burst`` ask that first and post nothing unless the
answer is ``check=wrapper``: the only way a handle of the wrong class is posted on purpose.
``group`` posts ``COrderGroupCommand`` through ordergroup.py (#537): the theatre and the
divisions are taken from the save named, and nothing is posted unless the class tests are on.
Rig only: never the person's game.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hoi4_harness import cmdchannel  # noqa: E402


def wait_ack(t, seq: int, timeout: float = 10.0) -> tuple[str | None, float]:
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < timeout:
        for line in t.acks():
            if f"seq={seq}|" in line:
                return line, time.perf_counter() - t0
        time.sleep(0.002)
    return None, timeout


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--pid", type=int, required=True)
    ap.add_argument("--pids", type=Path, required=True)
    ap.add_argument("--save", type=Path, required=True)
    ap.add_argument("--dll", type=Path, required=True)
    ap.add_argument("--allow-static", action="store_true")
    ap.add_argument("--need-wrapper", action="store_true",
                    help="post only if a state read is acked check=wrapper (#542)")
    ap.add_argument("what", choices=("inject", "layout", "burst", "clock", "state", "group"))
    ap.add_argument("rest", nargs="*")
    a = ap.parse_args(argv)
    dll = a.dll.resolve()
    if a.what == "clock":
        return clock_command(a, dll)
    if a.what in ("state", "group"):
        return guarded_command(a, dll)
    t = cmdchannel.WindowsTransport(a.pid, pid_files=[a.pids], save=a.save, log_dir=dll.parent)
    if a.what == "inject":
        t.inject(dll)
        for _ in range(100):
            if t.signatures_matched() is not None:
                break
            time.sleep(0.1)
        print("signatures_matched:", t.signatures_matched())
        return 0 if t.signatures_matched() else 1
    t.attach()                             # the DLL is already in: its ready line is older
    if t.signatures_matched() is not True:
        print("the DLL is not ready in this game (inject first)")
        return 1
    n = int(a.rest.pop(0)) if a.what == "burst" else 1
    name, values = a.rest[0], dict(kv.split("=", 1) for kv in a.rest[1:])
    # a list (the divisions of an order, the provinces of a path) is written a,b,c
    recipe = cmdchannel.recipe_for(name, allow_static=a.allow_static, **{
        k: _value(v) for k, v in values.items()})
    if a.need_wrapper:
        state = base_seq() - 1
        t.send(cmdchannel.STATE.pack(state))
        line, _dt = wait_ack(t, state)
        ack = cmdchannel.parse_ack(line) if line else None
        if ack is None or ack.check != "wrapper":
            print(f"not posted: the DLL does not validate through the engine's wrapper here ({line})")
            return 1
        print(line)
    if recipe.wire > t.recipe_version():
        print(f"this game's DLL takes recipe v{t.recipe_version()}; {name} needs v{recipe.wire} "
              "(a longer message would end its pipe session): relaunch with a rebuilt DLL")
        return 1
    base = base_seq()
    lines, lat = [], []
    for k in range(n):
        t.send(recipe.pack(base + k))
        line, dt = wait_ack(t, base + k)
        lines.append(line)
        lat.append(dt)
    if n == 1:
        print(lines[0], f"{lat[0] * 1000:.1f} ms")
        return 0 if lines[0] else 1
    lat.sort()
    print(json.dumps({"n": n, "acked": sum(1 for x in lines if x and "|ack|" in x),
                      "refused": sum(1 for x in lines if x and "guard=1" in x),
                      "p50_ms": round(lat[n // 2] * 1000, 1),
                      "p99_ms": round(lat[min(n - 1, int(n * 0.99))] * 1000, 1)}))
    return 0


def base_seq() -> int:
    return int(time.time()) % 100000 * 1000


def _value(text: str):
    """A layout value from the command line: a number, a list written a,b,c, or a word (the
    action of a diplomatic send)."""
    try:
        return [int(x, 0) for x in text.split(",")] if "," in text else int(text, 0)
    except ValueError:
        return text


def guarded_command(a, dll: Path) -> int:
    """``state``: the DLL's answer to a state read. ``group <save> <TAG> <theatre> <div,div>``:
    COrderGroupCommand from that save, behind the class tests (ordergroup.post)."""
    from hoi4_harness import ordergroup

    try:
        channel = cmdchannel.connect(a.pid, pid_files=[a.pids], save=a.save, dll=dll)
    except cmdchannel.NotReady as exc:
        print(exc)
        return 1
    if a.what == "state":
        ack = channel.state()
        print(ack.line if ack else "no ack")
        return 0 if ack else 1
    if len(a.rest) != 4:
        print("group takes: <text save> <TAG> <theatre id> <division id,division id>")
        return 2
    text = Path(a.rest[0]).read_text(encoding="utf-8", errors="replace")
    try:
        ack = ordergroup.post(channel, text, a.rest[1], int(a.rest[2]),
                              [int(x) for x in a.rest[3].split(",")], unproven=a.allow_static)
    except (ordergroup.OrderGroupError, cmdchannel.NotReady) as exc:
        print(f"not posted: {exc}")
        return 1
    print(ack.line if ack else "no ack")
    return 0 if ack else 1


def clock_command(a, dll: Path) -> int:
    """The rig game's clock. The rig is a game nobody plays, so the clock is the harness's here."""
    from hoi4_harness import clock

    try:
        channel = cmdchannel.connect(a.pid, pid_files=[a.pids], save=a.save, dll=dll)
    except cmdchannel.NotReady as exc:
        print(exc)
        return 1
    game = clock.Clock(channel, clock.HARNESS)
    verb = a.rest[0] if a.rest else "status"
    try:
        if verb == "pause":
            print("paused" if game.pause() else "was already paused")
        elif verb == "resume":
            print("resumed" if game.resume() else "was already running")
        elif verb == "speed":
            game.set_speed(int(a.rest[1]))
        elif verb == "save":
            ack = channel.post_wait(cmdchannel.recipe_for("CAutosave"))
            print(ack.line if ack else "no ack")
        elif verb != "status":
            print("clock takes status, pause, resume, speed N or save")
            return 2
        print(game.state().text())
    except clock.ClockRefused as exc:
        print(f"refused: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
