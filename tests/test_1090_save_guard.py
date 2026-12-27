"""#1090: every harness save goes through save_guard, which puts a person's own autosave back."""

from __future__ import annotations

import ast
import json
import os
import re
import threading
from pathlib import Path

import pytest

from hoi4_harness import save_guard as G

SRC = Path(__file__).resolve().parents[1] / "src" / "hoi4_harness"
OLD_NS = 1_600_000_000_000_000_000


def _person_save(tmp_path, body=b"HOI4txt\nthe person's own autosave\n"):
    folder = tmp_path / "save games"
    folder.mkdir()
    auto = folder / "autosave.hoi4"
    auto.write_bytes(body)
    os.utime(auto, ns=(OLD_NS, OLD_NS))
    return auto


def _game(auto, text=b"HOI4txt\nthe harness's save\n", then=None):
    """A post that makes the 'game' write the autosave; ``then`` runs after (the game's own)."""
    def post():
        auto.write_bytes(text)
        if then:
            then()
        return True
    return post


def _fast(**kw):
    return dict(wait_s=5, sleep=lambda s: None, **kw)


def test_1090_with_a_person_the_autosave_is_put_back_byte_for_byte_with_its_time(tmp_path):
    auto = _person_save(tmp_path)
    saved = G.guarded(_game(auto), autosave=auto, person=True, **_fast())
    assert saved.path == auto.parent / G.KEEP_NAME
    assert saved.path.read_bytes() == b"HOI4txt\nthe harness's save\n"
    assert auto.read_bytes() == b"HOI4txt\nthe person's own autosave\n"
    assert auto.stat().st_mtime_ns == OLD_NS
    # nothing else left behind, and nothing new in the load list but the one harness file
    assert sorted(p.name for p in auto.parent.iterdir()) == ["autosave.hoi4", G.KEEP_NAME]


def test_1090_a_genuine_autosave_written_meanwhile_is_never_replaced_by_the_older_copy(
        tmp_path, monkeypatch):
    auto = _person_save(tmp_path)
    real_copy = G.shutil.copyfile

    def copy_then_the_game_autosaves(src, dst):
        real_copy(src, dst)
        if str(dst).endswith(G.KEEP_NAME + ".tmp"):
            # between taking our copy and putting the person's back, the game writes its own
            Path(src).write_bytes(b"HOI4txt\nthe game's own newer autosave, longer\n")

    monkeypatch.setattr(G.shutil, "copyfile", copy_then_the_game_autosaves)
    saved = G.guarded(_game(auto), autosave=auto, person=True, **_fast())
    assert saved.path.read_bytes() == b"HOI4txt\nthe harness's save\n"
    assert auto.read_bytes() == b"HOI4txt\nthe game's own newer autosave, longer\n"
    assert sorted(p.name for p in auto.parent.iterdir()) == ["autosave.hoi4", G.KEEP_NAME]


def test_1090_no_previous_autosave_leaves_none_behind(tmp_path):
    folder = tmp_path / "save games"
    folder.mkdir()
    auto = folder / "autosave.hoi4"
    saved = G.guarded(_game(auto), autosave=auto, person=True, **_fast())
    assert saved.path.read_bytes() == b"HOI4txt\nthe harness's save\n"
    assert not auto.exists()


