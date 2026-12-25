# Rehearsal 10: live checks

## Coast and reserve awareness (#577)

Each check needs a running game with the live channel on, the LLM country at war with a country
that can land (GER against ENG from 1940 is the case the rehearsal 8 review is about), and nobody
clicking for the agent. "The tree" is the world-tree folder the responder reads (its `tree_dir`;
`reference/conditions.md` is in the same folder). Record the file, line and game date for each.

1. **The page exists and is dated.** After the first save of the war is read, open
   `<tree>/fronts/coast_reserve.md`. Pass: the `As of:` line names the newest save's date (the
   save file's own `date=`), and, once the live `div` lines are newer than the save, also says
   `live div lines of <date>` with a date no more than 2 game days before the log's newest line.
   Fail: the file is missing, or `(no save read yet ...)` after a save was read.
2. **An empty coast is listed, a guarded one is not.** Pick two coastal states the country holds
   from the page's list and one coastal state not in it. On the save the page names, `look
   view=state id=<state>` for each. Pass: the two listed states have 0 of the country's divisions
   in that save, the unlisted one has at least 1. Fail: any mismatch.
3. **The reserve count adds up.** On the page, `N of M divisions` under "Your divisions not on a
   front line". Pass: M equals the number of own divisions in `look view=divisions` on the same
   save; with a `Live (...)` line, its `divisions_total` equals the top bar's division count in
   the `army` line of game.log on that date. Fail: either differs.
4. **Kaluga shows.** When the country holds divisions in a state an enemy controls, the enemy's
   section reads `in <TAG>-held states: K divisions (...)`. Pass: K equals the sum of `own=` on
   that run's `LLMB|v5|div` lines whose `ctl=` is that enemy (or the save's own divisions in those
   states when the page says `save`). Fail: the line is missing or K differs.
5. **Fog holds.** Pass: no number on the page or in `look view=coast` equals an enemy `foe=` count
   of an enemy-held state on the same `div` run, and every enemy ship count reads `???` or a range
   unless the intel ledger for that country is at full navy intel. Fail: an exact enemy ship count
   at partial intel, or an enemy count from an enemy-held state.
6. **The live look is live and uses only existing ops.** Ask the model (or post through the
   responder's look tool) `look view=now id=coast`. Pass: the answer's `as_of` reads `game hour
   ... (live: asked the game X s ago)` with X under 5; game.log shows only `LLMB|v5|sight|k=front`,
   `k=country` and `k=states` headers for that look (no other `k=`); `divisions_total` equals the
   top bar's division count at that hour; `save_screen` carries its own `save_date`. With the
   channel not yet attached, the answer has `live: false`, the channel's reason in `why`, and the
   save screen. Fail: any of these.
7. **A launch-plan coast rule compiles and fires.** Before launch, give the plan a rule
   `{"id": "coast577", "when": {"coast_unguarded": true}, "do": [<any harmless order>]}` (or a
   goal review with that `when`). Pass: the plan installs; the game's `error.log` has no line
   naming `llmb_cond_coast_unguarded` or `is_coastal`; game.log has `LLMB|v5|plan|tag=<TAG>|rule=
   coast577` within one game day of the first hour a coastal state the country controls has none
   of its divisions. Fail: an error.log line, or no `rule=coast577` line while the page lists an
   empty coast.
8. **A live front_with rule fires when the front opens.** While the game runs and before the
   enemy holds any state bordering the country's land, add a rule `{"id": "west577", "when":
   {"front_with": "<TAG>"}, "do": [...]}`. Pass: `timeline.jsonl` in the run folder has no
   `live_rule_fired` for `west577` before the first complete `div` run with a `ctl=<TAG>` line,
   and has one within one telemetry tick (one game day) after it. Fail: it fires earlier, or not
   within that day.
9. **The landing case end to end.** When an enemy lands on a coast the country holds: Pass: the
   urgent `enemy_contact` alert of #515 arrives within one game day, and the next `look view=now
   id=coast` lists that state in `your_states_with_enemy_divisions_in_them`
   (the `div` run covers a held state with an enemy in it). Fail: the state is missing there while
   that game day's `div` line shows it held with `foe=` above 0.
