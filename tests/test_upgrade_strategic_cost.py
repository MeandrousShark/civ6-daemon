"""upgrade_unit shows the upgrade target's strategic resource cost (game data) and our stock, so a refusal for lack of
a resource says what is short. The game still decides the order; nothing is refused here on our own estimate."""

from __future__ import annotations

import asyncio

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402
from civ_mcp.game_state import GameState  # noqa: E402

FAKE = r"""
Game = {GetLocalPlayer = function() return 0 end}
GameInfo = {
    Units = {
        [5] = {UnitType = "UNIT_MUSKETMAN", UpgradeUnitCollection = {{UpgradeUnit = "UNIT_RIFLEMAN"}}},
        [6] = {UnitType = "UNIT_RIFLEMAN", UpgradeUnitCollection = {}, StrategicResource = TARGET_RESOURCE},
        [7] = {UnitType = "UNIT_SCOUT", UpgradeUnitCollection = {}},
    },
    Units_XP2 = {UNIT_RIFLEMAN = {ResourceCost = TARGET_COST}},
    Resources = {RESOURCE_IRON = {Index = 3}},
}
GameInfo.Units.UNIT_RIFLEMAN = GameInfo.Units[6]
Locale = {Lookup = function(s) return s end}
Players = {[0] = {GetResources = function()
    return {GetResourceAmount = function(_, idx) return idx == 3 and IRON_STOCK or 0 end}
end}}
local unit = {
    GetX = function() return 5 end, GetY = function() return 6 end,
    GetID = function() return 17694746 end,
    GetType = function() return UNIT_TYPE end,
}
UnitManager = {GetUnit = function() return unit end}
"""


def _query(
    unit_type: int,
    *,
    cost: int = 20,
    resource: str | None = "RESOURCE_IRON",
    stock: int = 5,
) -> list[str]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    g.UNIT_TYPE = unit_type
    g.TARGET_COST = cost
    g.IRON_STOCK = stock
    g.TARGET_RESOURCE = resource
    lua.execute(FAKE)
    lua.execute(lq.build_upgrade_resource_query(1))
    return lines


def test_query_reports_target_cost_and_our_stock() -> None:
    lines = _query(5)
    assert "UPRES|UNIT_RIFLEMAN|RESOURCE_IRON|20|5" in lines
    assert lq.parse_upgrade_resource(lines) == ("UNIT_RIFLEMAN", "RESOURCE_IRON", 20, 5)


def test_target_without_a_strategic_cost_reports_zero() -> None:
    lines = _query(5, cost=0, resource=None)
    assert lq.parse_upgrade_resource(lines) == ("UNIT_RIFLEMAN", "-", 0, 0)


def test_unit_with_no_upgrade_reports_nothing_to_parse() -> None:
    lines = _query(7)
    assert lines[0] == "UPRES|-"
    assert lq.parse_upgrade_resource(lines) is None


def test_parse_ignores_other_lines() -> None:
    assert lq.parse_upgrade_resource(["OK:UPGRADED|A -> B", "UPRES|A|B|3|1"]) == (
        "A",
        "B",
        3,
        1,
    )
    assert lq.parse_upgrade_resource(["UPRES|A|B|x|1"]) is None


class _Conn:
    def __init__(self, upgrade_lines: list[str], resource_lines: list[str]):
        self.upgrade_lines = upgrade_lines
        self.resource_lines = resource_lines
        self.readbacks = 0

    async def execute_write(self, lua: str, timeout: float = 5.0):
        if "Units_XP2" in lua:
            return self.resource_lines
        if "UPGRADED_UNIT|" in lua:
            self.readbacks += 1
            return ["UPGRADED_UNIT|17694999|0|5,6"]
        return self.upgrade_lines


@pytest.fixture
def no_sleep(monkeypatch):
    async def fast(_s):
        return None

    monkeypatch.setattr(asyncio, "sleep", fast)


RIFLE_LINE = "UPRES|UNIT_RIFLEMAN|RESOURCE_IRON|20|5"


def test_refusal_names_the_resource_cost_and_our_stock(no_sleep) -> None:
    conn = _Conn(
        ["ERR:CANNOT_UPGRADE|UNIT_MUSKETMAN -> UNIT_RIFLEMAN | not enough iron"],
        [RIFLE_LINE],
    )
    out = asyncio.run(GameState(conn).upgrade_unit(17694746))  # type: ignore[arg-type]
    assert out == (
        "Error: CANNOT_UPGRADE|UNIT_MUSKETMAN -> UNIT_RIFLEMAN | not enough iron"
        "|strategic:20 RESOURCE_IRON for UNIT_RIFLEMAN (game data), stock 5"
    )
    assert conn.readbacks == 0


def test_success_also_shows_the_strategic_line_before_the_new_id(no_sleep) -> None:
    conn = _Conn(
        [
            "UPGRADE_BEFORE|5|6|17694746|UNIT_RIFLEMAN|",
            "OK:UPGRADED|UNIT_MUSKETMAN -> UNIT_RIFLEMAN",
        ],
        [RIFLE_LINE],
    )
    out = asyncio.run(GameState(conn).upgrade_unit(17694746))  # type: ignore[arg-type]
    assert out == (
        "UPGRADED|UNIT_MUSKETMAN -> UNIT_RIFLEMAN"
        "|strategic:20 RESOURCE_IRON for UNIT_RIFLEMAN (game data), stock 5"
        "|new_id:17694999|moves:0"
    )


def test_no_strategic_cost_adds_no_line(no_sleep) -> None:
    conn = _Conn(
        ["ERR:CANNOT_UPGRADE|UNIT_X -> UNIT_Y | no gold"], ["UPRES|UNIT_Y|-|0|0"]
    )
    out = asyncio.run(GameState(conn).upgrade_unit(17694746))  # type: ignore[arg-type]
    assert out == "Error: CANNOT_UPGRADE|UNIT_X -> UNIT_Y | no gold"
