"""#1053: a ready-made command DLL ships with the package and is used only for its own hoi4.exe."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

from hoi4_harness import cmdchannel, shipped_dll
from llmb_cc import require_cc, under_ci

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _manifest(folder: Path) -> dict:
    return json.loads((folder / shipped_dll.MANIFEST).read_text(encoding="utf-8"))


def _shipped(root: Path, exe: Path, changes: dict | None = None) -> Path:
    """A shipped folder built for ``exe``, its manifest true unless ``changes`` says otherwise."""
    dll = b"MZ ready-made"
    folder = root / "9.9"
    folder.mkdir(parents=True)
    (folder / shipped_dll.DLL).write_bytes(dll)
    manifest = {"game_version": "9.9",
                "exe": {"size": exe.stat().st_size, "sha256": shipped_dll.file_sha256(exe)},
                "dll_sha256": hashlib.sha256(dll).hexdigest(),
                "sources": shipped_dll.source_hashes()}
    manifest.update(changes or {})
    (folder / shipped_dll.MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")
    return folder


@pytest.fixture
def exe(tmp_path):
    path = tmp_path / "game" / "hoi4.exe"
    path.parent.mkdir()
    path.write_bytes(b"MZ the game")
    return path


def test_1053_the_package_has_a_dll_built_from_the_sources_beside_it():
    """Fails in CI when anyone edits the DLL's sources without running scripts/ship_command_dll.py."""
    shipped = shipped_dll.entries()
    assert shipped, "no ready-made DLL in the package"
    for folder, manifest in shipped:
        assert shipped_dll.stale(folder, manifest) is None, (
            f"{folder.name}: {shipped_dll.stale(folder, manifest)}. Run python scripts/ship_command_dll.py")
        assert folder.name == manifest["game_version"]
        assert (folder / "signatures.h").is_file()
        assert manifest["compiler"].startswith("clang version")


@pytest.mark.skipif(sys.platform != "win32", reason="the pinned llvm-mingw is the Windows CI job's")
def test_1053_the_shipped_dll_is_the_one_its_source_compiles_to(tmp_path):
    cc = require_cc()
    version = subprocess.run([cc, "--version"], capture_output=True, text=True).stdout.splitlines()[0]
    import importlib.util

    spec = importlib.util.spec_from_file_location("llmb_dll_build", cmdchannel.DLL_SOURCE / "build.py")
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    for folder, manifest in shipped_dll.entries():
        if version != manifest["compiler"]:
            if under_ci():
                pytest.fail(f"CI's compiler ({version}) is not the one the DLL was shipped with "
                            f"({manifest['compiler']}): pin it in ci.yml and re-ship together")
            pytest.skip("this compiler is not the one the DLL was shipped with")
        out = tmp_path / folder.name / "llmb_cmd.dll"
        out.parent.mkdir()
        done = subprocess.run(build.compile_command(cc, folder, out, ("-Werror",)),
                              capture_output=True, text=True)
        assert done.returncode == 0, done.stderr
        assert out.read_bytes() == (folder / shipped_dll.DLL).read_bytes()


def test_1053_the_matching_game_gets_a_copy_and_no_compiler_is_asked(tmp_path, exe, monkeypatch):
    root = tmp_path / "shipped"
    _shipped(root, exe)
    monkeypatch.setattr(shipped_dll, "SHIPPED", root)

    def no_build(*a, **k):
        raise AssertionError("the compiler must not run")

    got = cmdchannel.build_dll(exe, tmp_path / "runs", run=no_build)
    assert got is not None and got.read_bytes() == b"MZ ready-made"
    assert (tmp_path / "runs") in got.parents                       # never loaded from the package
    assert cmdchannel.build_dll(exe, tmp_path / "runs", run=no_build) == got


@pytest.mark.parametrize("case, words", [
    ({"exe": {"size": 11, "sha256": "0" * 64}}, "another build"),
    ({"dll_sha256": "0" * 64}, "not the one its manifest names"),
    ({"sources": {"llmb_cmd.c": "0" * 64}}, "older than its source"),
])
def test_1053_another_build_or_a_stale_or_damaged_dll_is_refused(tmp_path, exe, case, words):
    root = tmp_path / "shipped"
    _shipped(root, exe, case)
    dll, why = shipped_dll.find(exe, root)
    assert dll is None and words in why
    assert shipped_dll.install(exe, tmp_path / "runs", root) is None
    assert not (tmp_path / "runs").exists()


def test_1053_no_match_and_no_compiler_is_one_line_that_says_both(tmp_path, exe, monkeypatch):
    from hoi4_harness import cli

    monkeypatch.setattr(cmdchannel, "build_dll", lambda exe, root: None)
    monkeypatch.setattr(cmdchannel, "compiler", lambda environ=None: None)
    said: list[str] = []
    assert cli._DllBuild("build", exe.parent, tmp_path / "runs", said.append, True).result() is None
    lines = [line for line in said if line.startswith("Command DLL: could not be built: ")]
    assert len(lines) == 1
    assert "ready-made DLL" in lines[0] and "no C compiler" in lines[0]
