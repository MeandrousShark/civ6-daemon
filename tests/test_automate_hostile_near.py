"""automate is refused while visible hostile military (at war or barbarian) is within 4 tiles; the refusal lists them."""

from __future__ import annotations

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402

SCOUT, WARRIOR, SPEARMAN, APOSTLE = 0, 1, 2, 3

FAKE = r"""
Game = {GetLocalPlayer = function() return 0 end}
GameInfo = {
    Units = {
        [0] = {UnitType = "UNIT_SCOUT", Combat = 0, RangedCombat = 0, Domain = "DOMAIN_LAND"},
        [1] = {UnitType = "UNIT_WARRIOR", Combat = 20, RangedCombat = 0, Domain = "DOMAIN_LAND"},
        [2] = {UnitType = "UNIT_SPEARMAN", Combat = 25, RangedCombat = 0, Domain = "DOMAIN_LAND"},
        [3] = {UnitType = "UNIT_APOSTLE", Combat = 0, RangedCombat = 0, Domain = "DOMAIN_LAND", ReligiousStrength = 60},
    },
    UnitOperations = {UNITOPERATION_AUTOMATE_EXPLORE = {Hash = 99}},
}
Locale = {Lookup = function(s) return s end}
PlayerConfigurations = {}
function mkUnit(x, y, owner, typ)
    return {
        GetX = function() return x end, GetY = function() return y end,
        GetOwner = function() return owner end, GetType = function() return typ end,
        GetID = function() return x * 1000 + y end,
        GetComponentID = function() return 1 end,
    }
end
ALL_UNITS = {mkUnit(10, 10, 0, 0)}
local function ownedBy(pid)
    local out = {}
    for _, u in ipairs(ALL_UNITS) do
        if u:GetOwner() == pid then out[#out + 1] = u end
    end
    return out
end
local function playerStub(pid)
    return {
        IsAlive = function() return true end,
        GetUnits = function() return {Members = function() return ipairs(ownedBy(pid)) end} end,
        GetDiplomacy = function()
            return {IsAtWarWith = function(_, o) return WAR[o] == true end}
        end,
    }
end
Players = {}
for _, pid in ipairs({0, 2, 63}) do Players[pid] = playerStub(pid) end
PlayersVisibility = {[0] = {IsVisible = function(_, x, y) return not HIDDEN[x .. "," .. y] end}}
Map = {GetPlotDistance = function(x1, y1, x2, y2)
    return math.max(math.abs(x1 - x2), math.abs(y1 - y2))
end}
UnitManager = {
    GetUnit = function() return ALL_UNITS[1] end,
    CanStartOperation = function() return true end,
    RequestOperation = function(_, op) REQ[#REQ + 1] = op end,
}
"""


def _run(
    others: list[tuple[int, int, int, int]],
    *,
    war: tuple[int, ...] = (),
    hidden: tuple[tuple[int, int], ...] = (),
    extra_lua: str = "",
) -> tuple[list[str], list[str]]:
    """others are (x, y, owner, type) units; war lists the owners we are at war with."""
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    lua.execute("REQ = {}; WAR = {" + ", ".join(f"[{w}] = true" for w in war) + "}")
    lua.execute(
        "HIDDEN = {" + ", ".join(f'["{x},{y}"] = true' for x, y in hidden) + "}"
    )
    lua.execute(FAKE)
    if extra_lua:
        lua.execute(extra_lua)
    for x, y, owner, typ in others:
        lua.execute(f"ALL_UNITS[#ALL_UNITS + 1] = mkUnit({x}, {y}, {owner}, {typ})")
    lua.execute(lq.build_automate_explore(1))
    req = lua.globals().REQ
    return lines, [req[i] for i in range(1, len(req) + 1)]


def test_visible_barbarian_warrior_within_four_tiles_refuses_and_is_named() -> None:
    lines, requests = _run([(13, 10, 63, WARRIOR)])
    assert requests == []
    assert (
        "ERR:HOSTILE_NEAR|Not automated: hostile military within 4 tiles "
        "(UNIT_WARRIOR at (13,10)). Auto-explore walks into them; move this unit by hand."
    ) in lines


def test_every_hostile_in_range_is_listed() -> None:
    lines, _ = _run([(13, 10, 63, WARRIOR), (10, 7, 2, SPEARMAN)], war=(2,))
    refusal = next(l for l in lines if l.startswith("ERR:HOSTILE_NEAR|"))
    assert "UNIT_WARRIOR at (13,10)" in refusal
    assert "UNIT_SPEARMAN at (10,7)" in refusal


def test_hostile_five_tiles_away_does_not_block_automation() -> None:
    lines, requests = _run([(15, 10, 63, WARRIOR)])
    assert requests == [99]
    assert "OK:AUTOMATED|10,10" in lines


def test_hostile_we_cannot_see_does_not_block_automation() -> None:
    lines, requests = _run([(13, 10, 63, WARRIOR)], hidden=((13, 10),))
    assert requests == [99]


def test_civ_at_peace_does_not_block_automation() -> None:
    lines, requests = _run([(12, 10, 2, SPEARMAN)], war=())
    assert requests == [99]


def test_religious_unit_of_a_civ_at_war_does_not_block_automation() -> None:
    lines, requests = _run([(12, 10, 2, APOSTLE)], war=(2,))
    assert requests == [99]


def test_civilian_unit_at_war_does_not_block_automation() -> None:
    lines, requests = _run([(12, 10, 2, SCOUT)], war=(2,))
    assert requests == [99]


# Distance overrides: the test map is 74 wide and wraps east to west; hex distance is not a square box
WRAP_DISTANCE = """
Map.GetPlotDistance = function(x1, y1, x2, y2)
    local dx = math.abs(x1 - x2)
    if dx > 37 then dx = 74 - dx end
    return math.max(dx, math.abs(y1 - y2))
end
ALL_UNITS[1] = mkUnit(1, 10, 0, 0)
"""
HEX_DISTANCE = """
Map.GetPlotDistance = function(x1, y1, x2, y2)
    local dq, dr = x2 - x1, y2 - y1
    return math.max(math.abs(dq), math.abs(dr), math.abs(dq + dr))
end
"""


def test_hostile_across_the_map_seam_within_four_tiles_blocks_automation() -> None:
    # (72,10) is 3 tiles from (1,10) across the wrap, but 71 tiles by raw coordinates
    lines, requests = _run([(72, 10, 63, WARRIOR)], extra_lua=WRAP_DISTANCE)
    assert requests == []
    assert (
        "ERR:HOSTILE_NEAR|Not automated: hostile military within 4 tiles (UNIT_WARRIOR at (72,10))"
        in lines[0]
    )


def test_box_corner_outside_four_hex_tiles_does_not_block_automation() -> None:
    # (14,14) is inside the old 4-square box around (10,10) but 8 hex tiles away
    lines, requests = _run([(14, 14, 63, WARRIOR)], extra_lua=HEX_DISTANCE)
    assert requests == [99]


def test_hostile_exactly_four_hex_tiles_away_blocks_automation() -> None:
    lines, requests = _run([(14, 10, 63, WARRIOR)], extra_lua=HEX_DISTANCE)
    assert requests == []
    assert "UNIT_WARRIOR at (14,10)" in lines[0]
