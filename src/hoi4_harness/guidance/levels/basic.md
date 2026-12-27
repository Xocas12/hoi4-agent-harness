# Basic: how the game works, and what loses it

## The game in brief

Hearts of Iron IV is a real-time grand strategy game of the Second World War era (mods move it to other eras and worlds). You lead one country. Time runs in hours and days at a speed the player sets, and can be paused. There is no turn order: every country acts at once, and the game's AI runs every country nobody plays.

A country's life runs in a loop. Political power, earned daily, pays for laws, advisors and decisions. Those set what the economy and army can do. Factories build more factories and produce equipment, and equipment fills divisions. Divisions fight wars. Wars are won by taking victory points until the enemy surrenders.

The words that recur:
- **State and province.** The map's units: a province is a tile, and a state is a group of them holding factories, resources and manpower. A state has an owner; the country occupying it in a war is its controller.
- **National focus.** One step on the country's own tree of goals, usually five or ten weeks each. It grants factories, claims, wars, alliances and spirits. Most of a country's story is in its focus tree.
- **Decisions.** Actions bought with political power, sometimes timed, often specific to a country. Missions are timed challenges the game gives you.
- **Ideas.** Laws (economy, trade, conscription), advisors and national spirits: standing modifiers on the country.
- **Civilian factory** (builds and trades), **military factory** (equipment), **dockyard** (ships).
- **Division and template.** A division is a unit on the map. Its template is the recipe of battalions and support companies, and it decides cost, width and stats.
- **Organization and strength.** How long a division keeps fighting, and how much of it is left.
- **War support and stability.** How willing the people are to fight, and how content they are. Both gate laws and wars.
- **World tension.** How close the world is to war. Aggression raises it, and some actions (notably for democracies) need it high.
- **Faction.** An alliance with a leader. Members share wars.
- **Victory points.** Cities and capitals; losing them drives surrender.

## Five habits and the economy pass

Every campaign that collapsed so far did so on the economy and the army behind the front, not on the front itself: the model spent its turns on front orders while production, templates and research ran on the AI's defaults. Fronts matter, but they are fed by what is built behind them.

**The five habits.**

1. **One or two good templates, not many.** A line infantry template that holds and an assault template (armour, or infantry with heavy support) that breaks through. Design them for the enemy you will fight: anti-tank where they field armour, anti-air where they hold the air, engineers where the ground is rough. Update them when research gives a better battalion or company, and keep every division on one of the two. Many templates split the equipment and leave every division short.
2. **Production on a few lines, not spread thin.** Infantry equipment, support equipment, artillery, the armour or plane your plan needs, and trucks if you move. Several factories on each line, not one factory each on a dozen lines: a line grows more efficient the longer it runs, and the equipment gap in the brief tells you which line is short. Do not switch lines back and forth.
3. **Fighters for air superiority.** Air superiority over your front multiplies every division in it, and losing it halves them. Build fighters before close air support or bombers, base them near the front, put them on air superiority over the regions you fight in, and read the air colours in the brief: red over your front is an emergency.
4. **Concentrated pushes and encirclements.** Do not attack everywhere at once. Pick one or two points, mass the assault divisions and support there, push through, and turn in behind the enemy line to cut divisions off. Encircled divisions without supply die; a broad push only bleeds. Hold everywhere else.
5. **An economic plan: civilian factories early, military factories later.** Build civilian factories while war is far, switch to military factories as it nears, and raise the economy law in step. The switch date is the plan's most important number; write it in your notes and keep to it.

**The economy pass.** Every few wakes, and always when the brief asks for it, answer these before any front order, each with an action or a reason not to act:

1. **Templates.** Do your templates fit the enemy you face now and use your newest battalions? If not, design or edit one.
2. **Production.** Does production match the equipment gap, and is it on few enough lines? If not, move factories.
3. **Research.** Is research aimed at what you need in the next two years (the next tank, fighter, artillery, industry), with no idle slot? If not, steer it.
4. **Construction and laws.** Is the factory plan on schedule (civilian then military), and is the economy law right for the date? If not, change it.
5. **Air.** Do you hold the air over your fronts? If not, fighters first.

Write the answers in a `note`, one line each. Leaving a lever to the game's AI is fine when it is a decision; it is a mistake when it is an oversight.

## How a battle is decided

- **Organization and strength.** Every division has organization (how long it keeps fighting) and strength (its men and equipment, its HP).
  - Attacks hit both, and a division at zero organization retreats, whatever its strength. So most battles are won by draining organization, not by killing.
  - Strength decides what survives and how fast a division comes back.
  - High-organization divisions hold lines. High-attack, low-organization divisions break them but cannot hold for long.
- **Attack against defense; breakthrough against attack.**
  - A defender's defense, and an attacker's breakthrough, decide how many incoming attacks are absorbed. Attacks beyond that hit far harder.
  - So infantry holds by defense, entrenchment and terrain, and tanks attack with breakthrough.
  - Soft attack hurts unarmoured targets and hard attack hurts armour. Armour that the enemy's piercing cannot beat takes and deals much better trades.
