"""A builder refuses to improve a tile we do not own, naming the owner, before any order is sent."""

from __future__ import annotations

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402

FAKE = r"""
Game = {GetLocalPlayer = function() return 0 end}
GameInfo = {Units = {}, Features = {}, UnitOperations = {}}
local imps = {
    IMPROVEMENT_FARM = {Hash = 1, ImprovementType = "IMPROVEMENT_FARM", Buildable = true},
    IMPROVEMENT_FORT = {Hash = 2, ImprovementType = "IMPROVEMENT_FORT", Buildable = true, CanBuildOutsideTerritory = true},
}
GameInfo.Improvements = setmetatable(imps, {__call = function() return function() return nil end end})
UnitOperationTypes = {PARAM_X = "x", PARAM_Y = "y", PARAM_IMPROVEMENT_TYPE = "i", BUILD_IMPROVEMENT = "b", REPAIR = "r"}
Locale = {Lookup = function(s) return s end}
PlayerConfigurations = {[2] = {GetCivilizationDescription = function() return "LOC_CIV_ROME_NAME" end}}
Players = {}
local city = {GetName = function() return "Roma" end}
Cities = {GetPlotPurchaseCity = function() return TILE_CITY end}
local unit = {
    GetX = function() return 5 end, GetY = function() return 4 end,
    GetType = function() return 0 end,
    GetMovesRemaining = function() return 2 end,
    GetBuildCharges = function() return 3 end,
}
UnitManager = {
    GetUnit = function() return unit end,
    CanStartOperation = function(_, op)
        if op == UnitOperationTypes.BUILD_IMPROVEMENT then return ENGINE_BUILD_OK end
        return true
    end,
    RequestOperation = function(_, op) REQ[#REQ + 1] = op end,
}
Map = {
    GetPlot = function(x, y)
        return {
            GetX = function() return x end, GetY = function() return y end,
            GetOwner = function() return TILE_OWNER end,
            IsImprovementPillaged = function() return false end,
            GetImprovementType = function() return -1 end,
            GetFeatureType = function() return -1 end,
        }
    end,
}
"""


def _run(
    owner: int,
    city: bool,
    improvement: str = "IMPROVEMENT_FARM",
    engine_ok: bool = True,
) -> tuple[list[str], list[str]]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    g.TILE_OWNER = owner
    g.TILE_CITY = {"GetName": lambda _self=None: "Roma"} if city else None
    g.ENGINE_BUILD_OK = engine_ok
    lua.execute("REQ = {}")
    lua.execute(FAKE)
    lua.execute(lq.build_improve_tile(1, improvement))
    req = lua.globals().REQ
    return lines, [req[i] for i in range(1, len(req) + 1)]


def test_foreign_owned_tile_is_refused_and_names_the_civ_and_city() -> None:
    lines, requests = _run(owner=2, city=True)
    assert requests == []
    assert (
        "ERR:NOT_OWNED|Tile at 5,4 is owned by LOC_CIV_ROME_NAME, city Roma, not by us. "
        "A builder improves only tiles inside our borders."
    ) in lines


def test_foreign_owned_tile_without_a_city_names_only_the_civ() -> None:
    lines, requests = _run(owner=2, city=False)
    assert requests == []
    assert any(
        l.startswith(
            "ERR:NOT_OWNED|Tile at 5,4 is owned by LOC_CIV_ROME_NAME, not by us."
        )
        for l in lines
    )


def test_unclaimed_tile_is_refused_as_nobody() -> None:
    lines, requests = _run(owner=-1, city=False)
    assert requests == []
    assert any(
        l.startswith("ERR:NOT_OWNED|Tile at 5,4 is owned by nobody (unclaimed)")
        for l in lines
    )


def test_our_own_tile_passes_the_ownership_check() -> None:
    lines, _ = _run(owner=0, city=False)
    assert not any(l.startswith("ERR:NOT_OWNED") for l in lines)


def test_outside_territory_improvement_is_left_to_the_engine_when_it_allows_it() -> (
    None
):
    # A Fort on unclaimed land: the data allows it, so the engine's check decides and the order goes out
    lines, requests = _run(owner=-1, city=False, improvement="IMPROVEMENT_FORT")
    assert not any(l.startswith("ERR:NOT_OWNED") for l in lines)
    assert requests == ["b"]
    assert "OK:IMPROVING|IMPROVEMENT_FORT|5,4" in lines


def test_outside_territory_improvement_the_engine_refuses_is_reported_as_cannot_improve() -> (
    None
):
    lines, requests = _run(
        owner=-1, city=False, improvement="IMPROVEMENT_FORT", engine_ok=False
    )
    assert requests == []
    assert not any(l.startswith("ERR:NOT_OWNED") for l in lines)
    assert any(l.startswith("ERR:CANNOT_IMPROVE|") for l in lines)


def test_foreign_tile_still_refused_for_an_improvement_without_the_flag() -> None:
    lines, requests = _run(
        owner=2, city=True, improvement="IMPROVEMENT_FARM", engine_ok=True
    )
    assert requests == []
    assert any(
        l.startswith("ERR:NOT_OWNED|Tile at 5,4 is owned by LOC_CIV_ROME_NAME")
        for l in lines
    )
