"""STOPPED_SHORT melee attacks settle before they are reported: a move-attack that lands after the read is the normal attack result, and only a unit that really stopped gets STOPPED_SHORT."""

from __future__ import annotations

import asyncio

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402
from civ_mcp.game_state import GameState, _stopped_short_landed  # noqa: E402
from test_attack_ignore_zoc import FAKE  # noqa: E402

# Garrison of the city variant: 70 of 100 HP, owned by player 2
CITY_PRELUDE = r"""
local function listOf(items)
    return {Members = function()
        local i = 0
        return function()
            i = i + 1
            if items[i] then return i, items[i] end
        end
    end}
end
local garrison = {
    GetType = function() return 5 end,
    GetMaxDamage = function() return 100 end,
    GetDamage = function() return 30 end,
}
local stockholm = {
    GetX = function() return 40 end, GetY = function() return 10 end,
    GetName = function() return "STOCKHOLM" end,
    GetDistricts = function() return listOf({garrison}) end,
}
Players[2] = {GetCities = function() return listOf({stockholm}) end}
local basePlot = Map.GetPlot
Map.GetPlot = function(x, y)
    local p = basePlot(x, y)
    if x == 40 and y == 10 then
        p.IsCity = function() return true end
        p.GetOwner = function() return 2 end
    end
    return p
end
Map.GetUnitsAt = function() return nil end
"""


def _run(*, city: bool) -> tuple[list[str], list[str]]:
    """Attack (40,10) from (38,10). The move order is recorded but does not move the unit,
    the way an async move looks to the same-frame read."""
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    g.ATTACKER_TYPE = (
        1  # cuirassier: ignores zone of control, so the approach check passes
    )
    g.START_X, g.START_Y = 38, 10
    lua.execute("REQ = {}; PATHS = {[1039] = {1039}}; ZOC_TILES = {}")
    lua.execute(FAKE)
    lua.execute("UnitManager.RequestOperation = function(_, op) REQ[#REQ + 1] = op end")
    if city:
        lua.execute(CITY_PRELUDE)
    lua.execute(lq.build_attack_unit(1, 40, 10))
    req = lua.globals().REQ
    return lines, [req[i] for i in range(1, len(req) + 1)]


def test_unit_stopped_mid_path_carries_the_attack_it_is_about_to_make() -> None:
    lines, requests = _run(city=False)
    assert requests == ["mv"]
    stopped = next(l for l in lines if l.startswith("ERR:STOPPED_SHORT|"))
    assert stopped.endswith(
        "|pending:MELEE_ATTACK|target:UNIT_WARRIOR at (40,10)|enemy HP:100 -> ?/100"
        "|your HP:100 -> ? CS:50|from:38,10"
    )


def test_city_stopped_mid_path_carries_the_owner_for_the_capture_check() -> None:
    lines, requests = _run(city=True)
    assert requests == ["mv"]
    stopped = next(l for l in lines if l.startswith("ERR:STOPPED_SHORT|"))
    assert stopped.endswith(
        "|pending:MELEE_ATTACK|target:CITY_CENTER (STOCKHOLM) at (40,10)|enemy HP:70 -> ?/100"
        "|your HP:100 -> ? CS:50|from:38,10|city_owner:2"
    )


# --- settle and report ---------------------------------------------------------

STOP_STALE = "STOP|41|9|3|0|2"  # the read before the move shows up
STOP_ADJACENT = "STOP|42|9|2.75|0|1"  # beside the target with moves left

CITY_OWNED = "CITY_OWNER|2"
CITY_CAPTURED = "CITY_OWNER|0"
GARRISON_70 = "CITY_DEF|wall:0/0|garrison:70/100"
GARRISON_60 = "CITY_DEF|wall:0/0|garrison:60/100"

CITY_STOPPED = (
    "ERR:STOPPED_SHORT|Unit was sent from (41,9) toward the target at (43,8) and did not "
    "end next to it (read back 2 tiles away at (41,9)). from:41,9"
    "|pending:MELEE_ATTACK|target:CITY_CENTER (STOCKHOLM) at (43,8)|enemy HP:70 -> ?/100"
    "|your HP:100 -> ? CS:25|from:41,9|city_owner:2"
)
UNIT_STOPPED = (
    "ERR:STOPPED_SHORT|Unit was sent from (41,9) toward the target at (43,8) and did not "
    "end next to it (read back 2 tiles away at (41,9)). from:41,9"
    "|pending:MELEE_ATTACK|target:UNIT_WARRIOR at (43,8)|enemy HP:20 -> ?/20"
    "|your HP:100 -> ? CS:25|from:41,9"
)


class SettleConn:
    """Serves the attack call, a stop-position script and a followup script.

    Each script repeats its last entry once it runs out.
    """

    def __init__(self, attack_line: str, stops: list[str], followups: list[list[str]]):
        self.attack_line = attack_line
        self.stops = stops
        self.followups = followups
        self.stop_reads = 0
        self.followup_reads = 0

    async def execute_write(self, lua: str) -> list[str]:
        if "STOP|" in lua:
            i = min(self.stop_reads, len(self.stops) - 1)
            self.stop_reads += 1
            return [self.stops[i]]
        if "ATTACKER|" in lua or "CITY_DEF" in lua:
            i = min(self.followup_reads, len(self.followups) - 1)
            self.followup_reads += 1
            return self.followups[i]
        if "ESTIMATE|" in lua:
            return []
        return [self.attack_line]


@pytest.fixture
def no_sleep(monkeypatch):
    async def fast(_s):
        return None

    monkeypatch.setattr(asyncio, "sleep", fast)


