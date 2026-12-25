"""The overnight rig's safety plumbing: isolation, the kill list, the real-file guard, window-only
capture and redaction. Nothing here launches HOI4 or touches the real user folder."""

import importlib.util
import io
import json
import sys
from pathlib import Path

import pytest

from hoi4_harness import native
from hoi4_harness.adapters import screen

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "overnight.py"
spec = importlib.util.spec_from_file_location("overnight_safety_under_test", SCRIPT)
ov = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = ov            # dataclasses look their module up while the class is built
spec.loader.exec_module(ov)


# --- launch_isolated ----------------------------------------------------------------------------------

def rig_user(tmp_path) -> Path:
    user = tmp_path / "rig" / "hoi4user"
    user.mkdir(parents=True)
    (user / "dlc_load.json").write_text('{"enabled_mods": []}', encoding="utf-8")
    return user


def test_launch_isolated_passes_userdir_and_never_the_real_folder(tmp_path):
    real = tmp_path / "Documents" / "Paradox Interactive" / "Hearts of Iron IV"
    real.mkdir(parents=True)
    user = rig_user(tmp_path)
    calls = []
    pid = native.launch_isolated(tmp_path / "game", user, ["-continuelastsave"], real_user_dirs=[real],
                                 launch=lambda game, args: calls.append((game, args)) or 4321)
    assert pid == 4321
    (_, args), = calls
    assert args == ["-gdpr-compliant", "-debug_mode", f"-userdir={user.as_posix()}", "-continuelastsave"]


@pytest.mark.parametrize("where", ["same", "inside", "parent"])
def test_launch_isolated_refuses_a_folder_overlapping_the_persons(tmp_path, where):
    real = tmp_path / "Documents" / "Paradox Interactive" / "Hearts of Iron IV"
    real.mkdir(parents=True)
    target = {"same": real, "inside": real / "rig", "parent": real.parent}[where]
    with pytest.raises(native.IsolationError, match="overlaps"):
        native.isolated_args(target, real_user_dirs=[real])


def test_launch_isolated_refuses_spaces_relative_paths_a_second_userdir_and_an_unbuilt_rig(tmp_path):
    with pytest.raises(native.IsolationError, match="whitespace"):
        native.isolated_args(tmp_path / "with space", real_user_dirs=[])
    with pytest.raises(native.IsolationError, match="absolute"):
        native.isolated_args(Path("rel/hoi4user"), real_user_dirs=[])
    with pytest.raises(native.IsolationError, match="second -userdir"):
        native.isolated_args(tmp_path / "u", ["-userdir=C:/x"], real_user_dirs=[])
    with pytest.raises(native.IsolationError, match="no dlc_load.json"):
        native.launch_isolated(tmp_path, tmp_path / "empty", real_user_dirs=[],
                               launch=lambda *a: pytest.fail("launched an unbuilt rig"))


# --- capture_window ------------------------------------------------------------------------------------

class FakeWindows:
    def __init__(self, owners):
        self.owners = owners          # hwnd -> pid

    def is_window(self, hwnd):
        return hwnd in self.owners

    def pid_of(self, hwnd):
        return self.owners.get(hwnd)

    def client_size(self, hwnd):
        return (2, 2)

    def print_window(self, hwnd, width, height):
        # top-down BGRA: red, green / blue, white
        return bytes([0, 0, 255, 255, 0, 255, 0, 255, 255, 0, 0, 255, 255, 255, 255, 255])


def test_capture_window_refuses_a_handle_of_another_process():
    api = FakeWindows({0x10: 999, 0x20: 4321})
    with pytest.raises(screen.ForeignWindow, match="process 999"):
        screen.capture_window(0x10, allowed_pids=[4321], api=api)
    with pytest.raises(screen.ForeignWindow, match="not a window"):
        screen.capture_window(0x30, allowed_pids=[4321], api=api)
    with pytest.raises(screen.ForeignWindow, match="no allowed"):
        screen.capture_window(0x20, allowed_pids=[], api=api)


