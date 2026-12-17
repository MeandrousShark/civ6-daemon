"""Great People passive/aura text: candidates fall back to the game's modifier Summary text,
and owned Great People units are listed with their aura."""

from __future__ import annotations

import pytest

import civ_mcp.lua as lq
from civ_mcp.lua.great_people import (
    build_owned_great_people_query,
    parse_owned_great_people_response,
)
from civ_mcp.narrate import narrate_great_people

lupa = pytest.importorskip("lupa.lua51")

AURA_TEXT = (
    "+5 [ICON_Strength] Combat Strength and +1 [ICON_Movement] Movement "
    "to Modern and Atomic era land units within 2 tiles."
)
CLEAN_AURA = (
    "+5 Combat Strength and +1 Movement to Modern and Atomic era land units within 2 tiles."
)

BASE = r"""
Locale = {Lookup = function(s)
    if s == "LOC_GREATPERSON_COMBAT_STRENGTH_AOE_MODERN_LAND" then return AURA_TEXT end
    return s
end}
Game = {GetLocalPlayer = function() return 0 end}
local timeline = {
    {Class = 2, Individual = 20, Era = 0, Cost = 90, Claimant = -1,
     ActionEffectText = "Instantly creates an Infantry unit with 1 promotion level.",
     PassiveEffectText = ""},
}
local gp = {
    GetTimeline = function() return timeline end,
    GetPatronizeCost = function() return 300 end,
    CanRecruitPerson = function() return false end,
}
Game.GetGreatPeople = function() return gp end
local pts = {GetPointsTotal = function() return 0 end}
local samori_unit = {
    GetName = function() return "Samori Ture" end,
    GetX = function() return 12 end,
    GetY = function() return 7 end,
    GetGreatPerson = function() return {GetIndividual = function() return 20 end} end,
}
local settler = {
    GetName = function() return "Settler" end,
    GetX = function() return 3 end,
    GetY = function() return 4 end,
    GetGreatPerson = function() return nil end,
}
local unitList = {settler, samori_unit}
Players = {[0] = {
    GetGreatPeoplePoints = function() return pts end,
    GetUnits = function()
        return {Members = function()
            local i = 0
            return function()
                i = i + 1
                if unitList[i] then return i, unitList[i] end
            end
        end}
    end,
}}
PlayerConfigurations = {}
local birthRows = {
    {GreatPersonIndividualType = "GREAT_PERSON_INDIVIDUAL_SAMORI_TURE", ModifierId = "GREATPERSON_COMBAT_STRENGTH_AOE_MODERN_LAND"},
    {GreatPersonIndividualType = "GREAT_PERSON_INDIVIDUAL_SAMORI_TURE", ModifierId = "GREATPERSON_MOVEMENT_AOE_MODERN_LAND"},
}
local function rowsOf(rows)
    return function()
        local i = 0
        return function() i = i + 1; return rows[i] end
    end
end
GameInfo = {
    GreatPersonClasses = {[2] = {Name = "Great General"}},
    GreatPersonIndividuals = {
        [20] = {Name = "Samori Ture", GreatPersonIndividualType = "GREAT_PERSON_INDIVIDUAL_SAMORI_TURE", ActionCharges = 1},
    },
    Eras = {[0] = {Name = "Modern"}},
    GreatPersonIndividualActionModifiers = rowsOf({}),
    GreatPersonIndividualBirthModifiers = rowsOf(birthRows),
    Modifiers = {},
    ModifierArguments = rowsOf({}),
    ModifierStrings = rowsOf({
        {ModifierId = "GREATPERSON_COMBAT_STRENGTH_AOE_MODERN_LAND", Context = "Summary", Text = "LOC_GREATPERSON_COMBAT_STRENGTH_AOE_MODERN_LAND"},
    }),
}
"""

GAME_EFFECTS = r"""
GameEffects = {
    GetModifierTextKey = function(mid, ctx)
        if mid == "GREATPERSON_COMBAT_STRENGTH_AOE_MODERN_LAND" and ctx == "Summary" then
            return "LOC_GREATPERSON_COMBAT_STRENGTH_AOE_MODERN_LAND"
        end
        return nil
    end,
    GetModifierText = function(mid, key) return AURA_TEXT end,
}
"""


def _run(query: str, prelude: str, aura: str = AURA_TEXT) -> list[str]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    lua.globals().print = lambda *v: lines.append("\t".join(str(x) for x in v))
    lua.globals().AURA_TEXT = aura
    lua.execute(BASE)
    if prelude:
        lua.execute(prelude)
    lua.execute(query)
    return lines


def test_candidate_passive_comes_from_the_game_summary_text() -> None:
    lines = _run(lq.build_great_people_query(), GAME_EFFECTS)
    gp = {g.individual_name: g for g in lq.parse_great_people_response(lines)}
    ability = gp["Samori Ture"].ability
    assert ability == (
        "Instantly creates an Infantry unit with 1 promotion level. "
        f"Passive: {CLEAN_AURA}"
    )


def test_candidate_passive_falls_back_to_modifier_strings_without_game_effects() -> None:
    lines = _run(lq.build_great_people_query(), "")
    gp = {g.individual_name: g for g in lq.parse_great_people_response(lines)}
    assert f"Passive: {CLEAN_AURA}" in gp["Samori Ture"].ability


def test_owned_units_list_their_aura_and_skip_non_gp_units() -> None:
    lines = _run(build_owned_great_people_query(), GAME_EFFECTS)
    owned = parse_owned_great_people_response(lines)
    assert [(o.name, o.x, o.y) for o in owned] == [("Samori Ture", 12, 7)]
    assert owned[0].aura == CLEAN_AURA


def test_owned_section_is_narrated_after_the_candidates() -> None:
    gp_lines = _run(lq.build_great_people_query(), GAME_EFFECTS)
    owned = parse_owned_great_people_response(
        _run(build_owned_great_people_query(), GAME_EFFECTS)
    )
    out = narrate_great_people(lq.parse_great_people_response(gp_lines), owned)
    assert "Owned Great People units (1):" in out
    assert f"  Samori Ture at (12,7): {CLEAN_AURA}" in out
    assert out.index("Owned Great People units") > out.index("Ability:")


def test_owned_query_reports_an_error_without_failing() -> None:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    out: list[str] = []
    lua.globals().print = lambda *v: out.append("\t".join(str(x) for x in v))
    lua.globals().AURA_TEXT = AURA_TEXT
    lua.execute(BASE)
    lua.execute("Players[0].GetUnits = nil")
    lua.execute(build_owned_great_people_query())
    assert any(line.startswith("GPUNIT_ERR") for line in out)
    assert parse_owned_great_people_response(out) == []


def test_narrate_without_owned_keeps_the_old_output() -> None:
    gp_lines = _run(lq.build_great_people_query(), GAME_EFFECTS)
    out = narrate_great_people(lq.parse_great_people_response(gp_lines))
    assert "Owned" not in out
    assert narrate_great_people([]) == "No Great People in timeline."
