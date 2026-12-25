"""The memory channel off Windows (#470): the node layouts, the Linux and macOS process
objects, the refusals, the probe.

Faked: FakeGame laid out in each layout (the whole locate, self-check and post path), a fake
/proc, a fake Mach api. Real, where the runner is that OS: a child's memory read and written
through /proc/<pid>/mem on Linux, and the task port asked for on macOS (granted or refused,
either is checked). No game is involved anywhere; the game's own layout is the live probe's
question (docs/platforms.md, probe 3).
"""

from __future__ import annotations

import argparse
import json
import os
import struct
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from hoi4_harness import fakememgame, memchannel, varnodes
from hoi4_harness.fakememgame import FakeGame
from hoi4_harness.plat import commands, launch_shim, memory, memprobe, process, report
from memgame_helpers import channel, ready

OTHERS = [varnodes.LIBSTDCXX, varnodes.LIBCXX, varnodes.LIBCXX_ALT]
real_linux = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="needs a Linux kernel")
real_macos = pytest.mark.skipif(sys.platform != "darwin", reason="needs macOS")
posix = pytest.mark.skipif(not hasattr(os, "pread"), reason="needs os.pread")
SRC = str(Path(memory.__file__).resolve().parents[2])


@pytest.fixture
def laid_out(monkeypatch):
    def use(layout):
        monkeypatch.setattr(fakememgame, "LAYOUT", layout)
    return use


# --- the layouts ---------------------------------------------------------------------------------


def test_470_the_measured_windows_layout_is_what_it_was():
    """Windows must not change: the MSVC layout's bytes are the pattern the channel always
    searched for, and a process that names no layout gets MSVC."""
    for name in ("llmb_mb_beacon", "x", "fifteen_chars_xx"[:15]):
        assert varnodes.MSVC.header_bytes(name, 0x1000) == varnodes.node_pattern(name)
    assert varnodes.layout_of(object()) is varnodes.MSVC
    assert fakememgame.LAYOUT is None and fakememgame.header_size() == 32


@pytest.mark.parametrize("layout", list(varnodes.LAYOUTS.values()), ids=lambda x: x.name)
def test_470_a_layout_matches_its_own_bytes_and_nothing_near_them(layout):
    at = 0x7F00_0000_1000
    raw = b"llmb_mb_op"
    good = layout.header_bytes("llmb_mb_op", at)
    assert len(good) == layout.header and layout.matches(good, 0, at, raw)
    assert not layout.matches(good, 0, at, b"llmb_mb_o")            # a prefix of the name
    assert not layout.matches(layout.header_bytes("llmb_mb_op2", at), 0, at, raw)   # a longer name
    wrong_size = bytearray(good)
    wrong_size[layout.size_at] ^= 1
    assert not layout.matches(bytes(wrong_size), 0, at, raw)
    if layout.ptr_at is not None:                 # libstdc++: a copy elsewhere points elsewhere
        assert not layout.matches(good, 0, at + 64, raw)
    assert varnodes.NodeLayout.from_json(json.loads(json.dumps(layout.to_json()))) == layout


def test_470_the_layouts_do_not_take_each_other_for_a_node():
    """A probe that tries every layout must not have two pass on the same bytes."""
    at = 0x5000
    for made in varnodes.LAYOUTS.values():
        data = made.header_bytes("llmb_mb_beacon", at) + bytes(16)
        for other in varnodes.LAYOUTS.values():
            if other is not made:
                assert not other.matches(data, 0, at, b"llmb_mb_beacon"), (made.name, other.name)


@pytest.mark.parametrize("layout", OTHERS, ids=lambda x: x.name)
def test_470_the_whole_channel_works_over_each_layout(layout, laid_out, tmp_path):
    """Locate, self-check, echo and 30 posts against the mod's own script, with the fake's
    memory laid out as that C++ library lays out a string; writes touch only the found cells."""
    laid_out(layout)
    game = FakeGame(("SOV", "GER"), seed=7, rate=2.0)
    assert game.mem.layout is layout
    game.advance(3)
    ch = channel(game, run_dir=tmp_path)
    ready(game, ch)
    assert ch.cells == game.cells("SOV") and ch.scale == 100000
    assert game.decoy_nodes and not set(game.decoy_nodes) & set(ch.cells.values())
    for i in range(30):
        ack = ch.post(1, [500 + i])
        assert isinstance(ack, memchannel.Ack) and ack.ok == 1 and ack.args[0] == 500 + i
    assert {address for address, _ in game.mem.writes} <= set(game.cells("SOV").values())
    for name, addr in game.cells("SOV").items():
        assert varnodes.guard(game.mem, addr, name) is not None
        assert varnodes.guard(game.mem, addr + 8, name) is None


