# War goals, claims and pending diplomacy (`diplomacy_claims`)

Module: `src/hoi4_harness/diplomacy_claims.py`, registered in `hooks.PLUGINS`.
Tests: `tests/test_diplomacy_claims.py`.

## What the model can now see

- **View `claims`.** With no id: war goals on you and yours (type, states, "justified, expires
  <date>" for a justified goal, "usable now" when the holder can declare with it), justifications
  running on you or by you (from game.log), your claims, other countries' claims on your cores,
  and the rest of the world's war goals (usable and justified ones first, capped at 40 lines).
  `id=TAG` gives one country: goals it holds and goals against it, its core count, its claims and
  others' claims on its cores. `id=<state id>` gives one state: who has a core or a claim on it and
  which war goals name it. State names come from the playset index. On the real 1939.12 autosave
  the no-id view is about 1.6k characters.
- **View `proposals`.** Diplomatic requests waiting for an answer: sent to you, and sent by you.
  A request asked again shows once, with its count and latest date. Requests between other
  countries are left out, because a player does not see them.
- **News (`@news`).**
  - `WARNING: GER is justifying a war goal on you (first seen <date>)` or
    `you are justifying a war goal on FIN (...)`, once per justification.
  - `GER stopped justifying a war goal on you (last seen <date>)`, after 10 days without a pulse.
    Whether the goal was won or dropped shows in the `claims` view once the next save is read.
  - `world news: ITA declared war on ETH`, once per declaration (pair and date). Declarations that involve you are left
    to GameNews.
- **Header (`@government`), at most two lines.** `WAR GOALS ON YOU (a war can start from one): ...`
  lists goals on you held by countries you are not already at war with, leaving out civil-war
  goals. `BEING JUSTIFIED ON YOU: GER since <date>` lists justifications still running.

There are no new orders. Justifying a war goal is already refused by
`policy_effects.DIPLOMACY_REFUSALS["justify_war_goal"]` (`create_wargoal` skips the time and
cost), and `set_ai_directive prepare_war` already steers the AI to justify.

## Files read

- The newest save, read through `ViewContext.text()`, plain or zipped `HOI4txt`. The parse is
  cached per save file. It finds keys with `str.find` at their fixed tab depth (0.6 s on a 73 MB
  save; `^`-anchored regexes took 7 to 16 s).
  - `countries/<A>/diplomacy/wargoals/<type>={ id={..} wargoaldata_actor wargoaldata_recipient
    states={..} puppets={..} type expire }`
  - `countries/<A>/diplomacy/available_wargoals/wargoal={ id=.. }`, matched to the goals by `id`.
  - `countries/<A>/cores={..}` and `countries/<A>/claims={..}`, as state ids.
  - `countries/<B>/incoming_diplomatic_action/<n>={ id={..} <action>={ actor recipient date } }`,
    where B is the recipient.
- game.log, through GameNews, which passes every line it does not handle itself to `hooks.notes`.
- Writes one mod file per AI country: `common/on_actions/llmb_<TAG>_claims.txt`.

## Script keys and where they are proven (game 1.20.2, read only)

| Key | Proof |
|---|---|
| `on_justifying_wargoal_pulse`, ROOT the justifier, FROM the target, fires daily | `common/on_actions/00_on_actions.txt:349-352` ("country, FROM = target nation", "triggered daily") |
| `on_declare_war`, FROM the war target | `common/on_actions/00_on_actions.txt:709-710` |
| on_actions from several files add up | `on_offer_join_faction` is defined in 10 vanilla files (`00_`, `03_wtt_`, `05_lar_`, ...) |
| `set_country_flag = { flag = X@FROM value = 1 days = N }` | `events/Generic.txt:1590` (`rejected_withdrawing_attache@FROM ... days = 365`) |
| `has_country_flag = X@FROM` | `common/decisions/NORDIC.txt:829` (`NORDIC_receiving_volunteers_from@ROOT`) |
| `tag = X`, `FROM = { ... }`, `OR`, `NOT` | `documentation/triggers_documentation.md:7727` (`tag`, targets include FROM) |
| `log = "..."` | `documentation/effects_documentation.md:4803` |
| `[ROOT.GetTag]` / `[FROM.GetTag]` in a `log` inside this on_action | the bridge mod's `llm_bridge_emit_war` does the same in `on_justifying_wargoal_pulse`. The real game.log (12-16) has `LLMB\|v5\|evt\|tag=GER\|other=D10\|kind=22` daily from 1939.10.06 to 10.15, followed by GER/D10 peace-conference lines. |

The flag holds the pulse to one log line a week per pair. The limit
`OR = { tag = <TAG> FROM = { tag = <TAG> } }` keeps the log to the model's own justifications and
those on it, the two that a player is told about. Every line carries `for=<TAG>`, so with two AI
countries each one reads only its own lines.

## Checked on real saves (copies in a scratch dir; nothing committed)

- autosave 1939.12.1 (1.20.2): 30 war goals, 320 countries with cores, 31 with claims, 5 pending
  requests. GER holds `take_state_focus` on HOL with `expire="1940.11.18.15"`, and HOL is in its
  available list. MAN holds `puppet_wargoal_focus` on JAP with `puppets={ JAP }` and an expire
  date. Danzig (85) is cored by POL and KSH and claimed by GER and PRE. GER (human) has four
  `market_access_rights` requests to CZE, asked from 1938.8 to 1939.10, still unanswered.
- GER_1942_06_07_06: `call_allies` from ENG to GER, with `on_action=on_call_allies`.
  SAF_1939_03_19_16 and CHI_1938_10_27_01: `market_access_rights` requests.
- `proposed_diplo_action` (`countries/<A>/diplomacy`, with `action`, `index` and a date that is
  often in the future) is the AI's memory of requests it made, with a cooldown. A player never
  sees it, so it is not shown.

## Limits

- A binary save (`HOI4bin`) is an error in the views, not an empty world: parsed as text it
  would read as "no war goals on you". Every goal list is capped at 40 lines, with a count of
  the rest.

- **A justification in progress is not in the save.** No sampled save (17 from 1937 to 1940, and the
  1939.10/1939.12 autosaves) holds one under any `justif`/`generate_wargoal` key. The running
  justifications come from game.log only, so they need this mod file installed (it is written with
  the plan at the next launch), and they are known only to the process that read the log since it
  started. The days left and the cost are not logged.
- **Pending requests to an AI country.** The model's country is run by the game's AI, which
  answers requests itself. The `proposals` view can show what is waiting, but the model cannot
  answer a request. Requests from the model's country to the human show until the human answers.
- **Assumption about other countries' war goals.** The view shows every country's war goals, on
  the assumption that the diplomacy screen shows a selected country's goals to anyone. If that
  is wrong, the no-id `world` list shows more than a player sees.
- The meaning of "usable now" (`available_wargoals`) is inferred from the real save. Goals listed
  there were on countries the holder was not at war with, or was not yet at war with.
- **GameNews** (`baked.py`, not changed here) turns every `LLMB|v5|evt|tag=A|other=B|...` line
  that names either player into `war: A and B`, whatever its kind. That includes the bridge mod's daily `kind=22` justification pulses, so while a
  justification runs, GameNews reports a "war" every day. This module's own lines (`justify`,
  `declare`) do not match its patterns.
