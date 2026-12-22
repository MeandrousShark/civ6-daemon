"""Spy travel names the real refusal, and the offensive missions match the game's OFFENSIVESPY set.

The game refuses travel only to an ally's city, so only a real ally is named as one. FOMENT_UNREST, LISTENING_POST and BREACH_DAM (on the Dam district) launch
like the other offensive missions.
"""

from __future__ import annotations

import re
import zlib
from pathlib import Path

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402
from civ_mcp.lua import espionage as esp  # noqa: E402

TRAVEL = esp._SPY_OP_HASHES["TRAVEL"]
FOMENT = esp._SPY_OP_HASHES["FOMENT_UNREST"]
BREACH = esp._SPY_OP_HASHES["BREACH_DAM"]
LISTEN = esp._SPY_OP_HASHES["LISTENING_POST"]

FAKE = r"""
Locale = {Lookup = function(s) return s end}
Game = {GetLocalPlayer = function() return 0 end}
UnitOperationTypes = {PARAM_X0 = "X0", PARAM_Y0 = "Y0"}
GameInfo = {
    Units = {[1] = {UnitType = "UNIT_SPY"}},
    Districts = {DISTRICT_SPACEPORT = {Index = 9}, DISTRICT_DAM = {Index = 12}, DISTRICT_CITY_CENTER = {Index = 1}},
    UnitOperations = setmetatable({}, {__call = function() return function() return nil end end}),
}
CAN = {}     -- CAN["hash@x,y"] = true when the game allows the order
REQ = {}
STATE = {}   -- STATE[player] = diplomatic state index (0 = allied)
CITIES = {}
function district(t, x, y)
    return {GetType = function() return t end, GetX = function() return x end, GetY = function() return y end}
end
function city(name, owner, dams)
    return {
        GetName = function() return name end,
        GetOwner = function() return owner end,
        GetDistricts = function()
            return {Members = function()
                local list = {}
                for _, d in ipairs(dams or {}) do list[#list + 1] = district(12, d[1], d[2]) end
                return ipairs(list)
            end}
        end,
    }
end
CityManager = {GetCityAt = function(x, y) return CITIES[x .. "," .. y] end}
function spy_from(id, x, y)
    return {
        GetType = function() return 1 end, GetX = function() return x end, GetY = function() return y end,
        GetName = function() return "Spy" end, GetID = function() return id end,
        GetExperience = function() return nil end, GetMovesRemaining = function() return 2 end,
        GetSpyOperation = function() return -1 end,
    }
end
MOVER = nil
OTHER = nil
UnitManager = {
    GetUnit = function(_, idx) if idx == 3 then return MOVER end return nil end,
    CanStartOperation = function(_, h, _2, p) return CAN[h .. "@" .. p.X0 .. "," .. p.Y0] == true end,
    RequestOperation = function(_, h, p) REQ[#REQ + 1] = h .. "@" .. p.X0 .. "," .. p.Y0 end,
}
Players = {
    [0] = {GetUnits = function()
        local list = {MOVER}
        if OTHER then list[#list + 1] = OTHER end
        return {Members = function() return ipairs(list) end}
    end},
    [1] = {GetDiplomaticAI = function() return {GetDiplomaticStateIndex = function() return STATE[1] end} end},
    [2] = {GetDiplomaticAI = function() return {GetDiplomaticStateIndex = function() return STATE[2] end} end},
}
"""

# The travel target, the spy's own tile, and the city tiles used by the stub
OSLO = (20, 20)
BERGEN = (14, 26)
CANBERRA = (12, 25)


def _world(
    *,
    owner_state: int = 2,
    mover: tuple[int, int] = CANBERRA,
    other: tuple[int, int] | None = None,
    dam: tuple[int, int] | None = None,
    dams: tuple[tuple[int, int], ...] = (),
    can: tuple[str, ...] = (),
):
    """A stub world: our spy, one foreign city owned by player 1 (Oslo, Bergen) and our Canberra.

    ``dam`` and ``dams`` give Canberra's Dam districts, in order.
    """
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    lua.globals().print = lambda *v: lines.append("\t".join(str(x) for x in v))
    lua.execute(FAKE)
    all_dams = ((dam,) if dam is not None else ()) + tuple(dams)
    dams_lua = "{" + ", ".join("{%d, %d}" % d for d in all_dams) + "}"
    lua.execute(
        f"""
MOVER = spy_from(3, {mover[0]}, {mover[1]})
STATE[1] = {owner_state}
CITIES["12,25"] = city("Canberra", 0, {dams_lua})
CITIES["20,20"] = city("Oslo", 1, nil)
CITIES["14,26"] = city("Bergen", 1, nil)
"""
    )
    if other is not None:
        lua.execute(f"OTHER = spy_from(4, {other[0]}, {other[1]})")
    for c in can:
        lua.execute(f'CAN["{c}"] = true')
    return lua, lines


def _requests(lua) -> list[str]:
    reqs = lua.eval("REQ")
    return [reqs[i] for i in range(1, len(reqs) + 1)]