PAIRS = [(a, b) for a in varnodes.LAYOUTS.values() for b in varnodes.LAYOUTS.values() if a is not b]


@pytest.mark.parametrize("has,assumed", PAIRS, ids=lambda x: x.name)
def test_470_the_wrong_layout_finds_nothing_and_writes_nothing(has, assumed, laid_out):
    """The negative control of the test above, and the safety property: a channel that assumes
    a layout the game does not have finds no beacon, never reaches ready and never writes."""
    laid_out(has)
    game = FakeGame(("SOV",), seed=3, rate=2.0)
    game.advance(3)
    game.mem.layout = assumed
    report = varnodes.locate_mailboxes(game.mem, clock=game.clock(), sleep=game.sleeper())
    assert report.beacons == 0 and report.cells == {}
    ch = channel(game)
    with pytest.raises(AssertionError, match="not done"):
        ready(game, ch, limit_s=120)
    assert game.mem.writes == [] and not ch.ready() and ch.cells == {}


# --- which layout a process gets -----------------------------------------------------------------


def _macho(tmp_path, magic: bytes, cpu: int = 0) -> Path:
    path = tmp_path / f"exe-{magic.hex()}-{cpu}"
    path.write_bytes(magic + struct.pack("<I", cpu) + bytes(64))
    return path


def test_470_the_default_layout_follows_the_platform_and_the_binary(tmp_path):
    assert memory.default_layout("windows") is varnodes.MSVC
    assert memory.default_layout("linux") is varnodes.LIBSTDCXX
    intel = _macho(tmp_path, b"\xcf\xfa\xed\xfe", 0x01000007)
    arm = _macho(tmp_path, b"\xcf\xfa\xed\xfe", 0x0100000C)
    fat = _macho(tmp_path, b"\xca\xfe\xba\xbe")
    assert memory.macho_arch(intel) == "x86_64" and memory.macho_arch(arm) == "arm64"
    assert memory.macho_arch(fat) == "universal" and memory.macho_arch(tmp_path / "none") is None
    assert memory.default_layout("macos", intel, machine="arm64") is varnodes.LIBCXX   # Rosetta
    assert memory.default_layout("macos", arm, machine="arm64") is varnodes.LIBCXX_ALT
    assert memory.default_layout("macos", fat, machine="arm64") is varnodes.LIBCXX_ALT
    assert memory.default_layout("macos", fat, machine="x86_64") is varnodes.LIBCXX


def test_470_layout_for_takes_the_env_then_the_saved_probe_then_the_default(tmp_path):
    exe = tmp_path / "hoi4"
    exe.write_bytes(b"x" * 100)
    home = tmp_path / "home"
    assert memory.layout_for(exe, "linux", {}, home) is varnodes.LIBSTDCXX
    saved = memory.save_layout(varnodes.LIBCXX, exe, home)
    assert saved == home / "node-layout.json"
    assert memory.layout_for(exe, "linux", {}, home) == varnodes.LIBCXX
    exe.write_bytes(b"x" * 101)                           # the game was updated: probe again
    assert memory.layout_for(exe, "linux", {}, home) is varnodes.LIBSTDCXX
    assert memory.layout_for(exe, "linux", {"HOI4_NODE_LAYOUT": "libcxx-alt"}, home) is varnodes.LIBCXX_ALT
    custom = varnodes.NodeLayout("mine", 40, 8, 0, "u64", 23)
    described = tmp_path / "mine.json"
    described.write_text(json.dumps(custom.to_json()), encoding="utf-8")
    assert memory.layout_for(exe, "linux", {"HOI4_NODE_LAYOUT": str(described)}, home) == custom
    with pytest.raises(memchannel.ChannelError, match="not a known layout"):
        memory.layout_for(exe, "linux", {"HOI4_NODE_LAYOUT": "msvcc"}, home)


