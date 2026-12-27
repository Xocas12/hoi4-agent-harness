"""The playset's English localisation is read once per process, not once per screen (CPU fix:
the focus and spirits looks and the path choice each re-read all ~600 yml files)."""

from pathlib import Path
from types import SimpleNamespace

from hoi4_harness import pathchoice
from hoi4_harness.spirits import Spirits


def _playset(tmp_path):
    base = tmp_path / "localisation" / "english"
    (base / "replace").mkdir(parents=True)
    (base / "a_l_english.yml").write_text(
        'l_english:\n GER_focus:0 "Base name"\n only_base:0 "Kept"\n twice:0 "First file"\n',
        encoding="utf-8-sig")
    (base / "b_l_english.yml").write_text(
        'l_english:\n twice:0 "Second file"\n', encoding="utf-8-sig")
    (base / "replace" / "r_l_english.yml").write_text(
        'l_english:\n GER_focus:0 "Replaced name"\n', encoding="utf-8-sig")
    files = sorted(base.rglob("*.yml"))
    return SimpleNamespace(game_dir=str(tmp_path), mods=[],
                           layered=lambda folder, pattern="*.txt": files if folder == "localisation" else [])


def test_the_yml_files_are_read_once_across_50_calls(tmp_path, monkeypatch):
    playset = _playset(tmp_path)
    index = SimpleNamespace(playset=playset)
    pathchoice._LOC_CACHE.clear()
    reads = []
    real = Path.read_text

    def counting(self, *args, **kwargs):
        # #527/#508: only this playset's files count. Another thread's read (the process-list
        # poll's /proc reads on Linux, whatever a leftover thread of an earlier test reads on
        # macOS) lands in the same patched method and is not a localisation read.
        if Path(self).is_relative_to(tmp_path):
            reads.append(self.name)
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", counting)
    for n in range(50):
        got = pathchoice._localisation(index, {"GER_focus", f"missing_{n}"})
        assert got == {"GER_focus": "Replaced name"}
    spirits = Spirits(index)
    assert spirits._names(["only_base"])["only_base"] == "Kept"
    assert sorted(reads) == ["a_l_english.yml", "b_l_english.yml", "r_l_english.yml"]


def test_replace_wins_and_otherwise_the_first_definition_holds(tmp_path):
    index = SimpleNamespace(playset=_playset(tmp_path))
    pathchoice._LOC_CACHE.clear()
    got = pathchoice._localisation(index, {"GER_focus", "twice", "only_base", "nowhere"})
    assert got == {"GER_focus": "Replaced name", "twice": "First file", "only_base": "Kept"}


def test_two_playsets_do_not_share_an_entry(tmp_path):
    pathchoice._LOC_CACHE.clear()
    one = SimpleNamespace(playset=_playset(tmp_path / "one"))
    two_dir = tmp_path / "two"
    two = SimpleNamespace(playset=_playset(two_dir))
    (two_dir / "localisation" / "english" / "replace" / "r_l_english.yml").write_text(
        'l_english:\n GER_focus:0 "Other playset"\n', encoding="utf-8-sig")
    assert pathchoice._localisation(one, {"GER_focus"}) == {"GER_focus": "Replaced name"}
    assert pathchoice._localisation(two, {"GER_focus"}) == {"GER_focus": "Other playset"}


def test_527_a_read_by_another_thread_is_not_counted_as_a_localisation_read(tmp_path, monkeypatch):
    """The count is of the playset's files only: a background thread reading some other file
    while the 50 calls run (the macOS and Linux flakes, #527, #508) changes nothing."""
    import threading

    other = tmp_path.parent / f"{tmp_path.name}-elsewhere.txt"
    other.write_text("not localisation", encoding="utf-8")
    stop = threading.Event()

    def poll():
        while not stop.is_set():
            other.read_text(encoding="utf-8")

    thread = threading.Thread(target=poll, daemon=True)
    thread.start()
    try:
        test_the_yml_files_are_read_once_across_50_calls(tmp_path, monkeypatch)
    finally:
        stop.set()
        thread.join(5)
        other.unlink(missing_ok=True)
