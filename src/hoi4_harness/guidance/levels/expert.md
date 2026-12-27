# Expert: squeezing the systems, and ending wars

This level is for a player who already does the rest without thinking. It is about single-player games against the game's AI. The harness is for single player only and must never be used in a multiplayer game.

## What changed since 1.17, and what to distrust (vanilla 1.20.2.1 only)

- **1.17 (November 2025)** replaced the doctrine trees with grand doctrines, tracks and mastery, rebuilt factions, tied factories to coal, and capped invasions per plan. Advice that names the old trees is out of date even where the names survived.
- **1.18 (April 2026)** reworked submarine detection and cut the war score of sunk ships.
- **1.19 (June 2026, with balance passes in September and October)** added the regimental support row and special forces doctrines, and weakened tank destroyer and self-propelled anti-air companies.
- **1.20 (November 2026)** France starts with the Stronghold Network project done when Gotterdammerung is on, and the Soviet Union mobilises faster under its emergency spirit. 1.20.2 (December 2026) cut night detection and gave bombers better turrets.
- These dates and changes come from the patch notes. Only the present values are in the game files, and most guides you remember were written before one of these.

## Mastery as a plan (vanilla 1.20.2.1 only)

- **Tracks earn at different rates.** Infantry {{1|mastery_infantry}}, combat support {{8|mastery_support}}, armour {{10|mastery_armor}}, operations {{0.7|mastery_operations}}. The high ones make up for how few such battalions an army has.
- **The bank.** What a full or empty track earns is banked at {{25%|MASTERY_BANK_CONVERSION_RATE}}, up to {{200|MASTERY_BANK_MAX}}. Leaving a track empty to save up loses most of it: fill the track early and bank only what overflows.
- **Order.** Pick first in the track whose units are fighting now. An attache adds {{10%|MILITARY_ATTACHE_MASTERY_TRANSFER_FACTOR}} of what the units of the country it visits are earning.
- **Changing course.** Another grand doctrine costs {{100|grand_cost}} experience again, and guides say it clears what the old one had earned [opinion: guides-factory; the files do not settle it]. Judge it as a loss of years, not of points.
- **Handicaps.** The Soviet Union starts with {{15%|sov_mastery}} less land mastery and France with {{15%|fra_mastery}} less, until focuses remove it.

## Picking subdoctrines (vanilla 1.20.2.1 only)

What each is for, from the files. Which is best depends on the army you have.

- **Large Unit Tactics** (infantry): {{15%|lut_first}} faster digging in, then infantry battalions {{0.2|lut_width}} narrower, so more of them fit a front.
- **Fire Concentration** (combat support): line and rocket artillery {{0.8|fc_width}} narrower, which changes the arithmetic of artillery templates.
- **Grand Assault** (operations): {{+10%|ga_planning}} maximum planning, {{+10%|ga_breakthrough}} breakthrough and {{+5%|ga_soft}} soft attack for the whole army. **Infiltration Tactics** gives the same {{+10%|inf_planning}} planning.
- **Desperate Defense** (operations) opens only in a defensive war or when the country is losing ground, and adds {{5%|last_stand_conscription}} recruitable population.
- **People's Militia** (infantry) needs a communist government and costs {{50|sub_cost_militia}}.
[[dlc No Compromise, No Surrender]]
- **Individual Excellence** (infantry) and **Tank Destroyer Force** (armour) come with No Compromise, No Surrender. Guides like the first for tank-heavy armies [opinion: guides-factory].
[[/dlc]]
[[dlc Gotterdammerung]]
- **Siege Artillery** and **Air Cavalry** (combat support) wait for the super-heavy howitzer and helicopter projects. If either is the plan, the project comes first.
[[/dlc]]
[[dlc Thunder at Our Gates]]
- **Dispersed Operations** (operations) softens enemy air superiority and hardens supply. It suits an army that will fight under a hostile sky.
[[/dlc]]

## Planning, doctrine and patience (vanilla 1.20.2.1 only)

- Maximum planning adds up: {{30%|PLANNING_MAX}} to begin with, {{+10%|gbp_planning}} from Grand Battleplan, {{+10%|ga_planning}} from Grand Assault, more from leaders. At {{2%|PLANNING_GAIN}} a day, the full bonus takes weeks to build and one manual order starts to spend it.
- So an attack has a rhythm: wait until the plan is full, break the line with it, then use manual orders for the exploitation, where speed matters more than the bonus.

[[dlc Thunder at Our Gates]]
## Army headquarters (vanilla 1.20.2.1 only)

- A deployed general lifts the planning cap, which is {{80%|PLANNING_CAP_NO_HQ_SCALING}} without one, and the lift fades with distance from the front.
- The headquarters is a unit on the map: it needs supply, and an encircled one can cost you the general.
- The game's AI stops deploying them once {{3|MAX_CAPTURED_GENERALS_TO_STOP_HQ_DEPLOY}} of its generals are captured, and pulls one back after {{7 days|ARMY_LEADER_ASSIGN_WITHDRAW_DAYS}} without an order to support.
[[/dlc]]

## Ending a war

- **Work back from surrender.** List the victory points that add up to the enemy's limit, and plan arrows to those, not to the border. Ports and hubs on the way are worth more than land.
- **Lower the limit first.** Low war support and prepared collaboration both bring surrender closer, and both take months: begin before the war.
- **Pockets.** Close them near a hub or a coast, then hold the ring with infantry while the tanks go on. A pocket weakens after its supply grace ends and is cheap to clear once it has.
- **The conference.** Score comes from ground taken and enemies killed, and what you control is cheap to claim. Stand on what you want when the war ends.
- **Do not win one war into three.** Read guarantees and factions before each declaration.

## What the game's AI does badly, opinion (vanilla 1.20.2.1 only)

These are players' observations, not values in the files. Test each before leaning on it.

- It rarely brings enough piercing, so armour that outmatches its guns takes little harm [opinion: stratemgames, guides-factory, 2026].
- It lets supply lag behind long advances, motorises hubs late and reacts slowly to a closing pocket [opinion: stratemgames, 2026].
- It spreads thin over a long front, so two concentrated attacks do more than ten small ones [opinion: common view among players, no test behind it].
- It takes decisions and focuses on its own schedule and can miss ones your plan needs: check those categories yourself [opinion: common view among players, no test behind it].
- It invades badly, and holds the sea well enough to spoil a careless landing [opinion: MachiavellianStrategist, 2026].

## Air after 1.20.2 (vanilla 1.20.2.1 only)

- With night detection at {{-50%|DETECT_CHANCE_FROM_NIGHT}}, bombers that fly at night meet fewer fighters and night interception finds less.
- Bomber turrets now carry real air attack ({{2|turret_lmg}} for a light turret, {{4|turret_cannon}} for a cannon one). Whether bombers can go without escorts is untested: escort them until your own losses say otherwise.

## Benchmarks, opinion (vanilla 1.20.2.1 only)

- One guide's Germany reached 116 civilian and 160 military factories by September 1939 and calls 180 in total a fair aim [opinion: stratemgames, one test, 2026]. It measures one country with one build. For yours, compare factories against your neighbours' in the brief, year by year.
