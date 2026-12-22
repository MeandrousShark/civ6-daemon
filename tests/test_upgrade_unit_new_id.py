"""upgrade_unit reports the new unit id and its moves: an upgrade gives the unit a new id on the same tile."""

from __future__ import annotations

import asyncio

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402
from civ_mcp.game_state import GameState  # noqa: E402

MUSKETMAN, RIFLEMAN = 5, 6  # type indexes in the fake GameInfo.Units below
FAKE = r"""
Game = {GetLocalPlayer = function() return 0 end}
GameInfo = {
    Units = {
        [5] = {UnitType = "UNIT_MUSKETMAN", UpgradeUnitCollection = {{UpgradeUnit = "UNIT_RIFLEMAN"}}},
        [6] = {UnitType = "UNIT_RIFLEMAN", UpgradeUnitCollection = {}},
    },
}
Locale = {Lookup = function(s) return s end}
UnitCommandTypes = {UPGRADE = 9}
local unit = {
    GetX = function() return 5 end, GetY = function() return 6 end,
    GetID = function() return 17694746 end,
    GetType = function() return 5 end,
    GetUpgradeCost = function() return 0 end,
}
local others = {}
for _, u in ipairs(OTHER_UNITS) do
    others[#others + 1] = {
        GetX = function() return u.x end, GetY = function() return u.y end,
        GetID = function() return u.id end,
        GetType = function() return u.type end,
    }
end
Players = {
    [0] = {
        GetUnits = function()
            return {Members = function() return ipairs(others) end}
        end,
        GetTreasury = function() return {GetGoldBalance = function() return 0 end} end,
    },
}
UnitManager = {
    GetUnit = function() return unit end,
    CanStartCommand = function() return CAN_UPGRADE, {} end,
    RequestCommand = function(_, cmd, params) REQ[#REQ + 1] = cmd end,
}
"""


def _build(others: list[dict]) -> tuple[list[str], int]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    g.CAN_UPGRADE = True
    g.OTHER_UNITS = (
        lua.table(*[lua.table_from(o) for o in others]) if others else lua.table()
    )
    lua.execute("REQ = {}")
    lua.execute(FAKE)
    lua.execute(lq.build_upgrade_unit(1))
    return lines, len(lua.globals().REQ)


def test_upgrade_lists_the_new_type_already_on_the_tile_before_requesting() -> None:
    lines, requests = _build([])
    assert requests == 1
    assert "UPGRADE_BEFORE|5|6|17694746|UNIT_RIFLEMAN|" in lines
    assert lines[-2] == "OK:UPGRADED|UNIT_MUSKETMAN -> UNIT_RIFLEMAN"


def test_upgrade_before_list_excludes_nothing_and_keeps_existing_riflemen() -> None:
    lines, _ = _build([{"x": 5, "y": 6, "id": 99, "type": RIFLEMAN}])
    assert "UPGRADE_BEFORE|5|6|17694746|UNIT_RIFLEMAN|99" in lines


def test_upgrade_before_list_ignores_other_tiles_and_types() -> None:
    lines, _ = _build(
        [
            {"x": 4, "y": 6, "id": 98, "type": RIFLEMAN},
            {"x": 5, "y": 6, "id": 97, "type": MUSKETMAN},
        ]
    )
    assert "UPGRADE_BEFORE|5|6|17694746|UNIT_RIFLEMAN|" in lines


def test_parse_upgrade_before() -> None:
    before = lq.parse_upgrade_before(
        ["noise", "UPGRADE_BEFORE|5|6|17694746|UNIT_RIFLEMAN|99,100"]
    )
    assert before == (5, 6, 17694746, "UNIT_RIFLEMAN", frozenset({99, 100}))
    assert lq.parse_upgrade_before(["OK:UPGRADED|A -> B"]) is None