- **Combat width.** Each battle has a frontage set by the terrain, and wider again for each extra direction the attack comes from.
  - Divisions that fit the width fight at full strength. Width over the limit is penalised. Width left unfilled is wasted.
  - So division size is chosen to fit the terrain where you fight. Attacking from several directions at once is how a big army brings more of itself to bear.
- **Terrain, rivers, forts, weather.**
  - Attacking into mountains, marshes, forests, cities, across rivers or into forts costs heavily.
  - Winter, mud and heat add attrition. Night favours the side with better equipment for it.
  - The defender chooses where to stand. A front along a river or a mountain line holds with fewer men.
- **Entrenchment and planning.** Divisions dig in while they hold, and plans gain a bonus while they are drawn up. Both are lost by moving. A rushed attack throws away the planning bonus; a defender who has been sitting on a line for months is much harder to move.
- **Air.** Air superiority over a region multiplies everything below it.
  - Enemy close air support and bombers hit divisions and supply.
  - Losing the air slows reinforcement and lowers combat performance.
  - Fighters for superiority come first, ground attack second.
- **Experience and leaders.** Generals' traits and skill, and the army's experience and doctrine, change the numbers. Doctrine is a long commitment that shapes which templates work.

## Production, construction and research

- **Construction.** Civilian factories build: more factories, infrastructure, rail, forts, refineries. A civilian factory spent on construction compounds. Trade, consumer goods and some laws or spirits take civilian factories away from it.
- **Production.**
  - Military factories make equipment and dockyards make ships.
  - Each line builds efficiency over time, so switching a line throws efficiency away.
  - A line short of a resource slows down.
  - Equipment unproduced is equipment unreinforced: a large army without the factories behind it is a hollow one.
- **The core trade-off.** Factories built early compound; factories built late come too late. The longer the peace, the more building pays. The nearer the war, the more each civilian factory should have been a military one. Know when your war starts.
- **Research.**
  - Each slot researches one tech at a time. Techs ahead of their year research much slower; a tech past its year gets no discount, it simply loses the penalty.
  - Industry and construction techs pay back across everything, so they come early. Then equipment you actually produce, the doctrine you committed to, and air.
  - Research nothing you will not build. An idle slot is the most common waste in the game.
- **Manpower.** Conscription laws set how much of the population can be drafted. Losses drain it. Training divisions holds manpower before they reach the front.

## Politics: political power, stability, war support

- **Political power** pays for laws, advisors, decisions and war goals. It is the scarcest currency early, and a decision that compounds (a factory, a construction bonus, a research bonus) is worth more taken now than later.
- **Stability** above the middle raises factory output, cuts consumer goods and adds political power; below it costs output and political power (numbers in the vanilla part below).
- **War support** gates the mobilisation (economy) laws. In vanilla it does not gate declaring war: ideology, world tension and political power do. Low war support slows mobilisation, cuts command power and lowers the surrender limit: a low-war-support country capitulates sooner (numbers in the vanilla part below).
- Both move with focuses, decisions, events, ideology and war. A democracy at peace usually cannot mobilise or declare war freely.
- **Ideology.** Governments differ in what they can do: justify war goals, join factions, use some laws, puppet and annex. Mods often add their own ideologies and coups. A country's government constrains its plan before anything else does.

## Judging your country and choosing a plan

Before choosing a plan, read your country:

1. **Size.** Factories, manpower and resources against your neighbours'. A country with half its rival's industry cannot win a long war against it, and needs allies, terrain, or a short war on its own terms.
2. **Geography.** Coast or landlocked, an island or a land border, what terrain the border runs through, how many neighbours could attack at once. Mountains, rivers and sea are a minor's best army.
3. **Government and focus tree.** What the tree is built to do (rearm, unify, expand, survive), what it gives (claims, wars, factories, spirits) and when. In mods the tree is often the whole plot, and its decisions and custom windows are where the country's mechanics live.
4. **Timeline.** When the big war comes to you, and who will be on which side. Plan the economy to peak when it is needed.
5. **The other players.** Who the person plays, and who the AI's strong countries are.

Then choose a style that fits, and keep to it unless the situation changes:

- **Builder.** Build long, stay out of wars until strong. Best for large, safe economies far from the first war (the US, the Soviet Union early on, distant minors).
- **Early aggressor.** Strike weaker neighbours before they or their friends are ready. It needs a war goal, war support and the industry lead now, not later.
- **Opportunist.** Wait for a neighbour to be busy or losing, then take claims. It needs good timing, and a war goal ready when the moment comes.
- **Fortress / survivor.** For minors next to great powers: forts and good terrain, a strong defensive line, guarantees or a faction that can actually reach you. Make attacking you more expensive than it is worth.
- **Maritime.** For islands and coastal empires: navy and convoys first, an army sized to defend the homeland and strike where the navy can land it.
- **Faction member.** Feed the faction's war where it matters most (a front, lend-lease, research), not where your own glory is.

