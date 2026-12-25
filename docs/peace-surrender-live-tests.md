# Peace conference and Conditional Surrender: live tests (#394)

What #394 built is checked by unit tests and by the 1.20 install's files. These eight tests are what
only a running game can show. Each says what to run, what to read and what counts as a pass. None
has been run yet.

**Where.** Only in the rehearsal rig, `C:/dev/hoi4-rehearse`: the game started with `play-ai`
under the Documents hook (`--user-dir C:/dev/hoi4-rehearse/user --hook-docs`, docs/play-vs-llm.md),
so its Documents is `C:/dev/hoi4-rehearse/user-docs` and its log is
`C:/dev/hoi4-rehearse/user/logs/game.log`. Never the real playset or the real Documents folder.
Save a copy of the rig's `save games` and `harness-runs` folders before each test that changes
the mod, and restore the mod afterwards (`hoi4-harness mod-directives` regenerates it).

**Reading the results.** `game.log` and `error.log` in `user/logs`; autosaves in
`user/save games`; the harness's run folder under `user/harness-runs`. A tooltip is read off a
screenshot of the diplomacy screen with the mouse over the action button.

**Fake human player.** Every step below is something a player could see or do. Console commands
(`event`, `white_peace`, `start_peace_conference`, `annex`, `tag` switching) are not used to make
the result happen: a test that needs a conference waits for a real one, or uses a bookmark where
one comes quickly (below).

**Quick wars.** A conference needs a war to end. In the 1936 bookmark, ITA's war on ETH usually
ends in spring 1936, and in the 1939 bookmark GER against POL alone (before ENG and FRA join, or
with a mod that keeps them out) ends within weeks; the rig can play either side with `play-ai` and
a person as the other.

## A. `target = peace_proposal` is recognised

**Why.** The held directives use `diplo_action_desire` / `diplo_action_acceptance` with
`target = peace_proposal`. No vanilla file uses that target; the name was read off the loc key
`DIPLOMACY_PEACE_PROPOSAL_*`. The game ignores an ai_strategy it does not know, so a wrong name
does nothing and says nothing in the game.

**Steps.**
1. In a copy of the rig's mod, set `HOI4_SURRENDER_DIRECTIVES=1` and regenerate
   (`hoi4-harness mod-directives`). Check `common/ai_strategy/llm_bridge_targets.txt` holds
   `llmb_accept_surrender_<TAG>` with `type = diplo_action_acceptance id = "<TAG>" target = peace_proposal value = 100`.
2. The control: a second copy of the mod where that block's target reads `peace_proposalX` and
   nothing else changes.
3. The person plays the losing side and offers; the AI country is the winner and answers. For
   example the person plays POL and the AI GER in the 1939 bookmark. Give GER the order
   `set_ai_directive accept_surrender POL` (it sets the flag `llmb_accept_surrender_POL`).
4. Play until POL has surrender progress, the war is 3 months old and the war score against POL is
   above 50%, then hover the Conditional Surrender button on GER's diplomacy screen as POL.
5. Read `error.log` from the launch to the hover.

