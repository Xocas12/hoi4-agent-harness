"""The team, offline, on a real save: the whole responder as `hoi4-harness baked --chat` builds it, with
scripted stand-ins for the models and a stand-in for the game's mailbox. No model is called and no game
is touched; the save and the mod are copies in the folder given (docs/team-play.md, "Checked offline").

    python scripts/team_rehearsal.py team     --save FILE --out FOLDER --game-dir GAME [--tag JAP]
    python scripts/team_rehearsal.py delegate --save FILE --out FOLDER --game-dir GAME [--tag ENG]

It prints what each part did and ends with the checks it made. Exit code 1 when one of them failed.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import re
import shutil
import sys
import threading
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECKS: list[tuple[bool, str]] = []


def check(ok, what: str) -> None:
    CHECKS.append((bool(ok), what))
    print(f"  {'ok  ' if ok else 'FAIL'} {what}", flush=True)


def title(text: str) -> None:
    print(f"\n== {text}", flush=True)


@contextlib.contextmanager
def part(text: str):
    """One part of the rehearsal: what breaks in it fails it, and the next still runs."""
    title(text)
    try:
        yield
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        check(False, f"it ran to its end ({type(exc).__name__}: {exc})")


class Model:
    """One scripted model session: answers from ``Scripts``, and keeps what it was shown."""

    def __init__(self, role, system_file, cwd, scripts):
        self.role, self.scripts, self.cwd = role, scripts, Path(cwd)
        self.system = Path(system_file).read_text(encoding="utf-8")
        self.prompts: list[str] = []

    def ask(self, text, images=(), deadline_s=25.0, *, hold_s=None, on_hold=None):
        from hoi4_harness.agent.llm.claude_session import Reply

        self.prompts.append(text)
        name = "head" if self.role == "plan" else self.role.removeprefix("team_")
        out = self.scripts.answer(name, text, self)
        return out if isinstance(out, Reply) else Reply(structured=out, text="")

    def new_month(self, month):
        return True

    def close(self):
        pass


class Scripts:
    """What each member answers next: a list of answers or functions per member, used in order."""

    def __init__(self):
        self.next: dict[str, list] = {}
        self.turns: list[tuple[str, str]] = []
        self.sessions: dict[str, Model] = {}
        self.lock = threading.Lock()

    def factory(self, role, system_file, cwd, schema, mcp_config):
        self.sessions[role] = Model(role, system_file, cwd, self)
        return self.sessions[role]

    def say(self, name: str, *answers) -> None:
        self.next.setdefault(name, []).extend(answers)

    def answer(self, name: str, text: str, session):
        with self.lock:
            self.turns.append((name, text))
            waiting = self.next.get(name) or []
            step = waiting.pop(0) if waiting else {"rules": [], "summary": f"{name}: nothing to change"}
        return step(text, session) if callable(step) else step


class Game:
    """The mailbox's end in the game: takes every order, unless told not to."""

    def __init__(self):
        self.got: list[dict] = []
        self.open = threading.Event()
        self.open.set()

    def ready(self, tag):
        return self.open.is_set()

    def status(self, tag):
        return "ready" if self.open.is_set() else "locating"

    def deliver_order(self, tag, order, timeout_s=30.0):
        from hoi4_harness import memchannel

        self.got.append(order)
        return memchannel.Ack(1, 101, (), 1, 0.3, 1)

    def post(self, tag, op, args, timeout_s=30.0):
        from hoi4_harness import memchannel

        return memchannel.Ack(1, 25, (), 1, 0.3, 1)

    def names(self):
        return [o["name"] for o in self.got]


GAME, SCRIPTS = Game(), Scripts()


class Link:
    def __init__(self, tag, **kw):
        self.session, self.error = GAME, None

    def start(self):
        return self

    def status(self):
        return "ready"

    def stop(self):
        pass


