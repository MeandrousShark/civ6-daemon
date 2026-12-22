"""unit_action move refuses to leave a city's last land garrison while a hostile unit is within 2 tiles.

leave_city_empty=True skips the check. Civilians, naval units, field units and unreadable state never block.
"""

from __future__ import annotations

import asyncio

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402

WARRIOR, ARCHER, BUILDER, GALLEY, FRIGATE = 0, 1, 2, 3, 4
BARBARIANS = 63
AT_WAR_CIV = 2
PEACE_CIV = 3
TARGET = (41, 10)
CITY = (40, 10)

WORLD = r"""
Game = {GetLocalPlayer = function() return 0 end}
GameInfo = {Units = {
    [0] = {UnitType = "UNIT_WARRIOR", Combat = 20, RangedCombat = 0, Domain = "DOMAIN_LAND", FormationClass = "FORMATION_CLASS_LAND_COMBAT"},
    [1] = {UnitType = "UNIT_ARCHER", Combat = 0, RangedCombat = 15, Domain = "DOMAIN_LAND", FormationClass = "FORMATION_CLASS_LAND_COMBAT"},
    [2] = {UnitType = "UNIT_BUILDER", Combat = 0, RangedCombat = 0, Domain = "DOMAIN_LAND", FormationClass = "FORMATION_CLASS_CIVILIAN"},
    [3] = {UnitType = "UNIT_GALLEY", Combat = 0, RangedCombat = 0, Domain = "DOMAIN_SEA", FormationClass = "FORMATION_CLASS_NAVAL"},
    [4] = {UnitType = "UNIT_FRIGATE", Combat = 50, RangedCombat = 75, Domain = "DOMAIN_SEA", FormationClass = "FORMATION_CLASS_NAVAL"},
}}
UnitOperationTypes = {PARAM_X = "x", PARAM_Y = "y", PARAM_MODIFIERS = "m", MOVE_TO = "mv"}
UnitOperationMoveModifiers = {ATTACK = 1}
Locale = {Lookup = function(s) return s end}
PlayerConfigurations = {}

local function mkUnit(owner, t, x, y, id)
    return {
        GetOwner = function() return owner end,
        GetType = function() return t end,
        GetX = function() return x end,
        GetY = function() return y end,
        GetID = function() return id end,
        GetComponentID = function() return id end,
        GetMovesRemaining = function() return 2 end,
        GetMaxDamage = function() return 100 end,
        GetDamage = function() return 0 end,
    }
end
local function listOf(items)
    return {Members = function()
        local i = 0
        return function()
            i = i + 1
            if items[i] then return i, items[i] end
            return nil
        end
    end}
end

local ME = mkUnit(0, MOVER_TYPE, MOVER_X, MOVER_Y, 1)
local OUR = {ME}
if HAS_GARRISON then OUR[#OUR + 1] = mkUnit(0, GARRISON_TYPE, 40, 10, 2) end
local HOSTILE = mkUnit(HOSTILE_OWNER, HOSTILE_TYPE, HOSTILE_X, HOSTILE_Y, 3)
HOSTILE_UNIT = HOSTILE
local PLAYER_UNITS = {[0] = OUR, [3] = {mkUnit(3, 0, 38, 10, 4)}}
PLAYER_UNITS[HOSTILE_OWNER] = {HOSTILE}
local CITY = {GetX = function() return 40 end, GetY = function() return 10 end, GetName = function() return "Gamla" end}
local CITIES = {[0] = {CITY}}
Players = {}
for pid = 0, 63 do
    Players[pid] = {
        IsAlive = function() return PLAYER_UNITS[pid] ~= nil end,
        GetUnits = function() return listOf(PLAYER_UNITS[pid] or {}) end,
        GetCities = function() return listOf(CITIES[pid] or {}) end,
        GetDiplomacy = function()
            return {IsAtWarWith = function(_, owner) return owner == 2 or owner == 63 end}
        end,
    }
end
UnitManager = {
    GetUnit = function() return ME end,
    CanStartOperation = function() return true end,
    GetMoveToPath = function() return {1041} end,
    RequestOperation = function(_, op) REQ[#REQ + 1] = op end,
}
local function plotAt(x, y)
    return {
        GetX = function() return x end,
        GetY = function() return y end,
        GetIndex = function() return y * 100 + x end,
        IsWater = function() return false end,
        IsLake = function() return false end,
        GetOwner = function() return -1 end,
        GetDistrictType = function() return -1 end,
    }
end
local function hexDist(x1, y1, x2, y2)
    local dx, dy = x2 - x1, y2 - y1
    return math.max(math.abs(dx), math.abs(dy), math.abs(dx + dy))
end
Map = {
    GetPlotDistance = hexDist,
    GetUnitsAt = function() return nil end,
    GetPlot = plotAt,
    GetPlotByIndex = function(i) return plotAt(i % 100, math.floor(i / 100)) end,
}
if NO_VIS then
    PlayersVisibility = nil
else
    PlayersVisibility = {[0] = {IsVisible = function(_, x, y)
        return not (HIDDEN and x == HOSTILE_X and y == HOSTILE_Y)
    end}}
end
"""


