# Cost and timing

Two objections come up immediately when you propose an LLM agent for HOI4: the
game runs in real time, and the state space is enormous. Both are real. Neither
is fatal, and the answers are structural rather than clever.

## 1. Real time is optional

HOI4 pauses, and it pauses instantly and completely. The loop therefore runs:

```
pause -> read state -> decide -> apply actions -> unpause N in-game days -> pause
```

The model never races the clock. Wall-clock latency stops mattering: a model that
takes forty seconds to think just means the game sits paused for forty seconds.
What *does* matter is in-game latency — how many game-days pass between a thing
happening and the agent noticing — and that is bounded two ways: a scheduled
review every `days_per_turn` (default 7), and an early return from `advance()`
the moment a critical event fires.

Speed 5 on a fast machine runs roughly a game-week in a couple of seconds, so a
1936–1939 campaign at weekly reviews is a few minutes of game time plus however
long the model takes across ~190 wakes, one a week (measured; see below). On the real game
add the pause check: the pause key is a toggle, so after each pause the input
driver watches the date stand still for `clock_probe_seconds` before it trusts
it ([adapters.md](adapters.md#the-clock-a-toggle-so-look-before-pressing)). At
the default 10 s that is about half an hour over the ~190 turns of that
campaign; at speed 5 the window can be cut to a couple of seconds.

## 2. Most game-days are not decisions

This is the part that decides the bill. Asking a model "what now?" every game-day
across 1936–1939 is ~1,300 calls to answer "keep building" nine hundred times.

The harness splits control:

- **Reflex** ([`agent/policy.py`](../src/hoi4_harness/agent/policy.py)) — deterministic Python. Refills an
  empty construction queue, reassigns idle military factories, and nothing that
  requires judgement. Free and instant.
- **Planner** — the model. Woken on: a critical event, no national focus running,
  an idle research slot, the *onset* of a front losing ground, or the scheduled
  review. At war, also on the *onset* of an encirclement, a supply collapse on a
  front that was supplied last turn, the capital coming under threat, an ally
  capitulating or leaving the war, and a front going quiet. Onset, not
  condition: a pocket wakes the model when it opens or grows, and a front wakes
  it when it starts losing ground, not every turn either one stands.

Widening that rule is how a run gets expensive. It is deliberately one small
function so the cost of a change is visible.

The review interval is `days_per_turn`, which is also how far each turn runs the
clock, so a turn that nothing else wakes the model for is a scheduled review. The
reflex layer plays a turn on its own when the budget has run out, when the
planner is disabled (the reflex-only baseline), or when the clock came back early
and fewer than `days_per_turn` game days have passed since the last review.

## 3. The state space is compressed before it is sent

A HOI4 save is tens of megabytes. Almost none of it is decision-relevant on any
given turn. Three reductions, in order:

1. **Normalise** — the adapter maps whatever it can see onto `GameState`, one flat
   struct of ~25 fields plus five short lists. Anything it cannot see is recorded
   in `unknown_fields` rather than defaulted to zero.
2. **Render** — `render_full` produces a ~300-token brief: numbers, not prose,
   empty sections omitted, long lists truncated to what matters, and the
   decision-shaped facts shouted (`NONE SELECTED`, `3 SLOT(S) FREE`, `QUEUE EMPTY`).
3. **Diff** — after the first brief, `render_delta` sends only what moved, with
   per-field thresholds so noise (manpower ticking up 120/day) never appears.
   A full brief returns when the diff grows past ~12 lines, every
   `full_brief_every` turns, or on any critical event.

## 4. The prompt is built for caching

Prefix caching only pays if the prefix is byte-identical. So:

- `system` is a frozen constant — role, doctrine, rules. No dates, no numbers.
- The tool block is generated deterministically from the catalog, filtered by
  adapter capability, in stable order.
- Everything volatile — brief, memory, wake reason — is in the last user message.

With the Anthropic provider both the system block and the tool block are marked
cacheable, so from the second call onward the ~1.5k-token prefix (measured) bills at
cache-read rates.

## 5. Memory instead of transcript

Each wake starts a fresh conversation. Continuity comes from two bounded things:

- a **journal** the agent writes itself through the `note` action (last 12 entries),
- a **digest** of recent turns (last 6 lines, auto-generated).

A growing transcript would be both more expensive and worse: old briefs
contradict the current one, and the model re-argues settled decisions.

## The arithmetic

This section started as an estimate: ~2.2k input tokens a wake, ~190 wakes for
1936–1939. It is now measured: the estimate was right on the number of wakes
and wrong, by 2-3x too low, on the size of one once a real model plays (see
"Measured with a real model"). The scripted-planner table and its notes below
measure the wake rules; they understate what a model bills.

**Method.** `hoi4-harness measure --campaign NAME` plays a long campaign against
the mock and reads its transcript. Every wake records the brief's size, what the
first request of the wake sends (split into the cacheable prefix — system prompt
plus tool schemas — and the per-turn message), whether the country was at war,
and why the model was woken. Two campaigns: neutral Sweden 1936-01-01 to
1939-08-31, and Germany 1939-08-01 to 1941-12-31 with its wars scripted onto the
mock (fronts opening and closing on their dates, the autumn mud, the December
counteroffensive — see `eval/campaigns.py`). The planner is the scripted
stand-in, so each is run twice: with the default wake rules, and with the two
opportunity rules off, since the stand-in fills one research slot per wake and
so inflates the idle-slot rule a real model would not.

**Caveats, stated rather than buried.** Token counts here are characters / 4:
the container this was measured in could not fetch a tokenizer. With `tiktoken`
installed the same command counts properly and the transcript says which method
it used. The mock's war is a script, not a simulation, and the scripted planner
is not a model, so wake *rate* is the harness's rule applied to the mock's
signals — the number to re-measure on a real game (#1, #3) and a real model.
Billed tokens and cache hits need a real provider; the command prints them when
the transcript has them and dashes when it does not. On the mock, as through the input driver, a
planner turn that ends in `advance_time` only ends the turn and the harness
moves the clock once (#65), so every turn is `days_per_turn` long unless a
critical event cuts it short. The default `max_llm_calls` of 250 is left in
place.

| campaign, wake rules | phase | game days | turns | wakes | wakes / month | brief mean (full / delta) | brief max | request: prefix + turn |
|---|---|---|---|---|---|---|---|---|
| peacetime, default | peace | 1,338 | 192 | 192 | 4.4 | 45 (134 / 33) | 151 | 1,531 + 150 |
| peacetime, schedule only | peace | 1,338 | 192 | 192 | 4.4 | 45 (134 / 33) | 151 | 1,531 + 148 |
| wartime, default | war | 852 | 123 | 123 | 4.4 | 58 (188 / 39) | 243 | 1,531 + 187 |
| wartime, schedule + alarms | war | 852 | 123 | 123 | 4.4 | 58 (188 / 39) | 243 | 1,531 + 185 |

These were re-measured with #63 (a review every `days_per_turn`), #65 (the
mock's `advance_time` ends the turn), #66 (the action cap holds the planner) and
#70 (a losing front wakes once) all in place, and with the scripted planner no
longer re-issuing its orders every tool round (it now hands the clock back once
they are out: 1.25 calls a wake, not ~1.5) and the last turn stopping on the
end date. Since then a delta brief also reports a value that crept past its
threshold over several turns rather than in one, which added ~3 tokens to the
mean delta. The earlier table (110 / 110 / 76 / 76 wakes) came from a mock whose
planner turns ran the model's days and then another week, so three turns in four
were 14 days long.

### Measured with a real model (claude-opus-5-5, 2026-11-16)

The table above is the harness's wake rules played by a scripted stand-in. The
same two campaigns were then played by `claude-opus-5-5` against the mock
(`hoi4-harness measure --campaign NAME --provider anthropic --model
claude-opus-5-5 --max-usd N`), priced at $4 in / $20 out / $0.20 cache read /
$5 cache write per million tokens. **These are mock-world numbers.** The mock's
war is a script, so brief size and wake rate in the real game's wartime still
need the live bridge (#1, #3). Token counts below are the provider's own, from
each call's `usage`; only the brief column is chars/4 (`tiktoken` was not
installed).

Both runs were capped, so each covers the start of its campaign and then fell
to reflexes when the ceiling hit. Rates are over the days the model was funded
for (the transcript's `budget_downgrade` marks where it stopped).

| campaign | funded to | wakes | calls (per wake) | input / wake | cache hit | output / wake | USD |
|---|---|---|---|---|---|---|---|
| peacetime 1936-39 | 1937-07-21 (cap $1.00) | 81 | 110 (1.36) | 4,880 | 68% | 273 | $1.01 |
| wartime 1939-41 | 1940-12-13 (cap $1.60) | 67 + 5 pre-war | 116 (1.73) | 7,055 | 56% | 522 | $1.61 |

Wake rate over the funded days was 4.3 a month in both, the same as the
scripted run: with a review due every turn it is the turn rate. What the
real model changed is the size of a wake.

**The estimate was falsified on input.** ~2.2k input tokens a wake was too low
by 2.2x in peacetime (4.9k) and 3.2x in wartime (7.1k). Extrapolating the
per-wake figures to the full 192 and 123 wakes gives about 0.94M input and 52k
output for 1936-1939 (estimate: ~400k / ~40k, so input 2.3x, output 1.3x
under), and about 0.87M input and 64k output for the wartime campaign; roughly
$2.4 and $3.0 at these prices (extrapolated, not run to the end). Three causes:

- The cacheable prefix is 2,426 tokens (the first call's cache write), not the
  ~1.5k that chars/4 gave.
- A real model makes 1.4-1.7 calls a wake, not 1.25, and each call resends the
  whole prompt.
- The per-turn message grows with the model's journal and digest: 562 (peace)
  and 917 (war) chars/4-tokens, against 150-187 for the scripted planner.

War did add: per-wake input rose by half, output nearly doubled, cache hit fell
from 68% to 56% as the per-turn part grew relative to the prefix. The brief
itself stayed small (mean 49 peacetime, 75 wartime; max 167 and 298).

What that says:

- **A wake sends ~1.7k tokens, not ~2.2k.** ~1.5k of it is the cacheable
  prefix, so the design's premise holds: the part that changes turn to turn is
  ~150-190 tokens, and most of that is the memory block and framing, not the
  brief.
- **Every turn is a review.** A review is due every `days_per_turn`, and a turn
  runs that long unless a critical event cuts it short and wakes the model
  anyway, so the opportunity rules only change why a turn wakes the model (in
  the default peacetime run: an idle research slot 139 times, no focus 32, the
  schedule 21), never whether it does. The schedule-only runs wake exactly as
  often.
- **1936–1939 is ~190 wakes at a weekly review, so the ~190 estimate was
  right.** 192 wakes at 1.25 calls each is 240 calls, just inside the default
  250-call ceiling; a real model that makes more calls a wake will reach it
  before the campaign ends, and drops to reflexes from there. At ~1.7k input a
  wake that is ~320k input tokens for the campaign, ~295k of them cacheable,
  against the ~400k estimated.
- **War did not compound.** The full brief grows by two fifths (134 → 188) and
  the per-turn message by a quarter (150 → 187), because fronts are capped at
  three lines. The wake rate is flat at 4.4 a month: with a review due every
  turn it is the turn rate. In the schedule-and-alarms run the alarms name 4 of
  123 wartime wakes (three critical events and the supply collapse in the
  October mud); the losing front after the counteroffensive falls on turns that
  are reviews anyway, so it never names one.
- **What the estimate got right:** the order of magnitude, the number of wakes,
  and that the prefix is most of the bill.

Reproduce with:

```bash
hoi4-harness measure --campaign peacetime_1936_1939
hoi4-harness measure --campaign wartime_1939_1941
echo '{"wake_on_free_research_slot": false, "wake_on_no_focus": false}' > sched.json
hoi4-harness measure --campaign peacetime_1936_1939 --profile sched.json
hoi4-harness measure --campaign wartime_1939_1941 --profile sched.json
hoi4-harness measure runs/transcript.jsonl       # or any transcript from play/eval
```

At frontier-model prices that lands around a dollar or two per campaign; on a
mid-tier model it is cents; on a local model behind an OpenAI-compatible endpoint
it is electricity. Set `--max-usd` and the harness enforces it — on exhaustion the
run does not stop, it drops to the reflex layer and keeps playing for free.

## What is counted where

Providers disagree about what their own usage fields mean, so each provider maps
onto one definition (`Usage` in `agent/llm/base.py`) and the budget prices that:

| | Anthropic | OpenAI / compatible | Gemini |
|---|---|---|---|
| `input_tokens` = all billed input | `input_tokens` + `cache_read_input_tokens` + `cache_creation_input_tokens` | `prompt_tokens` (already includes cached) | `prompt_token_count` (already includes cached) |
| `cached_input_tokens` | `cache_read_input_tokens` | `prompt_tokens_details.cached_tokens` (often absent on local endpoints: reads as 0) | `cached_content_token_count` |
| `cache_write_input_tokens` | `cache_creation_input_tokens` | 0 — caching is implicit | 0 — implicit caching |
| `output_tokens`, reasoning included | `output_tokens` | `completion_tokens` | `candidates_token_count` + `thoughts_token_count` |

Two of those were wrong until they were written down. Anthropic's
`input_tokens` is only the uncached remainder, so a run's input total was short
by its whole cached prefix and cache writes were never counted at all. Gemini's
`candidates_token_count` leaves out thinking, which bills as output.

Dollars are then `uncached × input rate + cache reads × cached rate + cache
writes × write rate + output × output rate`. The cached and write rates default
to the input rate — overstating a cached run rather than calling its prefix
free — so set all four from the price sheet (`HOI4_USD_PER_M_*`, or `budget.*`
in a profile). `doctor` warns when a real provider would run unpriced, since
`$0.00` then means "nobody set a rate", not "free".

Checked against a real run, mechanically: a 12-turn mock run on
`claude-opus-5-5` (2026-11-16 10:59:19-11:00:19 UTC, 15 calls) reported 45,724
input tokens (9,334 uncached, 33,964 cache read, 2,426 cache write), 3,838
output tokens, $0.1330, and the per-call usage in its transcript sums to those
figures. Anthropic's `output_tokens` already includes thinking tokens, which
the provider does not add again. Comparing that against the Console's usage
page is still to do (it needs the account owner) and is the remaining half of #23.

## Reconciling against a usage export

`hoi4-harness reconcile TRANSCRIPT EXPORT` (`eval/reconcile.py`) folds the run's `llm`
records and a provider usage export into the same four numbers per model (input,
cache read, cache write, output) and prints both, the difference and its percentage of
the export's figure, flagging anything beyond `--tolerance` (default 0.03). Exit 0 within
tolerance, 1 outside, 2 for bad input. With `--rate "MODEL:input=5,output=25,cached=0.5,write=6.25"`
(dollars per million; `*` for every model) it also prices both sides with the harness's
own `BudgetGuard.price`, and compares against the export's billed amount when the export
has one. No `--rate`, no cost lines.

The export must cover the run and nothing else, so use a dedicated key or workspace and a
tight time window. Formats:

| Format | What | Status |
|---|---|---|
| `anthropic` | JSON from `GET /v1/organizations/usage_report/messages` (Admin API key; the Console Usage page shows the same data). Reads `uncached_input_tokens`, `cache_read_input_tokens`, `cache_creation.ephemeral_5m/1h_input_tokens`, `output_tokens`, `model` | field names checked against the [reference page](https://platform.claude.com/docs/en/api/beta/organization/usage_report/retrieve_messages); never run on a real export. Group by `model` |
| `openai` | JSON from `GET /v1/organization/usage/completions`: `input_tokens` (includes cached), `input_cached_tokens`, `output_tokens`, `num_model_requests`, `model` | **not verified**: the docs page refused automated fetches; names are from memory |
| `csv` | `model,uncached_input_tokens,cache_read_tokens,cache_write_tokens,output_tokens[,requests][,cost_usd][,date][,provider]` (`date` is `YYYY-MM-DD`, UTC) | this tool's own format, for numbers copied out of a console by hand; I know of no documented CSV export from either console |

A dated export model name (`claude-opus-5-5-20261101`) matches the harness's
`claude-opus-5-5` when that is the only near match. A model on one side only is reported
and fails. OpenAI has no cache writes, so an OpenAI run reconciled against a harness
transcript that recorded writes will flag "cache write"; that is the expected shape, not a
bug. Tested on fixtures only (`tests/test_reconcile.py`); the real-invoice clause of #23
is still to do.

### Per model and per day

`--by day` prints one row per provider/model and UTC day instead of one block per model, each
cell `harness/export (difference)`, and the run fails when any day is outside tolerance. The
harness side gets its day from each `llm` record's own timestamp and its provider from the
`provider` field the loop now writes (older transcripts have none; the export's provider is
used as the label). The export side gets the day from the Anthropic bucket's `starting_at`,
the OpenAI bucket's `start_time` and the CSV's `date` column, so ask for **daily buckets**
(see below). If either side has no dates the days are summed and the report says so. A run
that crossed midnight UTC shows as two rows; the invoice's day is also UTC, so they line up.

### Getting the export (what the maintainer runs)

1. Use a key or workspace that only this run used, and note the run's start and end in UTC.
2. **Anthropic.** Console, Settings, Usage (group by model, daily) for a look; for the file,
   call the Admin API with an Admin API key (`sk-ant-admin...`; the key is read from your
   shell, never put in a file):
   `curl -s "https://api.anthropic.com/v1/organizations/usage_report/messages?starting_at=2026-11-16T00:00:00Z&ending_at=2026-11-18T00:00:00Z&bucket_width=1d&group_by[]=model&limit=31" -H "anthropic-version: 2023-06-01" -H "x-api-key: $ANTHROPIC_ADMIN_KEY" > usage.json`
   (follow `next_page` when `has_more` is true and pass the pages as a JSON list). The
   invoice's dollar total for the same days goes in a CSV `cost_usd` column if you want the
   cost line to compare against the bill and not against your own rates.
3. **OpenAI.** `GET /v1/organization/usage/completions?start_time=<unix>&bucket_width=1d&group_by=model`
   with an admin key (field names unverified, see above), or copy the Usage page by hand
   into the CSV.
4. Then:
   `hoi4-harness reconcile runs/priced/transcript.jsonl usage.json --by day --rate "<model>:input=..,output=..,cached=..,write=.."`
   and paste the output on #23. A difference beyond a few percent in one column points at
   the cause: output high on the harness side is thinking counted twice, cache read low is
   a cache breakpoint that stopped reaching the wire.

## Wall-clock budget of a real campaign (issue #157)

`hoi4-harness campaign-report --run-dir runs/x --budget` (add `--out budget.md` to keep it) takes
the wall clock from `transcript.jsonl` and splits it, per game year, into

- **model**: waiting for the reply (every `llm` record, from the record before it);
- **game**: the clock running, from the last action of a turn to its `turn_end` (advance, the
  pause probe, waiting for the date to land);
- **overhead**: the rest of the harness's own work: the read before a turn (`observe`: log and
  save reads, briefings), running the actions (console, mouse), skipped turns.

Time after a crash, a resume or a restart is not counted (it is shown as "down"). A turn is counted in
the year it ended in. Memory is only what the log carries, the `HOI4 holds N GB` line the campaign
writes when it reaches `campaign_memory_limit_gb`; a run that never got there has no memory column
and the report says so (use `memory-probe` for a number). Briefings land in overhead, because their
wall time is not in the transcript: the briefing runs between a turn and the next `observe`.

Measured on the two overnight runs (Haiku through `claude -p`, vanilla, Germany from 1936):

| run | renderer | game months | counted wall clock | min per game month | model | game | overhead |
|---|---|---|---|---|---|---|---|
| overnight-ger-1936 (11-22) | OpenGL | 146.5 (to 1948-03) | 7.4 h | 3.0 | 1.0 | 1.8 | 0.3 |
| overnight4-ger-1936 (11-27) | DirectX 11 | 97.7 (to 1945-01) | 5.8 h | 3.6 | 1.6 | 1.0 | 1.0 |

By year the first run went from 2.0 (1937, peacetime) to 5.0 minutes per game month (1940, the
war in the west) and back to 2-3 once Germany was out of the fight; the second ran 1.5 (1937),
2.8 (1938), then 3.8-4.4 from 1939 to 1944. The model is 33% of the first run and 45% of the second;
the model's time follows the calls in a year (1940: 23 and 15 calls, 2.3 and 1.6 min per month),
while game time stays at 1-2 min per game month at speed 5.

Why the two differ. Game time fell from 1.8 to 1.0 min per month: the 11-22 run was on OpenGL, which
also ran the game slower (DirectX 11 ran 88 game days in 5 minutes on the 1941 save). Overhead
rose from 0.3 to 1.0: the 11-27 run wrote four Sonnet briefings (each about 2-3 minutes, counted here), and the 11-22 run had none. The 11-22
log has the two memory lines (49 GB at 1942-06-27 and at 1944-12-19, both stops); the 11-27 log has
none, because HOI4 held 7.5-7.9 GB for six hours on DirectX 11.

**Targets** (what the report grades against; `campaign/budget.py`):

| quantity | target | 11-22 | 11-27 |
|---|---|---|---|
| wall clock per game month | at most 5 min | 3.0 | 3.6 |
| overhead per game month | at most 1 min | 0.3 | 1.0 |
| HOI4 private memory growth, DirectX 11 | at most 4 GB an hour (no restart in a night) | 49 GB reached in 4.4 h | 7.5-7.9 GB flat over 6 h |

At 5 minutes a game month 1936-1948 (156 months) is 13 hours: one night is a campaign to about 1946
in this setup, and the number to move is the model's share in wartime, not the harness. The
renderer matters more than anything else on this page: on OpenGL the memory limit forces a
restart every 1.5 hours.

Run `python scripts/live_setup.py prepare --apply` before a campaign: it also sets the renderer to
DirectX 11 in `pdx_settings.txt`, `campaign-check` FAILs on OpenGL, and `hoi4-harness doctor`
prints the renderer.

## What would break this

Honest failure modes, since they decide whether the numbers above survive contact:

- **Wartime.** Fronts, combats, and encirclements are the state that does not
  compress well, and war is exactly when reflexes are least adequate. Expect the
  wake rate and brief size to rise together. Brief size is now capped:
  `observation/fronts.py` shows at most three fronts in full, ranked by how much
  they need a decision (losing ground, a pocket forming, the capital threatened,
  supply failing, an attack), and folds the rest into one line that still says
  whether anything in the fold is in trouble. A synthetic twelve-front war renders
  as a ~450-character brief. Measured over a scripted 1939–1941 (above), and
  that war extended to mid-1942 with a front losing on every turn, neither brief
  size nor wake rate compounded; a real game is what would falsify that.
- **Screen-based observation.** A vision call per observation is 1–2k image tokens
  and cannot be cached across turns. It is for what numbers cannot express, not
  for routine ticks.
- **A chatty model.** A model that narrates instead of acting can double output
  tokens. `max_tool_rounds_per_turn` caps the damage; the prompt's "take the
  smallest set of actions, then advance_time" is doing real work.

## Model per role and the usage ledger (#573)

Each LLM role can run on its own model: `--role-model ROLE=MODEL` (repeatable or comma
separated) or `--models-config FILE` (`{"role_models": {"planner": "opus"}}`) on `baked`,
`play-ai`, `debrief` and `review-run`; `HOI4_ROLE_MODELS` carries the same text. The roles are
planner, goal_review, chat, quick, speak, decide, preanswer, fact_guard, urgent, judge and debrief
(`src/hoi4_harness/role_models.py`). The defaults are unchanged: `--plan-model` for planner,
goal_review, decide and debrief, `--chat-model` for chat, quick, speak, preanswer (the standing
event answers asked in bulk, #915), urgent and fact_guard, and
`review-run --model` for the judge. A goal review or a fact-guard resend gets a session of its own
only when its role has a model of its own.

Every answered turn writes one line to `<country>/usage.jsonl`: role, country, model, uncached
input, cache read, cache write, output and the CLI's own cost figure. `hoi4-harness cost <run>`
prints tokens and the API-equivalent cost per role and per country, and the post-game debrief
carries the same table. These runs use the Claude Code subscription, so no turn is billed per
token: the dollar column is what the same tokens would cost at API list prices, not spend. A run
from before the ledger (rehearsals 8 and 9) is estimated from its logs: each role's turns are
counted and multiplied by an assumed per-turn profile (`usage_ledger.PROFILE`), and the rows are
marked as estimates with a half-to-double range.
