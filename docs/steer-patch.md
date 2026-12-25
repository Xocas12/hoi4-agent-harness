# steer_patch: the variable-gated patch generator (parity wave 2a)

`src/hoi4_harness/steer_patch.py` lets the model raise or forbid any choice the game's own AI
makes from a weight block, mid-game, through the live channel:

| kind | entries | weight block | variable read in |
|---|---|---|---|
| `focus` | `focus` in a `focus_tree`, top-level `shared_focus` / `joint_focus` (`common/national_focus`) | `ai_will_do` | the country |
| `event` | each `option` of a `country_event` / `news_event` (`events`) | `ai_chance` | the country |
| `decision` | each decision of each category (`common/decisions`, not `categories/`) | `ai_will_do` | the country |
| `continuous` | `focus` in a `continuous_focus_palette` (`common/continuous_focus`) | `ai_will_do` | the country |
| `ability` | each ability (`common/abilities`) | `ai_will_do` | `FROM` |
| `diplo` | each scripted diplomatic action (`common/scripted_diplomatic_actions`) | `ai_desire` (sending) | `ROOT` (the sender) |

It is the fake-human-player rule made generic: nothing goes through the console, and the
modifiers only add to or multiply a weight the game already computes for an option the country
can take at that moment (`available`, `allowed`, `visible`, an option's `trigger` are never
touched). The AI still chooses only among what a human could choose.

## The gate

At the end of each entry's weight block (every block, when an option has two) the copy adds,
on one line, for the country variable `llmb_w_<kind>_<row>`:

```
modifier = { factor = 0 check_variable = { V = 1 } }      # forbid
modifier = { add = 10 check_variable = { V > 1 } }        # more: (w + 10) x 10
modifier = { factor = 10 check_variable = { V > 1 } }
modifier = { factor = 10 check_variable = { V > 2 } }     # much_more: x 100
modifier = { factor = 100 check_variable = { V > 3 } }    # only: x 10000
```

For `ability` each `check_variable` is wrapped in `FROM = { ... }`, for `diplo` in
`ROOT = { ... }`. With the variable unset (0) every modifier is off and the weight is the
game's own, so installing the copies changes nothing until the model posts a want. The `add` is
there because some weights start at or below zero (vanilla abilities use `factor = -1`), which
a factor alone would never raise.

Missing blocks: an entry without its weight block is listed with `steerable = False` and is not
gated, for every kind. The game's weight without the block is documented nowhere in the install,
and the copies serve every country, so adding a block could change the unsteered game for all of
them. focus_steer and event_steer assume a missing block weighs 1, but they add one only where a
plan steers. On vanilla 1.20 this refuses 3,645 focuses, 5,450 event options, 1,164 decisions
and 7 abilities. `KindSpec.add_missing` (off everywhere) turns the added block on for one kind;
turn it on only after a live test shows the AI's choices in such events and trees are unchanged
with the block (test 8 below).

## Sources checked in the 1.20 install (`documentation/*.md`, `common/**/_documentation.md`)

- `check_variable`, triggers_documentation.md:2136: supported scopes any; short forms
  `check_variable = { varname = 0 }` and `check_variable = { varname > 12 }`.
- `set_variable` with a variable as the value, effects_documentation.md:7890.
- Decision scopes, common/decisions/_documentation.md: `allowed`/`visible`/`available` all
  `THIS = Country` (`FROM` = the target of a targeted decision). The document does not name
  `ai_will_do`'s scope; vanilla's decision weights test country triggers directly.
- Abilities: no documentation file. Vanilla's own ability weights
  (common/abilities/generic_leader_abilities.txt, `force_attack`) test the country's war
  support through `FROM = { ... }` and the leader's own variables in `THIS`, so the gate reads
  `FROM`. UNVERIFIED in a running game.
- Scripted diplomatic actions: common/scripted_diplomatic_actions/scripted_diplomatic_actions.txt
  (the commented template is the documentation): "root is the initiator of action and this is
  the target country"; `ai_desire` decides whether the AI sends. Vanilla defines none.
- Peace AI (2d): common/peace_conference/ai_peace/_documentation.md: `ROOT` is the negotiator;
  "You might have to use e.g. `ROOT.FROM` to access the variable from inside another scope".
  steer_patch does not patch peace desires; 2d writes its own and may read the same variables.
- Overrides: the game replaces a file by its path (`Playset.layered`), and two definitions of one
  focus, event or decision id are an error, so a patched file must be a whole copy at the same
  path. `replace_path` in a mod's descriptor is honoured by `industry_files.source_files`.

## Frozen interface (other PRs build on these; change only by adding)

Constants: `KINDS` (append-only; a0 = 1-based place), `STEPS = ("clear", "forbid", "more",
"much_more", "only")` (a2 = index), `VAR_PREFIX = "llmb_w_"`, `OP_NAME = "steer_patch.want"`,
`HEADER`, `DISPATCH_EFFECT = "llmb_steer_want"`, `DISPATCH_FILE`, `ROWS_FILE =
"llmb_steer_rows.json"`, `ROW_LIMIT`, `KIND_SPECS: dict[str, KindSpec]`.

