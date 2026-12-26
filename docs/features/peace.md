# Peace conferences

Module: `src/hoi4_harness/peace.py` (listed in `hooks.PLUGINS`). Tests: `tests/test_peace.py`,
`tests/test_394_peace_surrender.py`, `tests/test_440_peace_aims_live.py`.

The AI player's country is run by the game's AI, so at a peace conference the game's AI bids for
it. This feature shows the model what a conference would split and the rules the AI bids by. It
also lets the model say what it wants from the peace. Those aims are compiled into the AI's own bid
rules.

## What the model can see: view `peace`

- **No id (own country).**
  - The conference in the newest save. This is the save's top-level `peace_conference` block, which
    is empty outside a conference. When a conference is under way, the block is shown flattened as
    saved.
  - Every war the country is in: the enemy, the start date, casualties on both sides, and the war
    score parts the save tallies for each side (`war_score_first_vs_second` /
    `war_score_second_vs_first`: equipment damage, province capture, casualties, convoys and so on).
    Provinces captured are counted, not listed.
  - The model's side: the country plus everyone at war with its enemies. For each, the war score
    against those enemies, and the country's share of that total.
  - States its side holds that belong to someone else, marked when the state is its core or claim.
    Also its own states that others hold.
  - War goals in which it is the actor or the recipient.
  - The ai_peace desires and cost modifiers whose triggers name its tag (the first 20), a count of
    the generic desires (listed by `id=rules`), how the AI adds desires up, and the peace defines that decide the split
    (`PEACE_SCORE_SCALE_FACTOR`, `PEACE_SCORE_DISTRIBUTION`, `PEACE_CONTEST_REFUND_FACTOR`,
    `PEACE_BID_FOLD_AGAINST_PLAYER_CHANCE`, `PEACE_AI_EVALUATE_FOR_NON_ALLIES`, ...).
- **`id=TAG`.** The same view for another country, without its rules. It shows only the war goals
  that involve the model's own country.
- **`id=rules` / `id=costs`.** Every desire or cost modifier in the playset, by name.
- **`id=<rule name>`.** One rule in full: file, types, value, category and its `enable` block.
- **`id=<state id>`.** One state: its owner, who holds it, whose core it is, who claims it, and the
  rules that name it.

On the real 1939 autosave the own-country view is 8 to 12k characters. `id=rules` is about 9k and
`id=costs` about 6k. Reading the save takes about 4 s for 72 MB. The result is cached per save file.

**Visibility.** All of this is on screen for a player: wars and their participation (war screen),
occupation and cores/claims (map modes), war goals that involve you (diplomacy), and the game files.

**Header line** (`@government`). While at war, one line says that the AI bids for the country at a
conference, that `peace_aims` orders set what it goes for, and that a capitulation is not a peace:
a war ends when a whole side is out, a Conditional Surrender is accepted or an event ends it
(a white peace, a limited conference), and only a conference makes the aims count.

**News** (`@news`). The bridge's `LLMB|v5|evt|...|kind=39` (`on_before_peace_conference_start`),
`kind=34` (started) and `kind=35` (ended) lines are reported as "peace conference is about to
begin/began/ended: A (a winner) and B (a loser)" when the model's country is one of the two.

## When a conference happens (#394)

A conference opens only when a war ends: one whole side is out, the losing side's war leader's
Conditional Surrender is accepted, or a scripted ending closes that one war. The install has
both kinds of script: events call `white_peace`, which ends the war with no conference, and the
effect `start_peace_conference` ("Starts a limited peace conference", `effects_documentation.md`)
opens one; `ITA_forced_italo_ethiopian_peace_deal` (`common/scripted_effects/ITA_scripted_effects.txt`)
uses it for Italy's war on Ethiopia (#722 item 8). No define or localisation line opens a
conference when a side's majors capitulate. **A capitulation is not a peace.** A country that capitulates
is out of the fighting, but its war goes on beside its allies, and nothing it held is split until
the whole war ends. Rehearsal 5 (12-18, GER against a person, 1939-1942) shows it: POL, BEL, HOL,
LUX, FRA, NOR, YUG and GRE capitulated to GER (evt kind 2 in game.log), their war lines read
`surr=100` to the end, and the log has no kind 34 or 35 line at all, because ENG fought on and none
of GER's wars ended. The one conference of that game (China's, 1942.02.14) had no harness country
in it, and the hooks then logged only the harness's own.