def test_readback_is_scoped_to_the_tile_and_type() -> None:
    src = lq.build_upgrade_readback(5, 6, "UNIT_RIFLEMAN")
    assert "m:GetX() == 5 and m:GetY() == 6" in src
    assert 'mi.UnitType == "UNIT_RIFLEMAN"' in src
    assert lq.parse_upgraded_units(["UPGRADED_UNIT|17694999|0|5,6", "junk"]) == [
        (17694999, 0)
    ]


def test_readback_rejects_a_bad_type_name() -> None:
    with pytest.raises(ValueError):
        lq.build_upgrade_readback(5, 6, 'UNIT"; os.exit()')


# ---------------------------------------------------------------------------
# GameState: report the new id and moves
# ---------------------------------------------------------------------------


class _Conn:
    def __init__(self, upgrade_lines: list[str], readbacks: list[list[str]]):
        self.upgrade_lines = upgrade_lines
        self.readbacks = readbacks
        self.readback_calls = 0

    async def execute_write(self, lua: str, timeout: float = 5.0):
        if "UPGRADED_UNIT|" in lua:
            idx = min(self.readback_calls, len(self.readbacks) - 1)
            self.readback_calls += 1
            return self.readbacks[idx]
        return self.upgrade_lines


@pytest.fixture
def no_sleep(monkeypatch):
    async def fast(_s):
        return None

    monkeypatch.setattr(asyncio, "sleep", fast)


UPGRADED = [
    "UPGRADE_BEFORE|5|6|17694746|UNIT_RIFLEMAN|",
    "OK:UPGRADED|UNIT_MUSKETMAN -> UNIT_RIFLEMAN",
]


def test_upgrade_reports_the_new_id_and_its_moves(no_sleep) -> None:
    conn = _Conn(UPGRADED, [["UPGRADED_UNIT|17694999|0|5,6"]])
    out = asyncio.run(GameState(conn).upgrade_unit(17694746))  # type: ignore[arg-type]
    assert out == "UPGRADED|UNIT_MUSKETMAN -> UNIT_RIFLEMAN|new_id:17694999|moves:0"


def test_upgrade_ignores_riflemen_that_were_already_on_the_tile(no_sleep) -> None:
    conn = _Conn(
        [
            "UPGRADE_BEFORE|5|6|17694746|UNIT_RIFLEMAN|99",
            "OK:UPGRADED|UNIT_MUSKETMAN -> UNIT_RIFLEMAN",
        ],
        [
            ["UPGRADED_UNIT|99|2|5,6"],
            ["UPGRADED_UNIT|99|2|5,6", "UPGRADED_UNIT|17694999|0|5,6"],
        ],
    )
    out = asyncio.run(GameState(conn).upgrade_unit(17694746))  # type: ignore[arg-type]
    assert "new_id:17694999|moves:0" in out


def test_upgrade_keeps_the_id_when_the_game_reuses_it(no_sleep) -> None:
    conn = _Conn(UPGRADED, [["UPGRADED_UNIT|17694746|1|5,6"]])
    out = asyncio.run(GameState(conn).upgrade_unit(17694746))  # type: ignore[arg-type]
    assert out.endswith("new_id:17694746|moves:1")


def test_upgrade_says_when_the_new_unit_is_not_found(no_sleep) -> None:
    conn = _Conn(UPGRADED, [[]])
    out = asyncio.run(GameState(conn).upgrade_unit(17694746))  # type: ignore[arg-type]
    assert "new unit not found on (5,6) yet" in out
    assert "old id 17694746" in out


def test_upgrade_refusal_passes_through_without_a_readback(no_sleep) -> None:
    conn = _Conn(["ERR:CANNOT_UPGRADE|UNIT_MUSKETMAN -> UNIT_RIFLEMAN | no gold"], [[]])
    out = asyncio.run(GameState(conn).upgrade_unit(17694746))  # type: ignore[arg-type]
    assert out == "Error: CANNOT_UPGRADE|UNIT_MUSKETMAN -> UNIT_RIFLEMAN | no gold"
    assert conn.readback_calls == 0