def prepare(out: Path) -> Path:
    """A user folder of its own: the mod, no save yet, an empty log."""
    user = out / "user"
    if out.exists():
        raise SystemExit(f"{out} is there already: name a new folder")
    shutil.copytree(ROOT / "mod" / "llm_bridge", user / "mod" / "llm_bridge")
    for folder in ("logs", "save games"):
        (user / folder).mkdir(parents=True)
    (user / "logs" / "game.log").write_text("", encoding="utf-8")
    os.environ["HOI4_USER_DIR"] = str(user)
    os.environ["HOI4_HARNESS_HOME"] = str(out / "home")
    os.environ.pop("ANTHROPIC_API_KEY", None)
    os.environ.pop("HOI4_COMMAND_DLL", None)
    return user


def no_models() -> None:
    """Whatever would start a real model, or open a running game, raises instead."""
    from hoi4_harness import cmdchannel, memchannel, responder
    from hoi4_harness.agent.llm import claude_cli, claude_session

    def never(*_a, **_kw):
        raise RuntimeError("a real model or a running game was asked for in the rehearsal")

    claude_session.ClaudeSession.__init__ = never
    claude_cli.ClaudeCliClient.complete = never
    responder.default_session_factory = lambda *a, **kw: SCRIPTS.factory
    responder.LiveLink = Link
    memchannel.WinProcess.open = classmethod(never)
    cmdchannel.Link.__init__ = never


def run(out: Path, argv: list[str], drive) -> None:
    """``baked`` as play-ai starts it; ``drive(Run)`` in place of its endless tick loop."""
    from hoi4_harness import cli

    done = []

    def instead(responder, run_dir, say, *, desk=None, link=None, tick_s=5.0):
        try:
            drive(Run(responder, run_dir))
            done.append(True)
        finally:
            if desk is not None:
                desk.stop()
            responder.close()
        return 0

    cli._run_responder = instead
    args = cli.build_parser().parse_args(["baked", *argv])
    with open(out / "baked.log", "a", encoding="utf-8") as log, contextlib.redirect_stdout(Tee(log)):
        code = args.func(args)
    if code or not done:
        raise SystemExit(f"baked ended with {code}; see {out / 'baked.log'}")


class Tee:
    """The harness's own lines to a file; the rehearsal's to the screen."""

    def __init__(self, log):
        self.log, self.out = log, sys.stdout

    def write(self, text):
        (self.out if threading.current_thread() is threading.main_thread() and SPEAKING else
         self.log).write(text)

    def flush(self):
        self.log.flush()
        self.out.flush()


SPEAKING: list[bool] = []