So the bridge now also hooks `on_before_peace_conference_start` (`common/on_actions/_documentation.md:26`,
kind 39, harness only) and counts every call of the three conference hooks in the global variables
`llmb_pc_before`, `llmb_pc_started` and `llmb_pc_ended`, for every conference in the world. Once a
week, once any of the three has counted a call (so a hook that never fires cannot hide the others),
each harness country prints them:
`LLMB|v5|pcn|tag=GER|before=8|started=8|ended=8`. Tags and the date only: the old weekly `peace`
line read `pc_*` triggers outside a conference and the game crashed after it (11-22). Whether the
counts move for an AI-only conference is live test F (`docs/peace-surrender-live-tests.md`).

## Conditional Surrender: what the model sees (#394, `surrender.py`)

The game's diplomacy screen has one way to end a war short of a whole side falling: the losing
side's war leader offers the strongest opponent a Conditional Surrender
(`DIPLOMACY_PEACE_PROPOSAL_*`, `localisation/english/diplomacy_l_english.yml`). If it is accepted,
the war ends in a conference and the winner gets a share of the conference points. The game refuses
the offer with five reasons (`:55`, `:956-959`), and its thresholds are two defines
(`00_defines.lua:171-172`: war score for the other side at least 0.5, the war at least 3 months
old). Whether the AI accepts is the game AI's own sum (`DIPLOMACY_ACCEPT_CONDITIONAL_SURRENDER_*`,
`:2464-2469`).

- **System text** (every role): what Conditional Surrender is, its rules, that a capitulation is
  not a peace, and that the game's AI decides both the offer and the answer for the model's country.
- **State of the war** (chat, quick, speak and plan prompts; `war_ledger.WarLedger.text`): whether
  the model's country could offer one now, and whether the person could offer one to it, checked
  live on the two rules the log shows, quoted in the game's words: surrender progress (`surr=` on the
  state line and on the person's war line, rounded to 5%; the war screen shows everyone's progress)
  and war length, per war (enemies whose wars began on different days get a line each), from the
  day the log showed the war begin; when it did not (a save loaded mid-war) the length is "not
  known" and points to the view, never the day the log first showed it. For example, on 1942.06.30 of rehearsal 5 with SOV as
  the person: `you offering one: not now: "We have no Surrender Progress." (surrender progress 0%)`
  and `SOV (the person) offering one to you: not ruled out by progress or length (surrender progress
  about 60%, the war 13 months old); still needs the war score and the war leaders right`.
- **View `peace`**, own country: `conditional_surrender` from the save, one entry per enemy (the
  save keeps a `war_relation` per pair and does not say which pairs make one war): when that war
  began and its months, the pair's war score **labelled raw** (the save's tallies, not the
  tooltip's percentage), the share computed from it **labelled inferred**, and the refusals those
  show, for the model's country and for the person. The war leader rules are under `not_checked`,
  never among the refusals: the save names no war leader, so the highest raw score of each side is
  given as a guess, and nobody when no score is above 0 or two tie. Each side's summed raw score is
  shown apart, labelled as counting allies whose war the save does not name.

Read-only: the model cannot make or answer an offer. That is what a player in the AI's seat could
do on the diplomacy screen, but no effect does it faithfully (`white_peace` and
`start_peace_conference` skip the other side's answer and the negotiation) and the game's AI answers
an offer the moment it arrives, so there is no hook to answer it per offer either.

**Held: the surrender directives.** `offer_conditional_surrender`, `accept_surrender` and
`refuse_surrender` (catalog `SURRENDER_DIRECTIVES`) lean the game's AI with `diplo_action_desire` /
`diplo_action_acceptance` and `target = peace_proposal`, values +100 / +100 / -100, with no Expert AI
boost (`modgen.NO_STRONG`). They are behind `HOI4_SURRENDER_DIRECTIVES=1`, **off by default**: while
off they are not generated into the mod, not in the `set_ai_directive` enum and not named in the
system text. **UNPROVEN**: no vanilla file uses `peace_proposal` as a target; the name comes from the
loc key. Live tests A (is the target recognised) and B (does the AI ever send one with the desire
raised) decide whether the switch may be turned on. The values are small on purpose: the acceptance
term is shown to the other side on the tooltip (`DR_STRATEGY_ACCEPTANCE` / `_RELUCTANCE`), and a
+/-1000 term would show the person the answer before the game's own reasons (each -20 to +20 per
unit) are read.

