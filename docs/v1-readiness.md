# v1 readiness

What stands between the harness and a v1 a first-time user can run, item by item. Started
2026-12-27 from every open issue (134), the graders of the latest runs (livechecks A,
rehearsal 10 S1/S5/leg 2, speed5, micro), [roadmap.md](roadmap.md) and the README.

Each item is in one of five states:

- **done**: every Acceptance clause met with evidence; ready to close (or closed).
- **owned**: another agent is working on it now (named).
- **offline**: can be fixed now with code and tests, no game. The PR is named once merged.
- **rig**: only clauses that need a running HOI4 game remain. The clause is named.
- **owner**: needs a person: a decision, money (paid API keys), a second machine or player.

## Counts

Of the 134 issues open on 2026-12-27:

| State | Issues |
|---|---|
| done, ready to close | 12 |
| owned by another agent | 27 |
| offline | 8 |
| rig | 67 |
| owner | 20 |

Filed since: #873 (CLI help, PR #875) and #876 (hold span, pause-setting agent). Of the 8 offline
items, 5 have a PR (#487, #516, #527/#543, #534, #873); #564 and #876 went to the pause-setting
agent; #486 and #246 item 28 stay offline at low priority, neither on a player's path. Nothing
offline is left that blocks v1: what remains is rig runs and owner rulings.

## Offline (fixed here, one PR each)

| Issue | What | State |
|---|---|---|
| #487 | hire_advisor guard and charge use the nominal cost, not the cost after the slot's cost factor | PR #871 |
| #486 | add_faction_goal ignores a faction's extra goal slots (stricter than the screen, never looser) | offline, low priority: needs a capacity cell on the live op and capacity-ranked triggers |
| #534 | the focus check matches any window whose title has the game's name | PR #883 (the check now asks the window's process) |
| #516 | `tool plan` lists a set_focus_path a later one replaced as still in force (rehearsal 9) | PR #870; clause (c) stays rig |
| #527, #543 | macOS/Linux test flakes: the localisation read count still counts every `read_text` | PR #879 counts only the test's own files; closing wants CI loops after merge |
| #564 | the apply phase still runs at speed 1 | left to the pause-setting agent (same code, clock.py and pace.py, PR #868) |
| #481b (grader) | 92 of 213 turns "decided on another date than plan_start's" under `--clock-hold urgent`, where a turn that is not held runs with the game going by design; the clause should count held turns only | owner (#481 is an epic) |
| #876 (livechecks A #644b) | ENG's urgent hold has 37.5 s between its begin and end rows while the game advanced 105 game hours; either the cap released the pause without an end row, or the span is not paused time | filed as #876; overlaps the pause-setting PR #868, left to that agent |
| #246 item 28 | sensing audit leftovers (guarantors of directive targets, energy under 100%, own states lost) | offline, low priority: a developer audit tool, not on a player's path |
| #873 | `hoi4-harness --help` listed fake-game-only commands as if they worked on a real game; `calibrate` crashed without a terminal; a missing game dir said nothing about `--game-dir` | PR #875 |
| docs/play-ai.md | said a revised plan applies at the next launch (the live channel applies it now) and left out five options | PR #885 |
| first run | fresh venv, `pip install -e .`, `hoi4-harness play --turns 20` offline, `hoi4-harness platform`: all work | checked 2026-12-27, nothing to fix |

## Owned by another agent

| Issues | Owner |
|---|---|
| #637, #612 | save-reader speed |
| #816 (PR #820), #614 live clause, #545 and #482a/b grader fails of livechecks A | chat reply speed |
| #823 | responder startup speed |
| #824 (PR #828) | state modifiers |
| #831 (PR #848), #832, #829 (PR #842), #830 (PR #841), #835 (PR #843), #836, #837, #838 (PR #845), #844, #847 (PR #850), perception coverage (PR #826) | perception packages P1-P7 |
| #734, #798, #805, #833 (PR #839), #840 | front micro and its bench |
| #827 (PR #846), #849, #725, #783, #782, #673, #699 | live checks / probe session P |
| #861, #864, #865, #866, #877, #878, #880, #884 (PRs #867, #881) | end-to-end audit agent |
| #854 (PR #868), #876, #564; PR #859 | prompt tone and the pause setting |
| prompt tone, pause setting | prompt tone agent |

## Rig (a running game)

Each issue is open only on the live clause named. Most map onto a grader clause
(`hoi4-harness rehearsal-grade`) and a session in [rehearsal10.md](rehearsal10.md).

| Issue | Live clause left |
|---|---|
| #7 | a directive visibly changes a major's behaviour (protect POL by ENG/FRA, strong weights) |
| #135 | balance of power read against the screen on a country that has one (DEN, ETH, FIN, PRC) |
| #136 | a mod GUI button pressed live (Expert AI or TNO) |
| #137 | LLM-driven fronts and research live, routes re-scoped after #568 |
| #139 | an enemy division next to the line shows in the brief, checked on screen |
| #157 | one 1936-1948 run on DX11 under 48 GB (clause 3 struck by #568: owner) |
| #234 | `ai-intent` calibration against a directive of known weight |
| #302 | the contested focus running in the next save |
| #304 | 3 runs per arm on the Spain scenario (or the owner takes the docs fallback) |
| #324, #349 | one effect per order kind read back from a save |
| #384 | `--new` over a played folder, plan names nothing old |
| #390, #391, #394, #396, #398 | rehearsal clauses for world lines, news, conferences |
| #412 | production_target on fighter and ship_hull_light holds factories a game month |
| #413 | a spy_operation starts |
| #416 | a hire acked with the advisor in the slot; occupation law |
| #418 | an embargo charged 100 PP; a steered NAP sent |
| #419, #547, #554 | a project started; error.log clean; prototype option taken |
| #420 | a faction goal added; a member removed |
| #427, #428 | error.log clean on load; targeted decision, list-row and inlay presses |
| #435 | one Workshop mod loads before llm_bridge; a mod-only order acked |
| #437, #477, #667 | an LLM event answer taken by the game (0 so far; #827 first) |
| #439 | set_focus_path followed with historical focuses off |
| #440 | test F, a conference takes a wanted state |
| #446 | one third-party `k=war` line |
| #447, #448, #453 | views against the game's screens from the LLM's seat |
| #450 | an AI request answered in game, read after the next autosave |
| #451 | live test 8: an unweighted focus weighs 1 |
| #456 | `tests/live/test_456_scope_probe.py` on a running game |
| #480 | a battle plan drawn and executed by command |
| #482 | quiet in real minutes, slow-turn wait, locate under a minute (code clauses met) |
| #502 | events, diplomacy, production desk by command, 50 orders in a row |
| #515 | an enemy landing logs kind=30 and an urgent alert |
| #530, #540 | rear move, withdraw, S11; fronts vs fronts-unpaired arms |
| #533, #563 | looks under a `--clock-hold pause` hold |
| #535 | live evidence posted on the issue (livechecks A, ger/chat.out, llmb_cmd.log acks, no crash folder); needs the negative-control quote, then close |
| #537, #542 | nonexistent group handle refused; wrong-class probe |
| #544 | a production answer posted by command and seen in the next save |
| #545 | a person chats during a harness hold |
| #614 | no `speak looks` line above the cap in a live run: livechecks A had speak looks up to 33.6 s and chat looks 40.1 s against the 10 s cap (commented; chat agent) |
| #558 | the first tree build dated the start save's day (new log line) |
| #570, #577, #595 | rehearsal checks of the ledger, coasts, cycle report |
| #574 | memsight scanner fixes, then another calibration round |
| #586 | `--continue-save` shown live (comment on the issue); the resume clause still needs a CLI `clock resume` log |
| #629 | a run from a save with a focus in progress |
| #764 | no diplomacy burst after a live load |
| #769 | a three-LLM session with a `when` goal review |
| #818 | a bomb dropped in a game with the new mod |

## Owner (a person)

| Issue | What is needed |
|---|---|
| #22, #23 | a second provider's key, a usage export: paid API, out of scope for zero spend |
| #31, #33, #91, #113, #161 | superseded by the no-input rule (#568): close, or re-scope onto the mailbox/DLL routes |
| #388 (3), #397 (f, h), #410 (e) | clauses reversed by owner decision #467 (no tone or plan-leak checks): strike them; the rest is rig |
| #327 | accept the reworded 1939 clause (the premise was false), then close |
| #546 | rule on "completed and not taken back since" (the game uncompleted Speer's focus) |
| #615 | clause 4 met on the grader's reading; the owner called it half met (prompt not captured) |
| #702 | close on the install reading, or a rig run with BBA/NSB off |
| #819 | accept the narrowed scope (default lookup only), then close |
| #530, #537 | reword a clause (cap artifact; "into another army") |
| #468, #469, #470, #471 | a Linux and a macOS machine with the game |
| #481 | epic: decide scope or split per item |
| #85, #183, #307 | research and epics, no closable Acceptance |

## Done (ready to close)

Closing was refused by this session's permission check; the closing comments, clause by clause,
are written and wait for the owner (or a session allowed to close issues).

| Issue | Evidence |
|---|---|
| #415 | #426 (3c96789), test_415_mio_live.py; the live check is outside its Acceptance |
| #417 | #434 (c341e7c), test_417_steer_patch.py; wiring in #443, add_missing in #457 |
| #474 | #478 (e1c22e2), test_474_command_map.py; live P1 passed 12-25 |
| #479 | #526 (655e830), #501, test_479_cmdchannel.py; 200 CPauseGame acked in the rig |
| #508 | duplicate of #512 (fixed in #505); macOS recurrence in #527 |
| #517 | #523 (b7ac749), test_517_manpower_top_bar.py; mpf_k within 1% live (rehearsal 9) |
| #528 | #529 (4d33f6b), #538 (f777593); redeploy and CMove confirmed in saves |
| #639 | e0a83bc, test_639_micro_lands.py; live A/B 10 posted=1, 7 arrivals |
| #647 | #653 (d0922c1), test_647_urgent_hold.py; live 4.0% held, longest 17.4 s; default since #785 |
| #654 | #671 (7852900), test_654_soak.py; later soaks showed leg 2 and the stall nudge |
| #660 | #732 (a630731), test_660_micro_hold.py; live A/B |
| #722 | every item settled or filed: #755, #796, #801; #782 and #783 carry on |

## Grader notes from the latest runs

- livechecks A `#565` fails as "0 chat looks including state 16" while the replies say the model
  looked: the models used their own `look` tool, which writes no `chat looks (` line. The grader
  reads only the pre-look. Not a harness bug; grader limitation.
- livechecks A `#545` counts a look refused because the person had paused the game (player
  clock, not a harness hold) as a fail, though it was answered from the save with its date.
  Some looks returned "nothing in the newest save" for a country (SOV) and a state (219): sent to
  the chat agent.
