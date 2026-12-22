"""get_city_states: the capital city name shows only when it differs from the civ name."""

from __future__ import annotations

import civ_mcp.lua as lq
from civ_mcp.narrate import narrate_city_states
from lua_stub import needs_lua, run_lua

# %s slots: the local capital, the member list, and the capital the city list returns.
PRELUDE = """
Game = {GetLocalPlayer = function() return 0 end}
Locale = {Lookup = function(s) return s end}
GameInfo = {Leaders = {LEADER_VENICE = {InheritFrom = "LEADER_MINOR_CIV_TRADE"}}}
PlayerConfigurations = {[1] = {
    GetPlayerName = function() return "Venice" end,
    GetLeaderTypeName = function() return "LEADER_VENICE" end,
    GetCivilizationShortDescription = function() return "Venice" end,
}}
local function cityObj(n) return {GetName = function() return n end} end
local capital = %s
local list = {%s}
Players = {
    [0] = {
        IsAlive = function() return true end,
        IsMajor = function() return true end,
        GetInfluence = function()
            return {GetTokensToGive = function() return 2 end,
                    CanGiveTokensToPlayer = function() return true end}
        end,
        GetDiplomacy = function() return {HasMet = function() return true end} end,
    },
    [1] = {
        IsAlive = function() return true end,
        IsMajor = function() return false end,
        IsBarbarian = function() return false end,
        GetInfluence = function()
            return {GetTokensReceived = function() return 1 end,
                    GetSuzerain = function() return -1 end,
                    CanGiveTokensToPlayer = function() return true end}
        end,
        GetCities = function()
            return {GetCapitalCity = function() return %s end,
                    Members = function() return ipairs(list) end}
        end,
    },
}
"""


def _status(capital: str = "nil", members: str = "", capital_call: str = "capital"):
    lines = run_lua(
        PRELUDE % (capital, members, capital_call) + lq.build_city_states_query()
    )
    return lq.parse_city_states_response(lines)


@needs_lua
def test_capital_name_that_differs_is_printed():
    status = _status(capital="cityObj('Antioch')")
    cs = status.city_states[0]
    assert cs.name == "Venice" and cs.capital_name == "Antioch"
    assert "  Venice (city: Antioch) (Trade) " in narrate_city_states(status)


@needs_lua
def test_capital_named_like_the_civ_is_not_repeated():
    status = _status(capital="cityObj('Venice')")
    assert status.city_states[0].capital_name == ""
    assert "  Venice (Trade) " in narrate_city_states(status)


@needs_lua
def test_first_city_is_used_when_there_is_no_capital():
    assert (
        _status(members="cityObj('Antioch')").city_states[0].capital_name == "Antioch"
    )


@needs_lua
def test_no_cities_leaves_the_name_alone():
    assert _status().city_states[0].capital_name == ""


@needs_lua
def test_failed_capital_lookup_keeps_the_city_state():
    status = _status(capital_call="(function() error('no capital') end)()")
    cs = status.city_states[0]
    assert cs.name == "Venice" and cs.capital_name == ""


def test_parse_without_capital_field_is_still_valid():
    status = lq.parse_city_states_response(
        ["TOKENS|2", "CS|7|Venice|Trade|1|-1|None|1"]
    )
    assert status.city_states[0].capital_name == ""
    assert "  Venice (Trade) " in narrate_city_states(status)


def test_parse_reads_the_capital_field():
    status = lq.parse_city_states_response(
        ["TOKENS|2", "CS|7|Venice|Trade|1|-1|None|1|Antioch"]
    )
    assert status.city_states[0].capital_name == "Antioch"
