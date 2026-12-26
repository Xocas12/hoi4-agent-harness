"""#707 (the build cache): the command DLL is rebuilt when cmdmap.py changes, and a build cut
short leaves nothing behind that a later run would load.

gen_signatures.py derives every address in signatures.h through hoi4_harness.cmdmap, but the
cache key hashed only the executable's size and time, llmb_cmd.c and gen_signatures.py.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from hoi4_harness import cmdchannel, cmdmap


def _rig(tmp_path, monkeypatch):
    exe = tmp_path / "hoi4.exe"
    exe.write_bytes(b"MZ")
    source = tmp_path / "source"
    source.mkdir()
    for name in ("llmb_cmd.c", "gen_signatures.py", "build.py"):
        (source / name).write_text(name, encoding="utf-8")
    fake_map = tmp_path / "cmdmap.py"
    fake_map.write_text("RVA = 1", encoding="utf-8")
    monkeypatch.setattr(cmdchannel, "DLL_SOURCE", source)
    monkeypatch.setattr(cmdchannel, "dll_sources", lambda: [source / "llmb_cmd.c",
                                                           source / "gen_signatures.py",
                                                           source / "build.py", fake_map],
                        raising=False)       # absent before the fix: the old key is then tested
    builds = []

    def run(argv, **kwargs):
        out = Path(argv[argv.index("--out") + 1])
        out.mkdir(parents=True, exist_ok=True)
        (out / "llmb_cmd.dll").write_bytes(b"dll %d" % len(builds))
        builds.append(out)
        return SimpleNamespace(returncode=0)

    return exe, fake_map, builds, run


def test_707_the_real_key_covers_cmdmap_and_the_build_script():
    names = {path.name for path in cmdchannel.dll_sources()}
    assert names == {"llmb_cmd.c", "gen_signatures.py", "build.py", "cmdmap.py"}
    assert Path(cmdmap.__file__) in cmdchannel.dll_sources()
    assert all(path.is_file() for path in cmdchannel.dll_sources())


def test_707_a_change_to_cmdmap_alone_rebuilds_the_dll(tmp_path, monkeypatch):
    exe, fake_map, builds, run = _rig(tmp_path, monkeypatch)
    first = cmdchannel.build_dll(exe, tmp_path / "root", run=run)
    again = cmdchannel.build_dll(exe, tmp_path / "root", run=run)
    assert first == again and first.is_file() and len(builds) == 1          # cached
    fake_map.write_text("RVA = 2", encoding="utf-8")                        # a derivation fixed
    rebuilt = cmdchannel.build_dll(exe, tmp_path / "root", run=run)
    assert len(builds) == 2 and rebuilt != first and rebuilt.is_file()


def test_707_a_build_cut_short_leaves_no_dll_to_reuse(tmp_path, monkeypatch):
    exe, _map, builds, run = _rig(tmp_path, monkeypatch)

    def cut_short(argv, **kwargs):
        out = Path(argv[argv.index("--out") + 1])
        out.mkdir(parents=True, exist_ok=True)
        (out / "llmb_cmd.dll").write_bytes(b"half")                         # the linker was killed
        return SimpleNamespace(returncode=1)

    root = tmp_path / "root"
    assert cmdchannel.build_dll(exe, root, run=cut_short) is None
    assert not list(root.rglob("llmb_cmd.dll"))
    built = cmdchannel.build_dll(exe, root, run=run)                        # the next run builds
    assert built is not None and built.read_bytes() == b"dll 0" and len(builds) == 1
    assert [p.name for p in (root / "cmd_dll").iterdir()] == [built.parent.name]
