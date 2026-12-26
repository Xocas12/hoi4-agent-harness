"""#707 (the link and the injection): every live PID is tried, newest process first; a refusal by
the DLL is remembered per PID; the injected path block is freed; inject checks what it is told
and refuses off Windows by name. The Win32 calls are fakes: nothing is injected anywhere.
"""

from __future__ import annotations

import ctypes
from pathlib import Path

import pytest

from hoi4_harness import cmdchannel


class _Chan:
    gate = None


def _link(tmp_path, pids, connect, *, started=None, now=None, said=None):
    now = now if now is not None else [0.0]
    return cmdchannel.Link([tmp_path / "pids.json"], lambda: None, tmp_path / "llmb_cmd.dll",
                           log=(said.append if said is not None else None), connect_fn=connect,
                           pids_fn=lambda: pids, clock=lambda: now[0],
                           started_fn=(started.get if started is not None else None))


# --- clause 1: each live pid, newest by creation time first --------------------------------------

def test_707_newest_first_orders_by_creation_time_not_by_pid():
    started = {1200: 2000.0, 9000: 1000.0, 50: None}
    assert cmdchannel.newest_first([9000, 50, 1200], started.get) == [1200, 9000, 50]
    # unknown times: the higher pid first, as before
    assert cmdchannel.newest_first([3, 7], lambda pid: None) == [7, 3]


def test_707_the_link_tries_each_live_pid_newest_by_creation_time_first(tmp_path):
    """The issue's repro: two live rows, the higher pid has exited. The link attaches to the
    other one in the same call instead of trying the dead one alone, forever."""
    calls, made = [], _Chan()

    def connect(pid, **kw):
        calls.append(pid)
        if pid == 9000:
            raise cmdchannel.NotReady(f"OpenProcess({pid}) failed: 87")
        return made

    now = [0.0]
    link = _link(tmp_path, [1200, 9000], connect, started={9000: 2000.0, 1200: 1000.0}, now=now)
    assert link.channel() is made and calls == [9000, 1200] and link.pid == 1200
    assert link.channel() is made and calls == [9000, 1200]       # 9000 waits for retry_s
    now[0] += 60
    assert link.channel() is made and calls == [9000, 1200, 9000]  # the newer is tried again first
    # and by creation time, not pid: the lower pid is the newer process here
    calls.clear()
    link = _link(tmp_path, [1200, 9000], connect, started={9000: 1000.0, 1200: 2000.0})
    assert link.channel() is made and calls == [1200]


# --- clause 2: a False verdict from the DLL is remembered per pid --------------------------------

def test_707_a_refusal_by_the_dll_is_remembered_per_pid(tmp_path):
    calls, made, said, now = [], _Chan(), [], [0.0]
    pids = [13]

    def connect(pid, **kw):
        calls.append(pid)
        if pid == 13:
            raise cmdchannel.DllRefused("llmb_cmd.dll is not usable in PID 13: it refused this game")
        return made

    link = _link(tmp_path, pids, connect, now=now, said=said)
    assert link.channel() is None and calls == [13]
    assert "refused the DLL; not loaded into it again" in said[-1]
    assert 13 in link.refused and "refused this game" in link.error
    for _ in range(5):
        now[0] += 60
        assert link.channel() is None
    assert calls == [13]                                  # never loaded into again
    pids.append(14)                                       # another game: tried
    assert link.channel() is made and calls == [13, 14]
    pids[:] = []                                          # both gone
    assert link.channel() is None
    pids[:] = [13]                                        # a new process reusing the pid
    assert link.channel() is None and calls == [13, 14, 13]


class _Transport:
    """connect()'s transport: what the DLL's log says, as a list of verdicts after each inject."""

    def __init__(self, before, after):
        self.verdict, self.after, self.injected = before, after, 0

    def attach(self): ...

    def fresh(self):
        pass

    def inject(self, dll):
        self.injected += 1
        if self.after != "silent":
            self.verdict = self.after

    def signatures_matched(self):
        return self.verdict

    def send(self, message): ...

    def acks(self):
        return []


def test_707_connect_raises_dll_refused_for_a_false_verdict(tmp_path):
    t = _Transport(None, False)
    with pytest.raises(cmdchannel.DllRefused):
        cmdchannel.connect(5, pid_files=[], save=None, dll=tmp_path / "x.dll", transport=t,
                           wait_s=0.0, sleep=lambda s: None)
    assert t.injected == 1
    # the DLL was already in this process and had refused: a second load logs nothing new
    t = _Transport(False, "silent")
    with pytest.raises(cmdchannel.DllRefused):
        cmdchannel.connect(5, pid_files=[], save=None, dll=tmp_path / "x.dll", transport=t,
                           wait_s=0.0, sleep=lambda s: None)
    # not ready for another reason (nothing logged, nothing before): retried, not remembered
    t = _Transport(None, "silent")
    with pytest.raises(cmdchannel.NotReady) as got:
        cmdchannel.connect(5, pid_files=[], save=None, dll=tmp_path / "x.dll", transport=t,
                           wait_s=0.0, sleep=lambda s: None)
    assert not isinstance(got.value, cmdchannel.DllRefused)


