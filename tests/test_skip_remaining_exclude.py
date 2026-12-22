"""skip_remaining_units leaves excluded unit ids alone."""

from __future__ import annotations

import asyncio

import pytest

import civ_mcp.lua as lq
from civ_mcp.game_state import GameState

lupa = pytest.importorskip("lupa.lua51")

FAKE = r"""
FINISHED = {}
FORTIFIED = {}
UnitOperationTypes = {FORTIFY = "FORTIFY"}
GameInfo = {Units = {[1] = {Combat = 20}, [2] = {Combat = 0}}, UnitOperations = {}}
UnitManager = {
    FinishMoves = function(u) FINISHED[#FINISHED + 1] = u:GetID() end,
    CanStartOperation = function() return true end,
    RequestOperation = function(u) FORTIFIED[#FORTIFIED + 1] = u:GetID() end,
}
local function unit(id, utype)
    return {
        GetX = function() return 5 end, GetID = function() return id end,
        GetMovesRemaining = function() return 2 end, GetType = function() return utype end,
        GetDamage = function() return 0 end,
    }
end
local units = {unit(10, 1), unit(11, 1), unit(12, 2), unit(13, 2)}
Game = {GetLocalPlayer = function() return 0 end}
Players = {[0] = {GetUnits = function() return {Members = function()
    local i = 0
    return function() i = i + 1 if units[i] then return i, units[i] end end
end} end}}
"""


def _run(builder, exclude):
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    lua.globals().print = lambda *v: lines.append("\t".join(str(x) for x in v))
    lua.execute(FAKE)
    lua.execute(builder(exclude))
    done = lua.eval("FINISHED")
    fort = lua.eval("FORTIFIED")
    return (
        lines,
        sorted(done[i] for i in range(1, len(done) + 1)),
        sorted(fort[i] for i in range(1, len(fort) + 1)),
    )


def test_skip_without_exclusions_finishes_everything() -> None:
    lines, done, _ = _run(lq.build_skip_remaining_units, [])
    assert done == [10, 11, 12, 13]
    assert lines[0] == "OK:SKIPPED|4 units"


def test_skip_leaves_excluded_units_alone() -> None:
    lines, done, _ = _run(lq.build_skip_remaining_units, [11, 13])
    assert done == [10, 12]
    assert lines[0] == "OK:SKIPPED|2 units, 2 left alone (excluded)"


def test_fortify_leaves_excluded_units_alone() -> None:
    _, _, fort = _run(lq.build_fortify_remaining_units, [10])
    assert fort == [11]


class FakeConn:
    def __init__(self):
        self.luas: list[str] = []

    async def execute_write(self, lua, timeout=5.0):
        self.luas.append(lua)
        return ["OK:FORTIFIED|0 fortified, 0 healing"]

    async def execute_read(self, lua, timeout=5.0):
        self.luas.append(lua)
        return ["OK:SKIPPED|0 units"]


def test_game_state_parses_exclude_ids() -> None:
    conn = FakeConn()
    asyncio.run(GameState(conn).skip_remaining_units("12, 40,12"))  # type: ignore[arg-type]
    # The route read changes nothing, so it takes no exclusions.
    acting = [lua for lua in conn.luas if lua != lq.build_route_trader_ids()]
    assert len(acting) == 2
    assert all("[12]=true,[40]=true" in lua for lua in acting)


def test_game_state_rejects_bad_exclude_ids() -> None:
    with pytest.raises(ValueError):
        asyncio.run(GameState(FakeConn()).skip_remaining_units("12,abc"))  # type: ignore[arg-type]


TRADER_FAKE = r"""
FINISHED = {}
UnitManager = {FinishMoves = function(u) FINISHED[#FINISHED + 1] = u:GetID() end}
GameInfo = {
    Units = {[1] = {Combat = 20}, [2] = {Combat = 0, MakeTradeRoute = true}},
    UnitOperations = {},
}
local function unit(id, utype, moves)
    return {
        GetX = function() return 5 end, GetID = function() return id end,
        GetMovesRemaining = function() return moves end, GetType = function() return utype end,
    }
end
local units = __UNITS__
Game = {GetLocalPlayer = function() return 0 end}
Players = {[0] = {GetUnits = function() return {Members = function()
    local i = 0
    return function() i = i + 1 if units[i] then return i, units[i] end end
end} end}}
"""

# 10 warrior, 11 and 12 traders, 13 trader with no moves, 14 warrior
SKIP_UNITS = (
    "{unit(10, 1, 2), unit(11, 2, 2), unit(12, 2, 2), unit(13, 2, 0), unit(14, 1, 2)}"
)
# 10 warrior and 12 trader without moves; 11 trader still has moves
AUTO_UNITS = "{unit(10, 1, 0), unit(11, 2, 2), unit(12, 2, 0)}"


def _run_traders(source: str, units: str = SKIP_UNITS) -> tuple[list[str], list[int]]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    lua.globals().print = lambda *v: lines.append("\t".join(str(x) for x in v))
    lua.execute(TRADER_FAKE.replace("__UNITS__", units))
    lua.execute(source)
    done = lua.eval("FINISHED")
    return lines, sorted(done[i] for i in range(1, len(done) + 1))