```python
@dataclass(frozen=True)
class Item:
    kind: str          # one of KINDS
    id: str            # focus id | "<event id>#<option n, 1-based>" | decision id | ...
    row: int           # 1-based within the kind (file path order, then position)
    file: str          # "common/national_focus/germany.txt": the copy's path
    parent: str = ""   # tree id / "shared" / "joint" | event id | category | palette | ability type
    name: str = ""     # event option name
    steerable: bool = True
    why: str = ""      # why not steerable
    variable: str      # property: "llmb_w_<kind>_<row>"

class Catalog:          # build(index) -> Catalog, cached per index
    items: tuple[Item, ...]
    skipped: dict[str, str]   # rel path -> why it could not be read
    def for_kind(kind) -> list[Item]
    def lookup(kind, item_id) -> Item | None
    def by_row(kind, row) -> Item | None
    def files(kind=None) -> list[str]
    def to_json() -> str; from_json(text) -> Catalog

build(index) -> Catalog
items(index, kind) -> list[Item]                 # every entry of a kind, in row order
lookup(index, kind, item_id) -> Item | None
tag_rows(index, tag) -> list[Item]               # the per-country row table
variable(kind, row) -> str
gate(kind, row) -> str                           # the five modifiers, one line
kind_number(kind) -> int; step_number(step) -> int
scan(kind, text, rel="", first_row=1) -> list[Item]
patch_text(kind, text, rows: Mapping[id, row] | None = None) -> (text, count)   # pure
generate_files(index, tags, kinds=KINDS, refused=None) -> {rel: text}
dispatch_text(catalog) -> str
install(mod_dir, index, tags, refused=None) -> list[Path]   # files + rows + binds, op on
fingerprint(catalog) -> str; installed_fingerprint(mod_dir) -> str | None
with_header(text) -> str; read_text(path) -> str
uninstall(mod_dir) -> list[Path]
write_rows(mod_dir, index, tags) -> Path
bind_index(index); mark_installed(mod_dir) -> bool; bound() -> bool
want_args(index, kind, item_id, step, tag=None) -> {"kind": a0, "row": a1, "step": a2}
```

Encoding a want: `mb_ops.encode(steer_patch.OP_NAME, steer_patch.want_args(index, "focus",
"GER_rhineland", "more", tag="GER"), ops, tables)`. The op carries all three arguments
unbranched (`value` tables), so its leaf in every country's op file is one line,
`llmb_steer_want = yes`, and the 12 MB per-country budget (docs/live-channel.md) is untouched.

`install` never overwrites a file at a copy's path that another patcher wrote (event_steer's
event copies, focus_steer's tree copy): it leaves it, names it in `refused`, and that file's
weights do not answer to wants. Two whole-file copies of one path cannot both load, so the
owner of a path composes instead. `install` also removes its own copies that the new install
does not produce. It takes no lock: call it under the caller's install lock.

The dispatch file's second line is `# catalog <fingerprint>` (`fingerprint(catalog)`: 12 hex
digits over every kind, row, id and verdict), and the row table carries the same value.
`mark_installed` keeps the op off when the bound playset numbers rows differently, so a want
never sets a variable that gates a different entry. The switch is per process.

Copies keep the original's byte-order mark and line endings (`read_text` reads with
`newline=""`); the header line goes after the BOM.

`Catalog.skipped` names the files the strict reader refused (vanilla:
`common/national_focus/TSR_lingguang_incident_joint_branch.txt`, unbalanced braces);
`generate_files` reports them in `refused`.

`patch_text` finds entries by id, so it composes with another patcher: 2c runs
event_steer's option log patch first and `patch_text("event", ...)` over the result, writing one
copy per event file. An option event_steer gave `ai_chance = { factor = 1 ... }` then gets the
gate in that block.

`tag_rows` (the per-country row table): focuses of the trees `index.trees_for(tag)` gives and
the shared/joint focuses those trees reach (`shared_focus = X` roots and their descendants);
decisions of `mod_context().decision_for(tag)`; options of the events whose text names the tag
or names no country; every continuous focus, ability and diplomatic action. `want_args(...,
tag=)` refuses an entry outside it, because its file may not be installed.

