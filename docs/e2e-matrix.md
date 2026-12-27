# End-to-end matrix (2026-12-27)

The owner asked for everything to be tried, from every angle. This is what was run against
`main` on 2026-12-27 (from 609f7d9c, pulled as it moved), what failed, and where each failure went.
Offline rows ran on this PC with no game: the mock and fake game, fixture saves, real saves
copied out of the rig, the installed Workshop mods (read only), and `play-ai --no-launch`. Live
rows ran in the rig (`C:/dev/hoi4-rehearse`) under `RIG.lock`, through `soak` and play-ai only.

No row sends input to any window, uses the console, or spends API money: model calls go to the
subscription CLI with `ANTHROPIC_API_KEY` unset, and the dry runs use the `reflex`/`plain` arms.

## Summary

| Area | Cases | Pass | Fail | Issues |
|---|---:|---:|---:|---|
| CLI: every subcommand, `--help` and an unknown flag | 122 | 120 | 2 | #864 |
| CLI: no-argument and safe-argument sweep | 43 | 43 | 0 | |
| CLI: post-game tools on real run folders, spaces, missing paths | 30 | 29 | 1 | #895 |
| CLI: `play`/`eval`/`measure`/`prompt`/`skills` with valid arguments, scripted provider | 14 | 14 | 0 | |
| CLI: `mailbox`, `inbox`, `replay`, `cost`, `reconcile`, `debrief` edge cases | 17 | 15 | 2 | #900 |
| `soak` plan, run and report arguments on a fake rig: missing, bad dates, bad --dll, speeds, empty --ai, end before the save | 13 | 9 | 4 | #902, #904 |
| `map`, `save-inspect`, `brief-world` (scripted) on the 1939 and 1942 saves: good, unknown and bad ids | 12 | 12 | 0 | |
| Chat CLI: session tags, GLOBAL, a tag outside the session, no session, 4 writers x 15 posts | 6 | 4 | 2 | #898 |
| Control profiles: preset x domain x level, files, env, routes, --decide | 1,629 | 1,629 | 0 | #866 (help text) |
| play-ai dry runs (`--no-launch`): presets, 1-3 LLM countries, clock modes, saves, bad input | 29 | 25 | 4 | #878, #887, #889 |
| Order kinds and tools: 63 kinds x 10 argument shapes x 3 paths x 5 profiles x 2 channel states | 18,900 | 18,900 | 0 | |
| Order kinds with real ids, per preset (acceptance, not pass/fail) | 504 | n/a | n/a | |
| Decision desk: 5 kinds, 4 settings, malformed answers, ask/deliver raising | 288 | 287 | 1 | #884 |
| Look views: 36 views x ids on 5 saves (1936, 1937 fixtures; 1939, 1941, 1942 real) | 605 | 604 | 1 | #865 |
| Hook views: 28 views x 3 ids on the 1939, 1941 and 1942 saves | 252 | 252 | 0 | |
| Saves: empty, zero bytes, cut, binary, zip, autosave_temp, written while read, deleted | 13 | 12 | 1 | #891 |
| Restart and recovery on the fake game: kill mid-run, resume, torn transcript, no transcript, log truncated | 5 | 5 | 0 | |
| Concurrency: install lock, 7 processes, holder killed | 1 | 1 | 0 | |
| Mods (read only): 10 Workshop playsets x 6 commands | 60 | 59 | 1 | #897 |
| **Offline total** | **22,039** | **22,020** | **19** | 14 issues |
| Live rig sessions (soak through play-ai): 4 presets, 1 and 3 LLM countries, 1939 and 1941 saves, chat, a resume | 5 legs | 5 reached their end date | 3 findings | #908, #924, events answered 0% by the LLM (routed) |

A "fail" is a traceback, a hang, a wrong exit code, a silent wrong answer, or a message that
misleads. A refusal with a clear reason is a pass.

## Offline rows

### CLI

