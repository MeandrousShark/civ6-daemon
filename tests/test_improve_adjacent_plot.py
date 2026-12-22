"""Improvements with BuildOnAdjacentPlot (ski resort, mountain road and tunnel) go on a tile next to the builder.

The builder may build on any adjacent tile the engine accepts; the tile is named by
target_x/target_y and the builder need not stand on it. Missing or non-adjacent targets are
refused with the valid adjacent tiles. Other improvements keep the NOT_AT_TARGET rule.
"""

from __future__ import annotations

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402

FAKE = r"""
Game = {GetLocalPlayer = function() return 0 end}
GameInfo = {
    Improvements = {
        IMPROVEMENT_SKI_RESORT = {Hash = 11, ImprovementType = "IMPROVEMENT_SKI_RESORT", Buildable = true},
        IMPROVEMENT_MOUNTAIN_TUNNEL = {Hash = 12, ImprovementType = "IMPROVEMENT_MOUNTAIN_TUNNEL", Buildable = true},
        IMPROVEMENT_MINE = {Hash = 7, ImprovementType = "IMPROVEMENT_MINE", Buildable = true},
    },
    Features = {},
    UnitOperations = {},
}
if XP2 then
    GameInfo.Improvements_XP2 = setmetatable({}, {__call = function()
        local rows = {
            {ImprovementType = "IMPROVEMENT_SKI_RESORT", BuildOnAdjacentPlot = true},
            {ImprovementType = "IMPROVEMENT_MOUNTAIN_TUNNEL", BuildOnAdjacentPlot = true},
        }
        local i = 0
        return function() i = i + 1; return rows[i] end
    end})
end
UnitOperationTypes = {PARAM_X = "x", PARAM_Y = "y", PARAM_IMPROVEMENT_TYPE = "imp",
                      BUILD_IMPROVEMENT = "build", BUILD_IMPROVEMENT_ADJACENT = "adj", REPAIR = "rep"}
DirectionTypes = {NUM_DIRECTION_TYPES = 6}
Locale = {Lookup = function(s) return s end}
PlayerConfigurations = {}
local unit = {
    GetX = function() return UX end, GetY = function() return UY end,
    GetType = function() return 0 end,
    GetMovesRemaining = function() return MOVES end,
    GetBuildCharges = function() return 3 end,
}
UnitManager = {
    GetUnit = function() return unit end,
    CanStartOperation = function(_, op, _unused, params)
        if op == "adj" then
            if VALID[params.x .. "," .. params.y] then return true end
            return false, {FailureReasons = {"LOC_NOT_VALID"}}
        end
        return true
    end,
    RequestOperation = function(_, op, params)
        REQ[#REQ + 1] = op .. "@" .. tostring(params.x) .. "," .. tostring(params.y)
    end,
}
local function plotAt(x, y)
    return {
        GetX = function() return x end, GetY = function() return y end,
        GetOwner = function() return OWNERS[x .. "," .. y] or 0 end,
        IsImprovementPillaged = function() return false end,
        GetImprovementType = function() return -1 end,
        GetFeatureType = function() return -1 end,
    }
end
Map = {
    GetPlot = plotAt,
    GetAdjacentPlot = function(x, y, d)
        local dx = {1, 0, -1, -1, 0, 1}
        local dy = {0, 1, 1, 0, -1, -1}
        return plotAt(x + dx[d + 1], y + dy[d + 1])
    end,
}
"""


def _run(
    improvement: str = "IMPROVEMENT_SKI_RESORT",
    target: tuple[int, int] | None = (6, 4),
    *,
    xp2: bool = True,
    valid: tuple[tuple[int, int], ...] = ((6, 4), (5, 5)),
    moves: int = 2,
    owners: dict[str, int] | None = None,
    builder: tuple[int, int] = (5, 4),
) -> tuple[list[str], list[str]]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    g.XP2 = xp2
    g.MOVES = moves
    g.UX, g.UY = builder
    g.VALID = lua.table_from({f"{x},{y}": True for x, y in valid})
    g.OWNERS = lua.table_from(owners or {})
    lua.execute("REQ = {}")
    lua.execute(FAKE)
    lua.execute(lq.build_improve_tile(1, improvement, *(target or (None, None))))
    req = lua.globals().REQ
    return lines, [req[i] for i in range(1, len(req) + 1)]


def _has(lines: list[str], prefix: str) -> bool:
    return any(line.startswith(prefix) for line in lines)


# --- target is required --------------------------------------------------------------


def test_missing_target_is_refused_and_lists_the_valid_adjacent_tiles() -> None:
    lines, requests = _run(target=None)
    assert requests == []
    assert _has(
        lines,
        "ERR:TARGET_REQUIRED|IMPROVEMENT_SKI_RESORT is built on a tile next to the builder at (5,4). "
        f"Pass target_x/target_y. Valid adjacent tiles: (6,4), (5,5)",
    )


