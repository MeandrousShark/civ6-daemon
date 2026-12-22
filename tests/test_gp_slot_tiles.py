"""Great-work GP activation: artists, writers and musicians list their free slots.

When the engine's activation highlights are empty (the artist case), the
activation error lists our districts and wonders with a free slot of the GP's
work type, or says there is none.
"""

from __future__ import annotations

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402
from civ_mcp.lua.great_people import _gp_class_lua, _slot_tiles_lua  # noqa: E402

# Slot types: 0 = ART, 1 = PALACE, 2 = WRITING, 3 = MUSIC
FAKE = r"""
Locale = {Lookup = function(s) return s end}
Game = {GetLocalPlayer = function() return 0 end}
GameInfo = {
    GreatWorkSlotTypes = {
        [0] = {GreatWorkSlotType = "GREATWORKSLOT_ART"},
        [1] = {GreatWorkSlotType = "GREATWORKSLOT_PALACE"},
        [2] = {GreatWorkSlotType = "GREATWORKSLOT_WRITING"},
        [3] = {GreatWorkSlotType = "GREATWORKSLOT_MUSIC"},
    },
    Districts = {
        DISTRICT_THEATER = {Index = 7, DistrictType = "DISTRICT_THEATER"},
    },
}
local classRows = {
    {GreatPersonClassType = "GREAT_PERSON_CLASS_ARTIST", UnitType = "UNIT_GREAT_ARTIST"},
    {GreatPersonClassType = "GREAT_PERSON_CLASS_WRITER", UnitType = "UNIT_GREAT_WRITER"},
    {GreatPersonClassType = "GREAT_PERSON_CLASS_SCIENTIST", UnitType = "UNIT_GREAT_SCIENTIST"},
}
GameInfo.GreatPersonClasses = setmetatable({}, {__call = function()
    local i = 0
    return function() i = i + 1; return classRows[i] end
end})
-- BLDGS[name] = {index, prereq, wonder, slots = {type,...}, filled = {[slot]=true}}
BLDGS = {
    BUILDING_MUSEUM_ART = {Index = 20, BuildingType = "BUILDING_MUSEUM_ART", PrereqDistrict = "DISTRICT_THEATER", IsWonder = false,
        slots = {0, 0}, filled = {[0] = true}},
    BUILDING_PALACE = {Index = 21, BuildingType = "BUILDING_PALACE", PrereqDistrict = nil, IsWonder = false,
        slots = {1}, filled = {}},
    BUILDING_PYRAMIDS = {Index = 22, BuildingType = "BUILDING_PYRAMIDS", PrereqDistrict = nil, IsWonder = true,
        slots = {0}, filled = {[0] = true}},
    BUILDING_AMPHITHEATER = {Index = 23, BuildingType = "BUILDING_AMPHITHEATER", PrereqDistrict = "DISTRICT_THEATER", IsWonder = false,
        slots = {}, filled = {}},
}
GameInfo.Buildings = setmetatable({}, {__call = function()
    local rows = {}
    for _, b in pairs(BLDGS) do table.insert(rows, b) end
    table.sort(rows, function(a, b) return a.Index < b.Index end)
    local i = 0
    return function() i = i + 1; return rows[i] end
end})
for name, b in pairs(BLDGS) do GameInfo.Buildings[name] = b end

local function building_api(owned)
    return {
        HasBuilding = function(_, idx)
            for _, b in pairs(BLDGS) do
                if b.Index == idx then return owned[b.BuildingType] == true end
            end
            return false
        end,
        GetNumGreatWorkSlots = function(_, idx)
            for _, b in pairs(BLDGS) do if b.Index == idx then return #b.slots end end
            return 0
        end,
        GetGreatWorkSlotType = function(_, idx, s)
            for _, b in pairs(BLDGS) do if b.Index == idx then return b.slots[s + 1] end end
        end,
        GetGreatWorkInSlot = function(_, idx, s)
            for _, b in pairs(BLDGS) do
                if b.Index == idx then return b.filled[s] and 5 or -1 end
            end
            return -1
        end,
    }
end

theater = {GetX = function() return 40 end, GetY = function() return 22 end}
function city(name, owned, x, y, districts)
    return {
        GetName = function() return name end,
        GetX = function() return x end,
        GetY = function() return y end,
        GetBuildings = function() return building_api(owned) end,
        GetDistricts = function()
            return {GetDistrict = function(_, idx)
                if districts[idx] then return theater end
                return nil
            end}
        end,
    }
end

CITIES = {}
Players = {[0] = {GetCities = function()
    return {Members = function()
        local i = 0
        return function()
            i = i + 1
            if CITIES[i] then return i, CITIES[i] end
        end
    end}
end}}
"""