class Run:
    def __init__(self, responder, run_dir):
        self.r, self.crew, self.run_dir = responder, responder.crew, Path(run_dir)
        self.date = None
        self.user = Path(os.environ["HOI4_USER_DIR"])
        SPEAKING[:] = [True]

    def at(self, date: str) -> None:
        """The stand-in game reaches ``date``: its log says so, as the game's does."""
        y, m, d, h = (int(x) for x in date.split("."))
        with open(self.user / "logs" / "game.log", "a", encoding="utf-8") as log:
            log.write(f"[12:00:00][{y}.{m:02}.{d:02}.{h:02}]: rehearsal\n")
        self.date = date
        time.sleep(0.5)
        self.settle()

    def autosave(self, save: Path) -> bool:
        """The stand-in game writes ``save``; True once the responder's own watch has read it and
        the team has compared it."""
        out = self.user / "save games" / "autosave.hoi4"
        shutil.copyfile(save, out.with_suffix(".tmp"))
        os.replace(out.with_suffix(".tmp"), out)
        return self.wait_save(self.date)

    def tick(self) -> None:
        try:
            self.r.tick()
        except Exception as exc:  # noqa: BLE001 - as the real loop takes it
            print(f"  tick: {type(exc).__name__}: {exc}", flush=True)

    def settle(self, timeout: float = 60.0) -> None:
        """Ticks until nobody works and nothing is queued."""
        end = time.monotonic() + timeout
        quiet = 0
        while time.monotonic() < end and quiet < 4:
            self.tick()
            time.sleep(0.25)
            queue = self.r.delivery.queue
            busy = any(lane.running for lane in self.crew.lanes.values()) or self.r._job is not None \
                or (GAME.open.is_set() and queue is not None and queue.pending())
            quiet = 0 if busy else quiet + 1

    def news(self, ident: str, text: str, kind: str, severity: int = 2) -> None:
        from hoi4_harness import alerts

        self.r.fast_wake([alerts.Alert(kind, severity, self.r.tag, text, self.date, ident)])
        self.settle()

    def wait_save(self, date: str, timeout: float = 900.0) -> bool:
        """Until the responder's own watch has read the save of ``date`` and the team has compared it."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            self.tick()
            stock = self.crew.stocks.get("political_power")
            from hoi4_harness.team.state import hours
            if stock is not None and stock.hour == hours(date):
                self.settle(20)
                return True
            time.sleep(1.0)
        return False

    def journal(self, **want) -> list[dict]:
        import json

        rows = [json.loads(x) for x in
                (self.run_dir / "team.jsonl").read_text(encoding="utf-8").splitlines()]
        return [r for r in rows if all(r.get(k) == v for k, v in want.items())]

    def show(self, since: int = 0) -> int:
        rows = self.journal()
        for r in rows[since:]:
            words = _line(r)
            if words:
                print(f"  {r.get('date')} {r.get('member') or '-'}: {words}", flush=True)
        return len(rows)


def _line(r: dict) -> str:
    """One line of the journal in words; "" for a line the rehearsal does not show."""
    what = r["what"]
    if what == "goal":
        return f"goal for {r.get('to')}: {r.get('text')}"
    if what == "order":
        return f"orders {_order(r['order'])} as {r['id']}, paying {r.get('cost')}"
    if what == "refused":
        return f"refused ({r.get('code')}): {_order(r['order'])}: {r['why']}"
    if what == "order_state":
        return f"{r['id']} is {r['state']}" + (f": {r['why']}" if r.get("why") else "")
    if what == "team":
        return f"team {r['action'].get('do')}: {r['text']}"
    if what == "member_failed":
        return f"failed: {r['why']}"
    if what == "person":
        return f"the person to {r.get('to')}: {r['text']}"
    return f"taken back: {', '.join(r['areas'])}" if what == "take_back" else ""


def _order(order: dict) -> str:
    return f"{order['name']} " + " ".join(f"{k}={v}" for k, v in (order.get("arguments") or {}).items())


def order(name: str, **args) -> dict:
    return {"name": name, "arguments": args}


def rule(ident: str, *orders) -> dict:
    return {"id": ident, "do": list(orders)}


def answer(*rules, team=(), summary="done", **more) -> dict:
    return {"rules": list(rules), "drop": [], "team": list(team), "summary": summary, **more}


def later_save(save: Path, folder: Path, date: str, swaps: dict[str, str], tag: str) -> Path:
    """A later save of the same game for the check "a save shows it": the copy with another date and
    ``tag``'s ideas swapped as the orders asked. An edited copy, not the game's own work."""
    text = save.read_text(encoding="utf-8", errors="surrogateescape")
    was = re.search(r'(?m)^date="([\d.]+)"', text).group(1)
    text = text.replace(f'date="{was}"', f'date="{date}"', 1)
    at = text.index("\ncountries={")
    own = text.index(f"\t{tag}={{", at)
    ideas = text.index("ideas={", text.index("politics={", own))
    end = text.index("}", ideas)
    block = text[ideas:end]
    for old, new in swaps.items():
        assert re.search(rf"\b{old}\b", block), f"{tag} has no {old} in the save"
        block = re.sub(rf"\b{old}\b", new, block)
    path = folder / "later.hoi4"
    path.write_text(text[:ideas] + block + text[end:], encoding="utf-8", errors="surrogateescape")
    return path


# --- a model's country run by a team --------------------------------------------------------------

def team(a, user: Path) -> None:
    from hoi4_harness.team.ledger import CANCELLED, POSTED, SHOWN

    plan = a.out / "plan.json"
    plan.write_text('{"rules": [], "summary": "the team plans"}', encoding="utf-8")
    argv = ["--tag", a.tag, "--no-person", "--llm-tags", f"{a.tag},SOV", "--chat", "--live-channel",
            "--plan-file", str(plan), "--mod-dir", str(user / "mod" / "llm_bridge"), "--game-dir", a.game_dir,
            "--run-dir", str(a.out / "run"), "--team", "full"]
    conscript, trade = order("change_law", law="all_adults_serve"), order("change_law", law="export_focus")

    def first(t: Run) -> None:
        with part("1. the head sets goals; each goal wakes its member; the stock is the save's own"):
            SCRIPTS.say("head", answer(team=[
                {"do": "goal", "to": "politics", "text": "Men for the army first, then trade."},
                {"do": "goal", "to": "economy", "text": "Military factories in the home islands."}]))
            t.at(a.start)
            check(t.autosave(a.save), f"the save was read: {t.crew.stocks['political_power'].value:g} "
                  "political power to spend")
            seen = t.show()
            check({"head", "politics", "economy"} <= {n for n, _ in SCRIPTS.turns}, "the head and two "
                  "members had their turns")
            check("Men for the army first" in SCRIPTS.sessions["team_politics"].prompts[-1],
                  "politics reads its goal in its prompt")
            root = SCRIPTS.sessions["team_politics"].cwd
            check((root / "INDEX.md").is_file() and len({s.cwd for s in SCRIPTS.sessions.values()}) == 1,
                  f"all read one prepared world folder ({sum(1 for _ in root.rglob('*.md'))} pages)")

        with part("2. two members want the same political power"):
            have = t.crew.stocks["political_power"].value
            big = int(have * 0.5)
            SCRIPTS.say("intelligence", answer(team=[{"do": "reserve", "resource": "political_power",
                                                      "amount": big, "why": "an agency upgrade"}]))
            SCRIPTS.say("economy", answer(team=[{"do": "reserve", "resource": "political_power",
                                                 "amount": int(have - big - 100), "why": "a decision"}]))
            t.at(_plus(a.start, 1))
            t.news("x:agency", "the agency can be upgraded", "agency", 3)
            t.news("x:factories", "factories stand idle", "idle_factories", 3)
            SCRIPTS.say("politics", answer(rule("men", conscript), summary="waiting for power"))
            t.news("x:decision1", "a law can be changed", "decision", 3)
            seen = t.show(seen)
            check("change_law" not in GAME.names(), "politics could not spend what the others hold")
            check(t.journal(what="refused", member="politics", code="budget"), "and was told who holds it")

        with part("3. politics asks for it, is told no, appeals; the head rules; the law is ordered once"):
            who = "intelligence"
            SCRIPTS.say(who, lambda text, s: answer(team=[{"do": "answer", "id": _asked(text), "answer": "no",
                                                           "text": "the agency first"}]))
            SCRIPTS.say("politics",
                        answer(team=[{"do": "ask", "to": who, "what": "give up your reservation",
                                      "why": "the army needs men"}]),
                        lambda text, s: answer(team=[{"do": "appeal", "id": _last(t)}]),
                        answer(rule("men", conscript), summary="all adults serve"))
            held = next(r["id"] for r in t.crew.state.data["reservations"] if r["member"] == who)
            SCRIPTS.say("head", lambda text, s: answer(team=[
                {"do": "answer", "id": _asked(text), "answer": "yes", "text": "men first"},
                {"do": "release", "id": held}]))
            t.at(_plus(a.start, 3))
            t.news("x:decision2", "the law still waits", "decision", 3)
            seen = t.show(seen)
            check(GAME.names().count("change_law") == 1, "the law reached the game once")
            check(any(r["state"] == POSTED for r in t.crew.ledger.rows()), "the game took it: not done yet")

        with part("4. an order outside one's area, and one the head overrules in the middle of a turn"):
            SCRIPTS.say("navy", answer(rule("mine", trade)))
            t.news("x:enemy_fleet", "a fleet off Okinawa", "enemy_fleet", 3)

            def overruled(text, s):
                t.crew.act("head", {"do": "overrule", "to": "politics", "text": "No free trade now."})
                return answer(rule("trade", trade))

            SCRIPTS.say("politics", overruled)
            t.news("x:decision5", "trade could be opened", "decision", 3)
            seen = t.show(seen)
            check(t.journal(what="refused", member="navy", code="owner"), "the navy's law was refused")
            check(t.journal(what="refused", member="politics", code="overruled"), "the overruled turn's too")
            check(GAME.names().count("change_law") == 1, "neither reached the game")

        with part("5. the air force dies twice; the head covers; it comes back"):

            def dead(text, s):
                raise OSError("the model's process died")

            SCRIPTS.say("air", dead, dead)
            t.crew.lanes["air"].clock = clock = Clock()
            t.news("bomb|1", "bombs on Tokyo", "bombed", 3)
            clock.now += 2000
            t.settle()
            check(t.crew.state.owner("air") == "head" and t.crew.lanes["air"].down, "the head covers the air")
            clock.now += 2000
            t.settle()
            check(t.crew.state.owner("air") == "air", "it has its areas back after its first good turn")
            seen = t.show(seen)

        with part("6. the harness stops with an order in the queue and one being sent"):
            GAME.open.clear()                                   # the game does not take anything now
            SCRIPTS.say("economy", answer(rule("plants", order("queue_construction", building="arms_factory",
                                                               state=a.state, level=1))))
            t.news("x:factories2", "factories stand idle again", "idle_factories", 3)
            t.show(seen)
            check(t.crew.ledger.rows("queued"), "an order waits in the queue")

    title("starting the responder on the save (the first read of the game files takes a minute)")
    run(a.out, argv, first)

    def second(t: Run) -> None:
        with part("7. started again on the same folder; then a later save"):
            n = len(GAME.got)
            t.at(_plus(a.start, 4))
            GAME.open.set()
            t.settle(40)
            check(GAME.names()[n:].count("queue_construction") <= 1 and GAME.names().count("change_law") == 1,
                  f"what waited went out at most once, nothing was sent twice ({len(GAME.got) - n} sent)")
            check(t.crew.state.goal("politics") is not None, "the goals are still there")
            later = _plus(a.start, 30)
            edited = later_save(a.save, a.out, later, {"service_by_requirement": "all_adults_serve"}, a.tag)
            t.at(later)
            check(t.autosave(edited), "the later save was read")
            law = next(r for r in t.crew.ledger.rows() if r["order"] == conscript)
            check(law["state"] == SHOWN, "the save shows the law: only now it counts as done")
            t.show(len(t.journal()) - 12)

        with part("8. an earlier save is loaded"):
            t.at(_plus(a.start, 1))
            t.settle()
            law = t.crew.ledger.get(law["id"])
            check(t.crew.state.timeline == 2 and law["state"] not in (POSTED, SHOWN, CANCELLED),
                  f"the law ordered after that date is void ({law['state']})")
            check(len(t.crew.state.owners()) == len(t.crew.roster.owners()), "every area has one owner")

    run(a.out, [*argv, "--restarted"], second)


class Clock:
    def __init__(self):
        self.now = time.monotonic()

    def __call__(self):
        return self.now


def _asked(text: str) -> str:
    """The first request a prompt says is waiting."""
    return re.search(r"Waiting for your (?:answer|ruling)[^\n]*\n- \W*(q\d+)", text).group(1)


def _last(t: Run) -> str:
    return t.crew.state.data["requests"][-1]["id"]


def _plus(date: str, days: int) -> str:
    from hoi4_harness.team.state import date_text, hours

    y, m, d = date_text(hours(date) + 24 * days).split("-")[:3]
    return f"{int(y)}.{int(m)}.{int(d)}.{date.split('.')[3] if date.count('.') == 3 else 1}"


# --- a person's country --------------------------------------------------------------------------

def delegate(a, user: Path) -> None:
    from hoi4_harness.chat import staff_id
    from hoi4_harness.team.roster import PERSON

    argv = ["--tag", a.tag, "--player", a.tag, "--llm-tags", "GER", "--delegate",
            "politics,economy", "--clock", "player", "--chat", "--live-channel", "--mod-dir",
            str(user / "mod" / "llm_bridge"), "--game-dir", a.game_dir, "--run-dir", str(a.out / "run")]
    law = order("change_law", law=a.law)

    def drive(t: Run) -> None:
        def write(member: str, text: str) -> None:
            t.r.chat.log.post("person", staff_id(a.tag, member), text)
            t.settle()
            last = [m for m in t.r.chat.log.messages() if m.to == "person"][-1:]
            print(f"  you to {member}: {text}" + "".join(f"\n  {m.frm.rsplit(':', 1)[-1]}: {m.text}"
                                                         for m in last), flush=True)

        def said() -> str:
            return [m.text for m in t.r.chat.log.messages() if m.to == "person"][-1]

        with part("1. what was handed over"):
            for line in t.crew.status_text().splitlines():
                print("  " + line)
            check("production" not in {k for k, v in t.crew.state.owners().items() if v != PERSON},
                  "what cannot be run here stayed the person's")
            t.at(a.start)
            check(t.autosave(a.save), "the save was read")
            check(t.r._job is None and "head" not in [n for n, _ in SCRIPTS.turns],
                  "no planner plans for the person")

        with part("2. they talk, the model answers and orders"):
            SCRIPTS.say("politics", lambda text, s: answer(
                messages=[{"to": "person", "text": "We can pay for one law. Shall I?"}]))
            write("politics", "can we afford a law?")
            check("one law" in said(), "the answer is in the chat")
            SCRIPTS.say("politics", answer(rule("steer", order("set_ai_directive", directive="protect",
                                                               target="GRE", weight=50)),
                                           rule("law", law), messages=[{"to": "person", "text": "Ordered."}]))
            GAME.open.clear()
            write("politics", "yes, do it")
            check(t.journal(what="refused", member="politics"), "an order that only steers an AI: refused")
            check(t.crew.ledger.rows("queued"), "the law waits in the queue")

        with part("3. taking it back while the order waits"):
            write("politics", "take it back")
            check("yours again" in said() and "1 order not sent yet was dropped" in said(), "said at once")
            GAME.open.set()
            t.settle(20)
            check("change_law" not in GAME.names(), "the order never reached the game")
            turns = len(SCRIPTS.turns)
            t.news("x:decision", "a decision waits", "decision", 3)
            check(len(SCRIPTS.turns) == turns, "its news wakes nobody now")

        with part("4. handing it over again; then a later save with the person's own change"):
            write("head", "give politics")
            check(t.crew.state.owner("politics") == "politics", "the model runs it again")
            t.at(_plus(a.start, 20))
            later = _plus(a.start, 30)
            edited = later_save(a.save, a.out, later, {a.law_now: a.law_person}, a.tag)
            t.at(later)
            check(t.autosave(edited), "the later save was read")
            check(f"law:{a.law_person}" in t.crew.state.data["held"], "the law the person chose is theirs")
            SCRIPTS.say("politics", answer(rule("again", law)))
            t.news("x:decision2", "a decision waits", "decision", 3)
            check("change_law" not in GAME.names(), "the model's order on it was refused")
            t.show(len(t.journal()) - 8)

    title("starting the responder on the save")
    run(a.out, argv, drive)


def main() -> int:
    sys.path.insert(0, str(ROOT / "src"))
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("what", choices=("team", "delegate"))
    p.add_argument("--save", type=Path, required=True, help="a text save (copied, never written)")
    p.add_argument("--out", type=Path, required=True, help="a new folder")
    p.add_argument("--tag")
    p.add_argument("--state", type=int, default=282, help="team: where the economy builds")
    p.add_argument("--law", default="all_adults_serve", help="delegate: the law the model orders")
    p.add_argument("--law-now", default="extensive_conscription")
    p.add_argument("--law-person", default="service_by_requirement")
    p.add_argument("--game-dir", required=True, help="the game's install, for its files (only read)")
    a = p.parse_args()
    a.out, a.tag = a.out.resolve(), a.tag or ("JAP" if a.what == "team" else "ENG")
    user = prepare(a.out)
    with open(a.save, encoding="utf-8", errors="replace") as f:
        a.start = re.search(r'(?m)^date="([\d.]+)"', f.read(4000)).group(1)
    no_models()
    (team if a.what == "team" else delegate)(a, user)
    bad = [what for ok, what in CHECKS if not ok]
    print(f"\n{len(CHECKS) - len(bad)} of {len(CHECKS)} checks passed; {len(SCRIPTS.turns)} scripted turns, "
          f"{len(GAME.got)} orders reached the stand-in game, no model was called")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
