"""Writers, artists and musicians: activation text and the unit list say works are left.

Their GetActionCharges() reads 0 while works remain, so the refusal must not say charges=0.
"""

from __future__ import annotations

import pytest

import civ_mcp.lua as lq
from civ_mcp.lua.great_people import GREAT_WORK_UNIT_TYPES
from civ_mcp.narrate import narrate_units

lupa = pytest.importorskip("lupa.lua51")

FAKE = r"""
Locale = {Lookup = function(s) return s end}
Game = {GetLocalPlayer = function() return 0 end}
GameInfo = {
    Units = {[1] = {UnitType = UNIT_TYPE, Combat = 0, RangedCombat = 0}},
    GreatPersonClasses = setmetatable({}, {__call = function()
        local rows = {
            {GreatPersonClassType = "GREAT_PERSON_CLASS_WRITER", UnitType = "UNIT_GREAT_WRITER"},
            {GreatPersonClassType = "GREAT_PERSON_CLASS_ARTIST", UnitType = "UNIT_GREAT_ARTIST"},
            {GreatPersonClassType = "GREAT_PERSON_CLASS_MUSICIAN", UnitType = "UNIT_GREAT_MUSICIAN"},
            {GreatPersonClassType = "GREAT_PERSON_CLASS_SCIENTIST", UnitType = "UNIT_GREAT_SCIENTIST"},
        }
        local i = 0
        return function() i = i + 1; return rows[i] end
    end}),
    UnitCommands = {UNITCOMMAND_ACTIVATE_GREAT_PERSON = {Hash = 99}},
    GreatWorkSlotTypes = {},
}
local gp = {
    GetActionCharges = function() return CHARGES end,
    GetActivationHighlightPlots = function() return {} end,
}
local unit = {
    GetName = function() return "Goethe" end,
    GetX = function() return 4 end,
    GetY = function() return 4 end,
    GetType = function() return 1 end,
    GetGreatPerson = function() return gp end,
}
UnitManager = {
    GetUnit = function(_, idx) if idx == 7 then return unit end return nil end,
    CanStartCommand = function() return CAN, {Requirements = {"Must be on a district with a free slot"}} end,
    RequestCommand = function() end,
}
Players = {[0] = {GetCities = function() return {Members = function() return ipairs({}) end} end}}
"""


def _activate(unit_type: str, charges: int, can: bool = False) -> list[str]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    lua.globals().print = lambda *v: lines.append("\t".join(str(x) for x in v))
    lua.execute(f'UNIT_TYPE = "{unit_type}"; CHARGES = {charges}; CAN = {str(can).lower()}')
    lua.execute(FAKE)
    lua.execute(lq.build_activate_great_person(7))
    return lines


def _line(lines: list[str], prefix: str) -> str:
    return next(line for line in lines if line.startswith(prefix))


@pytest.mark.parametrize(
    "unit_type,cls",
    [
        ("UNIT_GREAT_WRITER", "WRITER"),
        ("UNIT_GREAT_ARTIST", "ARTIST"),
        ("UNIT_GREAT_MUSICIAN", "MUSICIAN"),
    ],
)
def test_refusal_for_a_work_class_says_works_left_not_charges(unit_type, cls):
    err = _line(_activate(unit_type, 0), "ERR:CANNOT_ACTIVATE|")
    assert (
        f"class=GREAT_PERSON_CLASS_{cls} at (4,4) works left: yes "
        "(the unit disappears when spent; one work per turn). Requirements: "
    ) in err
    assert "charges=" not in err


def test_refusal_for_other_great_people_keeps_the_charges_text():
    err = _line(_activate("UNIT_GREAT_SCIENTIST", 1), "ERR:CANNOT_ACTIVATE|")
    assert "class=GREAT_PERSON_CLASS_SCIENTIST at (4,4) charges=1. Requirements: " in err
    assert "works left" not in err


def test_success_for_a_work_class_says_more_works_if_still_there():
    lines = _activate("UNIT_GREAT_WRITER", 0, can=True)
    ok = _line(lines, "OK:GP_ACTIVATED|")
    assert ok == (
        "OK:GP_ACTIVATED|Goethe (UNIT_GREAT_WRITER) at 4,4. If it is still on the map "
        "next turn, it has more works (one per turn)."
    )
    assert "---END---" in lines


def test_success_for_other_great_people_is_unchanged():
    ok = _line(_activate("UNIT_GREAT_SCIENTIST", 2, can=True), "OK:GP_ACTIVATED|")
    assert ok.startswith("OK:GP_ACTIVATED|Goethe (UNIT_GREAT_SCIENTIST) at 4,4 charges_remaining=1")
    assert "works" not in ok


def test_work_classes_are_the_three_unit_types():
    assert GREAT_WORK_UNIT_TYPES == (
        "UNIT_GREAT_WRITER",
        "UNIT_GREAT_ARTIST",
        "UNIT_GREAT_MUSICIAN",
    )


def _unit(uid: int, utype: str, charges: int) -> lq.UnitInfo:
    return lq.UnitInfo(
        unit_id=uid,
        unit_index=uid % 65536,
        name=utype.removeprefix("UNIT_").replace("_", " ").title(),
        unit_type=utype,
        x=4,
        y=4,
        moves_remaining=4,
        max_moves=4,
        health=100,
        max_health=100,
        combat_strength=0,
        build_charges=charges,
    )


def test_unit_list_shows_works_left_for_work_classes_only():
    out = narrate_units(
        [
            _unit(1, "UNIT_GREAT_ARTIST", 3),
            _unit(2, "UNIT_GREAT_SCIENTIST", 0),
            _unit(3, "UNIT_BUILDER", 2),
        ]
    )
    artist, scientist, builder = out.splitlines()[1:4]
    assert "moves 4/4 works left [id:1" in artist and "charges:" not in artist
    assert "charges:" not in scientist and "works left" not in scientist
    assert "moves 4/4 charges:2 [id:3" in builder
