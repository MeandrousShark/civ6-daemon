"""Game-over fallback: a culture win needs the winner's total visiting tourists above every other civ's domestic count.

Only the winner's GetTouristsTo counts. Tourists from one civ (GetTouristsFrom) must not decide it.
"""

from civ_mcp import lua as lq
from lua_stub import CAPTURE_PRINT, needs_lua, run_generated

# Player 0 (us, team 0) and player 2 (the winner, team 1) are majors; player 3 is a rival
# with domestic 291. The winner's visiting total and from-rival count come from the arguments.
_PRELUDE = (
    CAPTURE_PRINT
    + """
Game = {
    GetLocalPlayer = function() return 0 end,
    GetWinningTeam = function() return 1 end,
    TestVictory = function() return false end,
}
GameInfo = {Victories = function() return function() return nil end end}
Locale = {Lookup = function(s) return tostring(s) end}
PlayerConfigurations = {}
for id = 0, 3 do
    PlayerConfigurations[id] = {
        GetCivilizationShortDescription = function() return "Civ" .. id end,
        GetLeaderName = function() return "Leader" .. id end,
    }
end
local function culture(visiting, fromRival, domestic)
    return {
        GetTouristsTo = function() return visiting end,
        GetTouristsFrom = function() return fromRival end,
        GetStaycationers = function() return domestic end,
    }
end
local function player(team, cul)
    return {
        IsMajor = function() return true end,
        IsAlive = function() return true end,
        GetTeam = function() return team end,
        GetCulture = function() return cul end,
    }
end
Players = {
    [0] = player(0, culture(1, 1, 40)),
    [2] = player(1, culture(WINNER_VISITING, 999, 40)),
    [3] = player(0, culture(1, 1, 291)),
}
"""
)


def _gameover_lines(winner_visiting: int) -> list[str]:
    body = lq.build_gameover_check().replace(lq.SENTINEL, "---END---")
    prelude = _PRELUDE.replace("WINNER_VISITING", str(winner_visiting))
    return run_generated(prelude, body)


def _victory_type(lines: list[str]) -> str:
    game_over = next(line for line in lines if line.startswith("GAME_OVER|"))
    return game_over.split("|")[3]


@needs_lua
def test_culture_win_when_total_visiting_is_above_every_domestic_count() -> None:
    assert _victory_type(_gameover_lines(292)) == "VICTORY_CULTURE"


@needs_lua
def test_no_culture_win_on_a_tie_with_the_highest_domestic_count() -> None:
    assert _victory_type(_gameover_lines(291)) == "VICTORY_SCORE"


@needs_lua
def test_tourists_from_one_civ_do_not_make_a_culture_win() -> None:
    # The winner's tourists from rival 0 (999) would pass the old per-rival test; the total (150) does not
    assert _victory_type(_gameover_lines(150)) == "VICTORY_SCORE"