def test_missing_target_with_no_valid_tile_says_so() -> None:
    lines, requests = _run(target=None, valid=())
    assert requests == []
    assert lines[0].startswith("ERR:TARGET_REQUIRED|")
    assert "No adjacent tile can take it from here" in lines[0]


# --- valid adjacent target ---------------------------------------------------------------


def test_adjacent_target_builds_on_that_tile_from_next_door() -> None:
    lines, requests = _run(target=(6, 4))
    assert requests == ["adj@6,4"]
    assert "OK:IMPROVING|IMPROVEMENT_SKI_RESORT|6,4" in lines


def test_the_builder_does_not_have_to_stand_on_the_target() -> None:
    lines, requests = _run(target=(5, 5), builder=(5, 4))
    assert requests == ["adj@5,5"]
    assert "OK:IMPROVING|IMPROVEMENT_SKI_RESORT|5,5" in lines


def test_mountain_tunnel_takes_the_same_path() -> None:
    lines, requests = _run("IMPROVEMENT_MOUNTAIN_TUNNEL", target=(6, 4))
    assert requests == ["adj@6,4"]


# --- invalid targets ----------------------------------------------------------------------


def test_a_target_that_is_not_adjacent_is_refused_with_the_list() -> None:
    lines, requests = _run(target=(9, 4))
    assert requests == []
    assert _has(
        lines,
        "ERR:NOT_ADJACENT|(9,4) is not next to the builder at (5,4). "
        f"Valid adjacent tiles: (6,4), (5,5)",
    )


def test_an_engine_refusal_names_the_reasons_and_the_valid_tiles() -> None:
    lines, requests = _run(target=(5, 5), valid=((6, 4),))
    assert requests == []
    assert (
        "ERR:CANNOT_IMPROVE|IMPROVEMENT_SKI_RESORT cannot go on (5,5) from (5,4): LOC_NOT_VALID. Valid adjacent tiles: (6,4)"
        in lines
    )


def test_the_game_decides_about_a_target_in_foreign_land() -> None:
    lines, requests = _run(target=(6, 4), owners={"6,4": 17})
    assert requests == ["adj@6,4"]
    lines, requests = _run(target=(6, 4), owners={"6,4": 2}, valid=((5, 5),))
    assert requests == []
    assert _has(lines, "ERR:CANNOT_IMPROVE|IMPROVEMENT_SKI_RESORT cannot go on (6,4)")


def test_no_moves_left_is_refused_before_the_order() -> None:
    lines, requests = _run(target=(6, 4), moves=0)
    assert requests == []
    assert "ERR:CANNOT_IMPROVE|Builder has no moves remaining this turn" in lines


# --- other improvements are unchanged ------------------------------------------------------


def test_a_mine_away_from_the_builder_still_refuses_not_at_target() -> None:
    lines, requests = _run("IMPROVEMENT_MINE", target=(6, 4))
    assert requests == []
    assert "ERR:NOT_AT_TARGET|Builder is at (5,4), not (6,4); improve skipped" in lines


def test_a_mine_on_the_builder_tile_still_builds_there() -> None:
    lines, requests = _run("IMPROVEMENT_MINE", target=(5, 4))
    assert requests == ["build@5,4"]
    assert "OK:IMPROVING|IMPROVEMENT_MINE|5,4" in lines


def test_without_the_expansion_table_the_ski_resort_is_an_ordinary_improvement() -> (
    None
):
    # Base game has no Improvements_XP2 rows: the NOT_AT_TARGET rule applies as before
    lines, requests = _run(target=(6, 4), xp2=False)
    assert requests == []
    assert "ERR:NOT_AT_TARGET|Builder is at (5,4), not (6,4); improve skipped" in lines


def test_reasons_come_from_the_results_key_first_and_are_translated() -> None:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    g.XP2, g.MOVES, g.UX, g.UY = True, 2, 5, 4
    g.VALID = lua.table_from({})
    g.OWNERS = lua.table_from({})
    lua.execute("REQ = {}")
    lua.execute(FAKE)
    lua.execute(
        """
UnitOperationResults = {FAILURE_REASONS = "FR_KEY"}
Locale.Lookup = function(s) return "T:" .. s end
local base = UnitManager.CanStartOperation
UnitManager.CanStartOperation = function(u, op, plot, params)
    if op == "adj" then return false, {FR_KEY = {"LOC_NOT_VALID"}, FailureReasons = {"WRONG"}} end
    return base(u, op, plot, params)
end
"""
    )
    lua.execute(lq.build_improve_tile(1, "IMPROVEMENT_SKI_RESORT", 5, 5))
    assert (
        "ERR:CANNOT_IMPROVE|IMPROVEMENT_SKI_RESORT cannot go on (5,5) from (5,4): T:LOC_NOT_VALID. "
        "No adjacent tile can take it from here"
    ) in lines
