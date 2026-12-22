"""Repeatable techs and civics (TECH_FUTURE_TECH, CIVIC_FUTURE_CIVIC) can be chosen again.

A completed row is allowed only when its Repeatable flag is set and the game's
CanResearch/CanProgress says true. A repeat is sent by hash in exclusive mode, as the
game's own choosers send it. Completed rows without the flag stay refused.
"""

from __future__ import annotations

import asyncio

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402
from civ_mcp.game_state import GameState  # noqa: E402

FAKE = r"""
Locale = {Lookup = function(s) return s end}
Game = {GetLocalPlayer = function() return 0 end}
local empty = setmetatable({}, {__call = function() return function() return nil end end})
local function rows(list)
    local t = {}
    for i, r in ipairs(list) do t[i] = r; t[r.Key] = r end
    return setmetatable(t, {__call = function()
        local i = 0
        return function() i = i + 1; return t[i] end
    end})
end
GameInfo = {
    Technologies = rows({
        {Key = "TECH_POTTERY", Index = 0, TechnologyType = "TECH_POTTERY", Name = "Pottery", EraType = "ERA_ANCIENT", Hash = 101},
        {Key = "TECH_FUTURE_TECH", Index = 1, TechnologyType = "TECH_FUTURE_TECH", Name = "Future Tech", EraType = "ERA_ANCIENT", Hash = 202, Repeatable = true},
    }),
    Civics = rows({
        {Key = "CIVIC_CRAFTSMANSHIP", Index = 0, CivicType = "CIVIC_CRAFTSMANSHIP", Name = "Craftsmanship", EraType = "ERA_ANCIENT", Hash = 303},
        {Key = "CIVIC_FUTURE_CIVIC", Index = 1, CivicType = "CIVIC_FUTURE_CIVIC", Name = "Future Civic", EraType = "ERA_ANCIENT", Hash = 404, Repeatable = true},
    }),
    Eras = rows({{Key = "ERA_ANCIENT", EraType = "ERA_ANCIENT", Index = 0}}),
    Boosts = empty, TechnologyPrereqs = empty, Units = empty, Buildings = empty,
    Districts = empty, Improvements = empty, Resources = empty, Projects = empty,
    CivicPrereqs = empty,
}
CAN_T, HAS_T, CAN_C, HAS_C = {}, {}, {}, {}
CUR = -1
TE = {
    GetResearchingTech = function() return CUR end,
    GetTurnsToResearch = function() return 3 end,
    CanResearch = function(_, i) return CAN_T[i] == true end,
    HasTech = function(_, i) return HAS_T[i] == true end,
    GetResearchCost = function() return 100 end,
    GetResearchProgress = function() return 0 end,
    HasBoostBeenTriggered = function() return false end,
}
CU = {
    GetProgressingCivic = function() return -1 end,
    GetTurnsLeftOnCurrentCivic = function() return 2 end,
    HasCivic = function(_, i) return HAS_C[i] == true end,
    CanProgress = function(_, i) return CAN_C[i] == true end,
    GetCultureCost = function() return 100 end,
    GetCulturalProgress = function() return 0 end,
    HasBoostBeenTriggered = function() return false end,
    GetCultureYield = function() return 5 end,
}
Players = {[0] = {GetTechs = function() return TE end, GetCulture = function() return CU end}}
PlayerOperations = {PARAM_TECH_TYPE = "t", PARAM_CIVIC_TYPE = "c", PARAM_INSERT_MODE = "i",
                    VALUE_EXCLUSIVE = "x", RESEARCH = "RESEARCH", PROGRESS_CIVIC = "PROGRESS_CIVIC"}
UI = {RequestPlayerOperation = function(_, op, params)
    print("REQ|" .. tostring(op) .. "|" .. tostring(params["t"]) .. "|" .. tostring(params["c"]) .. "|" .. tostring(params["i"]))
end}
NotificationManager = {GetList = function() return nil end}
EndTurnBlockingTypes = {ENDTURN_BLOCKING_RESEARCH = 1, ENDTURN_BLOCKING_CIVIC = 2}
"""


def _rt(setup: str = ""):
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    lua.globals().print = lambda *v: lines.append("\t".join(str(x) for x in v))
    lua.execute(FAKE)
    lua.execute(setup)
    return lua, lines


def _requests(lines: list[str]) -> list[str]:
    return [line for line in lines if line.startswith("REQ|")]


COMPLETED_FUTURE_TECH = "HAS_T[1] = true; CAN_T[1] = true"
COMPLETED_FUTURE_CIVIC = "HAS_C[1] = true; CAN_C[1] = true"


# --- set_research / set_civic ---------------------------------------------------------


