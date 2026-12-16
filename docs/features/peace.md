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
conference and that `peace_aims` sets what it goes for.

**News** (`@news`). The bridge's `LLMB|v5|evt|...|kind=34` (started) and `kind=35` (ended) lines
from `on_peaceconference_started/_ended` are reported as "peace conference began/ended: A (a winner)
and B (a loser)" when the model's country is one of the two.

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

- **The rule's effect.** The order compiles to `set_country_flag = { flag = llmb_peace_aims value =
  N }`, where N is a stable number (1 to 2^20) naming these aims. When the rule runs, that set of
  aims is in force. A later `peace_aims` order replaces it.
- **The mod file.** `common/peace_conference/ai_peace/llmb_<TAG>_peace.txt` holds one
  `peace_ai_desires` entry per aim. Each one is gated with `tag = <TAG>` and `has_country_flag = {
  flag = llmb_peace_aims value = N }`.
  - Wanted actions get `ai_desire = 5000`.
  - `leave_states` gets `-10000` for every action type (take, puppet, liberate, force government).
  - `only` adds a `-10000` entry for each action type that matches nothing listed.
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
- **Going back to earlier aims in the same rule does nothing.** Each order's done-flag is named by
  the rule id and a digest of the order (baked.py). Aims A, then B, then A again under one rule id
  leave A's done-flag set from the first time, so the flag keeps B's value while the mod file holds
  only A's desires: no aims are in force. Use a new rule id when returning to earlier aims.
- **Live conferences are not shown live.** AI-only conferences resolve at once, and `on_weekly` does
  not run during one. The bridge's old weekly `peace` line was removed because `pc_current_score`
  errors outside a conference.
- **One core change**, in `baked.py`. `_WAR` no longer matches the evt kinds 34/35. They used to be
  reported as "war: A and B". Now they reach `hooks.notes`, so this plugin reports them.
