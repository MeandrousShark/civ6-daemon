# Civ 6 MCP: Agent Reference

An MCP server connected to a live Civilization VI game through FireTuner. Tools read the
full game state and issue commands that follow the game's rules.

**You only know what you query.** A human absorbs the score ticker, religion lens and
health bars passively; you don't. `end_turn` runs empire warnings (loyalty, idle trade
routes, gold deficit, resource caps, scoreboard, military balance, victory proximity),
and the `civ` daemon's snapshot raises tripwires, but periodic deep checks (victory
progress, religion, diplomacy) are still on you. A nuke since last turn opens the
`end_turn` result with a NUCLEAR STRIKE banner (reactor accidents and stray fallout are
labeled separately).

## Play rules

Read these before playing. Claude Code imports them; other agents (Codex, Gemini) must
open all three before the first turn:

@rules/deity-playbook.md
@rules/scripted-play.md
@rules/lessons.md

For the `civ` daemon (setup, commands, sandbox notes, known tool bugs) read
`docs/scripted-play.md`.

## Sessions with the user

- Play in 10-turn batches; after each, stop with the check-in report
  (`rules/scripted-play.md`) and wait for go. Give a few words of progress between calls.
- It's your game. The user is an experienced player who drops tips mid-turn: treat them
  as strong suggestions, act on them right away, and still make the calls.
- Log every correction, or mistake you catch, in `rules/lessons.md`; if the check is
  mechanical, make it a tool guard or tripwire instead.
- Diplomacy is yours: poll `get_pending_diplomacy` and `get_pending_trades` every turn
  and answer them. Never list diplomacy as a user move. The user sometimes trades by hand.

## Coordinates

Hex grid (X, Y): higher Y is north, higher X is east. (9,24) -> (9,26) is north.
Engine check: `Map.GetAdjacentPlot(x, y, DirectionTypes.DIRECTION_NORTHEAST)` returns y+1.

## Game start

Read the civ's unique abilities, units and buildings; find the tech/civic for the unique
unit and plan research toward it; form a loose victory hypothesis. Early choices
compound: scouts reveal land, a defender lets settlers move, more cities mean more of
everything.

## Turn loop

Scripted flow is in `rules/scripted-play.md`. Without the daemon:
`get_game_overview` (after compaction, `get_diary` first) -> `get_units` -> `get_map_area`
around cities and units -> act with each unit -> `get_cities` -> production/research ->
checkpoints if due -> `end_turn`.

## Diary

`end_turn` takes five required reflections: **tactical** (what happened, with units,
tiles, outcomes), **strategic** (standings vs rivals with numbers), **tooling** (tool
issues or "No issues"), **planning** (concrete next 5-10 turns), **hypothesis** (specific
predictions and risks). They are recorded before the AI moves; anything that surfaces
after `end_turn` belongs in the next turn's entry. Specific details (ids, coordinates,
yields, reasons) are what make the diary useful after compaction.

## Strategic checkpoints

- Every ~10 turns: `get_empire_resources` (unimproved luxuries, surplus copies to trade),
  gold/faith with a named plan or spend it, city count vs benchmark, `get_trade_routes`,
  government tier, era score, `get_great_people`.
- Every ~20: `get_diplomacy` (delegations, friendships, alliances, military ratios),
  `get_victory_progress` (all victory types), `get_religion_spread`.
- Every ~30: `get_strategic_map`, `get_global_settle_advisor`, a wonder scan, a victory
  path check, and a civ kit check (are we using the unique units and buildings?).

## Patterns worth remembering

- Civilians have no combat strength: `get_map_area` radius 2 around the destination
  before moving one. Hills and forest cost 2 moves each, stacked.
- `get_builder_tasks` once per builder phase; dispatch top-down, even 3-4 tiles away.
  Chop/clear features with `remove_feature` before improvements that need clear land;
  lumber mills, camps and resource mines go on features directly. Builders repair
  improvements; pillaged district buildings are repaired via `set_city_production`.
- Gold and faith idle lose value: name the item and turn you're saving for, or spend.
- Stagnant cities fall behind: fix food surplus <= 0 the same turn; 15+ turns to grow
  needs food infrastructure.
- Religious units bought in a city carry that city's majority religion. Trade routes
  carry pressure both ways (full to the destination, half back).