def _refusal(lines: list[str]) -> str:
    return next(line for line in lines if line.startswith("ERR:"))


# --- travel refusals -----------------------------------------------------------------------


REFUSED = "ERR:CANNOT_TRAVEL|Cannot send spy to "


def test_travel_to_an_allys_city_names_the_alliance() -> None:
    lua, lines = _world(owner_state=0)
    lua.execute(lq.build_spy_travel(3, *OSLO))
    assert _requests(lua) == []
    assert _refusal(lines) == (
        REFUSED + "(20,20): it belongs to an ally. Any other city is a valid target."
    )


@pytest.mark.parametrize("other", [None, BERGEN])
def test_another_refusal_claims_no_rule(other: tuple[int, int] | None) -> None:
    lua, lines = _world(other=other, owner_state=2)
    lua.execute(lq.build_spy_travel(3, *BERGEN))
    assert _requests(lua) == []
    assert _refusal(lines).startswith(
        REFUSED + "(14,26): the game refused and gave no reason."
    )


def test_travel_to_a_tile_without_a_city_says_so() -> None:
    lua, lines = _world()
    lua.execute(lq.build_spy_travel(3, 1, 1))
    assert _refusal(lines) == REFUSED + "(1,1): there is no city on that tile."


def test_travel_into_a_city_with_one_of_our_spies_is_sent() -> None:
    lua, lines = _world(other=BERGEN, owner_state=2, can=(f"{TRAVEL}@14,26",))
    lua.execute(lq.build_spy_travel(3, *BERGEN))
    assert _requests(lua) == [f"{TRAVEL}@14,26"]


def test_an_allowed_travel_is_sent() -> None:
    lua, lines = _world(owner_state=2, can=(f"{TRAVEL}@20,20",))
    lua.execute(lq.build_spy_travel(3, *OSLO))
    assert _requests(lua) == [f"{TRAVEL}@20,20"]
    assert lines[0].startswith("OK:SPY_TRAVEL|")


# --- offensive missions -----------------------------------------------------------------------


def test_foment_unrest_launches_from_the_city_tile() -> None:
    lua, lines = _world(can=(f"{FOMENT}@12,25",))
    lua.execute(lq.build_spy_mission(3, "FOMENT_UNREST", 12, 25))
    assert _requests(lua) == [f"{FOMENT}@12,25"]
    assert lines[0] == "OK:SPY_MISSION|FOMENT_UNREST mission launched at (12,25)."


def test_listening_post_is_accepted_in_lowercase() -> None:
    lua, lines = _world(can=(f"{LISTEN}@12,25",))
    lua.execute(lq.build_spy_mission(3, "listening_post", 12, 25))
    assert _requests(lua) == [f"{LISTEN}@12,25"]
    assert lines[0].startswith("OK:SPY_MISSION|")


def test_breach_dam_targets_the_dam_district_tile() -> None:
    lua, lines = _world(dam=(13, 27), can=(f"{BREACH}@13,27",))
    lua.execute(lq.build_spy_mission(3, "BREACH_DAM", 12, 25))
    assert _requests(lua) == [f"{BREACH}@13,27"]
    assert lines[0].startswith("OK:SPY_MISSION|BREACH_DAM")


def test_breach_dam_is_refused_without_a_dam() -> None:
    lua, lines = _world(can=())
    lua.execute(lq.build_spy_mission(3, "BREACH_DAM", 12, 25))
    assert _requests(lua) == []
    assert _refusal(lines).startswith("ERR:CANNOT_MISSION|BREACH_DAM")


def test_unknown_mission_lists_the_new_offensive_missions() -> None:
    lua, lines = _world()
    lua.execute(lq.build_spy_mission(3, "NOPE", 12, 25))
    assert _requests(lua) == []
    assert (
        "FOMENT_UNREST" in lines[0]
        and "LISTENING_POST" in lines[0]
        and "BREACH_DAM" in lines[0]
    )


def test_listing_offers_the_new_missions_where_the_game_allows_them() -> None:
    lua, lines = _world(
        dam=(13, 27), can=(f"{FOMENT}@12,25", f"{LISTEN}@12,25", f"{BREACH}@13,27")
    )
    lua.execute(lq.build_get_spies_query())
    row = next(line for line in lines if line.startswith("3|"))
    ops = row.split("|")[9].split(",")
    assert "FOMENT_UNREST" in ops and "LISTENING_POST" in ops and "BREACH_DAM" in ops


DAMS = ((13, 27), (14, 28))


def test_breach_dam_launches_at_the_first_dam_the_game_accepts() -> None:
    lua, lines = _world(dams=DAMS, can=(f"{BREACH}@14,28",))
    lua.execute(lq.build_spy_mission(3, "BREACH_DAM", 12, 25))
    assert _requests(lua) == [f"{BREACH}@14,28"]
    assert lines[0].startswith("OK:SPY_MISSION|BREACH_DAM")