def test_470_a_custom_layout_from_json_drives_the_channel(laid_out):
    """Data-driven: a layout nobody wrote code for, described as JSON, finds its nodes."""
    custom = varnodes.NodeLayout.from_json(
        {"name": "mine", "header": 40, "name_at": 8, "size_at": 0, "size_kind": "u64", "room": 23})
    laid_out(custom)
    game = FakeGame(("SOV",), seed=13, rate=2.0)
    game.advance(3)
    ch = channel(game)
    ready(game, ch)
    assert ch.cells == game.cells("SOV")
    assert isinstance(ch.post(1, [7]), memchannel.Ack)


def test_470_a_described_layout_is_checked_before_it_is_used(tmp_path):
    good = {"name": "mine", "header": 40, "name_at": 8, "size_at": 0, "size_kind": "u64", "room": 23}
    varnodes.NodeLayout.from_json(good)
    for bad in ({"size_kind": "u16"}, {"size_at": -1}, {"size_at": 36}, {"header": 44}, {"room": 32},
                {"ptr_at": 40}, {"cap_at": -8}, {"name_at": -1}):
        with pytest.raises(ValueError):
            varnodes.NodeLayout.from_json({**good, **bad})
    described = tmp_path / "bad.json"
    described.write_text(json.dumps({**good, "size_at": 99}), encoding="utf-8")
    with pytest.raises(memchannel.ChannelError, match="not a known layout"):
        memory.layout_for(None, "linux", {"HOI4_NODE_LAYOUT": str(described)}, tmp_path)
    for layout in varnodes.LAYOUTS.values():
        layout.check()


def test_470_linux_takes_the_layout_of_the_library_the_game_has_mapped(tmp_path, monkeypatch):
    monkeypatch.delenv("HOI4_NODE_LAYOUT", raising=False)
    monkeypatch.setenv("HOI4_HARNESS_HOME", str(tmp_path / "home"))
    for mapped, want in (("/games/hoi4/libc++.so.1", varnodes.LIBCXX),
                         ("/usr/lib/x86_64-linux-gnu/libstdc++.so.6.0.30", varnodes.LIBSTDCXX),
                         ("/usr/lib/libm.so.6", varnodes.LIBSTDCXX)):
        proc = _fake_proc(tmp_path / want.name / mapped.rsplit("/", 1)[-1])
        maps = proc / "4242" / "maps"
        maps.write_text(maps.read_text() + f"7f00-7f10 r-xp 00000000 08:01 9 {mapped}\n")
        p = memory.LinuxProcess(4242, None, True, proc=proc)
        assert p.layout is want, mapped


# --- Linux: a fake /proc -------------------------------------------------------------------------

MAPS = textwrap.dedent("""\
    55d0c0000000-55d0c0200000 r-xp 00000000 08:01 131 /games/hoi4/hoi4
    55d0c0400000-55d0c0410000 rw-p 00400000 08:01 131 /games/hoi4/hoi4
    55d0c1000000-55d0c1800000 rw-p 00000000 00:00 0 [heap]
    7f0000000000-7f0000100000 rw-p 00000000 00:00 0
    7f0000100000-7f0000200000 ---p 00000000 00:00 0
    7f0000200000-7f0000300000 r--p 00000000 00:00 0
    7f0000300000-7f0000400000 rw-s 00000000 00:01 9 /dev/shm/x
    7f0000400000-7f0000500000 rw-p 00000000 00:00 0 [anon:scudo]
    7ffc00000000-7ffc00021000 rw-p 00000000 00:00 0 [stack]
    ffffffffff600000-ffffffffff601000 --xp 00000000 00:00 0 [vsyscall]
    garbage
    """)


def test_470_maps_keeps_the_private_writable_anonymous_memory_only():
    assert memory.parse_maps(MAPS) == [(0x55D0C1000000, 0x800000), (0x7F0000000000, 0x100000),
                                       (0x7F0000400000, 0x100000)]


def _fake_proc(tmp_path, pid=4242, state="S", start=777, mem=b""):
    root = tmp_path / "proc" / str(pid)
    root.mkdir(parents=True)
    (root / "maps").write_text("1000-3000 rw-p 00000000 00:00 0\n", encoding="utf-8")
    (root / "stat").write_text(f"{pid} (hoi4 (x) y) {state} 1 " + " ".join(["0"] * 17)
                               + f" {start} 0 0\n", encoding="utf-8")
    (root / "mem").write_bytes(bytes(0x1000) + mem.ljust(0x2000, b"\0"))
    return tmp_path / "proc"


