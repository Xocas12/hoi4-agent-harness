# Division templates in a running game (#1233)

`set_template` makes, copies, changes and renames a division template by the command the division
designer's save button posts. It needs the command DLL and the live mailbox. The code is
`src/hoi4_harness/templatecmd.py` (the order, the price) and `mod/command_dll/llmb_cmd.c`, "division
templates" (the command).

**The two layouts are `static`**: read from hoi4.exe 1.20.2.1 as a file, checked against the image
by `cmdmap.check_layouts`, and not seen in a game yet. Only
`--command-route templates-unproven` posts them. Without it `set_template` is not offered and the
prompt says that templates change before launch only.

| Command | Constructor | What the DLL gives it |
| --- | --- | --- |
| `CCreateDivisionTemplateCommand` | same arguments as the edit | the new design, the template it was copied from |
| `CUpdateDivisionTemplateCommand` | `(design, cost, &country, template)` | the changed design, the template it replaces |

## What the DLL does

One message holds the whole change: both names, the base template's handle, the size of each grid and
every cell as it was and as it is to be. On the game's main thread the DLL finds the country and the
template, compares both with the message, lets the game copy the template into an object of its own,
fills the cells with the game's setters, asks the game for the price, and posts. It refuses, posts
nothing and frees what it made when:

- the message is not the size and form it expects, or a called function's bytes are not those of the
  build it was read from;
- the template is not this country's, is locked or capped (the designer's own test), or is not what
  the save said (its name, a cell, a grid's size);
- a unit type is not one the game knows;
- the country has less army experience than the full price;
- another template change is still being watched.

## Who refuses what

The command's own check covers little: the experience, a regiment's company, companies that exclude
one another. The rest is only on the screen, so it is asked on our side.

| Rule | Where it was found | Who asks |
| --- | --- | --- |
| locked, or a division cap | the designer's test at 0xbf9590; `is_locked`, `division_cap` in the save | harness and DLL |
| columns, rows, support slots | `NMilitary.MAX_DIVISION_BRIGADE_WIDTH`, `_HEIGHT`, `MAX_DIVISION_SUPPORT_HEIGHT`, the mod's own values included | harness; DLL against the game's grid |
| one battalion group a column | the sub-unit's `group` | harness |
| regimental row | `MAX_REGIMENTAL_SUPPORT_WIDTH`, `_HEIGHT` | harness |
| battalions a regimental company needs | `NMilitary.REGIMENTAL_SUPPORT_REQUIRED_BATTALIONS` | harness, then the command's check |
| which battalions it goes with | `allowed_battalion_groups` | harness |
| division row or regimental row | `divisional = no`, `regimental = no` | harness |
| unit unlocked | `active`, a technology's `enable_subunits`, DLC, and equipment to field it | harness |
| Army HQ units and templates | `allow_in_non_army_hq = no` | harness |
| one support company of a type | the command's check at 0x1c36ce0 | harness, then the command's check |
| companies that exclude one another | the same check | the command's check |
| army experience | the game's price function, for a person | DLL, then the command's check |

Unit types, groups and sizes are read from the playset, so a mod's own units work without a table.

## The price

The game charges a country its AI runs `NAI.DIVISION_TEMPLATE_XP_COST_FACTOR` (0.5) of the
designer's price, and to the game an LLM's country is one. The LLM pays the full price:

1. The DLL reads the price twice from the game: as a person pays it, and as this country is asked.
2. It reads the army experience in the frames just before and just after the change shows.
3. What the game took is the possible charge (asked, full or nothing) nearest to that fall, when it is
   within half a point. Otherwise it is what the game asked, and the log says the reading was not used.
4. The mailbox op `template_charge` collects the full price less what was taken. It takes nothing, and
   the debt stays, when the country has less than that.

An order that was refused or did not happen costs nothing. The debt is written to
`<run>/<TAG>_template_orders.json` before the command is sent. Orders are numbered and the country
variable `llmb_tpl_paid` holds the last one paid, so a charge sent twice is taken once. After a
restart, or when an earlier save is loaded, the next save says which orders are in it and unpaid. No
new template order is taken while one is unpaid.

## The game's own AI

`common/ai_templates/_documentation.md` in the game says its AI does not change a template in place:
it copies the best match and changes the copy. At each newer save the responder logs whether every
ordered template is `as ordered`, `marked obsolete`, `not as ordered` or `gone`, how many divisions and
training lines use it (`division_template_id` in `units.division` and in
`deployment.military_deployment_conveyor`), and how many charges could not be read from the
experience. `scripts/templateprobe.py` gives one order, or prints the same for every template, in a
rig game.

## Not here yet

Assigning a template to divisions or to training, its reinforcement priority, and its equipment
limits.