def _run(
    mover: int = WARRIOR,
    *,
    mover_xy: tuple[int, int] = CITY,
    garrison: bool = False,
    hostile: int = GALLEY,
    hostile_owner: int = BARBARIANS,
    hostile_xy: tuple[int, int] = (42, 10),
    hidden: bool = False,
    no_vis: bool = False,
    leave_city_empty: bool = False,
    hostile_on_target: bool = False,
) -> tuple[list[str], list[str]]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    g.MOVER_TYPE = mover
    g.MOVER_X, g.MOVER_Y = mover_xy
    g.HAS_GARRISON = garrison
    g.GARRISON_TYPE = ARCHER
    g.HOSTILE_TYPE = hostile
    g.HOSTILE_OWNER = hostile_owner
    g.HOSTILE_X, g.HOSTILE_Y = hostile_xy
    g.HIDDEN = hidden
    g.NO_VIS = no_vis
    lua.execute("REQ = {}")
    lua.execute(WORLD)
    if hostile_on_target:
        lua.execute(
            "Units = {GetUnitsInPlot = function(p) if p:GetX() == HOSTILE_X and p:GetY() == HOSTILE_Y then return {HOSTILE_UNIT} end return {} end}"
        )
    lua.execute(lq.build_move_unit(1, TARGET[0], TARGET[1], False, leave_city_empty))
    req = lua.globals().REQ
    return lines, [req[i] for i in range(1, len(req) + 1)]


@pytest.mark.parametrize(
    "owner, hostile_type, enemy",
    [(BARBARIANS, GALLEY, "UNIT_GALLEY"), (AT_WAR_CIV, ARCHER, "UNIT_ARCHER")],
)
def test_last_garrison_leaving_with_a_hostile_two_tiles_away_is_refused(
    owner: int, hostile_type: int, enemy: str
) -> None:
    lines, requests = _run(WARRIOR, hostile=hostile_type, hostile_owner=owner)
    assert requests == []
    assert lines[0] == (
        f"ERR:CITY_LEFT_EMPTY|Moving UNIT_WARRIOR leaves Gamla with no garrison while {enemy} is 2 tiles away. "
        "Units cannot stack in a city: swap in the same turn (this move with leave_city_empty=true, then the replacement in before end_turn)."
    )


def test_a_second_land_military_unit_in_the_city_lets_the_last_one_leave() -> None:
    lines, requests = _run(WARRIOR, garrison=True)
    assert requests == ["mv"]
    assert not any(line.startswith("ERR:CITY_LEFT_EMPTY") for line in lines)


def test_hostile_three_tiles_away_does_not_block() -> None:
    lines, requests = _run(WARRIOR, hostile_xy=(43, 10))
    assert requests == ["mv"]


def test_peaceful_civ_unit_within_two_tiles_does_not_block() -> None:
    lines, requests = _run(
        WARRIOR, hostile=ARCHER, hostile_owner=PEACE_CIV, hostile_xy=(42, 10)
    )
    assert requests == ["mv"]


def test_hostile_within_two_tiles_that_we_cannot_see_does_not_block() -> None:
    lines, requests = _run(WARRIOR, hidden=True)
    assert requests == ["mv"]


def test_unreadable_visibility_never_blocks_the_move() -> None:
    lines, requests = _run(WARRIOR, no_vis=True)
    assert requests == ["mv"]


def test_leave_city_empty_skips_the_check() -> None:
    lines, requests = _run(WARRIOR, leave_city_empty=True)
    assert requests == ["mv"]
    assert not any(line.startswith("ERR:CITY_LEFT_EMPTY") for line in lines)


def test_civilian_leaving_a_city_with_a_hostile_nearby_is_never_refused() -> None:
    lines, requests = _run(BUILDER)
    assert requests == ["mv"]


def test_naval_unit_leaving_a_city_with_a_hostile_nearby_is_never_refused() -> None:
    lines, requests = _run(FRIGATE)
    assert requests == ["mv"]


def test_military_unit_outside_a_city_is_not_refused() -> None:
    lines, requests = _run(WARRIOR, mover_xy=(40, 11))
    assert requests == ["mv"]


def test_unit_action_forwards_leave_city_empty_to_the_move(monkeypatch) -> None:
    from civ_mcp import server

    calls: list[tuple[int, int, int, bool, bool]] = []

    class _Game:
        async def move_unit(
            self,
            unit_index: int,
            target_x: int,
            target_y: int,
            allow_embark: bool = False,
            leave_city_empty: bool = False,
        ) -> str:
            calls.append(
                (unit_index, target_x, target_y, allow_embark, leave_city_empty)
            )
            return "OK:MOVING_TO|41,10"

    class _Camera:
        def push(self, x: int, y: int, label: str) -> None:
            pass

    async def _logged(ctx, name, params, run):
        return await run()

    monkeypatch.setattr(server, "_get_game", lambda ctx: _Game())
    monkeypatch.setattr(server, "_get_camera", lambda ctx: _Camera())
    monkeypatch.setattr(server, "_logged", _logged)
    asyncio.run(server.unit_action(None, 65562, "move", target_x=41, target_y=10))
    asyncio.run(
        server.unit_action(
            None, 65562, "move", target_x=41, target_y=10, leave_city_empty=True
        )
    )
    assert calls == [(26, 41, 10, False, False), (26, 41, 10, False, True)]


def test_cli_string_values_coerce_leave_city_empty_to_bool() -> None:
    from civ_mcp import server
    from civ_mcp.scripting.daemon import coerce_params

    raw = {"unit_id": "65562", "action": "move", "target_x": "41", "target_y": "10"}
    assert (
        coerce_params(server.unit_action, {**raw, "leave_city_empty": "true"})[
            "leave_city_empty"
        ]
        is True
    )
    assert (
        coerce_params(server.unit_action, {**raw, "leave_city_empty": "false"})[
            "leave_city_empty"
        ]
        is False
    )
    assert "leave_city_empty" not in coerce_params(server.unit_action, raw)


def test_attacking_a_hostile_from_the_city_is_not_refused() -> None:
    lines, requests = _run(WARRIOR, hostile_xy=TARGET, hostile_on_target=True)
    assert requests == ["mv"]
    assert not any("CITY_LEFT_EMPTY" in line for line in lines)