## What the model can do: order `peace_aims` (live since #440, parity wave 2d)

```json
{"name": "peace_aims", "arguments": {
  "take_states": [763, "Memel"],       // state ids or names, for yourself
  "give_states": {"LIT": [11]},        // states for an ally or subject to take
  "puppet": ["POL"], "liberate": ["EST"], "force_government": ["HUN"],
  "leave_states": [64],                // never bid on these
  "drop_states": [12], "drop_countries": ["ROM"],   // forget the aims set on these
  "only": true,                        // bid on nothing outside the aims in force (false: lift it)
  "clear": true                        // drop every aim first
}}
```

- **Each aim is a variable.** Nothing is compiled per plan; the order sets variables that the
  desires in the mod's own `common/peace_conference/ai_peace/llmb_<TAG>_peace.txt` read. That file
  is the same for every plan, so aims set while the game runs count at the next conference.
  - On a state, `llmb_pa_<TAG>`: 1 take it, 2 leave it alone, 100 + n give it to country n (n is
    the country's place, from 1, in the playset's sorted tags: `peace.tag_numbers`, the same list
    as the mailbox's `tags` table).
  - On a target country, `llmb_pa_<TAG>_puppet`, `_liberate` or `_govt` = 1: one of the three, the
    newest (setting one clears the other two; one order naming a country under two keys is refused).
  - On the country itself, `llmb_pa_<TAG>_only` = 1 while `only` is on.
  - Unset, every desire is off and the AI bids as the game's own rules say.
  - A save writes these names in lower case (`llmb_pa_ger`, `llmb_pa_ger_puppet`), as it does every
    variable name; `peace.saved_aims(text, tag)` reads them back. A search for `llmb_pa_GER` finds
    nothing even when the aims are set (rehearsal 8, #440).
- **Live.** The route table lists `peace_aims` as Live through the op `peace.aims`. One post
  carries a whole order: a0 (`head`) is the switches (1 clear first, 2 only on, 4 only off), a1-a7
  one aim each as `kind * 100000 + id` (1 take, 2 leave, 3 give, 4 drop a state; 5 the country
  the next gives go to; 6 puppet, 7 liberate, 8 force government, 9 drop a country). Every
  argument is carried, not branched on, so the op is one leaf in the country's op file, a call
  of `llmb_<TAG>_peace_live`; the decoder and the trees over every state and every country are in
  `common/scripted_effects/llmb_<TAG>_peace.txt`, written at every live install
  (`baked.install_live_for` / `write_live_files`) and at every plan install. `mb_ops.normalise_order`
  turns the order's arguments into the cells (`peace.live_args`). An order of more than 7 aims (a
  country you give states to takes one more) is refused before the post with how to split it:
  several orders add up. Any refusal of a live order is marked not live, so the reply says it
  will not happen, never "goes into the plan".
- **The plan path sets the same variables** (`64 = { set_variable = { llmb_pa_GER = 1 } }`,
  `POL = { set_variable = { llmb_pa_GER_puppet = 1 } }`, ...), in the same order as a post:
  clear, drops, aims, `only`.
- **Aims add up; the newest aim on a state or country wins.** A state left alone by one order and
  wanted by a later one is wanted. Until 2d each order was a set of desires behind its own flag
  (`llmb_peace_aims_<N>`) and a leave outweighed a later want while both were in force; the
  flags are no longer read.
- **Drop and clear.** `drop_states` / `drop_countries` forget the aims set on those. `clear: true`
  runs `llmb_<TAG>_peace_clear` (every state's and every country's variables of this country
  cleared, `every_possible_country` so a country not on the map is reached too, `only` off); with aims in the same order it clears first.
- **The desires.** Every entry starts with `tag = <TAG>`.
  - Wanted actions get `ai_desire = 5000`: take (`FROM = { tag = <TAG> }` and the state's value 1),
    give (one entry per country of the playset, the country itself included, so a live
    "give" to itself, which a post cannot refuse, counts as a take: `FROM = { tag = X }` and the state's value
    100 + n), puppet / liberate / force government (`FROM` holds the variable).
  - Left alone gets `-10000` for every action type on that state.
  - `only` adds a `-10000` entry per action type for what no aim in force wants. A state given to
    an ally is spared for any taker but the country itself (one entry per ally there would
    repeat them all).
  - Scopes follow the documentation: `FROM` is the taker, `FROM.FROM.FROM` the state.
    `force_government` reads `FROM` as the country the government is forced on, as vanilla
    does (`democracy_force_government_on_austria` checks `ROOT.FROM = { tag = AUS }`).
- **Size.** On vanilla 1.20 GER's two files are 83 kB (desires) and 232 kB (effects); the op file
  gains one leaf.
- **Refusals.**
  - Demands that ai_peace has no type for are refused with `OrderError`: `take_navy`, `reparations`,
    `demilitarize`, `resource_rights`, `dismantle_industry` and `annex`.
  - So are unknown keys, unknown states or tags, your own tag (in the plan; a live post does not
    know the posting country, and the decoder has no leaf for it), a state both wanted and left
    alone, given to two countries, or both dropped and set, and an order with no aim or switch.

**Faithfulness.** A desire changes what the AI wants and nothing else. The ai_peace documentation
says: "This affects AI behavior but not the cost". The AI still pays each action from its own
conference score, at the game's cost modifiers. It can bid only on what the game offers a winner,
and it contests and folds by the game's defines. Nothing skips the other side or charges less. Other
countries' bids are untouched: every entry needs the country's own tag.

## Files read

- Save: top-level `peace_conference`, `states/<id>/owner|controller`,
  `countries/<TAG>/cores|claims`, every `war_relation` block (under
  `countries/<A>/diplomacy/active_relations/<B>`), and `wargoaldata_actor/_recipient/states/type`
  entries. All were checked against a copy of the 1.20 autosave of 1939.10.1: 1081 states, 8
  occupied in full, 4 wars, 32 war goals, cores for 320 countries. `peace_conference={ }` was empty
  in that save and in the 40 newest saves, so the in-conference layout has never been seen. That is
  why it is shown as raw text.
- In that save, GER's country block has lines that start at column 0. Section ends are found by the
  next top-level key, not by the first `}` at the start of a line.
- Game: `common/peace_conference/ai_peace/*.txt`, `common/peace_conference/cost_modifiers/*.txt`
  and `common/defines/*.lua`, through `Playset.layered`, so mods are included.

## Script keys and where they were proven (game 1.20)

| Key | Proof |
| --- | --- |
| `peace_ai_desires`, `peace_action_type`, `enable`, `ai_desire`; the types `take_states puppet force_government liberate`; ROOT = negotiator, FROM = taker, FROM.FROM = giver, FROM.FROM.FROM = state | `common/peace_conference/ai_peace/_documentation.md` |
| Every file of the folder is loaded | 16 vanilla files (`00_misc.txt`, `SOV.txt`, `GER.txt`, ...), each its own `peace_ai_desires` block |
| `tag = SOV` at the top of `enable` (ROOT scope), `FROM = { tag = ROOT }`, `FROM.FROM.FROM = { OR = { state = 73 ... } }` | `ai_peace/SOV.txt` (`SOV_wants_konigsberg`, `SOV_claims_histo`) |
| `FROM` is the target of `force_government` | `ai_peace/00_misc.txt` `democracy_force_government_on_austria` (`ROOT.FROM = { tag = AUS }`), `cost_modifiers/00_generic_peace.txt` `democracy_force_government_on_evil_fascism` (`ROOT.FROM = { has_government = fascism }`) |
| `FROM` is the released tag for `puppet` / `liberate` | `ai_peace/00_misc.txt` comment on `generic_influence_cutoff_force_government_fascism_unaligned`, `:1122-1125` |
| `set_variable`, `subtract_from_variable`, `clear_variable`, `every_state`, `every_country` (scopes any) | `documentation/effects_documentation.md` (`## set_variable` :7890, `## subtract_from_variable`, `## clear_variable`, `## every_state`, `## every_country`) |
| `check_variable = { v > n }` in any scope (a state's, the taker's) | `triggers_documentation.md:2136` |
| `set_variable = { x = ROOT.y }` (another scope's variable as the value) | `events/TOA_Generic_Events.txt:2836` (`ROOT.monroe_defender`); `:2733` (`PREV.`) |
| `<state id> = { ... }` and `<TAG> = { ... }` as effect scopes | the mailbox's own ops (op 13, op 14) and vanilla events throughout |
| `always`, `tag`, `state`, `AND`/`OR`/`NOT` in ai_peace | `triggers_documentation.md:1184, 7727, 7639`; `ai_peace/00_misc.txt:38` |
| `peace_action_modifiers`, `cost_multiplier`, `category` | `common/peace_conference/cost_modifiers/_documentation.md` |
| `on_peaceconference_started/_ended` (the bridge's kind 34/35 lines) | `common/on_actions/00_on_actions.txt:5112, 5981` |
| `on_before_peace_conference_start` (kind 39), ROOT winner, FROM loser | `common/on_actions/_documentation.md:26`; vanilla `05_lar`, `12_wuw`, `14_sea`, `16_taog` |
| `add_to_variable = { global.x = 1 }`, `[?global.x]`, `check_variable` | `00_on_actions.txt:269`; `decisions/_debug_decisions.txt:149`; `triggers_documentation.md:2136` |
| Conditional Surrender rules and wording | `localisation/english/diplomacy_l_english.yml:52-56, 956-959, 1622-1628`; `00_defines.lua:171-172, 2464-2469` |
| `target = peace_proposal` | **unproven**: no vanilla use; live tests A and B |

## Limits

- **Aims apply at the next conference, not at once.** A post sets the variables within a second
  or two; the AI reads them only when a conference opens. AI-only conferences resolve at once, so
  aims must be set before the war ends.
- **The desire is a want, not a guarantee.** The AI still runs out of score, loses contests, and can
  bid only on states the conference offers. `PEACE_AI_EVALUATE_FOR_NON_ALLIES = false`, so
  `give_states` reaches only allies and subjects.
- **Vanilla desires still count.** They are summed with ours. Vanilla runs from -1000 (the influence
  cutoffs) to +2000 (`release_ukraine_...`, `00_misc.txt:1268`; the next is +1500). +5000 and
  -10000 outweigh any likely sum of them, but the AI still ranks our wanted actions against each
  other by their totals.
- **Some demands cannot be steered.** Navy, reparations, demilitarised zones, resource rights and
  dismantling have no ai_peace type. The AI decides them itself, and the order refuses them.
- **The war score is a tally, not a forecast.** The view shows the save's tallies and the
  country's share of its side's total. It does not compute conference points: state values are
  not in the save.
- **Aims apply only when a whole war ends.** See "When a conference happens": a capitulation
  splits nothing.
- **The model does not see its aims in force.** The variables are in the save, but the view
  does not read them yet; the orders it sent are in its own history.
- **A live post trusts the playset.** The cells number countries as the bound playset does; the
  files are written from the same index at the same install. A stale effects file from another
  playset would give states to the wrong country (the wave 3d stamp refuses stale tables).
- **Live conferences are not shown live.** AI-only conferences resolve at once, and `on_weekly` does
  not run during one. The bridge's old weekly `peace` line was removed because `pc_current_score`
  errors outside a conference.
- **One core change**, in `baked.py`. `_WAR` no longer matches the evt kinds 34/35. They used to be
  reported as "war: A and B". Now they reach `hooks.notes`, so this plugin reports them.