def _attack(conn: SettleConn) -> str:
    gs = GameState(conn)  # type: ignore[arg-type]

    async def nop() -> str:
        return ""

    gs.dismiss_popup = nop  # type: ignore[method-assign]
    return asyncio.run(gs.attack_unit(1, 43, 8))


def test_capture_that_lands_after_the_read_reports_the_capture(no_sleep) -> None:
    conn = SettleConn(
        CITY_STOPPED,
        stops=[STOP_STALE, STOP_ADJACENT],
        followups=[
            ["ATTACKER|100/100|42,9", CITY_OWNED, GARRISON_70],
            ["ATTACKER|100/100|42,9", CITY_OWNED, GARRISON_70],
            ["ATTACKER|70/100|43,8", CITY_CAPTURED, GARRISON_60],
        ],
    )
    out = _attack(conn)
    assert "STOPPED_SHORT" not in out
    assert out.startswith("MELEE_ATTACK|target:CITY_CENTER (STOCKHOLM) at (43,8)")
    assert "CITY CAPTURED (owner 2 -> 0)" in out
    assert "your HP:100 -> 70 (moved to 43,8)" in out
    assert "from:42,9" in out


def test_target_killed_with_the_attacker_moving_in_is_a_normal_kill(no_sleep) -> None:
    conn = SettleConn(
        UNIT_STOPPED,
        stops=[STOP_ADJACENT],
        followups=[
            ["ATTACKER|100/100|42,9", "UNIT|UNIT_WARRIOR|20/20|owner:2"],
            ["ATTACKER|100/100|43,8"],
        ],
    )
    out = _attack(conn)
    assert "STOPPED_SHORT" not in out
    assert "enemy HP:20 -> KILLED" in out
    assert "Target eliminated" in out


def test_fight_that_leaves_the_attacker_beside_the_target_is_a_normal_attack(
    no_sleep,
) -> None:
    conn = SettleConn(
        UNIT_STOPPED,
        stops=[STOP_ADJACENT],
        followups=[
            ["ATTACKER|100/100|42,9", "UNIT|UNIT_WARRIOR|20/20|owner:2"],
            ["ATTACKER|70/100|42,9", "UNIT|UNIT_WARRIOR|5/20|owner:2"],
        ],
    )
    out = _attack(conn)
    assert "STOPPED_SHORT" not in out
    assert "your HP:100 -> 70" in out
    assert "damage dealt:15" in out


def test_our_unit_killed_during_the_settle_is_reported_as_dead(no_sleep) -> None:
    conn = SettleConn(
        UNIT_STOPPED,
        stops=[STOP_ADJACENT],
        followups=[["ATTACKER|GONE", "UNIT|UNIT_WARRIOR|10/20|owner:2"]],
    )
    out = _attack(conn)
    assert "STOPPED_SHORT" not in out
    assert "your HP:100 -> DEAD" in out


def test_unit_that_really_stopped_short_is_reported_after_the_settle_window(
    no_sleep,
) -> None:
    conn = SettleConn(
        UNIT_STOPPED,
        stops=[STOP_ADJACENT],
        followups=[["ATTACKER|100/100|42,9", "UNIT|UNIT_WARRIOR|20/20|owner:2"]],
    )
    out = _attack(conn)
    assert conn.followup_reads > 1  # the settle wait ran before the report
    assert out == (
        "Error: STOPPED_SHORT|Unit moved to (42,9), next to the target at (43,8), "
        "with 2.75 moves left. Attack again from there."
    )


def test_unreadable_stop_reports_the_original_text_without_the_payload(
    no_sleep,
) -> None:
    conn = SettleConn(
        CITY_STOPPED, stops=["garbage"], followups=[[CITY_OWNED, GARRISON_70]]
    )
    out = _attack(conn)
    assert out.startswith("Error: STOPPED_SHORT|Unit was sent from (41,9)")
    assert "pending:" not in out


# --- landed check ----------------------------------------------------------------

ENEMY_ON_TILE = "UNIT|UNIT_WARRIOR|20/20|owner:2"


@pytest.mark.parametrize(
    ("followup", "owner_before", "pre_enemy_hp", "expected"),
    [
        (["ATTACKER|100/100|42,9", ENEMY_ON_TILE], None, 20, False),
        (["ATTACKER|100/100|43,8", ENEMY_ON_TILE], None, 20, True),
        (["ATTACKER|GONE", ENEMY_ON_TILE], None, 20, True),
        (["ATTACKER|70/100|42,9", ENEMY_ON_TILE], None, 20, True),
        (["ATTACKER|100/100|42,9"], None, 20, True),
        (["ATTACKER|100/100|42,9", "UNIT|UNIT_WARRIOR|5/20|owner:2"], None, 20, True),
        (["ATTACKER|100/100|42,9", "CITY_OWNER|0", GARRISON_70], 2, 70, True),
        (["ATTACKER|100/100|42,9", CITY_OWNED, GARRISON_60], 2, 70, True),
        (["ATTACKER|100/100|42,9", CITY_OWNED, GARRISON_70], 2, 70, False),
        ([], None, 20, False),
        (["ATTACKER|100/100|42,9", ENEMY_ON_TILE], None, None, False),
    ],
)
def test_landed_check_needs_the_attack_to_show_not_just_movement(
    followup: list[str],
    owner_before: int | None,
    pre_enemy_hp: int | None,
    expected: bool,
) -> None:
    landed = _stopped_short_landed(
        followup,
        (43, 8),
        0,
        pre_my_hp=100,
        pre_enemy_hp=pre_enemy_hp,
        owner_before=owner_before,
    )
    assert landed is expected
