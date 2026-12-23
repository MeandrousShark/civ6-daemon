"""Gain Sources boost in a city, checked before an offensive spy mission (InGame context).

The boost is the game's own per-city count: EspionageOverview.lua and
EspionageChooser.lua read Players[me]:GetDiplomacy():GetSourceTurnsRemaining(city).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from civ_mcp.lua._helpers import SENTINEL

# Missions that don't depend on a Gain Sources boost in the target city. LISTENING_POST has
# no Offensive flag in the game data; the other unflagged missions are still gated.
# FABRICATE_SCANDAL only targets city-states, where the game doesn't offer GAIN_SOURCES.
NO_SOURCES_NEEDED = frozenset(
    {"TRAVEL", "COUNTERSPY", "GAIN_SOURCES", "LISTENING_POST", "FABRICATE_SCANDAL"}
)


@dataclass
class CitySources:
    status: (
        str  # "OK" (turns known), "NONE" (no city at the tile), "UNKNOWN" (call failed)
    )
    turns: int = 0
    city: str = ""
    unreadable: str = ""  # with UNKNOWN: "city" (which city is at the tile), "owner" (the district's city), "boost" (turns left)


def build_city_sources_query(target_x: int, target_y: int) -> str:
    """InGame: the Gain Sources turns left in the city a mission at this tile targets.

    A tile with no city of its own is checked for a district: the district's owning city
    is the one whose boost counts. A lookup that fails or returns nothing readable is
    UNKNOWN, never NONE.
    """
    x, y = int(target_x), int(target_y)
    return f"""
local city = nil
local unknown = nil
local okC, cityAt = pcall(function() return CityManager.GetCityAt({x}, {y}) end)
if not okC then
    unknown = "city"
elseif cityAt ~= nil then
    city = cityAt
else
    local okD, d = pcall(function() return CityManager.GetDistrictAt(Map.GetPlot({x}, {y})) end)
    if not okD then
        unknown = "owner"
    elseif d ~= nil then
        local okO, owner = pcall(function() return d:GetCity() end)
        if okO and owner ~= nil then
            city = owner
        else
            unknown = "owner"
        end
    end
end
if city ~= nil then
    local okN, name = pcall(function() return (Locale.Lookup(city:GetName()):gsub("|", "/")) end)
    if not okN then
        print("SOURCES|UNKNOWN|0||city")
    else
        local ok, turns = pcall(function() return Players[Game.GetLocalPlayer()]:GetDiplomacy():GetSourceTurnsRemaining(city) end)
        if ok and turns ~= nil then
            print("SOURCES|OK|" .. tostring(turns) .. "|" .. name)
        else
            print("SOURCES|UNKNOWN|0|" .. name .. "|boost")
        end
    end
elseif unknown ~= nil then
    print("SOURCES|UNKNOWN|0||" .. unknown)
else
    print("SOURCES|NONE|")
end
print("{SENTINEL}")
"""


def parse_city_sources(lines: list[str]) -> CitySources:
    for line in lines:
        if line.startswith("SOURCES|"):
            parts = line.split("|")
            status = parts[1] if len(parts) > 1 else "UNKNOWN"
            city = parts[3] if len(parts) >= 4 else ""
            if status == "OK" and len(parts) >= 4:
                try:
                    turns = float(parts[2])
                except ValueError:
                    return CitySources("UNKNOWN", 0, city, "boost")
                if not math.isfinite(turns):
                    return CitySources("UNKNOWN", 0, city, "boost")
                return CitySources("OK", int(turns), city)
            if status == "NONE":
                return CitySources("NONE")
            unreadable = parts[4] if len(parts) >= 5 else ""
            return CitySources("UNKNOWN", 0, city, unreadable)
    return CitySources("UNKNOWN")