def test_capture_window_returns_that_windows_pixels_as_png():
    from PIL import Image

    png = screen.capture_window(0x20, allowed_pids=[4321], api=FakeWindows({0x20: 4321}))
    image = Image.open(io.BytesIO(png)).convert("RGB")
    assert image.size == (2, 2)
    assert [image.getpixel(p) for p in ((0, 0), (1, 0), (0, 1), (1, 1))] == [
        (255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 255)]


# --- the kill list ------------------------------------------------------------------------------------

class ProcessTable:
    """A fake process table: kill() is the only way anything leaves it."""

    def __init__(self, procs):
        self.procs = dict(procs)
        self.killed = []
        self.t = 0.0
        self.cmd = {}

    def image_of(self, pid):
        return self.procs.get(pid)

    def kill(self, pid, tree=False):
        self.killed.append(pid)
        self.procs.pop(pid, None)
        return True

    def clock(self):
        return self.t

    def sleep(self, s):
        self.t += s

    def game_processes(self):
        return [(pid, self.cmd.get(pid, "")) for pid, img in self.procs.items() if img == "hoi4.exe"]


def test_only_recorded_pids_are_killed_and_a_reused_pid_is_left_alone(tmp_path):
    table = ProcessTable({100: "hoi4.exe", 200: "python.exe", 300: "hoi4.exe", 400: "notepad.exe"})
    book = ov.PidBook(tmp_path / "pids.json")
    book.add(100, "game", "hoi4.exe")
    book.add(200, "responder", "python.exe")
    book.add(400, "game", "hoi4.exe")          # recorded as the game, but the PID now belongs to notepad
    result = book.kill_all(table)
    assert table.killed == [100, 200]
    assert 300 in table.procs                  # the person's own hoi4.exe: never in the list
    assert result["reused_not_killed"] == [400] and 400 in table.procs
    statuses = {r["pid"]: r["status"] for r in book.entries()}
    assert statuses == {100: "killed", 200: "killed", 400: "reused-not-killed"}
    assert book.kill_all(table)["killed"] == []          # idempotent


def test_kill_by_role_leaves_the_others(tmp_path):
    table = ProcessTable({100: "hoi4.exe", 200: "python.exe"})
    book = ov.PidBook(tmp_path / "pids.json")
    book.add(100, "game", "hoi4.exe")
    book.add(200, "responder", "python.exe")
    book.kill_all(table, roles=["game"])
    assert table.killed == [100] and book.live("responder")


def test_a_hoi4_is_adopted_only_when_its_command_line_carries_this_rigs_userdir(tmp_path):
    user = tmp_path / "rig" / "hoi4user"
    table = ProcessTable({100: "hoi4.exe", 101: "hoi4.exe", 102: "hoi4.exe"})
    table.cmd = {100: f'"hoi4.exe" -debug_mode -userdir={user.as_posix()}',
                 101: '"hoi4.exe" -debug_mode',
                 102: f'"hoi4.exe" -userdir={(tmp_path / "other").as_posix()}'}
    book = ov.PidBook(tmp_path / "pids.json")
    assert ov.adopt_game_pids(book, table, user) == [100]
    assert ov.adopt_game_pids(book, table, user) == []


# --- the real files -------------------------------------------------------------------------------------

def real_folder(tmp_path) -> Path:
    real = tmp_path / "real"
    real.mkdir()
    (real / "dlc_load.json").write_text('{"enabled_mods": ["mod/ugc_1.mod"]}', encoding="utf-8")
    (real / "settings.txt").write_bytes(b"master_volume=0.000000\r\n")
    (real / "launcher-v2.sqlite").write_bytes(b"SQLite format 3\x00" + bytes(100))
    return real


