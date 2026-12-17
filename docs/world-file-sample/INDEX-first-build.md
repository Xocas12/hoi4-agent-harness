# World file: you play Russia (SOV); a person plays Germany (GER)
build 1 | game date 1938-01-27
Freshness: LOG sections are live to 1938-01-27 (game.log, the mod writes daily or weekly); SAVE sections are the autosave of 1938-01-01, 26 days old (the game saves on the 1st of each month). Where they disagree, the log is newer. Foreign armies, factories and stockpiles are what your intel shows (ranges or unknown), never the true numbers.

## Now (log 1938-01-27)
PP 126 (net +0.7/day over 30 days, after what the AI spent) | stability 49% | war support 36% | manpower 843,690
PP spent in one go (newest last): 25 on 1937-05-16, 25 on 1937-06-12, 25 on 1937-07-15, 25 on 1937-08-02. A law, an advisor or a decision: the Laws line shows what changed; the game's AI spends unless steer_spending holds it back.
Trends (last 90 days): manpower +179,364/month
Factories: 51 civ (+4 from trade) / 39 mil / 6 dockyards
Focus: SOV_strengthen_the_mobilization_plan
Research: armored_train; basic_medium_tank_chassis; radio
Capitulated, still formally at war (nothing to fight): D07

## Alerts
- 1938-01-26 (log): SOV annexed D07
- equipment short in the field: infantry_equipment 85,088 of 105,750, light_tank_chassis 1,287 of 3,600, motorized_equipment 1,055 of 1,890, artillery_equipment 822 of 948
- Army condition: 12 out of supply 6+ days in Penza, Kalmykia, 2 encircled in Arkhangelsk, 42 under 30% org; 10 in battle (inspect_world view=divisions)
- Supply: divisions under 70% supply; Georgia hub: NO railway to the capital through your land; Pskov hub: NO railway to the capital through your land; Smolensk hub: railway level 1 at its weakest. No tool queues a railway (the game's AI builds them); a supply hub nearer the front (queue_province_building supply_hub) or fewer divisions on the weak line helps.
- Economy check (the economy pass is where you act on these): rifle stockpile nearly empty at war (0 infantry equipment): divisions cannot reinforce or deploy; infantry equipment before anything else; production spread thin: 5 of 8 military lines run on one factory; put several factories on the few lines your army needs; 4 templates in use: two or three are enough; retire the rest; at war on civilian_economy: raise ...
- YOUR divisions cut off: 1 in Arkhangelsk, no land path to your capital or a port, out of supply for 30 days. Break out (attack toward your line) or they starve
- YOUR divisions cut off: 1 in Kamchatka, Chukotka, Magadan, no land path to your capital or a port. Break out (attack toward your line) or they starve

## Changed since you last looked
- first look: nothing to compare with yet

## Files (open one with look view=file id=<path>; * = changed since you last looked)
path | what is in it | source, as of | ~tokens
you/now.md | top bar, focus, research, resources, equipment gap, wars (the freshest numbers) | log 1938-01-27 | 354
you/brief.md | the one-page summary: army, battles, supply, industry, laws, fronts, odds, pockets, AI intentions | save 1938-01-01 | 2,050
you/politics.md | ruling party, party support, leaders, elections, laws, advisors, spirits | save 1938-01-01 | 193
you/research.md | focus and progress, completed focuses, research slots, doctrines, timed and targeted decisions | save 1938-01-01 | 509
you/economy.md | factories, production lines, stockpile, equipment in service and need, resources, fuel, convoys, trade, design companies, your designs | save+log 1938-01-01 (resources and equipment need: log 1938-01-23) | 2,380
you/army.md | templates, divisions by state with what faces them, the worst-off divisions, commanders | save 1938-01-01 | 3,392
you/fronts.md | fronts and how they moved, battles, attack odds by sector, pockets, border states, supply | save 1938-01-01 | 3,001
you/navy-air.md | fleets and task forces with missions, air wings with bases and missions | save 1938-01-01 | 868
you/intel.md | your agency, operatives, networks, and the intel ledger for every country | save+log 1938-01-01; ledger lines marked (log): 1938-01-27 | 633
you/projects.md | active and finished projects, facilities, scientists, breakthrough points | save 1938-01-01 | 86
you/occupation.md | occupied states with resistance and compliance, your land held by others, victory points | save+log 1938-01-01 | 645
you/diplomacy.md | your wars, treaties, opinions of you, war goals, your faction's goals and rules | save 1938-01-01 | 183
world/wars.md | every war as two sides with its start date, every civil war, and war news newer than the save | save+log 1938-01-01 (news to 1938-01-27) | 189
world/treaties.md | guarantees, non-aggression pacts, subjects, military access, docking, embargoes, volunteers | save 1938-01-01 | 185
world/factions.md | every faction and its members; goals and rules of yours and the other player's | save 1938-01-01 | 244
world/tension.md | world tension percent and who raised it, newest last | save+log log 1938-01-27 / save 1938-01-01 | 303
world/countries.md | every country in one table: ideology, faction, wars, army and factories as your intel shows them | save 1938-01-01 | 2,368
world/map.md | states held by someone other than their owner (occupation, fronts), by owner and holder | save 1938-01-01 | 241
events.md | the message feed: states changing hands, wars, annexations, focuses, research, construction | log+save 1938-01-27 | 1,464
changes.md | every change between builds, newest first | build | 103

## Countries (99 pages, countries/<TAG>.md, ~29,958 tokens in all; every country is one line in world/countries.md)
- GER Germany (the person): fascism; axis; divisions 60-186
- D07 Russia rebels: communism; The Soviet Compact; AT WAR WITH YOU; divisions 0-23
- POL Poland: neutrality; no faction; divisions 42-122
- ROM Romania: democratic; no faction; divisions 22-70
- LAT Latvia: communism; The Soviet Compact; divisions 5-14
- D05 Estonia rebels: fascism; no faction; divisions 0-6
- ENG Britain: neutrality; no faction; divisions 0-102
- FRA France: democratic; no faction; divisions 78-204
- ITA Italy: fascism; no faction; divisions 44-159
- JAP Japan: neutrality; no faction; divisions 64-176
- USA America: democratic; usa commonwealth; divisions 26-94
- others: AFG ALB ARG AST BEL BHU BOL BRA BRM BUL CAN CHI CHL COG COL COS CRO CUB CZE D04 D06 DEN DOM ECU ELS ETH FIN GDC GRE GSM GUA GXC HAI HOL HON HUN ICE INS IRE IRQ JOR KUW LEB LIB LIT LUX MAL MAN MEX MON NEP NIC NOR NXM NZL OMA PAK PAL PAN PAR PER PHI POR PRC PRU RAJ SAF SAU SHX SIA SIC SIK SLV SPR SWE SWI SYR TAN TIB TUR URG VEN XIC XSM YEM YUG YUN

## How to look
Answer {"look": [{"view": "file", "id": "you/economy.md"}]} to open a file (a long file comes in pages: id "you/army.md#2"); {"view": "file", "id": "GER"} opens a country page; {"view": "find", "id": "Sudetenland"} searches every file for a word and returns the lines; {"view": "changes"} is the change log. The older views (divisions, odds, state id=..., public id=TAG, ...) still answer from the save.
