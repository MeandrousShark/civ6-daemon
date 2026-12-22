"""Tool errors that now say why: send_envoy (Lua stub) and stale spy ids."""

import asyncio

from civ_mcp import lua as lq
from civ_mcp.game_state import GameState
from lua_stub import CAPTURE_PRINT, needs_lua, run_generated

# Player 6 is the city-state under test; player 0 is us.
_ENVOY_PRELUDE = (
    CAPTURE_PRINT
    + """
local ME = 0
Game = {GetLocalPlayer = function() return ME end}
Locale = {Lookup = function(s) return tostring(s) end}

local TOKENS = 1
local CAN_GIVE = {}
local MET = {}
local WAR = {}
local MAJOR = {}
local DEAD = {}

local INFLUENCE = {
    GetTokensToGive = function() return TOKENS end,
    CanGiveTokensToPlayer = function(_, pid) return CAN_GIVE[pid] == true end,
}
local DIPLO = {
    HasMet = function(_, pid) return MET[pid] == true end,
    IsAtWarWith = function(_, pid) return WAR[pid] == true end,
}
local function player(pid)
    return {
        IsAlive = function() return not DEAD[pid] end,
        IsMajor = function() return MAJOR[pid] == true end,
        IsBarbarian = function() return false end,
        GetInfluence = function() return INFLUENCE end,
        GetDiplomacy = function() return DIPLO end,
    }
end
Players = setmetatable({}, {__index = function(_, pid)
    if pid == 0 or pid == 6 then return player(pid) end
    return nil
end})
PlayerConfigurations = {[6] = {GetPlayerName = function() return "Kumasi" end}}
PlayerOperations = {GIVE_INFLUENCE_TOKEN = 1, PARAM_PLAYER_ONE = "p1", PARAM_FLAGS = "f"}
UI = {RequestPlayerOperation = function() end}
"""
)


def _envoy(overrides: str) -> list[str]:
    body = lq.build_send_envoy(6).replace(lq.SENTINEL, "---END---")
    return run_generated(_ENVOY_PRELUDE + overrides, body)


@needs_lua
def test_unmet_city_state_says_not_met() -> None:
    lines = _envoy("")
    assert any(
        line.startswith("ERR:CANNOT_SEND|Cannot send envoy to player 6:")
        and "not met" in line
        for line in lines
    )


@needs_lua
def test_war_says_at_war() -> None:
    lines = _envoy("MET[6] = true; WAR[6] = true")
    assert any("at war with this city-state" in line for line in lines)


@needs_lua
def test_major_civ_says_envoys_are_for_city_states() -> None:
    lines = _envoy("MET[6] = true; MAJOR[6] = true")
    assert any("envoys only go to city-states" in line for line in lines)


@needs_lua
def test_dead_player_says_no_living_player() -> None:
    lines = _envoy("MET[6] = true; DEAD[6] = true")
    assert any("no living player with that id" in line for line in lines)


@needs_lua
def test_other_refusal_falls_back_to_generic_reason() -> None:
    lines = _envoy("MET[6] = true")
    assert any(
        "the game does not allow envoys to this player" in line for line in lines
    )


@needs_lua
def test_no_tokens_still_reports_no_envoys() -> None:
    lines = _envoy("TOKENS = 0; MET[6] = true; CAN_GIVE[6] = true")
    assert "ERR:NO_ENVOYS|No envoy tokens available" in lines


@needs_lua
def test_send_succeeds_when_allowed() -> None:
    lines = _envoy("MET[6] = true; CAN_GIVE[6] = true")
    assert "OK:ENVOY_SENT|Kumasi" in lines


class _StubConn:
    def __init__(self, write_lines: list[list[str]]):
        self._write = list(write_lines)

    async def execute_write(self, lua: str) -> list[str]:
        return self._write.pop(0)

    async def execute_read(self, lua: str) -> list[str]:
        raise AssertionError("no read expected")


@needs_lua
def test_send_envoy_tool_returns_the_reason() -> None:
    gs = GameState.__new__(GameState)
    gs.conn = _StubConn([_envoy("")])
    result = asyncio.run(gs.send_envoy(6))
    assert result.startswith("Error: CANNOT_SEND|Cannot send envoy to player 6")
    assert "not met" in result


# ---------------------------------------------------------------------------
# Spy ids (fix 7)
# ---------------------------------------------------------------------------


def _spy_row(uid: int, name: str) -> str:
    return f"{uid}|{name}|10|10|2|0|2|Rome|0|||idle"


def _gs(write_lines: list[list[str]]) -> GameState:
    gs = GameState.__new__(GameState)
    gs.conn = _StubConn(write_lines)
    gs._spy_seen = {}
    return gs


def test_travel_result_warns_that_the_spy_id_can_change() -> None:
    gs = _gs(
        [["OK:SPY_TRAVEL|Spy en route to (10,10). Travel completes at end of turn."]]
    )
    result = asyncio.run(gs.spy_travel(5, 10, 10))
    assert result.startswith("SPY_TRAVEL|Spy en route")
    assert "id can change" in result
    assert "re-read get_spies" in result


def test_stale_spy_id_without_a_lookup_points_to_get_spies() -> None:
    gs = _gs([["ERR:UNIT_NOT_FOUND"]])
    result = asyncio.run(gs.spy_travel(5, 10, 10))
    assert result.startswith("Error: UNIT_NOT_FOUND")
    assert "re-read get_spies" in result.lower()


def test_stale_spy_id_after_a_lookup_names_the_new_id() -> None:
    gs = _gs(
        [
            [_spy_row(65541, "Ortensia")],  # get_spies: id 65541, index 5
            ["ERR:UNIT_NOT_FOUND"],  # spy_action with the old id
            [_spy_row(65549, "Ortensia")],  # refreshed lookup: same name, new id
        ]
    )

    async def run() -> str:
        await gs.get_spies()
        return await gs.spy_travel(5, 10, 10)

    result = asyncio.run(run())
    assert result.startswith("Error: SPY_ID_CHANGED|")
    assert "was id 65541" in result
    assert "is now id 65549" in result
    assert "re-read get_spies" in result


def test_stale_spy_id_with_the_spy_gone_says_so() -> None:
    gs = _gs(
        [
            [_spy_row(65541, "Ortensia")],
            ["ERR:UNIT_NOT_FOUND"],
            [_spy_row(65550, "Someone Else")],
        ]
    )

    async def run() -> str:
        await gs.get_spies()
        return await gs.spy_mission(5, "GAIN_SOURCES", 10, 10)

    result = asyncio.run(run())
    assert result.startswith("Error: SPY_ID_CHANGED|Spy Ortensia (id 65541)")
    assert "no longer at that id" in result


def test_stale_spy_mission_uses_the_same_explanation() -> None:
    gs = _gs(
        [
            [_spy_row(65541, "Ortensia")],
            ["ERR:UNIT_NOT_FOUND"],
            [_spy_row(65549, "Ortensia")],
        ]
    )

    async def run() -> str:
        await gs.get_spies()
        return await gs.spy_mission(5, "GAIN_SOURCES", 10, 10)

    assert "is now id 65549" in asyncio.run(run())


def test_other_errors_pass_through_unchanged() -> None:
    gs = _gs([["ERR:NOT_A_SPY"]])
    assert asyncio.run(gs.spy_travel(5, 10, 10)) == "Error: NOT_A_SPY"
