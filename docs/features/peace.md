# Peace conferences

Module: `src/hoi4_harness/peace.py` (listed in `hooks.PLUGINS`). Tests: `tests/test_peace.py`.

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
a conference opens only when a whole side is out or a Conditional Surrender is accepted.

**News** (`@news`). The bridge's `LLMB|v5|evt|...|kind=39` (`on_before_peace_conference_start`),
`kind=34` (started) and `kind=35` (ended) lines are reported as "peace conference is about to
begin/began/ended: A (a winner) and B (a loser)" when the model's country is one of the two.

## When a conference happens (#394)

A conference opens only when a war ends: one whole side is out, or the losing side's war leader's
Conditional Surrender is accepted. **A capitulation is not a peace.** A country that capitulates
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

## What the model can do: order `peace_aims`

```json
{"name": "peace_aims", "arguments": {
  "take_states": [763, "Memel"],       // state ids or names, for yourself
  "give_states": {"LIT": [11]},        // states for an ally or subject to take
  "puppet": ["POL"], "liberate": ["EST"], "force_government": ["HUN"],
  "leave_states": [64],                // never bid on these
  "only": true                         // bid on nothing that is not listed
}}
```

- **The rule's effect.** The order compiles to `set_country_flag = llmb_peace_aims_<N>`, where N is a
  stable number (1 to 2^20) naming these aims. When the rule runs, that set of aims is in force.
- **Aims add up (#394).** Every set whose flag is set is in force: two rules with different aims
  both count. Until #394 the order set one flag `llmb_peace_aims` to the value N, so each order
  replaced the last and only the latest rule's aims counted.
- **Clear.** `{"clear": true}` runs `llmb_<TAG>_peace_clear`, a scripted effect in
  `common/scripted_effects/llmb_<TAG>_peace_clear.txt` that clears the flag of every set of aims in
  the plan (and the old single flag). With aims in the same order it clears first and then sets
  these: the old "replace" on demand. `clear` is not part of the aims' number.
- **The mod file.** `common/peace_conference/ai_peace/llmb_<TAG>_peace.txt` holds one
  `peace_ai_desires` entry per aim. Each one is gated with `tag = <TAG>` and `has_country_flag =
  llmb_peace_aims_<N>`.
  - Wanted actions get `ai_desire = 5000`.
  - `leave_states` gets `-10000` for every action type (take, puppet, liberate, force government).
  - `only` adds a `-10000` entry for each action type that matches nothing listed. What another
    set of aims of the plan wants is spared while that set's flag is set (`AND = { has_country_flag
    = llmb_peace_aims_<M> ... }`), so `only` means "nothing outside all the aims in force".
  - A state both left alone by one set and wanted by another sums to 5000 - 10000: left alone.
  - Scopes follow the documentation. `FROM` is the taker, so `take_states` and `give_states` use
    `FROM = { tag = X } FROM.FROM.FROM = { state = N }`, and `puppet` and `liberate` use `FROM = {
    tag = X }`. `force_government` also uses `FROM = { tag = X }`: FROM is the country the
    government is forced on, as vanilla reads it (`democracy_force_government_on_austria` checks
    `ROOT.FROM = { tag = AUS }`; the cost modifiers `democracy_force_government_on_evil_*` read
    the ideology of `ROOT.FROM`). `FROM.FROM` is the state's owner before the conference, which is
    some other country when the target had been annexed.
- **Install and uninstall.** The file is a new file of our own, so no vanilla file is overridden and
  no `patched_header` is needed. `hooks.owned_files` finds it by name. A plan with no `peace_aims`
  drops the file at the next install.
- **Refusals.**
  - Demands that ai_peace has no type for are refused with `OrderError`: `take_navy`, `reparations`,
    `demilitarize`, `resource_rights`, `dismantle_industry` and `annex`.
  - So are unknown keys, unknown states or tags, your own tag, a state both wanted and left alone,
    and an order with no aims.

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
| `has_country_flag = { flag = x value = n }` | `documentation/triggers_documentation.md:3660`; `common/ai_strategy/BUL.txt:616` |
| `has_country_flag` inside an ai_peace `enable` | `ai_peace/00_misc.txt:240` |
| `set_country_flag = { flag = x value = n }` | `common/decisions/AFG.txt:1229` |
| `always`, `tag`, `state`, `AND`/`OR`/`NOT` in ai_peace | `triggers_documentation.md:1184, 7727, 7639`; `ai_peace/00_misc.txt:38` |
| `peace_action_modifiers`, `cost_multiplier`, `category` | `common/peace_conference/cost_modifiers/_documentation.md` |
| `on_peaceconference_started/_ended` (the bridge's kind 34/35 lines) | `common/on_actions/00_on_actions.txt:5112, 5981` |
| `on_before_peace_conference_start` (kind 39), ROOT winner, FROM loser | `common/on_actions/_documentation.md:26`; vanilla `05_lar`, `12_wuw`, `14_sea`, `16_taog` |
| `add_to_variable = { global.x = 1 }`, `[?global.x]`, `check_variable` | `00_on_actions.txt:269`; `decisions/_debug_decisions.txt:149`; `triggers_documentation.md:2136` |
| `clr_country_flag`, `set_country_flag = name` | `effects_documentation.md:2793, 6732` |
| Conditional Surrender rules and wording | `localisation/english/diplomacy_l_english.yml:52-56, 956-959, 1622-1628`; `00_defines.lua:171-172, 2464-2469` |
| `target = peace_proposal` | **unproven**: no vanilla use; live tests A and B |

## Limits

- **Aims are compiled before launch.** A revised plan takes effect at the next launch, like every
  baked order. The rule has to run (weekly) before the conference starts.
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
- **A flag outlives its rule.** A set of aims dropped from the plan loses its desires at the next
  launch, but its flag stays set in the save. If the same aims come back in a later plan they are
  in force from that launch, before the rule runs again. A clear order clears only the plan's own
  sets.
- **Live conferences are not shown live.** AI-only conferences resolve at once, and `on_weekly` does
  not run during one. The bridge's old weekly `peace` line was removed because `pc_current_score`
  errors outside a conference.
- **One core change**, in `baked.py`. `_WAR` no longer matches the evt kinds 34/35. They used to be
  reported as "war: A and B". Now they reach `hooks.notes`, so this plugin reports them.