def test_completed_repeatable_tech_is_chosen_by_hash_in_exclusive_mode() -> None:
    lua, lines = _rt(COMPLETED_FUTURE_TECH)
    lua.execute(lq.build_set_research("TECH_FUTURE_TECH"))
    assert _requests(lines) == ["REQ|RESEARCH|202|nil|x"]
    assert lines[-2] == "OK:RESEARCHING|TECH_FUTURE_TECH"


def test_completed_repeatable_civic_is_chosen_by_hash_in_exclusive_mode() -> None:
    lua, lines = _rt(COMPLETED_FUTURE_CIVIC)
    lua.execute(lq.build_set_civic("CIVIC_FUTURE_CIVIC"))
    assert _requests(lines) == ["REQ|PROGRESS_CIVIC|nil|404|x"]
    assert lines[-2] == "OK:PROGRESSING|CIVIC_FUTURE_CIVIC"


def test_first_time_repeatable_tech_also_uses_the_hash_form() -> None:
    lua, lines = _rt("CAN_T[1] = true")
    lua.execute(lq.build_set_research("TECH_FUTURE_TECH"))
    assert _requests(lines) == ["REQ|RESEARCH|202|nil|x"]


def test_ordinary_tech_keeps_the_index_request() -> None:
    lua, lines = _rt("CAN_T[0] = true")
    lua.execute(lq.build_set_research("TECH_POTTERY"))
    assert _requests(lines) == ["REQ|RESEARCH|0|nil|nil"]


def test_completed_non_repeatable_tech_is_still_refused() -> None:
    lua, lines = _rt("HAS_T[0] = true; CAN_T[0] = true")
    lua.execute(lq.build_set_research("TECH_POTTERY"))
    assert lines[0] == "ERR:ALREADY_COMPLETED|TECH_POTTERY is already researched"
    assert _requests(lines) == []


def test_completed_non_repeatable_civic_is_still_refused() -> None:
    lua, lines = _rt("HAS_C[0] = true; CAN_C[0] = true")
    lua.execute(lq.build_set_civic("CIVIC_CRAFTSMANSHIP"))
    assert lines[0] == "ERR:ALREADY_COMPLETED|CIVIC_CRAFTSMANSHIP is already researched"
    assert _requests(lines) == []


def test_completed_repeatable_tech_refused_when_the_game_says_no() -> None:
    lua, lines = _rt("HAS_T[1] = true; CAN_T[1] = false")
    lua.execute(lq.build_set_research("TECH_FUTURE_TECH"))
    assert lines[0].startswith(
        "ERR:NOT_AVAILABLE|TECH_FUTURE_TECH is completed and cannot be repeated right now"
    )
    assert _requests(lines) == []


def test_completed_repeatable_tech_needs_an_explicit_yes() -> None:
    # The API erroring (or missing) must not count as a yes for a repeat
    lua, lines = _rt(
        COMPLETED_FUTURE_TECH + "\nTE.CanResearch = function() error('boom') end"
    )
    lua.execute(lq.build_set_research("TECH_FUTURE_TECH"))
    assert lines[0].startswith("ERR:NOT_AVAILABLE|TECH_FUTURE_TECH is completed")
    assert _requests(lines) == []
    lua, lines = _rt(COMPLETED_FUTURE_TECH + "\nTE.CanResearch = nil")
    lua.execute(lq.build_set_research("TECH_FUTURE_TECH"))
    assert lines[0].startswith("ERR:NOT_AVAILABLE|TECH_FUTURE_TECH is completed")
    assert _requests(lines) == []


def test_completed_repeatable_civic_refused_when_the_game_says_no() -> None:
    lua, lines = _rt("HAS_C[1] = true; CAN_C[1] = false")
    lua.execute(lq.build_set_civic("CIVIC_FUTURE_CIVIC"))
    assert lines[0].startswith(
        "ERR:NOT_AVAILABLE|CIVIC_FUTURE_CIVIC is completed and cannot be repeated right now (CanProgress"
    )
    assert _requests(lines) == []


def test_gamecore_fallback_repeats_a_completed_tech_and_refuses_the_ordinary_one() -> (
    None
):
    setup = (
        COMPLETED_FUTURE_TECH + "\nTE.SetResearchingTech = function(_, i) CUR = i end"
    )
    lua, lines = _rt(setup)
    lua.execute(lq.build_set_research_gamecore("TECH_FUTURE_TECH"))
    assert "OK:RESEARCHING_GAMECORE|TECH_FUTURE_TECH" in lines
    lua, lines = _rt("HAS_T[0] = true; CAN_T[0] = true")
    lua.execute(lq.build_set_research_gamecore("TECH_POTTERY"))
    assert lines[0].startswith("ERR:ALREADY_COMPLETED|TECH_POTTERY")