The live op is `steer_patch.want`. 2b (`set_focus_path`), 2c (`answer_events`) and 2d
(`peace_aims`) translate their orders into one or more wants and post them; when one of them
makes its kind live it adds that kind to the op's `routes` (one line in `_live_ops`).
`set_focus_path` is there (2b, #439).

## The focus path live (2b, #439)

- **Install.** `baked.install_live_for` (every LLM country's responder in play-ai / baked) runs
  `baked._install_steer` before `mb_ops.install_live`: `steer_patch.install` for the countries
  whose op file is in the mod plus this one (so one country's install never drops another's
  copies), bound to the channel's index (the session's merged playset, wave 3d), the row table
  stamped with the playset hash (`playset_files.STAMPED` checks it at start), `mark_installed` on.
  The op files are compiled after, so the want op has its leaf.
- **One copy per focus file.** A plan's copy (focus_steer's header) wins the path; the live
  install adds steer_patch's gates to it in place (`focus_steer.compose`), and a plan compiled
  while steer_patch is bound writes the composed copy itself (flags, then gates). A plan install
  overwrites steer_patch's own copy with its composed one; when a later plan drops the path, the
  file goes back to steer_patch's gated copy, not the bare original.
- **The order.** `Session.deliver_order` hands `set_focus_path` to `focus_steer.deliver_live`,
  which reads the installed row table and posts, one want each: `forbid` for `avoid`, `only` for
  every focus of the path, and `clear` for each focus the previous path wanted that the new one
  drops (kept in `<run>/focus_steer_<TAG>.json`, so a restarted harness still clears them). A
  want already in force is not posted again, except after a launch: the live install marks every
  earlier want stale (`focus_steer.reset_at_install`), since the save loaded may not hold it, and
  the next order clears or re-posts each. `only` for the whole path, not `much_more` for the
  later focuses: an older plan path's flags (+1000) outweighed `much_more` (review of #439). Two
  path focuses open at once are then picked by the game's own weights. A `goal` is expanded
  after the named focuses, which close what they exclude. A focus with no `ai_will_do`
  in the game's files has no row (GER: 326 of 438); the reply names it and the game's AI weighs it
  alone. A path with no weighable focus falls back to the plan (its old wants are cleared first).
- **What it does not do.** The plan's flags (`llmb_focus_*`, set at launch) stay set in the
  game; a live path still wins (`only` is x10000 after the plan's +1000 add and x0.05), but the
  flags are not cleared live.
- **The focus view** carries `steer`: the path, each focus's step, `avoid` and the focuses not
  weighed.

Live test for 2b: post `set_focus_path` with a focus GER would not pick next (e.g. `goal` on a
branch the AI avoids): the ack is ok=1 for each want, `llmb_w_focus_<row>` is set on GER in the
save, and GER's next focus is on the path; a second order with another path clears the first's
variables (0 in the next save) and the AI follows the new one; `avoid` on the focus the AI is
about to pick moves it to another.

## Size and load time (vanilla 1.20, measured 2026-12-24)

| | |
|---|---|
| entries | 27,237, of which 16,971 steerable: focuses 11,184 (7,539), event options 11,720 (6,270), decisions 4,297 (3,133), continuous focuses 14 (14), abilities 22 (15), diplomatic actions 0 |
| scan of the playset (`build`) | 8-28 s, once per process |
| GER's table | 3,925 rows: 112 focuses (of the 438 in its tree; the rest have no `ai_will_do`), 3,447 options, 337 decisions, 14 continuous, 15 abilities |
| GER's copies | 122 files (97 event files, 18 decision files, 5 ability files, 1 focus file, the continuous palette): 10.28 MB of originals, 12.82 MB copied (+2.53 MB) |
| seven majors' copies | 146 files: 13.69 MB of originals, 16.89 MB copied (+3.20 MB) |
| `llmb_steer_want.txt` | 2.53 MB (every steerable row of the playset; the same file for every country) |
| GER's op file | unchanged (11.80 MB); the want op is one leaf |

The copies replace the originals, so the game parses about 2.5-3.2 MB more of these files plus
the 2.5 MB dispatch at load: a few percent of a vanilla load. The event files dominate (generic
events name no country, so every country's table offers them). Each gated entry costs about
300 bytes.

## What a live test must prove

1. The game loads with the copies and the dispatch: error.log has no line naming a copied file
   or `llmb_steer_want.txt`, and every focus tree, event and decision of the copied files still
   works (a focus can be started, an event fires and shows its options).
2. A `want` post acks ok=1 and the variable is set on the posting country only (`llmb_w_...`
   readable from the save of that country, absent from the others).
3. `more`/`only` on a focus the AI would not pick makes the AI pick it next when it is
   available; `forbid` on the focus it would pick makes it pick another; `clear` gives the
   game's own choice back.
4. `only` on an event option makes the AI country take that option when the event fires;
   `forbid` on an option it would take moves it to another.
5. A decision with `only` is taken when available, with its cost paid as for a player.
6. An ability gated through `FROM`: error.log has no "Invalid scope" line from
   common/abilities and `only` makes the AI use the ability when its `allowed` holds.
7. The non-LLM countries play as before (their variables are never set).
8. Before `add_missing` is turned on for focuses or events: an event with no `ai_chance` on any
   option, and a focus tree whose focuses have no `ai_will_do`, are answered and taken the same
   with and without `ai_chance = { factor = 1 }` / `ai_will_do = { base = 1 }` added.
