"""Wonder advisor lists only placeable tiles (PLOTS), never BLOCKED_PLOTS."""

from __future__ import annotations

import pytest

import civ_mcp.lua as lq
from tests.test_district_advisor import FAKE

lupa = pytest.importorskip("lupa.lua51")

PRELUDE = r"""
CityOperationTypes.PARAM_BUILDING_TYPE = 3
CityOperationResults = {PLOTS = "PLOTS", BLOCKED_PLOTS = "BLOCKED_PLOTS"}
GameInfo.Buildings = {BUILDING_X = {Hash = 5000, IsWonder = true, BuildingType = "BUILDING_X"}}
GameInfo.Terrains = {[0] = {Name = "Plains", TerrainType = "TERRAIN_PLAINS"}}
CAN_PRODUCE = true
DISTS = {}
TARGETS = {PLOTS = {2820}, BLOCKED_PLOTS = {2924}}
"""


def _wonder_lines() -> list[str]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    lua.globals().print = lambda *v: lines.append("\t".join(str(x) for x in v))
    lua.execute("HAS_ENGINE = true")
    lua.execute(FAKE)
    lua.execute(PRELUDE)
    lua.execute(lq.build_wonder_advisor_query(65536, "BUILDING_X"))
    return lines


def test_wonder_advisor_skips_blocked_plots():
    places = lq.parse_wonder_advisor_response(_wonder_lines())
    assert [(p.x, p.y) for p in places] == [(20, 28)]