- Every one of the 61 subcommands with `--help` (exit 0 expected) and with `--no-such-flag-xyz`
  (exit 2 expected). `soak --help` and `bench-live --help` exited 2: their REMAINDER parsers never
  saw a leading flag (#864, fix in review).
- No-argument runs of the 43 subcommands that start nothing (no window, no game, no model):
  every one exits 0 or refuses with a usage message; none tracebacks. Commands that open windows,
  launch the game or loop (`play-ai`, `start`, `setup`, `chat-gui`, `chat-overlay`, `native`,
  `handover`, `calibrate`, `night`, `memory-probe`, `mailbox`, `fakegame`) were exercised through
  their own rows below or left to the live rows.
- `cost`, `speed5`, `run-check`, `campaign-report`, `sensing-audit`, `review-run --digest-only`
  and `production-ledger` on a real play-ai session folder (rehearsal 10 S1), its country folder, a
  speed-5 folder, and a missing folder, all under paths with spaces. `run-check` tracebacked on the
  missing folder and reported "nothing found" for checks that never ran (#895, fix in review).

- `play` with the four `--control` forms, `--advisor`, `--handover --handover-mode approve`, and
  `--mp-human` (refused: multiplayer needs the player to own the clock), `eval --no-llm`, `measure`,
  `prompt --guidance coach|doctrine`, `skills list`: all as expected.
- `mailbox` (show, wait with a timeout, answer with bad JSON and with nothing waiting, system),
  `inbox status|clear` on folders with spaces and missing folders, `replay`, `cost` and `debrief`
  on missing folders, `reconcile` with no files. `mailbox system` on a folder with no system.md and
  `mailbox answer --file` with a missing file tracebacked (#900, fix in review).

- `soak` on a fake rig: no arguments, `--end 1940-13-45` and `tomorrow`, `run` without `--dll` or
  with a missing one, a missing save, `report` with no report: all refused in a sentence. `--speed
  9`, `--speed 0` and `--ai ",,"` were accepted and built a play-ai line (#904, fix in review), and an end
  date before the save's own date would have launched the game to play nothing (#902, fix in review).

### Chat

`hoi4-harness chat` to a session's LLM country, to GLOBAL, to a tag that is not an LLM country in
the session, and into a folder with no session: the last two said "sent" and nobody would ever
answer (#898, fix in review: the post now says so). Four processes posting 15 messages of 600 characters
each into one chat.jsonl at the same time: 60 lines, all valid JSON, ids 1-60 with no gap or
repeat.

### Control profiles

`control_profile.resolve` over 4 presets x 17 domains x 9 level words (the four levels, the
aliases `llm`, `dll`, `game`, and `bogus` and empty), every `unproven=` and `--command-route` word,
`--decide` with and without routes, `HOI4_CONTROL` and `HOI4_DECISIONS`, 12 malformed profile
files and a missing one, and odd separators. Each result is a profile or a `ControlError`; every
profile round-trips through `text()`, `save`/`load_file`, `--control-file` and the env var, and its
`refusal()` agrees with `offered()` for every kind. No crash. The help text named `standard` as the
default (#866, fix in review).

### play-ai dry runs

`play-ai --no-launch --user-dir <scratch>` with the game-running checks stubbed (the rig's game was
running), reflex or plain arm, the playset checked for restoration after each:

| Case | Result |
|---|---|
| advisor, general, standard, commander (default) | pass |
| 3 LLM countries, no person, command DLL, harness clock | pass (183 s) |
| 2 LLM countries with a person | pass |
| clock hold pause, slow, urgent with cap/share/gather, off | pass |
| `--clock harness` with no DLL | **fail**: silent, game unheld (#878, fix in review) |
| `--control general,micro=command` with no DLL | runs; the command route falls back silently (sent to the prompt-tone owner) |
| `--control-file`, `HOI4_CONTROL`, `--decide all=game_ai`, `--command-route events-unproven,bogus` | pass |
| unknown preset | pass (refused, exit 1) |
| `--continue-save CFD_1939 --start 1939`; a missing save | pass; refused |
| duplicate country; lowercase tags; user folder with a space; `--vanilla`; `--new --start 1939` | pass |
| `--ai XXQ` (no such country) | **fail**: starts and installs a plan (#887, v1 lead) |
| missing `--user-dir` | pass (refused) |
| `--hold-share 2` | **fail**: dropped silently (#889, fix in review) |
| `--no-person` without `--ai`, stdin closed | **fail**: asks for the person's country, EOFError traceback (#889, fix in review) |

### Order kinds and tools

`ToolHost` over the offline console channel (`baked.offline_channel` on the vanilla install), the
way the responders call it: each of the 63 order kinds as its own tool, through `check_order`, and
inside `add_rule`, with 10 argument shapes (required fields guessed from the schema, every field,
empty, wrong types, nulls, an extra key, 5,000-character strings, non-ASCII text, a string, a
list), under no profile and each preset, with the live channel off and on. 18,900 calls, none
answered with "failed inside the harness" or a compiler exception; every refusal names its reason,
and a kind outside the profile names the profile and the level it needs.

With real ids (e.g. `production_target infantry_equipment_1 10`, `change_law war_economy`) the
accepted counts are: advisor 2/63, general 4/63, standard 39/63 (36 with the live channel),
commander 39/63 (36 live). The live refusals are the route table's ("its arguments are lists,
which do not fit the mailbox's 8 numbers"), each with its reason.

### Decision desk

`decisions.Desk` for focus, events, diplomacy, production and prototypes under `all=llm`,
`all=game_ai` and two mixes, fed malformed dict answers (wrong types, nulls, unknown keys,
negative and huge counts) and with `ask` or `deliver` raising. Non-dict answers cannot reach the
desk (`responder._parse_answer` returns a dict or None). One failure: a production count of 10^12
was delivered past `production_target`'s maximum of 300 (#884, fix in review).

### Look views

`GameSight.build(...).lookup(view, id)` as the responder calls it, for every view in `LOOK_VIEWS`
plus `nukes`, `now`, `live` and an unknown name, with no id, the own tag, foreign tags, a bad tag,
state ids and bad ids. Saves: the 1936 and 1937 fixtures (trimmed, 100 KB), CFD_1939 (GER),
R10_S4c_1941 (GER), BENCH_ger_1942_s1 (SOV). Reads took 48-116 s; no view answered empty where
the save had data; the world tree wrote 62-164 pages, none under 30 bytes. `research id=POL` on
1939 raised ValueError (#865, fix in review). The 28 hook views (air_missions ... coast) answered or
refused with a reason; `tension` takes about 5 s a call (sent to the save-reader owner). A later read of the 1941 save for the hook views took 410 s, with other agents'
jobs on the PC; the save-reader owner has the read time.

On the trimmed fixtures `public` says "no save has been read yet" when the save had no facts; not
confirmed on a real 1936 save (none exists in the rig), so not filed.

### Saves

`WorldWatch.check` on an empty folder, a zero-byte file, binary garbage, a `HOI4bin` header, a zip
header, `autosave_temp` alone and next to a good save, a newer cut save, a save being written while
read, a non-ASCII name, and a save deleted after a read: all refused or read with a reason. A text
save cut at 60% (39 MB of 65 MB) was read as complete with no note, and 27 views shrank (air 7,133
to 97 characters, faction 937 to 109): #891, save-reader owner.

### Restart and recovery

`play --headless --fake-game --provider scripted`: killed after 12 s and resumed (`--resume`,
exit 0, transcript continues), a torn last line in transcript.jsonl, no transcript, and the fake
game's game.log truncated mid-run: all exit 0.

### Concurrency

`cmdchannel.FileLock` (the install lock) with a holder that is killed while six others wait: the
first waiter took over 0.3 s after the stale time, the six ran one at a time, the lock file was gone
at the end. The 3-country dry run installed three responders into one mod folder without a hang.

### Mods (read only)

`index`, `index --country`, `mod-actions --offline`, `paths`, `mod-atlas --no-checks` and the
offline channel with every order kind, for Kaiserreich, TNO, Millennium Dawn, Old World Blues, Red
Flood, KaiserreduX, Europe in Flames, Expert AI, East Showdown and a small one (50 Construction
Slots). No traceback; atlases of 0.9-8.4 MB. `paths --country GER` on East Showdown (no GER)
printed a generic menu, as did `paths --country XXQ` on vanilla (#897, fix in review); `mod-actions`
refuses both.

## Live rows

Run in the rig through `hoi4-harness soak run` (play-ai with `--continue-save`, `--hook-docs`,
`--user-dir C:/dev/hoi4-rehearse/user`, the command DLL), the lock taken with noclobber and
released after each session; the playset checked against a copy taken before.

| Session | Save, start | LLM countries | Preset | Game days | Wall | Result |
|---|---|---|---|---:|---:|---|
| L1 | CFD_1939, 1939-08-15 | GER | commander (default) | 95 | 14.0 min | end date reached, 0 nudges; chat to GER and GLOBAL answered; 0 of 10 events answered by the LLM; first chat answer quoted the previous game's 1942 wars (#908) |
| L2 | R10_S4c_1941, 1941-01-10 | GER, SOV, ENG | general | 90 | 34.6 min | end date reached; the date stood at 1941-03-07 for about 12 min until soak's one nudge; 12 holds, longest 11.4 s; chat to SOV and GLOBAL answered by all three; game_date.json read 1942-07-27 from the previous game's log before the new log (#908) |
| L3 | CFD_1939, 1939-08-15 | ITA | advisor | 61 | 10.4 min | end date reached, 0 nudges, 3 holds (longest 3 s); chat to ITA answered and corrected itself when war came; game_date.json again read 1942-08-10 from the previous game first (#908) |
| L4 | CFD_1939, 1939-08-15, then `soak run --resume` with a later end | SOV | standard | 31 + 25 | 9.7 + 4.9 min | both legs reached their end; the resumed leg started from the autosave the first left (1939-09-16), as test_776 has it, and its live channel was ready after 26 s |

Every session: dlc_load.json identical to the copy taken before, the lock released by content
match, no window input, no console, model calls on the subscription.

## Issues

Fixes go to `main` through the merge steward: #917 carries the twelve offline fixes (one branch), #913
the three found from the owner's live session (built on #862), #925 the usage-ledger one.

| Issue | What | Owner | State |
|---|---|---|---|
| #864 | soak/bench-live --help exit 2 | e2e | PR #917 |
| #865 | foreign research look raises | e2e | PR #917 |
| #866 | control default in help | e2e | PR #917 |
| #878 | harness clock without DLL is silent | e2e | PR #917 |
| #884 | desk sends factories past the maximum | e2e | PR #917 |
| #889 | play-ai: --no-person without --ai, EOF, hold ranges | e2e | PR #917 |
| #895 | run-check: missing folder, checks that never ran | e2e | PR #917 |
| #897 | paths invents a menu for an undefined tag | e2e | PR #917 |
| #898 | chat to a tag nobody plays says "sent" | e2e | PR #917 |
| #900 | mailbox system / answer --file traceback | e2e | PR #917 |
| #902 | soak launches the game for a save already past --end | e2e | PR #917 |
| #904 | soak accepts speed 0/9 and an empty --ai | e2e | PR #917 |
| #908 | a new game starts with the previous game's wars and date | live checks | open |
| #909 | a responder started outside play-ai indexes another playset (SOV dropped) | e2e | PR #913 |
| #910 | 124 false "another patcher's copy" lines per responder start | e2e | PR #913 |
| #914 | two vanilla files refused for an end-of-file brace imbalance | e2e | PR #913 |
| #924 | usage rows name the CLI's helper model (3 planner calls a country) | e2e | PR #925 |
| (events) | L1: 0 of 10 events answered by the LLM with events=llm | live checks | routed |
| #887 | play-ai starts with an undefined tag | v1 lead | open |
| #891 | a cut save is read as complete | save reader | open |
| (prompt) | no DLL: the profile still tells the LLM "command DLL" | prompt tone | routed |
| (perf) | `tension` view about 5 s a call | save reader | routed |

## Not covered

- A 1942 save live: the rig's 1942 saves were in use by the micro bench all night; 1942 ran offline only.

- A 1936 start live: no 1936 save exists in the rig, and starting one needs the menus (no input).
- Expert AI live: it is in the Workshop folder but not in the rig's playset; offline rows only.
- A person playing alongside live: the rig sessions have no person at the keyboard.
- macOS and Linux: CI only.