def test_breach_dam_refusal_says_no_dam_can_be_targeted_not_to_travel() -> None:
    lua, lines = _world(dams=DAMS, can=())
    lua.execute(lq.build_spy_mission(3, "BREACH_DAM", 12, 25))
    assert _requests(lua) == []
    assert _refusal(lines) == (
        "ERR:CANNOT_MISSION|BREACH_DAM: no Dam in the city at (12,25) can be targeted."
    )


def test_listing_offers_breach_dam_when_any_dam_is_accepted() -> None:
    lua, lines = _world(dams=DAMS, can=(f"{BREACH}@14,28",))
    lua.execute(lq.build_get_spies_query())
    row = next(line for line in lines if line.startswith("3|"))
    assert "BREACH_DAM" in row.split("|")[9].split(",")


def test_listing_omits_breach_dam_when_no_dam_is_accepted() -> None:
    lua, lines = _world(dams=DAMS, can=())
    lua.execute(lq.build_get_spies_query())
    row = next(line for line in lines if line.startswith("3|"))
    assert "BREACH_DAM" not in row.split("|")[9].split(",")


# --- Gain Sources gate, through GameState ----------------------------------------------------


class _SpyConn:
    def __init__(self, sources_lines: list[str]) -> None:
        self.sources_lines = sources_lines
        self.calls: list[str] = []

    async def execute_write(self, lua: str, timeout: float = 5.0) -> list[str]:
        self.calls.append(lua)
        if "GetSourceTurnsRemaining" in lua:
            return self.sources_lines
        return ["OK:SPY_MISSION|launched"]


def _launch(mission: str, sources_lines: list[str]) -> tuple[str, _SpyConn]:
    import asyncio

    from civ_mcp.game_state import GameState

    conn = _SpyConn(sources_lines)
    out = asyncio.run(GameState(conn).spy_mission(65562, mission, 12, 7))  # type: ignore[arg-type]
    return out, conn


def test_listening_post_launches_without_a_gain_sources_check() -> None:
    out, conn = _launch("LISTENING_POST", ["SOURCES|OK|0|Gaul"])
    assert out == "SPY_MISSION|launched"
    assert not any("GetSourceTurnsRemaining" in c for c in conn.calls)


def test_a_flagged_offensive_mission_still_needs_gain_sources() -> None:
    out, _ = _launch("FOMENT_UNREST", ["SOURCES|OK|0|Gaul"])
    assert out.startswith("Error: NO_SOURCES|No Gain Sources boost in Gaul yet.")


# --- hashes and the game's offensive set --------------------------------------------------------


def _game_hash(op: str) -> int:
    value = ~zlib.crc32(op.encode()) & 0xFFFFFFFF
    return value - (1 << 32) if value >= 1 << 31 else value


@pytest.mark.parametrize("name", ["FOMENT_UNREST", "BREACH_DAM", "LISTENING_POST"])
def test_new_missions_hash_like_the_game_names_its_operations(name: str) -> None:
    assert _game_hash(f"UNITOPERATION_SPY_{name}") == esp._SPY_OP_HASHES[name]


GAME_DIR = (
    Path.home() / ".local/share/Steam/steamapps/common/Sid Meier's Civilization VI"
)
OP_FILES = [
    GAME_DIR / "Base/Assets/Gameplay/Data/UnitOperations.xml",
    GAME_DIR / "DLC/Expansion2/Data/Expansion1_UnitOperations.xml",
    GAME_DIR / "DLC/Expansion2/Data/Expansion2_UnitOperations.xml",
]


@pytest.mark.skipif(
    not all(f.exists() for f in OP_FILES), reason="game data not installed"
)
def test_offensive_missions_match_the_game_offensive_spy_category() -> None:
    names: set[str] = set()
    for path in OP_FILES:
        text = path.read_text(encoding="utf-8")
        for row in re.findall(r'<Row [^>]*CategoryInUI="OFFENSIVESPY"[^>]*>', text):
            op = re.search(r'OperationType="UNITOPERATION_SPY_([A-Z_]+)"', row)
            if op:
                names.add(op.group(1))
    ours = set(esp._SPY_OP_HASHES) - {"TRAVEL", "COUNTERSPY"}
    assert names == ours


@pytest.mark.skipif(
    not all(f.exists() for f in OP_FILES), reason="game data not installed"
)
def test_only_the_offensive_flagged_missions_are_named_in_the_game_data() -> None:
    flagged: set[str] = set()
    for path in OP_FILES:
        text = path.read_text(encoding="utf-8")
        for row in re.findall(r"<Row [^>]*>", text):
            op = re.search(r'OperationType="UNITOPERATION_SPY_([A-Z_]+)"', row)
            if op and 'Offensive="true"' in row:
                flagged.add(op.group(1))
    assert flagged == {
        "FABRICATE_SCANDAL",
        "FOMENT_UNREST",
        "NEUTRALIZE_GOVERNOR",
        "BREACH_DAM",
    }
    assert "LISTENING_POST" not in flagged
