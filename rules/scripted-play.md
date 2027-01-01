# Scripted play (civ daemon)

How to play with the `civ` daemon instead of the MCP tools. Setup and command reference:
`docs/scripted-play.md`. Strategy comes from `deity-playbook.md` and `lessons.md`.

Never run the daemon and the MCP server against one game: both drive the single FireTuner
connection, and an idle MCP server's popup watcher still connects (disable it first).
Restart the daemon after any code change.

## Turn flow

1. `civ snapshot`: overview, cities, units, threats, the AI-turn diff and tripwires.
   Read tripwires first. Then `get_pending_diplomacy`, `get_pending_trades`, and
   `get_builder_tasks` if builders are manual.
2. If `civ review` says a review is due, do it first.
3. Write the turn plan (it becomes the diary's planning/tactical text) and one script for
   the routine phase; `civ run <script> --gold-cap N`.
4. Handle what the report hands back (aborted chains, refusals, hot zones).
5. Combat as individual `civ call unit_action ...` calls.
6. `civ call end_turn tactical=... strategic=... tooling=... planning=... hypothesis=...`
   in its own call; clear the blockers it returns and call it again.

## Script or individual call

If a step's outcome changes the next step, make it an individual call; otherwise script
it. Script builders, production, research, trade routes, fortify/heal, marches,
retreats and end-of-turn safety checks. Individual: attacks, the capture hit, moves next
to an enemy, first-contact diplomacy. A war turn is usually: scripted approach,
individual attacks with a fresh look between them, scripted cleanup. Scripts skip
anything inside the snapshot's `hot_zones`.

`unit_action attack preview=true` shows the combat estimate without attacking.

## Tripwires

Each one names what it found; the response:

- `ENEMY_NEAR_CITY`, `NEW_WAR`, `CITY_LOST`, `CITY_DAMAGED`, `WOUNDED_EXPOSED`,
  `LOYALTY_RISK`, `CAVALRY_EXPOSED`, `SIEGE_RING_GAP`: that area goes to individual calls.
- `NUKE_USED` (banner): stop and re-plan; check our cities and every nuke stock.
  `REACTOR_ACCIDENT`: move units off the fallout, check our reactors.
- `ERA_CHANGED`: dedication, empty slots and civic before anything else.
  `ERA_DARK_RISK` / `ERA_ENDING_SOON`: schedule the cheapest moments in 3-5 turns.
- `EMPTY_POLICY_SLOT`, `NO_CIVIC`, `NO_RESEARCH`: fill them now.
- `POLICY_UPGRADE`: cards are free this turn and an unslotted one has an empty or clearly
  weaker slot: read it (and the card it replaces, if any) and `set_policies` now.
- `GOVERNMENT_AVAILABLE`: compare slots and bonus now; switch when a civic completes, or
  write in the plan why not.
- `GOVERNOR_POINT_IDLE`: appoint or promote a governor now.
- `GREAT_PERSON_IDLE`: activate it or move it to a free slot. A writer, artist or musician still on
  the map has works left (2-3 each, one per turn).
- `NEW_UNIT`: marching orders before any skip. `IDLE_BUILDER`: a job this turn.
- `UNIMPROVED_TILES`: send every builder; when it says charges are short, queue or buy Builders
  this turn. In the opening, resource tiles still come first.
- `IDLE_TRADER`: a route this turn.
- `GOODY_HUT`: nearest scout or spare unit. `SPY_SLOT_OPEN`: build or buy a spy.
- `UNPOWERED`: fix power before powered projects. `AMENITY_SHORT`: trade or build.
- `SOCIETY_DISCOVERED`: decide that turn (joining is permanent, one society ever).
- `OWN_CITY_CONVERTED`, `CITY_NOT_OUR_RELIGION`: missionary/apostle/inquisitor there.
  `RELIGIOUS_UNIT_NEAR`: block, condemn or counter it; move a Guru away.

## Writing scripts

`civ` and `Abort` are injected. Wrap each unit or city in `with civ.chain("label"):` so
one surprise stops only that chain; guard assumptions with `require(cond, msg)` from
`civ_mcp.scripting.helpers` (also `siege_ring_gaps`, `river_safe_tiles`,
`wounded_exposed`, `cavalry_exposed`, `idle_builders`, `in_hot_zone`). Try risky scripts
with `--dry-run`.

## Rails

Inside `civ run`, unless `--allow-destructive`: no `end_turn`, unit delete, raze, war,
denouncement, trade send, save load or restart. `--gold-cap N` caps gold spent per run.
Write Lua (`civ.lua(..., readonly=False)`) bypasses every rail and dry-run refuses it;
keep it to recipes with no tool. On Linux the game's latest AutoSave is the rollback point.

## Standing orders

`civ plan show` holds city queues, research/civic queues, builder automation and unit
marches; `civ orders` applies them. Keep it current so most turns are "orders + deltas".

## Strategic review (every 5 turns, plus triggers)

Off-cycle triggers: war declared on or by us, a city captured or lost, a new era, a
victory-proximity warning, a closing door within 10 turns. `civ review` prints the inputs
(benchmarks, swappable tiles, city focus, spies, diplomacy gaps). Update the
plan's `strategy`:

- **Victory shortlist:** every viable path with confidence and evidence.
- **Closing doors:** decisions that expire (religion ~T30-60, key wonders, early-war
  windows), each with a deadline and a decision.
- **Commit window:** around T100-120 the leader becomes the committed path.
- **Rival threats:** each rival's closest victory and what stops it.
- Act on the review lines: swap ring-4+ tiles, set food+production focus and lock clearly
  better tiles (a citizen eats 2 food), fill spy slots, spend idle gold/faith/governor points.

Every second review is the user's check-in report: shortlist changes, closing doors,
benchmark status, the next 10 turns' plan, and `civ stats --last 10` (if turns get faster
but benchmarks slip, play more turns by hand).
