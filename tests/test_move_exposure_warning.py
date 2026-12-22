"""A move that ends near visible enemy military gets an EXPOSED warning line. Warning only: the move still happens."""

from __future__ import annotations

import asyncio

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402
from civ_mcp.game_state import GameState  # noqa: E402

BUILDER, SUBMARINE, WARRIOR, TANK = 0, 1, 2, 3

# Our unit at (40,10). Enemy submarine at ENEMY_X/ENEMY_Y (visible, at war), an enemy warrior at (41,10)
# we cannot see, a peaceful tank at (39,10) and an enemy city at (43,10).
WORLD = r"""
Game = {GetLocalPlayer = function() return 0 end}
GameInfo = {Units = {
    [0] = {UnitType = "UNIT_BUILDER", Combat = 0, RangedCombat = 0, Domain = "DOMAIN_LAND", FormationClass = "FORMATION_CLASS_CIVILIAN"},
    [1] = {UnitType = "UNIT_SUBMARINE", Combat = 65, RangedCombat = 0, Domain = "DOMAIN_SEA", FormationClass = "FORMATION_CLASS_NAVAL"},
    [2] = {UnitType = "UNIT_WARRIOR", Combat = 20, RangedCombat = 0, Domain = "DOMAIN_LAND", FormationClass = "FORMATION_CLASS_LAND_COMBAT"},
    [3] = {UnitType = "UNIT_TANK", Combat = 85, RangedCombat = 0, Domain = "DOMAIN_LAND", FormationClass = "FORMATION_CLASS_LAND_COMBAT"},
}}
UnitOperationTypes = {PARAM_X = "x", PARAM_Y = "y", PARAM_MODIFIERS = "m", MOVE_TO = "mv"}
UnitOperationMoveModifiers = {ATTACK = 1}
Locale = {Lookup = function(s) return s end}
PlayerConfigurations = {}

local function mkUnit(owner, t, x, y, moves)
    return {
        GetOwner = function() return owner end,
        GetType = function() return t end,
        GetX = function() return x end, GetY = function() return y end,
        GetMovesRemaining = function() return moves end,
        GetMaxDamage = function() return 100 end, GetDamage = function() return 0 end,
        GetComponentID = function() return 1 end,
        GetReligionType = function() return -1 end,
    }
end
local function listOf(items)
    return {Members = function()
        local i = 0
        return function()
            i = i + 1
            if items[i] then return i, items[i] end
            return nil
        end
    end}
end
local ME = mkUnit(0, BUILDER_TYPE, 40, 10, MY_MOVES)
local PLAYER_UNITS = {
    [0] = {ME},
    [2] = {mkUnit(2, SUBMARINE, ENEMY_X, ENEMY_Y, 2), mkUnit(2, WARRIOR, 41, 10, 2)},
    [3] = {mkUnit(3, TANK, 39, 10, 2)},
}
local CITIES = {[2] = {{GetX = function() return 43 end, GetY = function() return 10 end, GetName = function() return "Vasteras" end}}}
Players = {}
for pid = 0, 63 do
    Players[pid] = {
        IsAlive = function() return PLAYER_UNITS[pid] ~= nil or CITIES[pid] ~= nil end,
        GetUnits = function() return listOf(PLAYER_UNITS[pid] or {}) end,
        GetCities = function() return listOf(CITIES[pid] or {}) end,
        GetDiplomacy = function()
            return {IsAtWarWith = function(_, owner) return owner == 2 or owner == 63 end}
        end,
    }
end
UnitManager = {
    GetUnit = function() return ME end,
    CanStartOperation = function() return true end,
    GetMoveToPath = function(_, idx) return {} end,
    RequestOperation = function() end,
}
PlayersVisibility = {[0] = {IsVisible = function(_, x, y) return not (x == 41 and y == 10) end}}
local function hexDist(x1, y1, x2, y2)
    local dx, dy = x2 - x1, y2 - y1
    return math.max(math.abs(dx), math.abs(dy), math.abs(dx + dy))
end
Map = {
    GetPlotDistance = hexDist,
    GetUnitsAt = function() return nil end,
    GetPlot = function(x, y)
        return {GetX = function() return x end, GetY = function() return y end,
                GetIndex = function() return y * 100 + x end, IsWater = function() return false end,
                GetOwner = function() return -1 end, GetDistrictType = function() return -1 end}
    end,
    GetPlotByIndex = function(i) return {GetX = function() return i % 100 end, GetY = function() return math.floor(i / 100) end} end,
}
"""


def _exposure_lines(
    *,
    unit_type: int = BUILDER,
    moves: int = 2,
    enemy_xy: tuple[int, int] = (42, 10),
) -> list[str]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    g.BUILDER_TYPE = unit_type
    g.MY_MOVES = moves
    g.ENEMY_X, g.ENEMY_Y = enemy_xy
    g.SUBMARINE = SUBMARINE
    g.WARRIOR = WARRIOR
    g.TANK = TANK
    lua.execute(WORLD)
    lua.execute(lq.build_move_exposure_query(7))
    return lines


