# The fast perception path

`src/hoi4_harness/perception.py` gets a game.log line to the LLM country's plan job in tens of
milliseconds at any game speed. Before it, the `baked --chat` responder read the log once a tick
(a fixed 2 s sleep after each tick), and a chat turn of up to 25 s held every wake behind it. At
speed 5 that put a lost state 14 to 40 game hours late before the model heard of it.

Nothing here starts the game or writes to it. The path only reads game.log.

## What it does

**LogTail** reads only the bytes game.log grew by since the last read. A line still being
written waits for the next read. A log that shrank, was replaced by another file at the same
path, or whose first 256 bytes changed (the game restarted and rewrote it) is read again from its
start. The handle stays open between reads, because reopening a file the game is writing costs
about 10 ms on Windows while reading from a held handle costs about 0.1 ms. On Windows it is
opened with `CreateFileW` and `FILE_SHARE_READ | WRITE | DELETE`, so the game can still write,
truncate, replace or delete its log while the harness holds it (Python's `open()` does not share
delete). It hands on only the mod's lines (`LLMB|v`).

**Perception** polls the tail every 25 ms from its own thread (`POLL_S`). It classifies one batch
at a time and coalesces what belongs together: twelve `ctl` lines of one encirclement are one
alert listing twelve states, not twelve wakes. Every alert goes into one of three bounded lanes:

- `urgent`: a war on us, a capitulation on our side, a lost core state, an enemy landing or
  paradrop in one of our states, a nuke by someone we care about.
- `wake`: other states lost or taken (ours, ones we own that change hands between others, and
  those of countries we care about), relations (entering wars, annexations, subjects, factions,
  war goals justified against us).
- `note`: not used for game events yet.

A full lane drops its oldest alert and counts it; the next take starts with a note saying how
many went. The urgent lane never drops: past its bound, the overflow is merged into one alert.

**Situation** keeps, per reader (`chat`, `plan`), what changed since that reader last looked,
measured in game hours: states lost and taken, wars, capitulations, landings, and the country's
own top-bar numbers then and now. It is a few hundred characters and is refreshed on every batch,
so a wake prompt starts from it.

**TierDiff** sends a persistent model session only the sections of tier A (the world tree's
INDEX) that changed since its last prompt. It sends the whole text the first time, after the
session process restarted, when the session will rebuild at its next ask (a month change waiting
for a running turn, a full context), and after a turn that failed or went to a different process
than the one the diff was cut for.

**In the responder** (`Responder.start_perception`), a consumer thread waits on the perception's
wakeup event, debounces the alerts and queues the plan job at once, whatever the chat turn is
doing. An urgent alert also sets `Responder.kick`, which cuts the CLI's 1 s tick (`TICK_S`, was
2 s) short so the speak-first turn runs now. With the fast path on, the tick no longer turns the
`evt` and `ctl` lines into alerts itself (that would wake twice), and the world tree's log pass
(about 0.1-0.3 s of CPU) runs at most once a second (`TREE_MIN_S`). Its lines wait for the next
pass; none is skipped. A plan job keeps 12 reasons (`MAX_REASONS`) and counts the rest, and keeps
the 40 most severe alerts.

