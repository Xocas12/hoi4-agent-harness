"""#685: a Windows CI job builds and runs the command DLL's tests and the Windows-only tests,
and under CI a missing compiler fails those tests instead of skipping them."""

from __future__ import annotations

import importlib.util
import shutil
from pathlib import Path

import pytest

import llmb_cc

ROOT = Path(__file__).resolve().parents[1]
CI_YML = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
DLL_TESTS = ("test_502_event_diplomacy_commands.py", "test_528_unit_commands.py",
             "test_537_order_group_guarded.py", "test_542_validity_wrapper.py",
             "test_709_dll_hardening.py", "test_725_focus_doctrine_commands.py")


def _selector():
    spec = importlib.util.spec_from_file_location("windows_tests",
                                                  ROOT / ".github" / "scripts" / "windows_tests.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _no_compiler(monkeypatch, ci: str | None):
    monkeypatch.delenv("LLMB_CC", raising=False)
    monkeypatch.setattr(shutil, "which", lambda name: None)
    if ci is None:
        monkeypatch.delenv("CI", raising=False)
    else:
        monkeypatch.setenv("CI", ci)


def test_685_under_ci_a_missing_compiler_fails(monkeypatch):
    _no_compiler(monkeypatch, "true")
    with pytest.raises(pytest.fail.Exception, match="no C compiler under CI"):
        llmb_cc.require_cc()


def test_685_off_ci_a_missing_compiler_skips(monkeypatch):
    _no_compiler(monkeypatch, None)
    with pytest.raises(pytest.skip.Exception, match="no C compiler"):
        llmb_cc.require_cc()
    _no_compiler(monkeypatch, "false")
    with pytest.raises(pytest.skip.Exception):
        llmb_cc.require_cc()


def test_685_every_dll_test_goes_through_require_cc():
    for name in DLL_TESTS:
        text = (ROOT / "tests" / name).read_text(encoding="utf-8")
        assert "require_cc()" in text, name
        assert 'pytest.skip("no C compiler' not in text, name
    for path in (ROOT / "tests").glob("test_*.py"):
        text = path.read_text(encoding="utf-8")
        if "--target=x86_64-w64-windows-gnu" in text:
            assert "require_cc()" in text, path.name       # a compile without the helper


def test_685_the_windows_job_runs_the_dll_tests_and_the_windows_only_tests():
    chosen = {p.name for p in _selector().select(ROOT / "tests")}
    assert set(DLL_TESTS) <= chosen
    # the Windows-only files the audit named
    assert {"test_memchannel.py", "test_481_clock_hold.py", "test_324_review.py",
            "test_window_guard.py", "test_ocr.py"} <= chosen
    assert "test_707_dll_build_cache.py" not in chosen          # runs everywhere already


def test_685_ci_has_a_windows_job_with_a_pinned_llvm_mingw():
    job = CI_YML[CI_YML.index("  test-windows:"):]
    job = job[:job.index("\n  agent-smoke:")]
    assert "runs-on: windows-latest" in job
    assert "llvm-mingw-20261215-ucrt-x86_64" in job and "LLVM_MINGW_SHA256:" in job
    assert "mstorsjo/llvm-mingw/releases/download/20261215/" in job
    assert "LLMB_CC=" in job and "GITHUB_ENV" in job
    assert "windows_tests.py" in job and "actions/cache@" in job