def test_the_guard_puts_back_a_changed_file_and_reports_it(tmp_path):
    real = real_folder(tmp_path)
    rig = ov.Rig(tmp_path / "rig")
    guard = ov.RealFilesGuard(real, rig)
    hashes = guard.snapshot()
    assert hashes["pdx_settings.txt"] is None and hashes["dlc_load.json"]
    assert guard.verify_and_restore()["unchanged"]
    (real / "dlc_load.json").write_text('{"enabled_mods": ["mod/llm_bridge.mod"]}', encoding="utf-8")
    (real / "pdx_settings.txt").write_text("created", encoding="utf-8")
    out = guard.verify_and_restore()
    assert out["changed"] == ["dlc_load.json", "pdx_settings.txt"] and not out["failed"]
    assert "ugc_1" in (real / "dlc_load.json").read_text(encoding="utf-8")
    assert not (real / "pdx_settings.txt").exists()                     # set aside, not deleted
    assert (real / "pdx_settings.txt.created-by-rig").exists()
    assert guard.verify_and_restore()["unchanged"]


def test_a_second_snapshot_never_takes_a_changed_file_as_the_original(tmp_path):
    real = real_folder(tmp_path)
    rig = ov.Rig(tmp_path / "rig")
    first = ov.RealFilesGuard(real, rig).snapshot()
    (real / "settings.txt").write_bytes(b"changed")
    assert ov.RealFilesGuard(real, rig).snapshot() == first
    assert ov.RealFilesGuard(real, rig).changed() == ["settings.txt"]


def test_the_rig_environment_points_every_harness_file_inside_the_rig(tmp_path):
    rig = ov.Rig(tmp_path / "rig")
    env = rig.env({"ANTHROPIC_API_KEY": "secret", "PATH": "x"})
    assert env["HOI4_USER_DIR"] == str(rig.user)
    assert env["HOI4_HARNESS_HOME"].startswith(str(rig.root))
    assert env["HOI4_CHAT"].startswith(str(rig.root))
    assert "ANTHROPIC_API_KEY" not in env and env["PATH"] == "x"


# --- redaction ---------------------------------------------------------------------------------------

def test_redact_blanks_the_player_field_and_save_header_never_returns_it(tmp_path):
    text = 'HOI4txt\nplayer="GER"\nideology=fascism\n\tplayer = SOV\ndate="1941.5.1.12"\n'
    out = ov.redact(text)
    assert "GER" not in out and "SOV" not in out and "1941.5.1.12" in out
    save = tmp_path / "a.hoi4"
    save.write_text(text, encoding="utf-8")
    head = ov.save_header(save)
    assert head == {"date": (1941, 5, 1, 12), "ironman": False, "text": True}
    assert "GER" not in json.dumps(head)


@pytest.mark.skipif(sys.platform != "win32", reason="GDI is Windows-only")
def test_getdibits_takes_64_bit_handles_on_this_python():
    """No window, no screen: a memory DC and bitmap of our own, read back through the same gdi32
    the capture uses. Without GetDIBits.argtypes a 64-bit handle raised ArgumentError."""
    import ctypes

    api = screen._Win32WindowApi()
    assert len(api.gdi32.GetDIBits.argtypes) == 7
    header = (ctypes.c_uint32 * 10)(40, 4, ctypes.c_uint32(-4).value, 1 | (32 << 16), 0, 0, 0, 0, 0, 0)
    for _ in range(20):
        memory_dc = api.gdi32.CreateCompatibleDC(None)
        bitmap = api.gdi32.CreateCompatibleBitmap(memory_dc, 4, 4)
        old = api.gdi32.SelectObject(memory_dc, bitmap)
        try:
            buffer = ctypes.create_string_buffer(4 * 4 * 4)
            assert api.gdi32.GetDIBits(memory_dc, bitmap, 0, 4, buffer, ctypes.byref(header), 0) == 4
        finally:
            api.gdi32.SelectObject(memory_dc, old)
            api.gdi32.DeleteObject(bitmap)
            api.gdi32.DeleteDC(memory_dc)