A plan says what to build toward, the next war you want and why you can win it, and what would make you change course. Write it down with `note` and judge it by results: surrender progress, victory points held, factories gained.

## Economy, trade and conscription laws (vanilla 1.20)

- **Economy laws.** Each step frees civilian factories. A change costs {{150|law_cost}} political power.

  | Law | Consumer goods | Needs war support | Energy use of factories |
  |---|---|---|---|
  | Civilian Economy | {{35%|goods_civilian}} | | {{-30%|energy_civilian}} |
  | Low Mobilisation | {{30%|goods_low}} | over {{15%|support_low}} | {{-15%|energy_low}} |
  | Partial Mobilisation | {{25%|goods_partial}} | over {{25%|support_partial}} | |
  | War Economy | {{20%|goods_war}} | over {{50%|support_war}}, and fascist or communist, or at war with a strong enemy | {{+25%|energy_war}} |
  | Total Mobilisation | {{15%|goods_total}} | over {{80%|support_total}}, at war with a strong enemy; costs {{3%|total_conscription}} recruitable population | {{+50%|energy_total}} |

  A democracy at peace cannot take War Economy.
- **Trade laws.**

  | Law | Factory output | Construction | Research | Exported |
  |---|---|---|---|---|
  | Free Trade | {{+15%|trade_output_free}} | {{+15%|trade_build_free}} | {{+10%|trade_research_free}} | {{80%|export_free}} |
  | Export Focus | {{+10%|trade_output_focus}} | {{+10%|trade_build_focus}} | {{+5%|trade_research_focus}} | {{50%|export_focus}} |
  | Limited Exports | {{+5%|trade_output_limited}} | {{+5%|trade_build_limited}} | {{+1%|trade_research_limited}} | {{25%|export_limited}} |
  | Closed Economy | none | none | none | {{0|export_closed}} |

  The open laws are strong until a war needs your own steel and oil.
- **Conscription laws.** The recruitable share of the population: Volunteer Only {{1.5%|draft_volunteer}}, Limited {{2.5%|draft_limited}}, Extensive {{5%|draft_extensive}}, Service by Requirement {{10%|draft_service}}, All Adults Serve {{20%|draft_adults}}, Scraping the Barrel {{25%|draft_barrel}}. The last three cost factory output: {{10%|draft_output_service}}, {{30%|draft_output_adults}} and {{40%|draft_output_barrel}}. Raise the law before manpower runs out, not after.
- **Stability.** Over half, it gives up to {{+20%|stab_output_good}} factory output, {{-20%|stab_goods_good}} consumer goods and {{+10%|stab_pp_good}} political power; under half, up to {{-50%|stab_output_bad}} output and {{-20%|stab_pp_bad}} political power.
- **War support.** Under half, it costs up to {{50%|ws_mobilization_bad}} mobilisation speed and {{95%|ws_command_bad}} command power gain, and lowers the surrender limit by up to {{30%|ws_surrender_bad}}.
- **Production lines.** A line starts at {{10%|BASE_FACTORY_START_EFFICIENCY_FACTOR}} efficiency and can reach {{50%|BASE_FACTORY_MAX_EFFICIENCY_FACTOR}} before technology. Changing to another variant of the same model keeps {{90%|BASE_FACTORY_EFFICIENCY_VARIANT_CHANGE_FACTOR}} of it, and changing to the next model keeps {{30%|BASE_FACTORY_EFFICIENCY_PARENT_CHANGE_FACTOR}}.

## What tends to work early (opinion)

- **Civilian then military.** Civilian factories in 1936 and 1937, military factories from about January 1938, earlier when a war is close [opinion: stratemgames and grandstrategy-hub guides, 2026]. A country invaded in 1937 or a small one beside an aggressor has no such time: its date is set by its own war.
- **Political power.** The economy and trade laws first, then an advisor that adds factories, construction or research, with a reserve for a war goal or an urgent decision [opinion: common view among players, no test behind it].
- **Air.** Fighters before close air support [opinion: common view among players, no test behind it].
- **Two or three templates.** More of them split the equipment and the game's AI handles them badly [opinion: common view among players, no test behind it].

## Common mistakes

1. Doctrine advice from before 1.17 describes a system the game no longer has.
2. Do not keep building civilian factories into the year a war starts, and do not switch production lines back and forth.
3. Do not declare a war you cannot supply, or fight one with no air superiority.
4. Do not let manpower or fuel run out unnoticed: raise conscription before the pool is empty, and watch the oil.
5. Do not change laws or advisors for small gains: every change costs political power that a war goal or a decision needed.
6. Do not open a second front by accident: a guarantee or a faction can declare it for you.
7. Do not judge a war by how long it has run. Judge it by surrender progress, and by the victory points taken and held.
8. Do not carry vanilla numbers into a mod without checking them, and do not trust this guide over the brief: if the game shows something else, the game is right.