@posix
def test_470_linux_process_reads_writes_and_knows_when_the_pid_is_someone_else(tmp_path, monkeypatch):
    monkeypatch.setenv("HOI4_NODE_LAYOUT", "libstdcxx")
    proc = _fake_proc(tmp_path, mem=b"hello")
    p = memory.LinuxProcess.open(4242, proc=proc)
    try:
        assert p.layout is varnodes.LIBSTDCXX and p.create_time == 777
        assert p.regions() == [(0x1000, 0x2000)]
        assert p.read(0x1000, 5) == b"hello"
        assert len(p.read(0x2FF0, 64)) == 16                       # runs off the end: short
        p.write(0x1008, b"WXYZ")
        assert p.read(0x1008, 4) == b"WXYZ" and p.alive()
        stat = proc / "4242" / "stat"
        stat.write_text(stat.read_text().replace(" 777 ", " 999 "))  # the pid went to another
        assert not p.alive()
        stat.write_text(stat.read_text().replace(") S ", ") Z "))    # or it is a zombie
        assert not p.alive()
    finally:
        p.close()
    assert p.read(0x1000, 5) == b"" and not p.alive()
    ro = memory.LinuxProcess.open(4242, read_only=True, proc=proc)
    try:
        with pytest.raises(memchannel.ChannelError, match="read-only"):
            ro.write(0x1000, b"x")
    finally:
        ro.close()
    assert (proc / "4242" / "mem").read_bytes()[0x1000:0x1005] == b"hello"   # untouched
    with pytest.raises(memchannel.ChannelError, match="not running"):
        memory.LinuxProcess.open(4243, proc=proc)


def test_470_a_linux_refusal_says_which_setting_and_changes_nothing():
    denied = PermissionError(13, "Permission denied")
    one = memory.linux_refusal(9, 1, denied)
    assert "ptrace_scope is 1" in one and "let play-ai start" in one and "Nothing was changed" in one
    two, three = memory.linux_refusal(9, 2, denied), memory.linux_refusal(9, 3, denied)
    assert "CAP_SYS_PTRACE" in two and "plan path" in two and "nobody at all" in three
    zero = memory.linux_refusal(9, 0, denied)
    assert "same user" in zero and "Flatpak" in zero
    for text in (one, two, three, zero):          # never an instruction to weaken the system
        assert "sudo" not in text and "sysctl" not in text and "setcap" not in text


def test_470_yama_scope_reads_the_setting(tmp_path):
    f = tmp_path / "ptrace_scope"
    assert memory.yama_scope(f) is None
    f.write_text("1\n")
    assert memory.yama_scope(f) == 1
    assert "ptrace_scope" in memory.access_report("linux")[0]


# --- macOS: a fake Mach api ----------------------------------------------------------------------


class FakeMach:
    def __init__(self, code=0, regions=(), image="/Applications/hoi4.app/Contents/MacOS/hoi4"):
        self.code, self.image, self.released, self.writes = code, image, [], []
        self.table = list(regions)                 # (base, bytes, protection, shared)

    def task_for_pid(self, pid):
        return self.code, (0 if self.code else 0x1203)

    def path(self, pid):
        return self.image

    def region(self, task, address):
        for base, data, protection, shared in self.table:
            if base + len(data) > address:
                return base, len(data), protection, shared
        return None

    def read(self, task, address, size):
        for base, data, _, _ in self.table:
            if base <= address and address + size <= base + len(data):
                return bytes(data[address - base:address - base + size])
        return b""                                  # all or nothing, as mach_vm_read_overwrite

    def write(self, task, address, data):
        for base, mem, protection, _ in self.table:
            if base <= address and address + len(data) <= base + len(mem) and protection & 2:
                mem[address - base:address - base + len(data)] = data
                self.writes.append(address)
                return 0
        return 1

    def release(self, task):
        self.released.append(task)