def test_builder_with_a_visible_enemy_submarine_two_tiles_away_is_warned() -> None:
    lines = _exposure_lines(unit_type=BUILDER, moves=0)
    # The hidden warrior at (41,10) is one tile away but must not be the one reported
    assert lines[0] == "EXPOSURE|0|0|UNIT_SUBMARINE|42|10|2|Vasteras|3"
    assert lq.parse_move_exposure(lines) == (
        "EXPOSED: nearest enemy UNIT_SUBMARINE at (42,10), 2 tiles; enemy city Vasteras at 3 tiles"
    )


def test_only_hidden_enemies_and_peace_units_nearby_give_no_warning() -> None:
    # Submarine moved to 3 tiles: the hidden warrior (41,10) and the peaceful tank (39,10) are ignored
    lines = _exposure_lines(unit_type=BUILDER, moves=2, enemy_xy=(43, 10))
    assert lines[0] == "EXPOSURE|0|2|-|0|0|99|Vasteras|3"
    assert lq.parse_move_exposure(lines) is None


def test_military_unit_with_moves_left_next_to_an_enemy_is_not_warned() -> None:
    lines = _exposure_lines(unit_type=TANK, moves=3)
    assert lq.parse_move_exposure(lines) is None


def test_military_unit_with_no_moves_left_next_to_an_enemy_is_warned() -> None:
    lines = _exposure_lines(unit_type=TANK, moves=0)
    assert lq.parse_move_exposure(lines) == (
        "EXPOSED: nearest enemy UNIT_SUBMARINE at (42,10), 2 tiles; enemy city Vasteras at 3 tiles"
    )


@pytest.mark.parametrize(
    "line, expected",
    [
        (
            "EXPOSURE|0|0|UNIT_SUBMARINE|42|10|2|Vasteras|3",
            "EXPOSED: nearest enemy UNIT_SUBMARINE at (42,10), 2 tiles; enemy city Vasteras at 3 tiles",
        ),
        (
            "EXPOSURE|0|1|UNIT_WARRIOR|41|10|1|-|99",
            "EXPOSED: nearest enemy UNIT_WARRIOR at (41,10), 1 tile",
        ),
        (
            "EXPOSURE|0|1|UNIT_WARRIOR|41|10|2|Rome|4",
            "EXPOSED: nearest enemy UNIT_WARRIOR at (41,10), 2 tiles",
        ),
        (
            "EXPOSURE|1|0|UNIT_TANK|41|10|2|-|99",
            "EXPOSED: nearest enemy UNIT_TANK at (41,10), 2 tiles",
        ),
        ("EXPOSURE|1|2|UNIT_TANK|41|10|2|-|99", None),
        ("EXPOSURE|0|0|-|0|0|99|-|99", None),
        ("ERR:UNIT_NOT_FOUND", None),
    ],
)
def test_warning_text_and_threshold(line: str, expected: str | None) -> None:
    assert lq.parse_move_exposure([line]) == expected


class _ExposureConn:
    def __init__(
        self, exposure: list[str], move_result: str = "OK:MOVING_TO|41,10|from:40,10"
    ) -> None:
        self.exposure = exposure
        self.move_result = move_result
        self.writes: list[str] = []

    async def execute_write(self, lua: str, timeout: float = 5.0):
        self.writes.append(lua)
        if "MOVE_TO" in lua:
            return [self.move_result]
        if '"EXPOSURE|"' in lua:
            return self.exposure
        return []

    async def execute_read(self, lua: str, timeout: float = 5.0):
        return ["POS|41|10"]


def test_move_that_ends_near_an_enemy_appends_the_warning_and_still_moves() -> None:
    conn = _ExposureConn(["EXPOSURE|0|0|UNIT_SUBMARINE|42|10|2|Vasteras|3"])
    result = asyncio.run(GameState(conn).move_unit(7, 41, 10))  # type: ignore[arg-type]
    assert result.startswith("MOVING_TO|41,10|from:40,10|now_at:41,10")
    assert result.endswith(
        "\nEXPOSED: nearest enemy UNIT_SUBMARINE at (42,10), 2 tiles; enemy city Vasteras at 3 tiles"
    )
    assert any("MOVE_TO" in w for w in conn.writes)


def test_move_with_no_enemy_nearby_has_no_warning_line() -> None:
    conn = _ExposureConn([])
    result = asyncio.run(GameState(conn).move_unit(7, 41, 10))  # type: ignore[arg-type]
    assert "EXPOSED" not in result


def test_blocked_move_skips_the_exposure_check() -> None:
    conn = _ExposureConn(
        ["EXPOSURE|0|0|UNIT_SUBMARINE|42|10|2|-|99"],
        move_result="ERR:BLOCKED|No path to (41,10) this turn. No order was given.",
    )
    result = asyncio.run(GameState(conn).move_unit(7, 41, 10))  # type: ignore[arg-type]
    assert "EXPOSED" not in result
    assert not any('"EXPOSURE|"' in w for w in conn.writes)