def test_game_state_set_research_returns_the_repeat_when_verified() -> None:
    class _Conn:
        async def execute_write(self, code, timeout=5.0):
            return ["OK:RESEARCHING|TECH_FUTURE_TECH"]

        async def execute_read(self, code, timeout=5.0):
            return ["MATCH"]

    out = asyncio.run(GameState(_Conn()).set_research("TECH_FUTURE_TECH"))
    assert out == "RESEARCHING|TECH_FUTURE_TECH"


# --- the available list ----------------------------------------------------------------


def _status(setup: str):
    lua, lines = _rt(setup)
    lua.execute(lq.build_tech_civics_query())
    return lq.parse_tech_civics_response(lines)


def test_available_list_shows_a_completed_repeatable_tech_and_civic_the_game_allows() -> (
    None
):
    status = _status(
        "HAS_T[0] = true; CAN_T[0] = false; "
        + COMPLETED_FUTURE_TECH
        + "; HAS_C[0] = false; "
        + COMPLETED_FUTURE_CIVIC
    )
    assert [t.tech_type for t in status.available_techs] == ["TECH_FUTURE_TECH"]
    assert [c.civic_type for c in status.available_civics] == [
        "CIVIC_CRAFTSMANSHIP",
        "CIVIC_FUTURE_CIVIC",
    ]


def test_available_list_hides_a_completed_repeatable_the_game_refuses() -> None:
    status = _status(
        "HAS_T[1] = true; CAN_T[1] = false; HAS_C[1] = true; CAN_C[1] = false"
    )
    assert "TECH_FUTURE_TECH" not in [t.tech_type for t in status.available_techs]
    assert "CIVIC_FUTURE_CIVIC" not in [c.civic_type for c in status.available_civics]


def test_available_list_lists_an_unlearned_repeatable_once() -> None:
    status = _status("CAN_T[1] = true; CAN_C[1] = true")
    assert [t.tech_type for t in status.available_techs].count("TECH_FUTURE_TECH") == 1
    assert [c.civic_type for c in status.available_civics].count(
        "CIVIC_FUTURE_CIVIC"
    ) == 1


def test_completed_ordinary_tech_is_not_listed() -> None:
    status = _status("HAS_T[0] = true; CAN_T[0] = true")
    assert "TECH_POTTERY" not in [t.tech_type for t in status.available_techs]


@pytest.mark.parametrize(
    "broken",
    [
        "CU.CanProgress = function() error('no answer') end",
        "CU.CanProgress = nil",
    ],
)
def test_a_completed_repeatable_civic_stays_listed_when_the_game_cannot_say(
    broken: str,
) -> None:
    status = _status(COMPLETED_FUTURE_CIVIC + "\n" + broken)
    assert "CIVIC_FUTURE_CIVIC" in [c.civic_type for c in status.available_civics]


# --- GameCore civic read-back ----------------------------------------------------------


def test_gamecore_civic_reports_success_when_the_slot_changed() -> None:
    setup = (
        "CAN_C[1] = true; CUR_C = -1\n"
        "CU.SetProgressingCivic = function(_, i) CUR_C = i end\n"
        "CU.GetProgressingCivic = function() return CUR_C end"
    )
    lua, lines = _rt(setup)
    lua.execute(lq.build_set_civic_gamecore("CIVIC_FUTURE_CIVIC"))
    assert "OK:PROGRESSING_GC|CIVIC_FUTURE_CIVIC" in lines


def test_gamecore_civic_reports_an_error_when_the_slot_did_not_change() -> None:
    setup = (
        "CAN_C[1] = true; CUR_C = -1\n"
        "CU.SetProgressingCivic = function() end\n"
        "CU.GetProgressingCivic = function() return CUR_C end"
    )
    lua, lines = _rt(setup)
    lua.execute(lq.build_set_civic_gamecore("CIVIC_FUTURE_CIVIC"))
    assert lines[0] == "ERR:CIVIC_FAILED|GameCore also failed to set CIVIC_FUTURE_CIVIC"
    assert not any(line.startswith("OK:") for line in lines)


def test_gamecore_research_read_back_error_keeps_its_label() -> None:
    setup = "CAN_T[0] = true\nTE.SetResearchingTech = function() end"
    lua, lines = _rt(setup)
    lua.execute(lq.build_set_research_gamecore("TECH_POTTERY"))
    assert lines[0] == "ERR:RESEARCH_FAILED|GameCore also failed to set TECH_POTTERY"