def test_470_mac_process_lists_private_writable_regions_and_reads_short(monkeypatch):
    monkeypatch.setenv("HOI4_NODE_LAYOUT", "libcxx")
    api = FakeMach(regions=[(0x1000, bytearray(0x1000), 1, False),         # read-only
                            (0x4000, bytearray(b"A" * 0x2000), 3, False),  # the heap
                            (0x8000, bytearray(0x1000), 3, True)])         # shared
    p = memory.MacProcess(77, 0x1203, api, False, created=lambda pid: 1700000000.0)
    assert p.layout is varnodes.LIBCXX and p.image.endswith("/hoi4")
    assert p.regions() == [(0x4000, 0x2000)]
    assert p.read(0x4000, 16) == b"A" * 16
    assert p.read(0x5800, 0x1000) == b"A" * 0x800          # into unmapped memory: short, not empty
    p.write(0x4010, b"zz")
    assert p.read(0x4010, 2) == b"zz" and api.writes == [0x4010]
    with pytest.raises(memchannel.ChannelError, match="mach_vm_write"):
        p.write(0x1000, b"x")
    p.close()
    assert api.released == [0x1203] and p.read(0x4000, 4) == b"" and p.regions() == []
    ro = memory.MacProcess(77, 0x1203, api, True, created=lambda pid: 1.0)
    with pytest.raises(memchannel.ChannelError, match="read-only"):
        ro.write(0x4000, b"x")


def test_470_mac_alive_needs_the_same_creation_time(monkeypatch):
    born = {"t": 100.0}
    monkeypatch.setattr(memory, "_mac_alive", lambda pid: True)
    p = memory.MacProcess(77, 5, FakeMach(), False, layout=varnodes.LIBCXX, created=lambda pid: born["t"])
    assert p.alive()
    born["t"] = 200.0
    assert not p.alive()
    born["t"] = None
    assert not p.alive()


def test_470_a_mac_refusal_says_what_macos_wants_and_falls_back(monkeypatch):
    monkeypatch.setattr(memory, "_mac_alive", lambda pid: True)
    with pytest.raises(memchannel.ChannelError) as plain:
        memory.MacProcess.open(77, api=FakeMach(code=5), root=False)
    text = str(plain.value)
    assert "task_for_pid returned 5" in text and "root" in text and "plan path" in text
    assert "asks for neither" in text and "sudo" not in text
    with pytest.raises(memchannel.ChannelError) as rooted:
        memory.MacProcess.open(77, api=FakeMach(code=5), root=True)
    assert "Even root was refused" in str(rooted.value) and "not checked here" in str(rooted.value)
    assert "codesign" in str(rooted.value) and "csrutil status" in str(rooted.value)
    monkeypatch.setattr(memory, "_mac_alive", lambda pid: False)
    with pytest.raises(memchannel.ChannelError, match="not running"):
        memory.MacProcess.open(77, api=FakeMach(code=5), root=False)


# --- the dispatcher and open_game ----------------------------------------------------------------


def test_470_the_opener_is_per_platform_and_windows_keeps_its_own():
    assert memory.opener("windows") == memchannel.WinProcess.open
    assert memory.opener("linux") == memory.LinuxProcess.open
    assert memory.opener("macos") == memory.MacProcess.open


def test_470_open_game_takes_the_platform_opener_and_checks_the_image(tmp_path, monkeypatch):
    monkeypatch.setattr(memchannel, "allowed_pids", lambda files: {4242})
    monkeypatch.setattr(memchannel, "save_is_ironman", lambda save: False)
    monkeypatch.setattr(sys, "platform", "linux")
    seen = []

    class P:
        def __init__(self, image):
            self.image, self.closed = image, False

        def close(self):
            self.closed = True

    made = {}

    def fake_open(pid, read_only=False):
        seen.append(pid)
        made["p"] = P(made["image"])
        return made["p"]

    monkeypatch.setattr(memory.LinuxProcess, "open", staticmethod(fake_open))
    made["image"] = "/home/u/.steam/steam/steamapps/common/Hearts of Iron IV/hoi4"
    assert memchannel.open_game(4242, pid_files=[tmp_path / "p.json"], save=tmp_path / "s") is made["p"]
    made["image"] = "/usr/bin/python3.12"                      # the pid went to another program
    with pytest.raises(memchannel.Refused, match="python3.12"):
        memchannel.open_game(4242, pid_files=[tmp_path / "p.json"], save=tmp_path / "s")
    assert made["p"].closed and seen == [4242, 4242]


def test_470_platform_report_has_a_memory_section(monkeypatch, tmp_path):
    for osname, needle in (("linux", "ptrace_scope"), ("macos", "root or a debugger-entitled"),
                           ("windows", "ReadProcessMemory")):
        lines = report.SECTIONS["memory"]({"os": osname, "executable": None})["lines"]
        assert needle in lines[0], lines
        assert "node layout" in lines[1]
    assert "mem-probe" in report.SECTIONS["memory"]({"os": "linux", "executable": None})["lines"][1]