def test_skip_keeps_route_traders_moving_and_still_skips_idle_ones() -> None:
    lines, done = _run_traders(lq.build_skip_remaining_units([], [11, 13], False))
    assert done == [10, 12, 14]
    assert lines[0] == "OK:SKIPPED|3 units, 1 on trade routes (not skipped)"


def test_protected_route_traders_are_not_reported_as_excluded() -> None:
    lines, done = _run_traders(lq.build_skip_remaining_units([10], [11], False))
    assert done == [12, 14]
    assert (
        lines[0]
        == "OK:SKIPPED|2 units, 1 left alone (excluded), 1 on trade routes (not skipped)"
    )


def test_failed_route_read_protects_every_trader() -> None:
    lines, done = _run_traders(lq.build_skip_remaining_units([], [], True))
    assert done == [10, 14]
    assert lines[0] == "OK:SKIPPED|2 units, 2 traders left alone (route check failed)"


def test_auto_skip_ignores_route_traders_that_still_have_moves() -> None:
    lines, done = _run_traders(lq.build_auto_skip_units([11], False), AUTO_UNITS)
    assert "AUTO_SKIPPED" in lines
    assert done == [10, 12]


def test_auto_skip_still_waits_for_idle_traders_with_moves() -> None:
    lines, done = _run_traders(
        lq.build_auto_skip_units([11], False), "{unit(11, 2, 2), unit(12, 2, 2)}"
    )
    assert "UNITS_NEED_ORDERS" in lines
    assert done == []


def test_auto_skip_protects_every_trader_when_the_route_read_fails() -> None:
    lines, done = _run_traders(lq.build_auto_skip_units([], True), AUTO_UNITS)
    assert "AUTO_SKIPPED" in lines
    assert done == [10]


ROUTE_FAKE = r"""
Game = {GetLocalPlayer = function() return 0 end}
local function members(list)
    return {Members = function()
        local i = 0
        return function() i = i + 1 if list[i] then return i, list[i] end end
    end}
end
local cities = __CITIES__
Players = {[0] = {GetCities = function() return members(cities) end}}
"""

OK_CITIES = (
    "{{GetTrade = function() return {GetOutgoingRoutes = function() "
    "return {{TraderUnitID = 11}, {TraderUnitID = 13}} end} end}, "
    "{GetTrade = function() return {GetOutgoingRoutes = function() return nil end} end}}"
)
ERROR_CITIES = (
    "{{GetTrade = function() return {GetOutgoingRoutes = function() "
    "return {{TraderUnitID = 11}} end} end}, "
    "{GetTrade = function() error('no routes api') end}}"
)
NO_ID_CITIES = (
    "{{GetTrade = function() return {GetOutgoingRoutes = function() "
    "return {{}} end} end}}"
)


def _run_route_read(cities: str) -> list[str]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    lua.globals().print = lambda *v: lines.append("\t".join(str(x) for x in v))
    lua.execute(ROUTE_FAKE.replace("__CITIES__", cities))
    lua.execute(lq.build_route_trader_ids())
    return lines


def test_route_trader_read_collects_ids_from_every_city() -> None:
    assert lq.parse_route_trader_ids(_run_route_read(OK_CITIES)) == {11, 13}


def test_route_trader_read_fails_when_one_city_cannot_be_read() -> None:
    with pytest.raises(ValueError):
        lq.parse_route_trader_ids(_run_route_read(ERROR_CITIES))


def test_route_trader_read_fails_on_a_route_without_a_trader_id() -> None:
    with pytest.raises(ValueError):
        lq.parse_route_trader_ids(_run_route_read(NO_ID_CITIES))


def test_route_trader_read_without_its_end_marker_is_rejected() -> None:
    with pytest.raises(ValueError):
        lq.parse_route_trader_ids(["ROUTER|11"])


class RouteConn(FakeConn):
    """FakeConn that also answers the InGame route read."""

    def __init__(self, route_lines):
        super().__init__()
        self.route_lines = route_lines

    async def execute_write(self, lua, timeout=5.0):
        if lua == lq.build_route_trader_ids():
            self.luas.append(lua)
            if self.route_lines is None:
                raise RuntimeError("route read failed")
            return self.route_lines
        return await super().execute_write(lua, timeout)


def test_skip_remaining_passes_route_traders_to_the_skip_lua() -> None:
    conn = RouteConn(["ROUTER|11", "ROUTEEND|1"])
    asyncio.run(GameState(conn).skip_remaining_units())  # type: ignore[arg-type]
    assert lq.build_skip_remaining_units([], [11], False) in conn.luas


def test_skip_remaining_protects_every_trader_when_the_route_read_fails() -> None:
    conn = RouteConn(None)
    asyncio.run(GameState(conn).skip_remaining_units())  # type: ignore[arg-type]
    assert lq.build_skip_remaining_units([], [], True) in conn.luas


def test_partial_route_read_counts_as_failed() -> None:
    conn = RouteConn(["ROUTER|11"])
    protection = asyncio.run(GameState(conn).route_trader_protection())  # type: ignore[arg-type]
    assert protection == (set(), True)