# --- clauses 3 and 4: inject, against a fake kernel32 --------------------------------------------

class _Fn:
    def __init__(self, k, name, impl):
        self.k, self.name, self.impl = k, name, impl
        self.argtypes = self.restype = None

    def __call__(self, *args):
        self.k.calls.append(self.name)
        return self.impl(*args)


class _Kernel32:
    REMOTE, PROC, THREAD = 0x5000, 0x44, 0x88

    def __init__(self, *, write_ok=True, short=False, wait=0, code=0x7FF10000):
        self.calls, self.freed = [], []

        def write(proc, remote, data, n, written):
            written._obj.value = n - 2 if short else n
            return 1 if write_ok else 0

        def exit_code(thread, code_ref):
            code_ref._obj.value = code
            return 1

        impls = {
            "OpenProcess": lambda *a: self.PROC,
            "GetModuleHandleW": lambda name: 0x1000,
            "GetProcAddress": lambda mod, name: 0x2000,
            "VirtualAllocEx": lambda *a: self.REMOTE,
            "VirtualFreeEx": lambda proc, remote, size, kind: self.freed.append((remote, size, kind))
            or 1,
            "WriteProcessMemory": write,
            "CreateRemoteThread": lambda *a: self.THREAD,
            "WaitForSingleObject": lambda thread, ms: wait,
            "GetExitCodeThread": exit_code,
            "CloseHandle": lambda h: 1,
        }
        for name, impl in impls.items():
            setattr(self, name, _Fn(self, name, impl))


def _transport(pid=77):
    t = object.__new__(cmdchannel.WindowsTransport)
    t.pid = pid
    return t


def test_707_inject_frees_the_path_block_after_the_remote_thread_ends():
    k = _Kernel32()
    _transport().inject(Path("C:/x/llmb_cmd.dll"), kernel32=k)
    assert k.freed == [(k.REMOTE, 0, 0x8000)]                 # MEM_RELEASE, size 0
    assert k.calls.index("VirtualFreeEx") > k.calls.index("WaitForSingleObject")
    assert k.calls.count("CloseHandle") == 2                  # the thread and the process


def test_707_a_thread_still_running_keeps_its_path_block():
    k = _Kernel32(wait=0x102)                                 # WAIT_TIMEOUT
    with pytest.raises(cmdchannel.NotReady, match="did not finish"):
        _transport().inject(Path("C:/x/llmb_cmd.dll"), kernel32=k)
    assert k.freed == []                                      # LoadLibraryW may still read it


def test_707_inject_checks_write_process_memory():
    for kw in ({"write_ok": False}, {"short": True}):
        k = _Kernel32(**kw)
        with pytest.raises(cmdchannel.NotReady, match="WriteProcessMemory"):
            _transport().inject(Path("C:/x/llmb_cmd.dll"), kernel32=k)
        assert "CreateRemoteThread" not in k.calls            # no thread on a bad block
        assert k.freed == [(k.REMOTE, 0, 0x8000)]


def test_707_inject_checks_the_remote_threads_exit_code():
    k = _Kernel32(code=0)                                     # LoadLibraryW returned NULL
    with pytest.raises(cmdchannel.NotReady, match="LoadLibraryW.*failed in PID 77"):
        _transport().inject(Path("C:/x/llmb_cmd.dll"), kernel32=k)
    assert k.freed == [(k.REMOTE, 0, 0x8000)]


def test_707_inject_sets_argtypes_on_every_call_it_makes():
    k = _Kernel32()
    _transport().inject(Path("C:/x/llmb_cmd.dll"), kernel32=k)
    for name in set(k.calls):
        fn = getattr(k, name)
        assert fn.argtypes is not None and fn.restype is not None, name
    assert k.CloseHandle.argtypes == (ctypes.c_void_p,)
    assert k.WaitForSingleObject.argtypes == (ctypes.c_void_p, ctypes.c_uint32)
    assert {"WaitForSingleObject", "CloseHandle", "GetExitCodeThread", "VirtualFreeEx"} <= set(k.calls)


def test_707_inject_refuses_off_windows_by_name(monkeypatch):
    monkeypatch.setattr(cmdchannel, "on_windows", lambda: False)
    with pytest.raises(cmdchannel.DllRefused, match="Windows build"):
        _transport().inject(Path("/tmp/llmb_cmd.dll"))