def _note(cities_setup: str, gp_class: str) -> str:
    """slotNote after the class lookup and the snippet run against the fake cities."""
    unit_type = gp_class.replace("GREAT_PERSON_CLASS_", "UNIT_GREAT_")
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lua.execute(FAKE)
    lua.execute(cities_setup)
    lua.execute(f'uInfo = {{UnitType = "{unit_type}"}}; me = 0')
    lua.execute(
        "function runSlotSnippet()\n"
        + _gp_class_lua()
        + _slot_tiles_lua()
        + "\nreturn slotNote\nend"
    )
    return lua.eval("runSlotSnippet()")


ONE_CITY = """
CITIES = {city("Delhi", {BUILDING_MUSEUM_ART = true, BUILDING_PALACE = true}, 19, 32, {[7] = true})}
"""


def test_artist_gets_the_theater_with_a_free_art_slot():
    note = _note(ONE_CITY, "GREAT_PERSON_CLASS_ARTIST")
    assert note.startswith(" Free ART slot tiles: ")
    assert "40,22=DISTRICT_THEATER BUILDING_MUSEUM_ART (Delhi: 1 free ART)" in note


def test_palace_slot_counts_for_an_artist():
    note = _note(ONE_CITY, "GREAT_PERSON_CLASS_ARTIST")
    assert "19,32=CITY_CENTER BUILDING_PALACE (Delhi: 1 free ART)" in note


def test_wonder_with_a_free_slot_is_named_without_a_tile():
    setup = """
BLDGS.BUILDING_PYRAMIDS.filled = {}
CITIES = {city("Delhi", {BUILDING_PYRAMIDS = true}, 19, 32, {})}
"""
    note = _note(setup, "GREAT_PERSON_CLASS_ARTIST")
    assert "BUILDING_PYRAMIDS in Delhi (wonder, tile not readable; 1 free ART)" in note


def test_full_slots_say_so():
    setup = """
CITIES = {city("Delhi", {BUILDING_MUSEUM_ART = true, BUILDING_PYRAMIDS = true}, 19, 32, {[7] = true})}
BLDGS.BUILDING_MUSEUM_ART.filled = {[0] = true, [1] = true}
"""
    note = _note(setup, "GREAT_PERSON_CLASS_ARTIST")
    assert note == " No free ART or PALACE slot in any of our districts or wonders."


def test_writer_looks_at_writing_slots_only():
    note = _note(ONE_CITY, "GREAT_PERSON_CLASS_WRITER")
    # the museum's ART slot is the wrong type; only the palace (any type) is free
    assert "19,32=CITY_CENTER BUILDING_PALACE (Delhi: 1 free WRITING)" in note
    assert "DISTRICT_THEATER BUILDING_MUSEUM_ART" not in note


def test_classes_without_slots_get_no_note():
    assert _note(ONE_CITY, "GREAT_PERSON_CLASS_SCIENTIST") == ""


def test_non_great_person_unit_resolves_to_no_class():
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lua.execute(FAKE)
    lua.execute('uInfo = {UnitType = "UNIT_WARRIOR"}')
    lua.execute(
        "function resolveClass()\n" + _gp_class_lua() + "\nreturn gpClassName\nend"
    )
    assert lua.eval("resolveClass()") == ""


def test_class_resolves_from_the_class_table():
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lua.execute(FAKE)
    lua.execute('uInfo = {UnitType = "UNIT_GREAT_ARTIST"}')
    lua.execute(
        "function resolveClass()\n" + _gp_class_lua() + "\nreturn gpClassName\nend"
    )
    assert lua.eval("resolveClass()") == "GREAT_PERSON_CLASS_ARTIST"


def test_listing_is_capped():
    cities = ", ".join(
        f'city("C{i}", {{BUILDING_MUSEUM_ART = true}}, {i}, 1, {{[7] = true}})'
        for i in range(8)
    )
    note = _note(f"CITIES = {{{cities}}}", "GREAT_PERSON_CLASS_ARTIST")
    assert note.count("(C") == 6


def test_activation_script_compiles():
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lua.globals().src = lq.build_activate_great_person(5)
    lua.execute("compiled, err = loadstring(src)")
    assert lua.eval("compiled ~= nil"), lua.eval("tostring(err)")
