# World file, wired as a view (#16)

The world file (`world_file.py`, design in `docs/world-file-design.md`) is now something the
baked player can open. The module `world_file_view.py` (listed in `hooks.PLUGINS`) adds:

- **view `world`**
  - no id: `INDEX.md`, about 7k characters on a real 1939 game. It has the date, how old the
    log and the save are, the top bar, alerts, what changed since the model last looked, one
    line per file and one per country that matters. Opening it moves the "since you last
    looked" mark (`WorldFile.mark_read`).
  - `id=<file>`: that file. The id can be `world/wars.md`, `wars`, `you/army.md`, `GER` or
    `Germany`; `<file>#2` gives the next page. Pages are 12k characters and a look is capped at
    14k.
  - `id=find:<words>`: every line of every file that contains the words.
- **one header line** (`@government`): the world file exists, the date it is built to, how many
  files it has, and how to open it. The header is written once per save (WorldWatch), so before
  the first build the line only says the build started with this save, and the view says
  whether it is ready.

The existing views (`public`, `spirits`, `focus`, the own-country views) are unchanged; this one
sits beside them.

## Building without blocking the chat

There is one `Builder` per (country, person, save folder), made the first time the view or the
header asks for it. It starts a daemon thread that polls every 30 s and calls
`WorldFile.refresh()` only when the newest save (name, mtime, size) or the size of game.log has
changed since its last pass. A save the game is still writing (`*_temp.hoi4`) does not count.
A look reads what is already built and never waits. Before the
first build finishes, the view answers `status: building` straight away.

Measured on the real 1939 SOV/GER autosave (73 MB, a copy), running at below-normal priority
while the game was running:

- playset index: 6.3 s
- first look: 0.02 s (`building`)
- first build: 99 s (own picture 54 s, public pass 38 s). It produced 138 files, 219,607
  characters, and an index of 6,839 characters.
- a pass with nothing new: 0.00 s (the cache key matched, no refresh).

The tree is written to `$HOI4_WORLD_FILE_DIR/<TAG>-vs-<PLAYER>/`, or by default to
`%LOCALAPPDATA%/hoi4-harness/world/<TAG>-vs-<PLAYER>/`. It never goes in the game's folders.

## Files read

These are all read-only:

- the save folder of the newest save, found as `ViewContext.save_path.parent`
- `<user dir>/logs/game.log` (the LLM Bridge lines)
- the playset (`ViewContext.index.playset`): localisation for country names, plus the map

## The save the log trailed (fixed)

The bug was in `world.newest_save`, not `world_public.newest_save`, which takes the newest
`.hoi4` by mtime and has no date check. `world.newest_save` refused any save dated after the
game date, and the world file and `WorldObserver` take the game date from the last game.log
line. The log's date only moves on a telemetry tick: once a day by default, or every N days
with `--telemetry-hours`. So the new month's autosave was ignored until the next tick.

On the real files, the autosave is dated 1939-11-01 (hour 2) and the last LLM Bridge line in
game.log is 1939-10-31. With the old rule, `newest_save` returned **None** (no save at all). With
the fix it returns the autosave.

The fix: `world.LOG_LAG_DAYS = 31`. A save up to 31 days after the log's date counts as this
moment, which covers the slowest supported cadence (`--telemetry-hours 720`, every 30 days,
`cadence.SLOW_DAYS`) plus a day. A save further ahead is still refused as another, later game
left in the folder (the 11-28 case). The cost of the wider window: after a reload of an earlier
save, an abandoned autosave less than a month ahead is read until the game writes the next one. The INDEX now says "N days newer than
the last log line" instead of "-N days old", and "the newer of the two is right" instead of
"the log is newer". Tests: `tests/test_world_file_view.py::test_a_save_a_few_days_ahead_of_the_log_is_this_moment`
and `::test_the_world_file_reads_the_new_save_before_the_next_log_tick` both fail on the old rule.

## Script keys

None. This feature adds no order and no mod file, so it emits no effect, trigger or
`ai_strategy`.

## Faithfulness

The view shows what `world_file.py` shows: the country's own screens in full, and others as the
game shows them. That means public diplomacy, plus foreign armies, factories and stockpiles
through the intel bands in `intel.py` (exact from 70%, a range from 5%, unknown below). The
plugin adds no data of its own.

## Limits

- The first build of a new save costs 40 to 100 s of one core. At speed 5 the save sections can
  lag one save behind, and the INDEX says how old they are.
- The tree persists across runs with the same tag and opponent. The change log and read mark
  carry over to the next run. When the log or the save is dated before what the last build read
  (a reload, or another campaign of the same pair) the change log starts again; a different
  campaign that is LATER in date still diffs once against the old one. The view only serves a
  tree built in this process.
- The build runs in a thread of the chat's process: while a new save is parsed (40-100 s) it
  shares the GIL with the chat. A log-only pass (the log grows every tick) costs about 2 s every
  30 s poll on the real 1939 save.
- The read mark moves whenever the INDEX is opened through the view. A plan rewrite and a chat
  line share it (design doc, open question 4).
- `WorldFile` and `OwnView` still each parse the save (design doc, open question 1).