# --- the probe -----------------------------------------------------------------------------------


@pytest.mark.parametrize("layout", OTHERS, ids=lambda x: x.name)
def test_470_the_probe_names_the_layout_the_game_has_and_writes_nothing(layout, laid_out):
    laid_out(layout)
    game = FakeGame(("SOV", "GER"), seed=21, rate=2.0)
    game.advance(3)
    game.mem.layout = varnodes.MSVC                   # what the process object assumed
    result = memprobe.probe(game.mem, locate=lambda proc, **kw: varnodes.locate_mailboxes(
        proc, clock=game.clock(), sleep=game.sleeper(), **kw))
    assert result["passing"] == [layout.name], result
    assert result["layouts"][layout.name]["slots_found"] and game.mem.writes == []
    assert game.mem.layout is varnodes.MSVC           # put back
    text = "\n".join(memprobe.render(result, "msvc"))
    assert f"layout: {layout.name}" in text and "NOT the platform default" in text


def test_470_the_dump_shows_the_bytes_around_the_name_for_an_unknown_layout(laid_out):
    odd = varnodes.NodeLayout("odd", 48, 16, 8, "u64", 23, ptr_at=0)
    laid_out(odd)
    game = FakeGame(("SOV",), seed=2, rate=2.0)
    game.advance(3)
    game.mem.layout = varnodes.MSVC
    result = memprobe.probe(game.mem, locate=lambda proc, **kw: varnodes.locate_mailboxes(
        proc, clock=game.clock(), sleep=game.sleeper(), **kw))
    assert result["passing"] == []
    assert "no known layout" in "\n".join(memprobe.render(result, "libstdcxx"))
    rows = memprobe.dump(game.mem)
    assert rows
    beacon = game.cells("SOV")[varnodes.BEACON]
    row = next(r for r in rows if int(r["name_at"], 16) == beacon - 48 + 16)
    words = {w["offset"]: w for w in row["words"]}
    assert words[-16]["points_at_name"]                       # the pointer, 16 bytes before the name
    assert words[-8]["int"] == len(varnodes.BEACON)           # the size
    assert words[32]["beacon_at"] == 100000                   # the value, 32 after: header 48
    assert game.mem.writes == []


def test_470_the_mem_probe_command_reports_saves_and_refuses_politely(laid_out, tmp_path, monkeypatch):
    monkeypatch.setenv("HOI4_HARNESS_HOME", str(tmp_path / "home"))
    laid_out(varnodes.LIBCXX)
    game = FakeGame(("SOV",), seed=5, rate=2.0)
    game.advance(3)
    exe = tmp_path / "hoi4"
    exe.write_bytes(b"\x7fELF" + bytes(60))
    game.mem.image = str(exe)
    monkeypatch.setattr(memprobe.varnodes, "locate_mailboxes", varnodes.locate_mailboxes)
    real = memprobe.probe
    monkeypatch.setattr(memprobe, "probe", lambda proc: real(proc, locate=lambda p, **kw: (
        varnodes.locate_mailboxes(p, clock=game.clock(), sleep=game.sleeper(), **kw))))
    out: list[str] = []
    args = argparse.Namespace(pid=None, save=True, dump=False, json=False)
    code = commands.cmd_mem_probe(args, opener=lambda pid, read_only=False: game.mem,
                                  games=lambda: [(11, 5.0), (12, 9.0)], out=out.append)
    text = "\n".join(out)
    assert code == 0 and "PID 12" in text and "layout: libcxx" in text and "saved:" in text
    assert memory.layout_for(exe, "linux", {}) == varnodes.LIBCXX and game.mem.writes == []

    def refuse(pid, read_only=False):
        assert read_only
        raise memchannel.ChannelError(memory.linux_refusal(pid, 1))

    out.clear()
    assert commands.cmd_mem_probe(args, opener=refuse, games=lambda: [(11, 5.0)], out=out.append) == 3
    assert "ptrace_scope is 1" in out[0]
    out.clear()
    assert commands.cmd_mem_probe(args, opener=refuse, games=lambda: [], out=out.append) == 2
    assert "no running game" in out[0]