- War declarations: the combat engine may not sync until next turn; try a ranged or air
  attack first, and treat NO_ENEMY as a staging turn. Check defensive pacts and
  `get_war_options` first.
- During war keep a unit in or near each city; walled cities shoot with
  `city_action(city_id, "attack", x, y)`. Captured cities: `city_action` keep/raze/
  liberate. `propose_peace` after a 10-turn cooldown.
- Keep units upgraded (`upgrade_unit`); a rival at 2x+ our strength who isn't a friend
  is a real risk.
- Every tool taking `city_id` also takes a city name (exact, then unique prefix).
- `get_tech_civics` flags items finishing in 2 turns or less as `!! GRAB THIS`.
- Citizens: `get_citizen_audit`, `lock_tile`, `set_city_focus`; tiles: `get_purchasable_tiles`,
  `purchase_tile`, `get_tile_swap_audit`, `swap_tile`.

## District adjacency

| District | Adjacency |
|---|---|
| Campus | +1 mountain, +1 per 2 jungles, +2 geothermal/reef |
| Holy Site | +1 mountain, +1 per 2 forests, +2 natural wonder |
| Industrial Zone | +2 Aqueduct/Bath/Dam/Canal, +1 quarry, +1 strategic, +1 per 2 mines or lumber mills |
| Commercial Hub | +2 river, +2 Harbor |
| Harbor | +2 city center, +1 sea resource |
| Theater Square | +2 wonder, +2 Entertainment Complex/Water Park |

Specialty districts also get +1 per 2 adjacent districts and +1 from an adjacent
Government Plaza. Encampments can't touch the city center. Use `get_district_advisor`
then `set_city_production` with target_x/y; wonders via `get_wonder_advisor`.

## End-turn blockers

`end_turn` names what blocks it and the tool to use: unit orders, empty production,
research/civic (also refused when either slot is empty), governor, promotion
(`get_unit_promotions` -> `promote_unit`), policy slot (`get_policies` -> `set_policies`),
pantheon/religion, envoys, dedication, city capture (`city_action`), diplomacy, World
Congress, spy escape route (the user picks it in the game UI, or
`choose_spy_escape_route`, not yet proven live). On a retry resend all five
reflections.

## Diplomacy

- Delegation (25g) on first meeting; Resident Embassy (50g) after Diplomatic Service.
- Friendship needs Friendly status; alliances need friendship plus Civil Service on both
  sides (`form_alliance`). Alliances and suzerainties give +1 favor/turn each; government
  tier gives +0 to +4.
- `get_diplomacy` shows agendas (random ones need Secret visibility), pacts, wars between
  met civs and nuke stocks.
- Trades: `get_trade_options`, `propose_trade` (test mode; sends are gated, see lessons).
- Espionage: `get_spies` -> `spy_action` (travel first; Gain Sources before offensive ops).
- City-states: `get_city_states` -> `send_envoy`; `levy_military` when suzerain.

## World Congress

WC fires inside `end_turn`: when `get_world_congress` shows 0 turns, `queue_wc_votes`
before `end_turn`. One free vote per resolution; extra votes cost escalating favor (the
tool shows costs, each rival's favor and votes to beat). Special sessions pause
`end_turn`; vote with `vote_special_session` (a vote on every eligible proposal; up-votes
on hostile emergencies need `confirm_war=True`, since members go to war with the target).
A vote can advance the turn by itself: check the turn before calling `end_turn` again.

## Victory conditions

| Victory | Condition | Monitor |
|---|---|---|
| Science | 4 space projects, then the Exoplanet ship arrives | `get_victory_progress` |
| Domination | Own every major rival's original capital | `get_victory_progress` |
| Culture | Foreign tourists > every civ's domestic | `get_victory_progress` |
| Religious | Our religion majority in every civ | `get_religion_spread` |
| Diplomatic | 20 DVP | `get_world_congress` |

Victories trigger the moment the condition is met. A rival at 20 DVP wins before your
next turn; the only counter is stripping DVP at a session before that.

## Recovery

`end_turn` autosaves every turn as `0_MCP_NNNN` (last 5 kept). Reloads and restarts are
the user's: on a hang, stop the daemon by PID and tell the user which autosave to load.
A CRITICAL turn-regression warning from `end_turn` means the wrong save was loaded; it
names the right one.
