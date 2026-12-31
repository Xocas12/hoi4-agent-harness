# The live channel: orders into a running game through its memory

`--live-channel` lets an LLM country's mid-game orders take effect without a relaunch. The
`llm_bridge` mod keeps a register file of country variables for each harness country (the
mailbox: `llmb_mb_beacon`, `op`, `a0`..`a7`, `seq`, `ack`, `spare`, plus `h`, `slot`, `on`,
`disc`). The harness finds those variables in hoi4.exe's memory and writes an op into them; each
game hour the mod runs it if `seq` differs from `ack`, logs an `LLMB|v5|mb|ack|...` line and sets
`ack = seq`. Code: `src/hoi4_harness/varnodes.py` (finding), `src/hoi4_harness/memchannel.py`
(the channel), `src/hoi4_harness/responder.py` (`LiveLink`), `scripts/mbprobe.py` (the read-only
probe). Not to be confused with `docs/mailbox.md`, the file mailbox for an outside agent.

Each harness country's values use its `slot`: its position in the slot table, +1. The install
writes the table for every country tag of the playset (`modgen.write_playset_tags`, #703:
`llm_bridge_mb_slots.txt` and `llmb_mb_slots.json` in the installed mod): `modgen.DEFAULT_TAGS`
keep their committed slots 1-112 and every other tag of the game and the enabled mods follows,
sorted, up to 799 slots. The same install writes the directive blocks and the live target table
`ai.targets` for every tag of the playset, so a released or formed nation, or a total
conversion's country, can be a harness country and the target of an order.

## Memory layout (measured 2026-12-18)

Measured on the running 12-18 game (pid 39488, GER slot 1, HAI slot 64) with a process handle
opened `PROCESS_VM_READ | PROCESS_QUERY_INFORMATION` only. Nothing was written.

- **Every script variable is a heap node that carries its own name.** The node holds an MSVC
  `std::string` with the name inline (a 16-byte buffer, then the size as u64, then the capacity
  as u64 = 15), followed by the value. The name starts at value - 32, its size is at value - 16,
  the capacity at value - 8. Every `llmb_mb_*` name is 15 characters or fewer, so all are inline.
  Measured bytes at the GER beacon's value - 32:
  `6c6c6d625f6d625f626561636f6e0000 0e00000000000000 0f00000000000000 8060675017000000`
  ("llmb_mb_beacon", 14, 15, 1001332 x 100000).
- **The value is an int64 at scale 100000, 8-byte aligned, in private read-write memory.** A
  differential scan found exactly one cell following the logged beacon, at `0x1e7f31f2cd8`, with
  zero difference over 12 reads; it kept its address for more than 30 minutes.
- **The 12-17 search could not have worked.** It looked for the values as i32 x1000, i64 x1000,
  f32 and f64. Two probe scans (8.13 GB of all readable memory at natural alignment in nine
  encodings, and 8.56 GB of i32/i64 x1000 at every byte offset) found 723 and 410 candidates, and
  none followed the beacon. A 4-byte write, which the old code made, would also have corrupted an
  8-byte cell.
- **Each country's mailbox nodes sit next to its beacon node, one per name.** All 16 other names
  were within -1,104..+22,560 bytes of the GER beacon and -1,152..+4,224 bytes of the HAI beacon.
  Elsewhere the names occur many times (50,070 copies of `llmb_mb_a1`, 60,274 of `llmb_mb_ok`,
  6 to 234 for the rest): script parse copies, a few of them with the full 32-byte header, none
  near a live beacon.
- **The two countries' mailboxes were about 1.2 GB apart** (`0x1e7f31f2cd8`, `0x1e7ab8d7d58`).

## How the cells are found

1. **Beacon pass.** One pass over the private, committed, read-write memory for the beacon's
   32-byte header, 8-aligned. A node is a beacon candidate when its int64, at one of the scales
   100000, 1000, 65536 or 1, is an integer in a slot's range `[1e6 + 1000*slot, +1000)`.
2. **Register pass.** Each other name's node within 256 KB of the beacon, then 4 MB. A name with
   no node or with more than one is a miss. A candidate missing more than half its names is a
   copy of the name and is dropped; one missing at most 3 gets one pass over all memory for them.
3. **Self-check, with no timing.** Every node still carries its name; `slot` equals the slot
   exactly (this fixes the scale); `on` >= 1; `h` agrees with the beacon (re-read once, as an
   hour may tick between two reads); the registers are integers at the scale. Several candidates
   passing for one slot are settled by which beacon moves within 6 s.

A read that fails part way keeps what it got and retries page by page; the bytes that could not
be read are counted (`bytes_lost`). The mod is unchanged (v5): no magic values, no new script.

## The channel

```
detached -> [no line of this country's since it started looking: waiting (no scan)]
         -> locating (worker thread, off Session.lock)
         -> [disc == 1: ending_disc (spare = 9 once, wait for disc == 0)]
         -> echo (op 1, random a0; the ack line must repeat it) -> ready <-> paused
ready -> re-find (the old beacon's memory first) on: a node that no longer carries its name,
         a beacon outside its slot's range, a beacon that stands still while game.log moves on
         (3 lines logged after it last moved with a value ahead of it, or 20 s still while lines
         keep arriving), no ack within 3 game hours (counted from the beacon read just after
         seq is written; an ack timeout first re-checks the located cells where they are, once)
any failure -> backoff 10, 20, 40, 80, 160 s, then every 300 s; reset when ready or on a
         re-find; a failure of a locate that ran before this country's first mailbox line is
         cut short by that line (once)
```