def test_470_any_reader_is_only_on_request_and_only_on_linux(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    (game / "hoi4").write_bytes(b"\x7fELF")
    plain = process.launch_command(game, ["-x"], tracer_pid=55, osname="linux", environ={})
    asked = process.launch_command(game, ["-x"], tracer_pid=55, osname="linux",
                                   environ={"HOI4_PTRACE_ANY": "1"})
    off = process.launch_command(game, ["-x"], tracer_pid=0, osname="linux",
                                 environ={"HOI4_PTRACE_ANY": "1"})
    (game / "hoi4.app" / "Contents" / "MacOS").mkdir(parents=True)
    (game / "hoi4.app" / "Contents" / "MacOS" / "hoi4").write_bytes(b"x")
    mac = process.launch_command(game, ["-x"], tracer_pid=55, osname="macos",
                                 environ={"HOI4_PTRACE_ANY": "1"})
    assert plain[2] == "55" and asked[2] == "any" and mac[2] == "55"
    assert off[2] == "any"        # the probe run is read-only: no live channel, any reader

    class Libc:
        def __init__(self):
            self.calls = []

        def prctl(self, option, who, *rest):
            self.calls.append((option, getattr(who, "value", who)))
            return 0

    libc = Libc()
    assert launch_shim.allow_tracer("any", libc) is None and launch_shim.allow_tracer(55, libc) is None
    assert libc.calls == [(launch_shim.PR_SET_PTRACER, 2 ** (8 * __import__("ctypes").sizeof(
        __import__("ctypes").c_ulong)) - 1), (launch_shim.PR_SET_PTRACER, 55)]


# --- real kernels --------------------------------------------------------------------------------

CHILD = textwrap.dedent("""
    import ctypes, mmap, struct, sys
    sys.path.insert(0, sys.argv[1])
    from hoi4_harness import varnodes
    layout = varnodes.LAYOUTS[sys.argv[2]]
    m = mmap.mmap(-1, 1 << 16, flags=mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS)
    base = ctypes.addressof(ctypes.c_char.from_buffer(m))
    at = base + 4096 + 8
    node = layout.header_bytes("llmb_mb_op", at) + struct.pack("<q", 4200000)
    m[4096 + 8:4096 + 8 + len(node)] = node
    print(at + layout.header, flush=True)
    sys.stdin.readline()
    print(struct.unpack_from("<q", m, 4096 + 8 + layout.header)[0], flush=True)
    sys.stdin.readline()
""")


def _child(tmp_path, layout):
    script = tmp_path / "child.py"
    script.write_text(CHILD, encoding="utf-8")
    child = subprocess.Popen([sys.executable, str(script), SRC, layout.name], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, text=True)
    return child, int(child.stdout.readline())


def _find_guard_write(proc, cell, layout):
    """The channel's own calls on a real process: find the node by name, guard it, write it."""
    assert any(base <= cell < base + size for base, size in proc.regions())
    found = varnodes.find_nodes(proc, ["llmb_mb_op", "llmb_mb_seq"])
    # libc++'s string has no self-pointer, so the child's own copy of the bytes it wrote (a
    # Python bytes object) can match too: the node asked for must be among the hits
    hits = {n.addr: n.raw for n in found["llmb_mb_op"]}
    assert hits.get(cell) == 4200000 and found["llmb_mb_seq"] == []
    if layout.ptr_at is not None:
        assert list(hits) == [cell]
    assert varnodes.guard(proc, cell, "llmb_mb_op") == 4200000
    assert varnodes.guard(proc, cell, "llmb_mb_ack") is None
    proc.write(cell, struct.pack("<q", 123456789))


@real_linux
@pytest.mark.parametrize("layout", [varnodes.LIBSTDCXX, varnodes.LIBCXX], ids=lambda x: x.name)
def test_470_real_linux_a_childs_memory_is_found_by_name_and_written(tmp_path, layout, monkeypatch):
    monkeypatch.setenv("HOI4_NODE_LAYOUT", layout.name)
    child, cell = _child(tmp_path, layout)
    try:
        proc = memory.LinuxProcess.open(child.pid)
        try:
            assert proc.alive() and Path(proc.image).name.startswith("python")
            _find_guard_write(proc, cell, layout)
            child.stdin.write("\n")
            child.stdin.flush()
            assert int(child.stdout.readline()) == 123456789      # the child sees the write
            ro = memory.LinuxProcess.open(child.pid, read_only=True)
            with pytest.raises(memchannel.ChannelError):
                ro.write(cell, b"12345678")
            ro.close()
        finally:
            child.stdin.close()
            child.wait(timeout=20)
            assert not proc.alive()                               # exited: no longer the game
            proc.close()
    finally:
        child.kill()


SIBLING = textwrap.dedent("""
    import struct, sys
    sys.path.insert(0, sys.argv[1])
    from hoi4_harness import memchannel, varnodes
    from hoi4_harness.plat import memory
    pid, cell = int(sys.argv[2]), int(sys.argv[3])
    try:
        proc = memory.LinuxProcess.open(pid)
    except memchannel.ChannelError as exc:
        print("REFUSED", exc, flush=True)
        sys.exit(0)
    found = varnodes.find_nodes(proc, ["llmb_mb_op"])
    assert [n.addr for n in found["llmb_mb_op"]] == [cell], found
    assert varnodes.guard(proc, cell, "llmb_mb_op") == 4200000
    proc.write(cell, struct.pack("<q", 987654321))
    print("WROTE", flush=True)
""")


@real_linux
@pytest.mark.parametrize("through_shim", [True, False], ids=["shim", "no-shim"])
def test_470_real_linux_a_sibling_reads_and_writes_only_through_the_shim(tmp_path, monkeypatch, through_shim):
    """The live channel's real shape: the reader is not the game's parent but another child of
    play-ai. Under ptrace_scope = 1 it gets in when the game was started through the launch
    shim naming play-ai (this test process), and is refused, with the setting named, when not."""
    scope = memory.yama_scope()
    if scope != 1 and not through_shim:
        pytest.skip(f"ptrace_scope is {scope}: nothing refuses a sibling here")
    if scope in (2, 3):
        pytest.skip(f"ptrace_scope is {scope}: nobody without privilege may read")
    monkeypatch.setenv("HOI4_NODE_LAYOUT", "libstdcxx")
    child_py, sibling_py = tmp_path / "child.py", tmp_path / "sibling.py"
    child_py.write_text(CHILD, encoding="utf-8")
    sibling_py.write_text(SIBLING, encoding="utf-8")
    game = subprocess.Popen([sys.executable, str(process.SHIM), str(os.getpid() if through_shim else 0),
                             sys.executable, str(child_py), SRC, "libstdcxx"],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        cell = int(game.stdout.readline())
        done = subprocess.run([sys.executable, str(sibling_py), SRC, str(game.pid), str(cell)],
                              capture_output=True, text=True, timeout=120)
        assert done.returncode == 0, done.stderr
        game.stdin.write("\n")
        game.stdin.flush()
        seen = int(game.stdout.readline())
        if through_shim:
            assert done.stdout.strip() == "WROTE" and seen == 987654321
        else:
            assert done.stdout.startswith("REFUSED") and "ptrace_scope is 1" in done.stdout
            assert "let play-ai start" in done.stdout and seen == 4200000      # untouched
    finally:
        game.kill()


@real_macos
def test_470_real_macos_the_task_port_is_granted_or_refused_with_the_reason(tmp_path, monkeypatch, capsys):
    """Whatever this Mac decides, the code's answer is checked: granted, the child's memory is
    found by name and written; refused, the error says what macOS wants. The outcome is printed
    (pytest -s, or -rP) so a run on a Mac records which it was."""
    monkeypatch.setenv("HOI4_NODE_LAYOUT", "libcxx")
    child, cell = _child(tmp_path, varnodes.LIBCXX)
    try:
        try:
            proc = memory.MacProcess.open(child.pid)
        except memchannel.ChannelError as exc:
            print(f"task_for_pid as uid {os.geteuid()}: REFUSED: {exc}")
            if os.environ.get("HOI4_REQUIRE_TASK_PORT") == "1":       # the root step of the CI job
                pytest.fail(f"the task port was required and refused: {exc}")
            assert "task_for_pid returned" in str(exc) and "plan path" in str(exc)
            return
        print(f"task_for_pid as uid {os.geteuid()}: GRANTED")
        try:
            assert proc.alive()
            _find_guard_write(proc, cell, varnodes.LIBCXX)
            child.stdin.write("\n")
            child.stdin.flush()
            assert int(child.stdout.readline()) == 123456789
        finally:
            proc.close()
    finally:
        child.kill()
