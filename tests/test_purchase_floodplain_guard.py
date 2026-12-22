"""Buying a building in a floodplain district is refused unless its river has a Dam of ours."""

from __future__ import annotations

import asyncio

import pytest

from civ_mcp.game_state import GameState
from civ_mcp.lua.cities import build_floodplain_guard, parse_floodplain_guard

lupa = pytest.importorskip("lupa.lua51")

# Our city (id 65536 -> index 0) has an Industrial Zone at (10,5) on floodplains
# of the Karun. Dams are our districts; river names come from RiverManager.
FAKE = r"""
Game = {GetLocalPlayer = function() return 0 end}
Locale = {Lookup = function(s) return s end}
GameInfo = {
    Buildings = {BUILDING_FACTORY = {PrereqDistrict = "DISTRICT_INDUSTRIAL_ZONE"},
                 BUILDING_PALACE = {PrereqDistrict = nil}},
    Districts = {DISTRICT_INDUSTRIAL_ZONE = {Index = 6, Name = "LOC_IZ"},
                 DISTRICT_DAM = {Index = 9, Name = "LOC_DAM"}},
    Features = {[3] = {FeatureType = "FEATURE_FLOODPLAINS"}, [4] = {FeatureType = "FEATURE_FOREST"}},
}
PLOTS = {
    ["10,5"] = {feature = 3, river = "Karun"},
    ["10,6"] = {feature = 4, river = "Karun"},
    ["30,20"] = {feature = -1, river = "Karun"},
    ["40,20"] = {feature = -1, river = "Ofanto"},
}
Map = {GetPlot = function(x, y)
    local p = PLOTS[x .. "," .. y]
    if p == nil then return nil end
    return {
        GetFeatureType = function() return p.feature end,
        river = p.river,
    }
end}
RiverManager = {GetRiverName = function(plot)
    if not RIVERS_AVAILABLE then error("no river api") end
    return plot.river
end}
function district(t, x, y)
    return {GetType = function() return t end, GetX = function() return x end, GetY = function() return y end}
end
local function listOf(items) return {Members = function() return ipairs(items) end} end
CITY_DISTRICTS = {}
CITY_LIST = {}
CityManager = {GetCity = function(me, id)
    return {GetDistricts = function() return listOf(CITY_DISTRICTS) end}
end}
Players = {[0] = {GetCities = function() return listOf(CITY_LIST) end}}
"""

IZ_AT_10_5 = "district(6, 10, 5)"
DAM_ON_KARUN = "district(9, 30, 20)"
DAM_ON_OFANTO = "district(9, 40, 20)"


def _check(
    *,
    city_districts: list[str],
    dams: list[str],
    building: str = "BUILDING_FACTORY",
    rivers: bool = True,
):
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    lua.globals().print = lambda *v: lines.append("\t".join(str(x) for x in v))
    lua.execute(FAKE)
    lua.execute("RIVERS_AVAILABLE = " + ("true" if rivers else "false"))
    lua.execute("CITY_DISTRICTS = {" + ", ".join(city_districts) + "}")
    lua.execute(
        "CITY_LIST = {{GetDistricts = function() return {Members = function() return ipairs({"
        + ", ".join(dams)
        + "}) end} end}}"
    )
    lua.execute(build_floodplain_guard(65536, building))
    return parse_floodplain_guard(lines)


def test_unprotected_when_the_river_has_no_dam() -> None:
    assert _check(city_districts=[IZ_AT_10_5], dams=[]) == (
        "UNPROTECTED",
        10,
        5,
        "LOC_IZ",
    )


def test_protected_when_one_of_our_dams_is_on_the_same_river() -> None:
    assert _check(city_districts=[IZ_AT_10_5], dams=[DAM_ON_KARUN]) == (
        "PROTECTED",
        10,
        5,
        "LOC_IZ",
    )


def test_a_dam_on_another_river_does_not_protect() -> None:
    got = _check(city_districts=[IZ_AT_10_5], dams=[DAM_ON_OFANTO])
    assert got is not None and got[0] == "UNPROTECTED"


def test_unknown_when_the_river_api_fails() -> None:
    got = _check(city_districts=[IZ_AT_10_5], dams=[], rivers=False)
    assert got is not None and got[0] == "UNKNOWN"


def test_none_when_the_district_is_not_on_floodplains() -> None:
    got = _check(
        city_districts=["district(6, 10, 6)"], dams=[]
    )  # forest tile on the Karun
    assert got is not None and got[0] == "NONE"


def test_none_when_the_building_has_no_district() -> None:
    got = _check(city_districts=[IZ_AT_10_5], dams=[], building="BUILDING_PALACE")
    assert got is not None and got[0] == "NONE"


def test_parser_returns_none_without_a_flood_line() -> None:
    assert parse_floodplain_guard([]) is None


# GameState wiring ----------------------------------------------------------------


class _Conn:
    def __init__(self, flood_lines: list[str]) -> None:
        self.flood_lines = flood_lines
        self.calls: list[str] = []

    async def execute_write(self, lua: str, timeout: float = 5.0) -> list[str]:
        self.calls.append(lua)
        if "RiverManager" in lua:
            return self.flood_lines
        if "QUOTE|" in lua:
            return ["QUOTE|10|1000|2"]
        return ["OK:PURCHASED|bought"]

    def flood_calls(self) -> list[str]:
        return [c for c in self.calls if "RiverManager" in c]

    def purchases(self) -> list[str]:
        return [c for c in self.calls if "RiverManager" not in c and "QUOTE|" not in c]


FLOOD_UNPROTECTED = ["FLOOD|UNPROTECTED|10|5|Industrial Zone"]


def _buy(conn: _Conn, **kw) -> str:
    return asyncio.run(
        GameState(conn).purchase_item(65536, "BUILDING", "BUILDING_FACTORY", **kw)
    )  # type: ignore[arg-type]


def test_purchase_refused_on_unprotected_floodplains() -> None:
    conn = _Conn(FLOOD_UNPROTECTED)
    out = _buy(conn)
    assert out.startswith(
        "Error: FLOODPLAIN_UNPROTECTED|district on unprotected floodplains; a flood can pillage it."
    )
    assert "pass confirm=True" in out
    assert conn.purchases() == []


def test_confirm_skips_the_floodplain_check_and_buys() -> None:
    conn = _Conn(FLOOD_UNPROTECTED)
    assert _buy(conn, confirm=True) == "PURCHASED|bought"
    assert conn.flood_calls() == []


def test_unknown_river_state_refuses_with_its_own_message() -> None:
    conn = _Conn(["FLOOD|UNKNOWN|10|5|Industrial Zone"])
    out = _buy(conn)
    assert out.startswith("Error: FLOODPLAIN_UNVERIFIED|")
    assert conn.purchases() == []


def test_protected_or_none_buys_normally() -> None:
    for status in ("PROTECTED", "NONE"):
        conn = _Conn([f"FLOOD|{status}|10|5|Industrial Zone"])
        assert _buy(conn) == "PURCHASED|bought"


def test_units_skip_the_floodplain_query() -> None:
    conn = _Conn(FLOOD_UNPROTECTED)
    asyncio.run(GameState(conn).purchase_item(65536, "UNIT", "UNIT_WARRIOR"))  # type: ignore[arg-type]
    assert conn.flood_calls() == []