- The readiness gate. A new scan starts only after this country's mod has logged a mailbox
  line (`mb|disc`, `mb|run`, `mb|b`, `mb|ack`, any kind) since the channel (re)started looking
  or last failed. The mailbox nodes do not exist before on_startup or the daily watchdog has
  run, so a scan at the main menu or the loading screen can only fail; on 12-18 (rehearsal 2)
  seven such 7 GB scans ran from 08:12:48, the save launched at 08:25:03 and the backoff they
  had built up held the next locate until 08:29:11. Located or cached cells are used at once
  and never wait. If the rest of the mod logs dated `LLMB` lines for 60 s and none are this
  country's mailbox lines (the switch is off, an older mod), it scans anyway and backs off as
  before. Any `mb|` kind opens the gate, so it does not matter that discovery ends after 720
  game hours, or that a loaded save does not rerun on_startup.
- A first attach's beacon pass stops once each slot of the session, and of every country seen
  logging mailbox lines (other responders' countries, so the shared cache still serves them),
  has a beacon with its registers nearby that passes the self-check and moves. Any other slot
  the stopped pass happened to reach is kept only if its beacon moves: its live node may lie
  past the stop, behind a copy a load froze in place. Each locate
  row records where the wanted beacons sat in the scan (`beacon_where`), the wall time per read
  (`read_ms_p50`, `read_ms_p99`) and the process's CPU next to the worker's (`process_cpu_s`,
  `cpu_s`): GIL waits show as a busy process and an idle worker, a starved PC as both low.
- The promote-to-normal check also runs from the channel's poll, not only after a read
  returns: a worker starved before its first read could not promote itself (12-18: under 1 MB
  read after 20.7 s).

- Nothing disables the channel for good. Only a refused game (a PID not in `pids.json`, an
  ironman or binary save) is permanent, and that is decided before the channel exists.
- A paused game (beacon and this country's log lines both still for 5 s) gives `NotReady("game
  paused")` and starts no re-find. Ending discovery and the echo wait for the unpause.
- While not ready, `post` returns `NotReady` at once (the locate runs in its own thread), and
  the order goes into the plan for the next launch, with the channel's state as the reason
  ("locating (12 s)", "ending discovery", "backing off: <why>, retry in 40 s", "game paused",
  "write breaker until 21:40").
- Every write is 8 bytes at an 8-aligned address, after a 40-byte guard read of the node, and is
  read back. `seq` is written last and only while `seq == ack`. A read-back mismatch, or an ack
  line whose op or arguments differ from what was written, stops all writes for 10 minutes and
  starts a re-find. The mod rewriting `spare` itself during discovery (its hourly step, or
  zeroing it on leaving discovery) between the write and the read-back is not a mismatch: the
  write is tried again.
- **No write before the beacon moves.** The first write after attaching (from a scan or from
  the cache) and every write after the beacon has been still for 5 s (a pause, during which a
  save may have been loaded) waits until the beacon cell changes. Nodes a load freed but left
  intact pass the guard and the self-check, but their beacon never changes again, so they are
  never written; the stale rules re-find instead. A post that waits for this writes nothing, so
  its `NotReady` is a safe plan fallback.
- **Taking back an op.** An op not acked in time is taken back (op zeroed, `seq` set back to
  `ack`) so it can never run late. The mod's dispatch reads `op`, runs the op, and only then logs
  the ack line (with `op` and `seq` as they are by then) and sets `ack = seq`; the helper's writes
  race that from another process. So neither an `op=0` ack line nor `ack` reading the old seq
  proves the op did not run. A retraction is claimed (`retracted=True`, plan fallback) only once
  game.log has a `mb|b` line for the beacon hour read after the writes, or a later one, and no
  `mb|ack` line of this country came after the post. An ack line for the post's seq with its
  op is an `Ack`. Any other ack line, or no beacon line within 15 s, is a `Timeout` with
  `retracted=False`: no fallback, because an order lost is better than an order run twice.
- **Counting game hours for an ack.** The baseline is the beacon cell read right after `seq` is
  written, not the poll's reading from before the post: the ten guarded writes of a post took
  0.86 s on the loaded 12-18 PC, 3 to 4 game hours at the speed the game ran, and the echo was
  timed out 80 ms after it was posted. Each check reads the beacon before the ack cell, so a
  read stalled under load cannot count hours the ack read did not see.
- **Re-check before a re-locate.** An ack timeout says nothing against the cells, so the re-find
  first re-checks the cells the locate found at their addresses (the guard and the self-check:
  17 reads of 40 bytes) and goes back to the echo if they pass, with no scan. Once per failure
  chain: if the echo after a re-check fails too, the full locate runs.
- **A game that exits.** A dead process reads as empty memory, not as an error, so the
  responder's `LiveLink` checks the process (GetExitCodeProcess) on every poll and `pids.json`
  every 5 s; when the game has exited or is no longer the live row, it closes the handle and
  attaches to the game `pids.json` names now (newest PID first, exited ones skipped).
- **Which pids.json.** The overnight rig's `<rig>/pids.json`, or, under `play-ai`, the session's
  own `runs/play-.../pids.json` (#354, `session_pids.py`): play-ai writes the game it launched
  there, or the newest `hoi4.exe` created after the session started, keeps it current across an
  exit and a relaunch, and passes it to each responder with `--pid-file`. With no live game row
  for a minute the responder says `live channel <TAG>: waiting for the game's process (no live
  game row in <file>)`, once per wait.

**One scan per game.** The locate holds `memcells-<pid>.lock` and writes
`memcells-<pid>-<process creation time>.json` next to the rig's `pids.json`. Every other
responder on the same game, and a restarted harness, loads that file and accepts it after the
guard and the self-check (about 1 ms live), so the 12-17 run's per-country 8 GB scans are gone.
A cache file another process is reading cannot be replaced on Windows; the save is retried, and
if it still fails the locate's result is kept and only the cache is stale. A locate that waited
for the lock is skipped only when the cache gained an entry for the slot that asked.

**Locate priority.** The locate thread starts at below-normal priority. When, after 10 s, its
read rate projects a locate longer than 60 s, it raises itself to normal, once (journal row
`locate_priority`). Each locate row carries `priority` and `cpu_s` (the worker's CPU time):
`cpu_s` far below `scan_s` means the worker was waiting (CPU starved, or the GIL held by the
responder's other threads), close to it means the reads themselves were slow. Until 12-18 the
priority call never took effect (`SetThreadPriority` was called without ctypes handle types and
failed with ERROR_INVALID_HANDLE), so every locate so far, the 234 s one included, ran at normal
priority.

Measured on this PC (i9-10885H, 16 logical CPUs) with a synthetic game: a child process with
2 GB committed and a 60 Hz frame loop (6 ms of work a frame), scanned by `varnodes.find_nodes`
from a thread at each priority, 12 s per phase:

| load | scan | frames | p50 ms | p99 ms | frames over 33 ms | scan GB/s |
|---|---|---|---|---|---|---|
| idle | none | 600 | 16.7 | 17.2 | 0 | |
| idle | normal | 658 | 16.6 | 17.1 | 0 | 1.57 |
| idle | below normal | 632 | 16.7 | 17.1 | 0 | 1.43 |
| 16 busy processes | none | 584 | 22.7 | 45.0 | 107 | |
| 16 busy processes | below normal | 628 | 25.6 | 48.6 | 168 | 0.31 |
| 16 busy processes | normal | 518 | 29.5 | 53.2 | 206 | 0.84 |
| 16 busy processes | none (after) | 573 | 21.5 | 47.7 | 118 | |

Idle, the scan costs the frame loop nothing at either priority. On a saturated PC, a normal
priority scan costs it about twice the late frames a below-normal one does, and reads 2.7 times
faster. Hence below normal first, and normal only when the locate would otherwise take minutes.
At 32 busy processes the frame loop itself was starved (about 95 frames in 10 s) with or without
a scan, and the scan rates were noise. The real game was not measured: it was not to be launched
for this change. Watch `cpu_s`, `priority` and the game's own frame rate in the next live run.

**Files.** `runs/<tag>/memchannel.jsonl`: one row per locate, state change, write, post and ack
(not one per read). `runs/<tag>/memchannel-metrics.json`, rewritten every 10 s and on each state
change: state and time in state, each locate's `scan_s`, GB read, GB/s, `bytes_lost` and the
window that found each register, the scale, attaches, re-finds, backoffs, breaker trips, and ack
latency p50/p95 in wall seconds and game hours. The responder's output gets one line per state
change (`live channel GER: ready`).

## Which orders go live (#349)

Every order kind the model can choose is either *live* (a mailbox op the mod runs within about a
game hour) or *hidden* while `--live-channel` is configured, with the reason in the tool text. One
table says which: `src/hoi4_harness/live_routes.py` (`ROUTES`); the tool list, the replies and the
tests read it. A kind not in the table is hidden ("no live route yet").

| Kind | Op | Notes |
|---|---|---|
| steer_research, change_law, set_front_order, queue_construction, diplomacy_act | 10, 11, 13, 14, 15 | the v1 ops; front orders now take exploit and careful, and a state by name |
| steer_production, army, spending, navy, intelligence, market | 16 `steer` | `pair` indexes `steer.pairs` (`<area>.<kind>:<id>`, `-` for no id). Region steers are not in the table: steer_navy kind dominance is refused while live, and the air region weight has no steer kind (steer_air was removed as air_mission's duplicate, #412); air_mission and set_region_order set those strategies |
| set_ai_directive, set_ai_posture, clear_ai_directives | 17, 18, 19 | weight is ignored live (the mod's blocks have fixed weights) |
| set_region_order | 20 | region by id or name |
| production_target, construction_target | 21, 22 | the number travels as a `value` argument copied into `llmb_pt_<family>` (a land family, a ship hull or a ship/plane role, #412) / `llmb_bt_<building>`; the strategy file is written as range bands (below). Buildings by their `common/buildings` ids (industrial_complex, arms_factory, anti_air_building, radar_station, ...: `production.LIVE_BUILDINGS` that the playset has, plus any the plan names), the same list for op 22's table and the bands |
| queue_province_building | 24 | provinces of the states the country owns in history at install, then whole countries while they fit in 300 more provinces (`mb_ops.province_domain`): the person's country (or the other LLM country with `--no-person`), the tags the plan's directives name, then the countries sharing a strategic region with it, most shared provinces first. For GER vs POL (1.20 playset) that adds 281 provinces: POL 149, DEN 29, LAT 29, EST 24, LIT 23 and the 27 of CZE that GER does not own in history; ITA (272) does not fit. The op file went from 11.17 to 11.80 MB (about 2.2 KB per province, measured before #438 made every leaf smaller; sizes below). A province outside (rehearsal 1's supply hubs in Norway, 9204 and 11078) is refused live, and the model is told "not live, a province gained after launch: ... it will not happen while this game runs", not a plan fallback with ok=true. The body runs in the state's scope, so its "ran" mark sets the country's `llmb_mb_ok` through `<TAG> = { ... }` |
| air_mission, naval_invasion_priority, naval_mission_priority, coast_defense, navy_reflex, invasion_sea_control, recruit_operative | 100+ | the domain ops; `region` travels as its id (`region` / `sea_region` tables); a missing optional argument travels as 0 |
| design_equipment, edit_template, design_division_template | hidden | list arguments do not fit 8 numbers; templates have `set_template` through the command DLL ([template commands](template-commands.md)) |
| set_focus_path | `steer_patch.want` | several wants per order (focus_steer.deliver_live, docs/steer-patch.md) |
| peace_aims, answer_events, naval_blockade, construction_level_target, say | hidden | their files are read at launch, or the combinations are too many |
| hire_advisor, fire_advisor, set_occupation_law, set_doctrine | 100+ (`politics_live`) | #416. The tables are the playset's (advisor character ids and slots, occupation laws, doctrines), read at install from the bound index. Each leaf of hire, fire and doctrine is one call (`llm_bridge_pl_hire_<token> = yes` ...) into the committed mod: `llm_bridge_politics.txt` and `llm_bridge_politics_triggers.txt`, written once for every country by `python -m hoi4_harness.politics_live <game dir>` from the 1.20 install, so GER's four ops add about 62 KB to its op file. Each shared effect answers the mailbox itself (ok=2, then 1 inside the guard). Only a country whose `allowed` holds for the advisor outright gets its leaf. Hiring needs a free slot (`count_triggers` over every advisor token of that slot against the `character_slot` counts of common/idea_tags) and charges its political power; a subdoctrine needs a grand doctrine that opens its track and none of its `xor` set. Plan-only (the encode fails, or the leaf is missing, so the order goes into the plan): an idea token instead of a character id, an occupation override (`occupied` or `state`), and an advisor or doctrine the committed file leaves out (a mod's, or one whose conditions test the character or use undocumented script; the file lists them) |
| take_decision, MIO orders, raids and the other P2 kinds | hidden | each needs a per-country table first |
| (looks, not orders) `look view=now` | 100+ (`world_sight.states`, `.country`, `.front`, `.map`) | #496, docs/live-sight.md: the mod logs what a player sees now and the harness reads it before the ack; no order kind routes through them |

Ops 25 (`cond`) and 26 (`plan_off`) serve the live rules below. 23 and 27 are kept for the focus
path. The per-country op file (`llm_bridge_mb_ops_<TAG>.txt`) holds every state: a state-scoped
body that is the same for every state (a front order's flag switch) is written once in
`llm_bridge_mb_sub_<TAG>.txt` and called. The number tables
are per country too (`llmb_mb_tables_<TAG>.json`). The op tables are written at launch only:
the responder never reinstalls them mid-run (a changed table would change what every op number
means).

**Op file size (#438).** The game reads every op file at launch, and the files grew with each
op: on the 1.20 playset before #438, SOV 16.04 MB, USA 13.05, FRA 12.64, ENG 12.21, CHI 12.14,
GER 11.99 (`mb_ops.install_live` with the opening plan; GER against POL, the others against GER).
About 70% is ops 13, 14 and 24, one leaf per state or province. Three changes that leave every
post running the same body:

- no indentation: `mb_ops.tree` writes every line from column 0 (GER: 2.1 MB of tabs);
- the ack's ok is set by `llmb_r1 = yes` / `llmb_r2 = yes`, two scripted effects that set the
  same `llmb_mb_ok`, instead of a 33-byte `set_variable` at every leaf (GER: 1.9 MB). They are
  written in `llm_bridge_mb_dispatch_tags.txt`, which every install rewrites with the op files
  (and its committed stub), so an installed mod cannot have op files calling them without them;
- a two-argument op whose every leaf is `head(one argument)` then `tail(the other)` is written
  as two trees in sequence behind a range guard (`mb_ops.sequence_tree`), n + m leaves instead
  of n x m. Only ai_directive (17) has that shape: 2800 leaves, 629 KB, became 137 and 19 KB.
  Diplomacy (15) does not: its target is inside the order's own guard, so it stays nested until
  the target can travel as a scope.

After: SOV 11.66 MB, USA 9.20, FRA 8.85, ENG 8.50, CHI 8.44, GER 8.31.
`tests/test_438_mb_ops_shrink.py` runs the dispatch in the fake game's VM for every op and every
argument combination (GER's real install: every leaf, plus each argument one past either end)
and checks that it reaches the same body as the leaf the compiler built.

The budget, `OP_FILE_BUDGET` in `tests/test_349_mod_static.py`, is 12 MB over the largest of
GER, SOV, USA, FRA, ENG and CHI. It is a guard against growth nobody meant, not a limit of the
game: no limit on a scripted-effects file's size is known. It started in #353 as 12 MB for GER
alone (a round number above GER's 11.2 MB then), and #438 kept the number and measured all six.
Raise it on purpose, with the new sizes here. `llmb_mb_sizes.json` in the mod folder records
each install.

**Scope arguments (#456, on by default).** Ops 13 and 14 do not write one leaf per state.
`HOI4_MB_SCOPE_ARGS=0` in the environment of the process that installs the op tables turns this
off. The state
travels in its cell as before, and the leaf runs in `var:llmb_mb_a0 = { ... }`, guarded by the
cell being > 0. The click marker reads `click|o<op>|a0=<state>` (`[?ROOT.llmb_mb_a0]`: ROOT, since
op 14's marker sits inside the state's scope). The form is written only when every state of the
table compiled to the same body but for the id (`mb_ops.scope_tree`); otherwise the op keeps one
leaf per state. `encode` still checks the id against the live table, so the ids a post may carry
do not change. `tests/test_456_scope_args.py` runs every (state, other arguments) pair of GER's and
SOV's install through the scope dispatch in the fake game's VM against the per-state leaf.

Op 14's compiled body (console `_plan_construction`) has no marker of its own, so the op adds one
after each `add_building_construction`, inside the state's scope and the slot guard. Its ack is
then ok=1 only when a level was queued, and ok=2 when the guard said no (no free slot, not owned).
Before rehearsal 8's fix ok=1 was set before the scope was entered, so it proved nothing.

Op 24 (province buildings) keeps one leaf per province with the switch on too. 1.20 reads only a
number for `province =`: rehearsal 8 posted the scope form and error.log said `Malformed token:
var:ROOT.llmb_mb_a0` and `Province id is required for building type: bunker` (and the same for
coastal_bunker, naval_base, supply_node), and the acks were ok=2. `mb_ops._scoped_leaf` refuses any
leaf that names a province, and the fake VM's `load_errors` writes those two lines for that form,
so a test of a generated file fails the way the game did.

Measured on the 1.20 install (whole op file plus its sub file; GER with rehearsal 8's plan and HAI
as the person, SOV with no plan and GER): off, GER 8.47 MB and SOV 11.76 MB; on with 13 and 14
scoped and 24 per province, 4.53 and 7.82 MB. The broken form that also scoped 24 was 3.39 and
3.32 MB. Op 24's per-province tree is most of the difference (SOV has many more provinces).

Rehearsal 8 (8a, `C:/dev/hoi4-rehearse/rehearsal8-copy/8a`) ran the probe with the old form: op 13
acked ok=1 with `click|o13|a0=64` and the 1940-06-01 autosave has the flag `llmb_front_hold` on
state 64; op 14 acked ok=1 and its construction was in state 62's queue from the post hour,
but the ack proved nothing (above); op 24 failed.

Rehearsal 9 (`C:/dev/hoi4-rehearse/rehearsal9/probe`, main 58afcb2, so with the switch on by
default since #504) ran it on the fixed form: op 13 on state 64 acked ok=1 with
`click|o13|a0=64` and the save has `llmb_front_hold` on state 64; op 14 on state 62 acked ok=1
with `click|o14|a0=62` and the save has the infrastructure construction there (on state 64 it
acked ok=2, the guard: no free level); op 24 on province 3522 acked ok=1, its click
`qc84614498a` is in game.log and the save has a bunker at 3522; error.log had no op-file,
`var:llmb_mb_a` or `Province id` line. The op 24 test still failed, on its own filter (#548,
fixed). The probe, for the fixed form:

1. In the rehearsal rig only (`C:/dev/hoi4-rehearse`, `--user-dir C:/dev/hoi4-rehearse/user
   --hook-docs`; never the real playset or Documents; the save is loaded with
   `--continue-save <SAVE>` or by the person, never by a click helper: [no-input.md](no-input.md)).
   Start the session (the switch is on unless
   `HOI4_MB_SCOPE_ARGS=0` is set): `hoi4-harness play-ai ... --user-dir
   C:/dev/hoi4-rehearse/user --hook-docs` with GER as an LLM country. Check that
   `user/mod/llm_bridge/common/scripted_effects/llm_bridge_mb_ops_GER.txt` has
   `var:llmb_mb_a0 = {` and no `province = var:`.
2. Once the install is written, stop GER's responder process, so that the probe is the only
   writer to GER's mailbox. Create `ger/responder.stop` in the matchup folder first: play-ai
   restarts a responder that exits (responder_watch, #473) unless that file marks the stop as
   deliberate. The probe finds the cells itself (`memchannel.Session.start`, as
   `python -m hoi4_harness.memchannel order` does).
3. Pick a state GER owns with a free infrastructure level (`HOI4_PROBE_STATE`, e.g. 64) and a
   province of a GER state with a free fortification level (`HOI4_PROBE_PROVINCE`). Run:
   `set HOI4_SCOPE_PROBE=1` and set `HOI4_PROBE_PID`, `HOI4_PROBE_PIDS` (the session's pids.json),
   `HOI4_PROBE_SAVE` (the session's text save), `HOI4_PROBE_LOG` (`user/logs/game.log`),
   `HOI4_PROBE_MOD` (`user/mod/llm_bridge`), `HOI4_PROBE_RUN` (a new folder), then
   `python -m pytest tests/live/test_456_scope_probe.py -s`.
4. Pass: all three tests pass. Each ack is ok=1. Each click line is the marker of the leaf the
   post reached in the installed op file (`mb_ops.leaf_markers`, printed as `markers` in the
   report): `click|o13|a0=<state>`, `click|o14|a0=<state>`, and for op 24 the nonce the compiler
   gave that province's leaf (#548: rehearsal 9's probe looked for `o24` and failed on a post the
   game ran). Only a click printed during the post counts. `error.log` gained no line naming
   the op file, a `var:llmb_mb_a` scope or `Province id is required`. Then, in the next autosave
   (`user/save games`, text), the state's block has the flag `llmb_front_hold` (the flag is
   `llmb_front_<order>`, no `_own`), and GER's construction queue has the infrastructure level in
   that state and a fortification in that province. A fail on any of these: note what error.log
   said, and turn the switch off.

**Production bands.** ai_strategy files are read at launch, so a live country's production and
construction targets are written as range bands: for each family (and building), one block per
edge {1,2,3,4,5,6,8,10,12,15,20,25,30,40,50,60,80,100,125,150,200,250,300} plus the launch
plan's own values, on while `lo - 0.5 < llmb_pt_<f> < next - 0.5`. Exactly one block of a family
is on, holding the largest edge at or below the value: the tool says "held at 40 (asked 45)".

**Queue.** An order made while the channel is not ready (locating, ending discovery, echo
pending, paused, backing off, breaker, waiting for the beacon, another op pending) is queued
(`src/hoi4_harness/live_queue.py`, `runs/<tag>/live_queue.jsonl`) and posted once the channel is
ready, one at a time: an urgent turn's orders and front orders first, then condition probes, then
event answers (`answer_events`, spent once the event fires), then the rest in the order made
(#764, #929). The drainer writes where its seconds went to `runs/<tag>/live_queue_stats.json`:
posts, time posting and in the settle listeners (with the slowest of each), time empty, and time
idle with items waiting by reason (`not ready: <status>`, `retry backoff`); a settle listener
that takes 1 s or more is logged, as the drainer posts nothing meanwhile. It is also in the plan, marked `queued`, so
a relaunch still runs it; once acked ok=1 it is marked `delivered: live`. A permanent reason (no
live route, an argument outside the installed tables, ack ok=0 or ok=2) leaves it a plan order
and the model is told. A later order of the same kind on the same target replaces a waiting one
where the later one undoes the earlier (a front order on a state, a production target of a
family, the same directive on the same tag); orders that add up (construction, province
buildings, operatives, diplomatic acts, a second directive on a tag) are never replaced. A fresh launch
clears the queue. `deliver.jsonl` rows carry `channel` = queued, dequeued, live, plan, probe or
superseded, with `op`, `args` and `wait_s`. The responder waits at most 3 s for an ack.

**Live rules.** A rule with a condition or a repeat added while the game runs is judged by the
harness (`src/hoi4_harness/live_rules.py`, `runs/<tag>/live_rules.json`) and its orders go out
through the queue when it fires; it is also in the plan, marked `live`, for a relaunch. Dates
come from the newest line stamp, PP, stability and war support from the country's own `state`
line; the other conditions are asked in the game with op 25 (ok=1 true, ok=2 false), only when
an unknown condition decides the result, after a line that may have changed it (an `evt` war,
capitulation, annexation or faction line, a `ctl` line for the state, the own `focus` line), or
every 24 game hours, at most once per rule per game hour and 6 times per game day in all. Rules of
the launch plan run in the mod and are never judged by the harness; dropping one, or replacing it
(with a conditional rule or an always-rule), posts op 26, which sets
`llmb_plan_off_<id>_<version>`, a flag the compiled rule's limit checks. The version is a digest of
the rule's condition, orders and repeat (`baked.plan_version`), so the flag a save keeps never
stops a later version of the same id. A live rule that fired leaves the plan only for the orders
that went live: a queued order is settled when it is acked, a refused one stays a plan order for
the next launch, and one the game's guard refused (ok=2: political power, the order's own
condition) re-arms the rule, which fires again once its condition holds, at most every 24 game
hours.

## Country numbers in the diplomacy ops (#1184)

A diplomacy order (`trade_embargo`, `revoke_guarantee`, `recall_volunteers`, `recall_attache`,
`grant_license`, `diplomacy_steer`) carries its country as a number. `diplo_live.table_for(index)`
is the numbering, `llm_bridge_diplo.txt` is the one effect that applies it in the game, and it runs
only when such an order is posted.

- Vanilla: `modgen.DEFAULT_TAGS`, the same numbers, files and ops as before.
- With mods: the same countries at the same numbers, then every other country tag of the playset,
  sorted. Steers need strategy blocks (53 a country), so those are written for the added countries
  that hold land at the start or in a later bookmark; the other orders can name any of them.
- With mods, a post's last cell is a check number made from the whole list in its order, and the
  installed index file sets the same number (`llmb_dl_check`) each time it runs. The op clears it,
  runs the index, and compares. When they differ no country is touched, the ack is `ok=3` and
  game.log says `LLMB|v5|dtable|tag=GER|refused|table=..|posted=..`. This covers a running game
  that loaded an earlier install, and a save with a post still waiting in it. The numbers a save
  holds are never used: the loaded index file sets them again before each order.
- Before posting, a session also compares its op tables with the installed index file, and refuses
  with the reason when they differ.

Rig check: `scripts/diplo_tag_probe.py` (two posts that change nothing visible in the game).

## An order that meets nothing is refused (#1191)

Some ops carry a number the op file does not branch on: a scripted effect or an ai_strategy block
picks it up. If no branch has that number, the leaf still acknowledges `ok=1` and nothing happens.

- Such an op declares its branches (`LiveOp.branches`): the values of its cells that find something,
  read from what the install writes. The install puts them in `llmb_mb_branches_<TAG>.json`, and
  `mb_ops.encode` refuses any other post with the reason, before it reaches the game.
- An op that carries a number without declaring its branches is left out of the install, with a
  warning. `mb_ops.ANSWERS_ITSELF` lists the few that cannot miss, and why.
- This holds in vanilla too: a spy order against a country without blocks was acknowledged and
  ignored, and is now refused. The files the game reads do not change.
- With mods, spy missions, operations and decryption, `raid_priority`, convoy raiding and the market
  steers reach every country that holds land at the start or in a later bookmark
  (`diplo_live.table_for`, as the diplomacy steers). The others are refused with that reason. A mod's
  own operations and agency upgrades have rows after vanilla's.

## The same country numbers, or no post (#1194)

With mods, the number tables of an install carry an id (`tables.id`) made from its op numbers and
every table that holds countries. The installed op file answers op 99 with `ok=1` for its own id and
`ok=3` for any other. A session asks once per country before its first post, and posts nothing when
the answer is no: the running game loaded another install, and a number would name another country. A
running game cannot load another mod, so one answer is enough. Vanilla has no id and is not asked.

A save keeps two kinds of country number: the spy steers (`llmb_esp_more`, `llmb_esp_much_more`) and
the states a peace aim gives away. When the save was written with another numbering
(`llmb_mb_saved_table`), op 99 drops both and logs `LLMB|v5|tables|tag=GER|dropped|...`, so the
orders have to be given again.

## Time to attach

Bound: **attach <= game.log's lag (the first line opens the gate) + locate + 2 game hours
(ending discovery) + echo (1 game hour + game.log's lag)**. The locate does not depend on game
speed.

Measured on the live 12-18 game (read-only, `scripts/mbprobe.py`, speed 1, about 2 game hours
per second): the locate read 7.94 GB in **19.1 s** (0.42 GB/s; 5.2 MB lost to pages freed during
the scan), found GER and HAI with every register in the 256 KB window, and the self-check
passed. A second run in the same session found both in 21.8 s; a second process loading the cache
attached in **10 ms**. 60 s of the ready-state watch rules on the live game raised no false
re-find or pause.

Simulated (`tests/test_324_attach.py`, a 21 s locate, log lag 0.4-4 s with bursts), virtual
seconds from start to ready, both countries:

| game hours per second | 0.3 | 1 | 3.2 | 10 | 40 |
|---|---|---|---|---|---|
| attach (s), full beacon pass (before #370) | 34.1 | 32.2 | 34.0 | 34.3 | 35.7 |
| attach (s), pass stops at the confirmed beacon (#370) | 23.9 | 18.0 | 17.2 | 18.8 | 18.9 |

How much the early stop saves on the live game depends on where the live beacon sits in scan
order, which the fake does not model; the locate rows' `beacon_where` measure it.

A re-find after a load searches the old beacon's memory first (a few seconds); with the cache
after a harness restart it is under a second plus the echo.

**Measured live, rehearsals 1-3 (12-18, GER with the game running, `runs/ger/memchannel.jsonl`).**
The read-only 19-21 s above does not hold with the game running at speed: the locate that found
the beacon took 195.4 s (R1), 227.6 s (R2, 0.035 GB/s) and 112.3 s (R3, 0.069 GB/s with 18 chunk
failures, after the #373 priority raise at 27 s); locates that find nothing run at 0.4-0.6 GB/s.
From the first mailbox line to ready: 197.6 s (R1), 231.4 s (R2), and in R3 979.8 s, of which
864.6 s was waiting for the first GER line while the person was in the menus. So expect **2-4
minutes from the first mailbox line to ready** on this PC; orders made meanwhile queue and go out
once it is ready.

**Delivery latency (post to ack), model orders, non-echo acks:**

| run | acks | wall median | wall max | game hours median | p90 | max | over 1 game hour |
|---|---|---|---|---|---|---|---|
| R1 (POL vs GER) | 31 | 0.28 s | 2.0 s | 4 | 13 | 34 | 23 |
| R2 (HAI vs GER) | 34 | 0.23 s | 2.4 s | 3.5 | 8 | 34 | 24 |
| R3 | 35 | 0.25 s | 1.7 s | 4 | 9 | 32 | 31 |

The design bound of "one game hour plus the log's lag" holds only at low speed: the wall time is a
quarter of a second, and at the speeds played that is several game hours. The model is told "live:
within a second or two (a few game hours at high speed)" (`live_routes.LIVE_TEXT`), and a
conditional rule is "judged live by the harness" and goes out the same way once it holds
(`CONDITIONAL_TEXT`).

**What the model is offered.** With the channel on, the tool list, `reference/orders.md` and the
tree pages' `Levers:` lines offer only the kinds with a live route (`live_routes.filter_levers`);
the hidden ones are named with their reason. Order kinds written with the tool prefix
(`mcp__hoi4__production_target`, rehearsal 1) are read without it, and a region named rather than
numbered (air_mission over "Southern England", rehearsal 3) is resolved at staging the same way
the live encoder does.

## Live validation

Read-only first, on the match's game or any game:

1. **Find.** `python scripts/mbprobe.py --pid <game pid> --names --tag GER --log <rig>/hoi4user/logs/game.log`.
   Pass: one beacon node with scale 100000; every register within 256 KB of it; `slot` = 1,
   `on` = 1, `h` consistent with the beacon; the beacon moving with the log's `b=`; the locate
   time printed. If the layout differs (a game update), the channel stays in backoff and the
   plan carries the match: do not ship another fix that night.
2. **Write path, on a throwaway save, not the match.** With the game in the rig's `pids.json` on a
   text, non-ironman save: `python -m hoi4_harness.memchannel discover --pid <pid> --pids
   <rig>/pids.json --save <save> --log <game.log> --mod <rig mod> --run <dir> --tag GER`, then
   the same with `echo --posts 50`. Pass: every ack echoes its arguments and the wall p95 is under
   5 s (`memchannel-echo.json`). Then turn on `--live-channel` for the match.
3. **During the match.** Watch `runs/<tag>/memchannel-metrics.json`: ready (below),
   `bytes_lost` about 0, no breaker trips; the responder output says `live channel <TAG>: ready`.
   "Ready" means within about 2-4 minutes of the country's first mailbox line (measured above),
   not 60 s; the time spent in the menus before that line does not count.

## Remaining risks

- A game update that changes the node layout: the self-check fails, the channel backs off, the
  plan carries the orders. `mbprobe.py --names` shows what changed.
- Two countries' mailboxes within 256 KB of each other: every name is ambiguous there, so both
  are rejected (journalled) rather than guessed, and the orders go through the plan
  (`tests/test_324_review.py` stages it with the fake's `shared_arena`). Not seen live (1.2 GB
  apart: in the 12-18 game the second harness country got its mailbox a game day later, from the
  daily watchdog). Two countries set up in the same `on_startup` pass would likely sit together.
- An `op=0` ack line cannot be told from a real op whose line was logged after the op cell was
  zeroed, so the rare dispatch inside the retraction's window ends as "may have run" (no
  fallback). Logging the op the dispatch read (a temp copy at its start) would make that line
  proof; that is a mod change and was not made.
- A write racing the hourly tick: seq is written last, every write is read back, and the ack
  line must repeat what was written.
- Scan load on the person's game: one locate per game (the cache), from one below-normal
  priority thread, about 8 GB read at 0.4 GB/s, raised to normal if it would take over a minute.
- A slow locate on a loaded PC: 12-18's took 234 s at 0.034 GB/s, at normal priority (see
  "Locate priority"); the cause is not known. The next run's `cpu_s` tells waiting from slow reads.

## Live test 12-18 (hooked rig, speed 2, GER, PC under load)

Evidence: `memchannel.jsonl` from row 483, `memchannel-metrics.json`, `game.log`, `probe1.json`.

1. Locates 1-3 ran during the save load (the game grew from 2.3 to 6.9 GB) and found no beacon
   node; the backoff (10, 20, 40 s) worked. Locate 4 took 233.9 s (7.9 GB, 0.034 GB/s) and found
   GER (slot 1) and HAI (64). A read-only probe of the same game had read 7.9 GB in 21.9 s.
2. The channel went from locating straight to the echo, which was right. The mod dispatches only
   in run mode (`llm_bridge_mb_tick`: the dispatch is the `else` of `llmb_mb_disc > 0`, and
   `llm_bridge_mb_disc_step` rewrites seq and ack every discovery hour). Discovery started at the
   load (GER `k=1` at 03:48:47) and hit its 720-hour cap during locate 4: game.log 03:52:56
   `mb|run|tag=GER|slot=1|b=1001721|dh=720`, then `mb|timeout|tag=GER`, then a `mb|b` line every
   hour. The attach at 03:53:07 read `disc = 0` (journal `attached` row). `probe1.json`'s
   `llmb_mb_disc = 1` was read earlier, during discovery.
3. The echo (seq 1, op 1) was timed out 80 ms after seq was written, because the hours were
   counted from the beacon read before the ten writes (0.86 s, about 4 game hours at 4 hours a
   second). The take-back's `retracted=true` was right: game.log has no `mb|ack` line, and every
   GER `mb|b` line shows `seq=0`, so no tick saw seq 1. Fixed: see "Counting game hours".
4. The re-find after the timeout started a full locate although the cells were fine. Fixed: see
   "Re-check before a re-locate".
5. The locate's priority call had never worked (see "Locate priority").

`tests/test_324_live1218.py` replays the run on the fake game (4 game hours a second, a 230 s
locate, 30 ms per read or write call, discovery hitting its cap during the locate).