**Pass.** With the real mod, the offer's tooltip lists `DR_STRATEGY_ACCEPTANCE` ("GER has
strategic reasons to accept: " with 100); with the control mod, at the same save, it lists no
strategic reasons, and `error.log` may name `peace_proposalX` (note whether it does: the game may
drop an unknown target silently). With `refuse_surrender` the tooltip shows
`DR_STRATEGY_RELUCTANCE` with -100.
**Fail.** No strategic reasons line with the directive on: the target is not `peace_proposal`
(try the names in the game's exe strings next), or the acceptance does not read ai_strategy for
this action at all.

## B. The game's AI ever sends a Conditional Surrender with the desire raised

**Steps.**
1. With test A passed, set `offer_conditional_surrender <person's tag>` on an AI country that is
   losing a war against the person's country: surrender progress above 0, the war 3 months old, the
   war score for the person above 50%, and the AI country its side's war leader.
2. Play on for two game months at speed 3, watching the person's notifications.
3. Repeat once with the directive off (the control).

**Pass.** With the directive on, the person receives at least one "offers to capitulate" request
(`DIPLOMACY_PEACE_PROPOSAL_REQUEST_DESC`) from the AI. Note how many days it took. With it off,
note whether one came anyway (the game's own desire). **Fail.** None in two months with the
directive on: the desire target is not read, or the AI never offers whatever its desire. Either way
the switch stays off.

## C. Value calibration

**Steps.** With A and B passed, repeat A's hover with values 25, 50, 100 and 200 (edit
`modgen.STRATEGIES`, regenerate). Note the other terms on the tooltip (manpower in the field,
world tension, war support, embargoes, own surrender level, minor war:
`DIPLOMACY_ACCEPT_CONDITIONAL_SURRENDER_*`, `00_defines.lua:2464-2469`) and their sum.

**Pass.** A value is found that tips a close case without swamping the game's own reasons (the
total moves across zero only when the game's own sum is within that value of it). Record it in
`modgen.py` with the tooltip numbers. A value of 1000 or more fails by design: it would show the
person the answer outright.

## D. The war score ratio against the tooltip

**Why.** The view `peace` sums the save's raw tallies (`war_score_first_vs_second` and the reverse)
per side and shows the other side's share, labelled inferred. The game's own figure, in
`DIPLOMACY_PEACE_PROPOSAL_NOT_WARSCORE_ENOUGH` ("currently N%"), may be computed differently.

**Steps.** In a war where the offer is refused for war score, hover the offer and note "currently
N%". Save at once (a manual save in the rig is a player's action), read the view `peace`
(`hoi4-harness` view with that save) and note that war's `their_share_inferred` (under `wars`). Repeat at three points of one
war.

**Pass.** The inferred share is within 5 points of the tooltip at all three. **Otherwise** record
the three pairs in `docs/features/peace.md` and keep the "inferred" label; if a fixed formula fits
(per war, not per side; weighted parts), change `surrender.war_view` to it and its test.

## E. War leader inference

**Why.** The save names no war leader; `surrender.war_view` takes the side's highest raw war score.

**Steps.** In two wars with more than one country a side (GER, ITA against ENG, FRA; and SOV
against GER with ENG), hover each side's member's offer button and note who the game names in
`DIPLOMACY_PEACE_PROPOSAL_THEY_NOT_WAR_LEADER` ("the strongest opponent, X") and who is refused with
`_YOU_NOT_WAR_LEADER`. Compare with the guess under `not_checked` in the view `peace` of a save of
that day.

**Pass.** Both match in both wars. **Otherwise** record what the game names (the war's starter, the
faction leader, the biggest army ...) and change the guess to it. Either way, only then may the
leader rules move from `not_checked` to the refusals.

## F. Conference lines and the ai_peace route

**Steps.**
1. While the game runs with the live channel on, give the AI country a `peace_aims` order with one
   state it would not take on its own (`take_states: [<a state of the enemy it does not hold>]`)
   and one to leave (`leave_states: [<a state it holds>]`), in a war that will end (a quick war
   above). It goes live (#440): the reply says "live", and `deliver.jsonl` has the post with op
   `peace.aims` and ack ok=1.
2. Save at once (a manual save is a player's action) and read the save: the wanted state's block
   holds `llmb_pa_<tag>=1`, the left one's `llmb_pa_<tag>=2`, and no other state has the variable.
   The save writes variable names in lower case (`llmb_pa_ger`, not `llmb_pa_GER`; flags keep
   their case): read it with `peace.saved_aims(text, "<TAG>")`, or search without case.
3. Play until the war ends.
4. Read `game.log` for the conference lines and the weekly counts, `error.log` for any line naming
   `llmb_<TAG>_peace` (either file), and the next autosave for who owns the two states.

**Pass.** The save shows the variables after step 2; `error.log` names neither peace file;
`game.log` has `evt|...|kind=39|detail=before`, then `kind=34`, then `kind=35`, naming the AI
country and the loser; a weekly `LLMB|v5|pcn|tag=<TAG>|before=N|started=N|ended=N` line after it
with N at least 1, and N rising later for a conference with no harness country in it (any AI-only
war that ends). The AI took the wanted state if the conference offered it and it had the score,
and did not take the left state. **Fail.** No variable in the save, searched without case (the op's leaf
or the decoder does not work; `ROOT.llmb_pa_v` from a state scope does: rehearsal 8); an
`error.log` line for
the peace files (a scope or keyword the game rejects in `ai_peace`: `check_variable` inside
`FROM.FROM.FROM`); no kind 39/34/35 line for the harness's own conference (the hooks or the
filter are wrong); counts that never rise for AI-only conferences (the hooks do not fire for
them); the left state taken.

## G. A conference snapshot in `on_peaceconference_started`

**Why.** The live table is unread: the mod's weekly `peace` line crashed the game when its `pc_*`
triggers ran outside a conference (11-22). Inside `on_peaceconference_started` a conference is
under way, so a guarded read may be safe.

**Steps.** In a copy of the mod, add to `on_peaceconference_started`:
`if = { limit = { is_in_peace_conference = yes pc_is_on_winning_side = yes } log = "LLMB|v5|pcsnap|tag=[ROOT.GetTag]|other=[FROM.GetTag]" }`
(both triggers are in `documentation/triggers_documentation.md`; check before the run). Run test F's
war to its end with this mod, then load the last autosave before the war ended and end it again.

**Pass.** One `pcsnap` line per winner and no crash, both times. Only then may a later change add
score fields (`pc_current_score` and the rest) to that line, one at a time, each with the same
test. **Fail.** A crash or an `error.log` line about the triggers: the hook runs outside the
conference's scope, and the snapshot stays out.

## H. `peace_aims` while the game runs: add up, newest wins, drop, clear (#440)

**Why.** Since #440 `peace_aims` is live: one post sets the aim variables (`llmb_pa_<TAG>` on a
state, `llmb_pa_<TAG>_puppet` / `_liberate` / `_govt` on a country, `llmb_pa_<TAG>_only` on the
country) through the op `peace.aims` and the decoder in
`common/scripted_effects/llmb_<TAG>_peace.txt`. The fake game's VM runs that script
(`tests/test_440_peace_aims_live.py`); only the game shows that the real engine reads the cells,
switches scope to a state and a country from inside the decoder, and reads `ROOT.llmb_pa_v` there.

**Steps.** While the rig's game runs with the live channel and the mailbox on:
1. Order `peace_aims` with `take_states: [A]`, `leave_states: [B]`, `puppet: [X]`. Save.
2. Order `peace_aims` with `take_states: [B]`, `give_states: {<an ally>: [C]}`. Save.
3. Order `peace_aims` with `drop_countries: [X]`, `only: true`. Save.
4. Order `peace_aims` with `clear: true`. Save.
5. Order `peace_aims` with eight aims (e.g. eight states to take).

Rehearsal 8 (phaseb, 1942) ran one post by hand: `take_states: [219]`, `leave_states: [64]`,
ack ok=1, and the next autosave had `llmb_pa_ger=1` on state 219 and `llmb_pa_ger=2` on 64. So
the engine reads the cells, switches to a state scope inside the decoder and reads
`ROOT.llmb_pa_v` there. Steps 2-5 and the country aims are still to run.

**Pass.** Every order's reply says live and its post acks ok=1. In the saves (names in lower
case, `peace.saved_aims`): after 1, state A
`llmb_pa_<TAG>=1`, B `=2`, country X `llmb_pa_<TAG>_puppet=1`; after 2, A still 1 (aims add up),
B 1 (the newest aim wins), C `100 + n` with n the ally's place in the sorted tags of
`llmb_mb_tables_<TAG>.json`; after 3, X has no `_puppet` variable and the country has
`llmb_pa_<TAG>_only=1`; after 4, no state or country has any `llmb_pa_<TAG>` variable and `_only`
is 0. Order 5 is refused before any post with "at most 7" and how to split it. `error.log` names
neither peace file. **Fail.** Any variable missing or wrong in a save: note which step, and read
the decoder's branch for that kind.