**The war ledger** (`war_ledger.py`, #371) keeps who the country is at war with (the last
complete telemetry tick's `war` lines: a tick is complete at its `divend`), when each war began
(evt 1 and 21), who capitulated (evt 2, which the mod logs with no `other=`), who entered the war
against one of our enemies, and the last few annexations, subjects and faction joins. The
responder renders it as a "State of the war" block in the chat, quick, speak and plan prompts,
built at prompt time from this thread, so a stalled tick cannot freeze it (on 12-18 the INDEX was
40-60 game days old while the chat answered). It goes through TierDiff with tier A, so a session
that already has it gets it again only when it changed; the INDEX's own war section, built from
the tree, is dropped from the prompt when the live block is there. A harness started mid-game
backfills the ledger from the log before the tail's start, once, in the perception thread. A
state taken by a country the ledger says we are not at war with reads as "handed", not "lost". A line dated
more than a day before the newest one read is a save loaded: the ledger (and the log reader's
capitulations) drop what happened after the loaded day and wait for the next complete tick.

## Fog of war

The fast path reads only what a player of that country sees: its own exact numbers (the `state`
and `army` lines for its own tag), map control (`ctl`, the political map) and events that name
countries (`evt`). Of the `war` line it reads the enemy's tag and whether it shares a front;
the enemy division count, the surrender progress and the `intelb` buckets are never read here; they stay with the tree, which bands them through `fog.py`.
`tests/test_perception.py::test_the_situation_never_shows_a_foreign_number` checks this.

## Measured numbers

`python -m hoi4_harness.perception_bench` replays a synthetic war-time game.log, in the mod's own
line formats, at the line rate of a game speed. A pocket collapses and the harness country loses
twelve states in one game hour, four of them cores. A writer thread appends each game hour's
lines on time and records when each `ctl` line was written; the pipeline records when that state
first appears in an alert. `old` is the responder as it was at 7c66298 (2 s ticks); `new` is the
perception thread plus the consumer.

The game-hours-per-second rates come from earlier runs: 4.8 h/s at speed 4 at war, 7 h/s at
speed 5 at war in 1941 (DX11), and 16 h/s at speed 5 in 1940 (OpenGL, 1.5 s a game day, the
fastest on record).

Run on 2026-12-18 on the dev PC, `--hps 4.8 7 16 --seconds 10`, line to alert:

| game hours / s | old p50 | old p90 | new p50 | new p90 | new max | new p90 in game hours |
|---:|---:|---:|---:|---:|---:|---:|
| 4.8 | 779 ms | 1644 ms | 7 ms | 24 ms | 39 ms | 0.11 |
| 7 | 1077 ms | 2044 ms | 19 ms | 27 ms | 32 ms | 0.19 |
| 16 | 1314 ms | 2502 ms | 10 ms | 28 ms | 43 ms | 0.45 |

So the old path was 1.5-2.5 s at p90 (8 to 40 game hours) and the new one is 24-28 ms at p90
and 43 ms at worst (well under one game hour at the fastest speed). The WIP run of 12-17 measured
about 16-31 ms on the same replay. Other numbers from the same run, at 16 h/s:

- Classifying one batch (`Perception.feed`): p50 0.14 ms, p90 0.29 ms, worst 1.4 ms.
- Lane take, debounce and situation text: p50 0.35 ms, p90 0.57 ms.
- Nothing dropped (0 in every lane).
- The tree pass is still the slow tier: p50 162 ms, p90 255 ms a pass, and tier A reaches the
  tree about 0.7-1.4 s after the line (it was 1.3-2.5 s).
- Whole-process CPU during the replay: 7.1% of one core for `new` (5.6% for `old`); most of it
  is the tree pass and the replay's writer thread.
- An idle 25 ms poll loop costs about 0.3% of one core; an idle read (`os.stat` and a size
  compare) is about 13 µs.

`tests/test_perception_lag.py` runs the same replay at 16 h/s for 4 s and holds the budget: line
to alert under one game hour (62.5 ms) at p90, with the old pipeline required to miss it by four
times as the negative control.

**Not yet confirmed live.** These are synthetic replays on the dev PC. The first real game with
the fast path on should check `perception.summary()` (batches, dropped, worst batch) in the run
log and compare the game date of a lost state's `ctl` line with the plan job's start.

## Known limits

- Coalescing is per batch (25 ms). An encirclement that falls over several game hours is several
  alerts; the plan job merges them into one turn.
- A failed turn makes the next prompt carry tier A whole. A turn that raised mid-ask does too.
- The `note` lane exists but nothing fills it yet.
