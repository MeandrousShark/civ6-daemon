"""A repair is requested only when the engine's CanStartOperation(REPAIR) allows it.

Only the improvement already on a pillaged tile is repaired. A different requested
improvement goes through the normal build path.
"""

from __future__ import annotations

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402

FAKE = r"""
Game = {GetLocalPlayer = function() return 0 end}
GameInfo = {Units = {}, Features = {}, UnitOperations = {UNITOPERATION_REPAIR = {Hash = "r"}}}
local imps = {
    IMPROVEMENT_FARM = {Hash = 1, ImprovementType = "IMPROVEMENT_FARM", Buildable = true},
    IMPROVEMENT_FORT = {Hash = 2, ImprovementType = "IMPROVEMENT_FORT", Buildable = true, CanBuildOutsideTerritory = true},
}
imps[1] = imps.IMPROVEMENT_FARM
imps[2] = imps.IMPROVEMENT_FORT
GameInfo.Improvements = setmetatable(imps, {__call = function() return function() return nil end end})
UnitOperationTypes = {PARAM_X = "x", PARAM_Y = "y", PARAM_IMPROVEMENT_TYPE = "i", BUILD_IMPROVEMENT = "b", REPAIR = "r"}
Locale = {Lookup = function(s) return s end}
PlayerConfigurations = {}
Players = {}
Cities = {GetPlotPurchaseCity = function() return nil end}
local unit = {
    GetX = function() return 5 end, GetY = function() return 4 end,
    GetType = function() return 0 end,
    GetMovesRemaining = function() return 2 end,
    GetBuildCharges = function() return 3 end,
}
UnitManager = {
    GetUnit = function() return unit end,
    CanStartOperation = function(_, op, _, _, wantResult)
        local ok = BUILD_OK
        if op == "r" then ok = REPAIR_OK end
        if wantResult then return ok, {FailureReasons = REPAIR_REASONS} end
        return ok
    end,
    RequestOperation = function(_, op) REQ[#REQ + 1] = op end,
}
Map = {
    GetPlot = function(x, y)
        return {
            GetX = function() return x end, GetY = function() return y end,
            GetOwner = function() return TILE_OWNER end,
            IsImprovementPillaged = function() return PILLAGED end,
            GetImprovementType = function() return TILE_IMP end,
            GetFeatureType = function() return -1 end,
        }
    end,
}
"""


def _run(
    build,
    *,
    owner: int = 0,
    pillaged: bool = True,
    tile_imp: int = 1,
    repair_ok: bool = False,
    build_ok: bool = True,
    reasons: tuple[str, ...] | None = None,
) -> tuple[list[str], list[str]]:
    """tile_imp is the tile's improvement index: 1 = Farm, 2 = Fort."""
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    g.TILE_OWNER = owner
    g.PILLAGED = pillaged
    g.TILE_IMP = tile_imp
    g.REPAIR_OK = repair_ok
    g.BUILD_OK = build_ok
    g.REPAIR_REASONS = lua.table(*reasons) if reasons is not None else None
    lua.execute("REQ = {}")
    lua.execute(FAKE)
    lua.execute(build)
    req = lua.globals().REQ
    return lines, [req[i] for i in range(1, len(req) + 1)]


def _improve(improvement: str = "IMPROVEMENT_FARM") -> str:
    return lq.build_improve_tile(1, improvement)


def test_improve_refuses_a_repair_the_engine_refuses_on_a_foreign_pillaged_tile() -> (
    None
):
    lines, requests = _run(
        _improve("IMPROVEMENT_FORT"), owner=2, tile_imp=2, repair_ok=False
    )
    assert requests == []
    assert any(
        l.startswith(
            "ERR:CANNOT_REPAIR|The engine refuses to repair the pillaged improvement at 5,4."
            " IMPROVEMENT_FORT was not built."
        )
        for l in lines
    )
    assert not any(l.startswith(("WARN:", "OK:")) for l in lines)


def test_improve_refusal_carries_the_engine_reasons() -> None:
    lines, requests = _run(
        _improve("IMPROVEMENT_FORT"),
        owner=2,
        tile_imp=2,
        repair_ok=False,
        reasons=("Not inside our borders",),
    )
    assert requests == []
    assert any(
        l.startswith("ERR:CANNOT_REPAIR|") and "(Not inside our borders)." in l
        for l in lines
    )


def test_improve_sends_the_repair_when_the_engine_allows_it() -> None:
    lines, requests = _run(_improve(), owner=0, repair_ok=True)
    assert requests == ["r"]
    assert "OK:REPAIRING|IMPROVEMENT_FARM|5,4" in lines


def test_fort_over_a_pillaged_farm_skips_the_repair_and_goes_to_the_build_path() -> (
    None
):
    lines, requests = _run(
        _improve("IMPROVEMENT_FORT"), owner=2, tile_imp=1, build_ok=True
    )
    assert requests == ["b"]
    assert "OK:IMPROVING|IMPROVEMENT_FORT|5,4" in lines
    assert not any(l.startswith(("ERR:CANNOT_REPAIR", "OK:REPAIRING")) for l in lines)


def test_fort_over_a_pillaged_farm_is_still_refused_when_the_engine_refuses_the_build() -> (
    None
):
    lines, requests = _run(
        _improve("IMPROVEMENT_FORT"), owner=2, tile_imp=1, build_ok=False
    )
    assert requests == []
    assert any(l.startswith("ERR:CANNOT_IMPROVE|") for l in lines)
    assert not any(l.startswith("ERR:CANNOT_REPAIR") for l in lines)


def test_unclaimed_fort_on_an_unpillaged_tile_still_reaches_the_engine_build() -> None:
    lines, requests = _run(
        _improve("IMPROVEMENT_FORT"),
        owner=-1,
        pillaged=False,
        tile_imp=-1,
        build_ok=True,
    )
    assert requests == ["b"]
    assert "OK:IMPROVING|IMPROVEMENT_FORT|5,4" in lines


def test_repair_action_refuses_when_the_engine_refuses() -> None:
    lines, requests = _run(lq.build_repair_improvement(1), repair_ok=False)
    assert requests == []
    assert (
        "ERR:CANNOT_REPAIR|The engine refuses to repair IMPROVEMENT_FARM at (5,4)"
        in lines
    )


def test_repair_action_sends_the_repair_when_the_engine_allows_it() -> None:
    lines, requests = _run(lq.build_repair_improvement(1), repair_ok=True)
    assert requests == ["r"]
    assert "OK:REPAIRING|IMPROVEMENT_FARM at (5,4)" in lines