def test_1090_two_posting_at_once_are_one_at_a_time_and_both_put_back(tmp_path):
    auto = _person_save(tmp_path)
    inside, worst, gate = [0], [0], threading.Lock()

    def post_of(n):
        def post():
            with gate:
                inside[0] += 1
                worst[0] = max(worst[0], inside[0])
            auto.write_bytes(b"HOI4txt\nharness save %d\n" % n)
            return True
        return post

    def sleep(_s):
        threading.Event().wait(0.01)

    def done_post(n):
        out = G.guarded(post_of(n), autosave=auto, person=True, wait_s=5, sleep=sleep)
        with gate:
            inside[0] -= 1
        return out

    results = [None, None]
    threads = [threading.Thread(target=lambda i=i: results.__setitem__(i, done_post(i))) for i in (0, 1)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert worst[0] == 1                                        # never two saves at once
    assert all(r is not None and r.path is not None for r in results)
    assert auto.read_bytes() == b"HOI4txt\nthe person's own autosave\n"
    assert auto.stat().st_mtime_ns == OLD_NS


def test_1090_a_crash_between_post_and_put_back_is_recovered_only_when_provably_ours(tmp_path):
    auto = _person_save(tmp_path)
    copy, record = G._held(auto)
    copy.write_bytes(auto.read_bytes())
    auto.write_bytes(b"HOI4txt\nthe harness's save\n")                # ours, then the crash
    st = auto.stat()
    record.write_text(json.dumps({"had": True, "mtime_ns": OLD_NS,
                                  "ours": [st.st_mtime_ns, st.st_size]}), encoding="utf-8")
    G.configure(auto, person=True)
    assert auto.read_bytes() == b"HOI4txt\nthe person's own autosave\n"
    assert auto.stat().st_mtime_ns == OLD_NS
    assert not copy.exists() and not record.exists()

    # ours not yet recorded (crashed before the save was seen whole): the file is left alone
    copy.write_bytes(b"HOI4txt\nold\n")
    record.write_text(json.dumps({"had": True, "mtime_ns": OLD_NS, "ours": None}), encoding="utf-8")
    auto.write_bytes(b"HOI4txt\nperhaps the game's own\n")
    G.configure(auto, person=True)
    assert auto.read_bytes() == b"HOI4txt\nperhaps the game's own\n"
    assert not copy.exists() and not record.exists()
    G.configure(None, person=False)


def test_1090_a_lock_left_by_a_dead_process_is_taken_over(tmp_path, monkeypatch):
    auto = _person_save(tmp_path)
    (auto.parent / G.LOCK_NAME).write_text("999999", encoding="utf-8")
    monkeypatch.setattr(G, "_pid_alive", lambda pid: False)
    saved = G.guarded(_game(auto), autosave=auto, person=True, **_fast())
    assert saved.path is not None and not (auto.parent / G.LOCK_NAME).exists()


def test_1090_nobody_playing_posts_straight_through(tmp_path):
    auto = _person_save(tmp_path)
    saved = G.guarded(_game(auto), autosave=auto, person=False, **_fast())
    assert saved.path == auto and auto.read_bytes() == b"HOI4txt\nthe harness's save\n"
    assert not (auto.parent / G.KEEP_NAME).exists()


# --- every CAutosave post goes through the guard -------------------------------------------------

#: (file, function) that build the post and hand it to a guarded caller, with that caller.
HANDED_ON = {("cli.py", "_fresh_save"): "fresh_save.FreshSave.request -> save_guard.guarded"}
_SAVE_NAMES = {"SAVE", "SAVE_COMMAND"}
_MAYBE = re.compile(r"\bSAVE(_COMMAND)?\b|CAutosave")


def _save_posts(tree):
    parents = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[child] = node
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
        if "post" not in name and name != "recipe_for":
            continue
        args = list(node.args) + [k.value for k in node.keywords]
        if not any((isinstance(a, ast.Name) and a.id in _SAVE_NAMES)
                   or (isinstance(a, ast.Constant) and a.value == "CAutosave") for a in args):
            continue
        yield node, parents


def _guarded(node, parents) -> tuple[bool, list[str]]:
    """Whether the post is inside a save_guard call, and the functions it is in, innermost first."""
    fns: list[str] = []
    while node in parents:
        node = parents[node]
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and isinstance(node.func.value, ast.Name) and node.func.value.id == "save_guard":
            return True, fns
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            fns.append(node.name)
    return False, fns


def test_1090_every_cautosave_post_in_src_goes_through_the_guard():
    found, bad = 0, []
    for path in sorted(SRC.rglob("*.py")):
        if path.name == "save_guard.py":
            continue
        text = path.read_text(encoding="utf-8")
        if not _MAYBE.search(text):
            continue                  # parsing every file is slow; a post needs one of these words
        tree = ast.parse(text)
        for node, parents in _save_posts(tree):
            found += 1
            ok, fns = _guarded(node, parents)
            if not ok and not any((path.name, fn) in HANDED_ON for fn in fns):
                bad.append(f"{path.relative_to(SRC)}:{node.lineno} ({'.'.join(reversed(fns))})")
    assert found >= 5          # clock, deskcmd, prodcmd, micro tactical, cli's fresh save
    assert bad == [], "a CAutosave post that does not go through save_guard.guarded: " + ", ".join(bad)
    src = (SRC / "fresh_save.py").read_text(encoding="utf-8")
    assert "save_guard.guarded(" in src.split("def request", 1)[1]


def test_1090_the_routes_read_the_guarded_save():
    """prodcmd and deskcmd read the path the guard gives (the harness's copy with a person)."""
    for name in ("prodcmd.py", "deskcmd.py"):
        text = (SRC / name).read_text(encoding="utf-8")
        assert "saved.path.read_text(" in text, name


@pytest.fixture(autouse=True)
def _reset():
    yield
    G.configure(None, person=False)
