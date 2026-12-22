"""Buying a district at a tile, and the 25% spending guard on purchase_item.

The guard and the district readback run as generated Lua, so the Python-level tests
here execute that Lua in a Lua runtime (the connection fake runs each chunk).
"""

from __future__ import annotations

import asyncio

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402
from civ_mcp import game_state as gs_module  # noqa: E402
from civ_mcp.game_state import GameState  # noqa: E402
from tests.test_purchase_offer_rules import PURCHASE_FAKE, _runtime  # noqa: E402

# Districts at a tile: the plot-keyed completion state the readback looks up
DISTRICT_FAKE = (
    PURCHASE_FAKE
    + r"""
CityCommandTypes.PARAM_X = "x"
CityCommandTypes.PARAM_Y = "y"
GameInfo.Districts.DISTRICT_AERODROME = {Hash = 310, Index = 31, PurchaseYield = "YIELD_FAITH", DistrictType = "DISTRICT_AERODROME"}
GameInfo.Districts[310] = GameInfo.Districts.DISTRICT_AERODROME
GameInfo.Districts[300] = {DistrictType = "DISTRICT_CAMPUS"}
DISTRICTS = {}
DISTRICT_TYPES = {}
Map.GetPlot = function(x, y) return {x = x, y = y} end
CityManager.GetDistrictAt = function(plot)
    local key = plot.x .. "," .. plot.y
    local d = DISTRICTS[key]
    if d == nil then return nil end
    return {
        GetType = function() return DISTRICT_TYPES[key] or 310 end,
        IsComplete = function() return d == "complete" end,
    }
end
"""
)

# The guard's turns estimate reads the city's build queue
GUARD_FAKE = (
    DISTRICT_FAKE
    + r"""
TURNS = 9
local baseGetCity = CityManager.GetCity
CityManager.GetCity = function(...)
    local c = baseGetCity(...)
    c.GetBuildQueue = function() return {GetTurnsLeft = function() return TURNS end} end
    return c
end
"""
)


@pytest.fixture(autouse=True)
def _no_readback_wait(monkeypatch):
    monkeypatch.setattr(gs_module, "_DISTRICT_READBACK_STEP_S", 0)


def _lua_value(v) -> str:
    return "nil" if v is None else str(v)


class _LuaConn:
    """Runs each chunk in a Lua runtime holding the given price, balances and districts."""

    def __init__(self, cost, balance, turns: int = 9, setup: str = ""):
        self.lua = lupa.LuaRuntime(unpack_returned_tuples=True)
        self.sent: list[str] = []
        self.lua.execute(GUARD_FAKE)
        self.lua.execute(
            f"STATE.cost = {_lua_value(cost)}; STATE.gold = {_lua_value(balance)}; "
            f"STATE.faith = {_lua_value(balance)}; TURNS = {turns}"
        )
        if setup:
            self.lua.execute(setup)

    async def execute_write(self, lua: str, timeout: float = 5.0) -> list[str]:
        self.sent.append(lua)
        lines: list[str] = []
        self.lua.globals().print = lambda *v: lines.append("\t".join(str(x) for x in v))
        self.lua.execute(lua)
        return lines

    def requests(self) -> int:
        return self.lua.eval("#REQ")


class _SeqConn:
    """Answers the purchase chunk with OK, then the readbacks from a list in order."""

    def __init__(self, readbacks: list[str]):
        self.readbacks = list(readbacks)
        self.reads = 0

    async def execute_write(self, lua: str, timeout: float = 5.0) -> list[str]:
        if "GetDistrictAt" in lua:
            self.reads += 1
            return [
                f"DISTRICT|{self.readbacks.pop(0) if self.readbacks else 'not_found'}"
            ]
        return [
            "OK:PURCHASED|DISTRICT_AERODROME|cost=120f (had 90f, now 0f)",
            "---END---",
        ]


def _gs(conn) -> GameState:
    gs = GameState.__new__(GameState)
    gs.conn = conn
    return gs


def _buy(conn, **kw) -> str:
    args = dict(city_id=7, item_type="BUILDING", item_name="BUILDING_LIBRARY")
    args.update(kw)
    return asyncio.run(_gs(conn).purchase_item(**args))


def _district_buy(conn, **kw) -> str:
    args = dict(
        item_type="DISTRICT",
        item_name="DISTRICT_AERODROME",
        yield_type="YIELD_FAITH",
        target_x=12,
        target_y=34,
    )
    args.update(kw)
    return _buy(conn, **args)


# district placement -----------------------------------------------------------


def test_district_purchase_sends_the_tile_and_yield():
    lua, lines = _runtime(DISTRICT_FAKE + "STATE.faith = 1000")
    lua.execute(
        lq.build_purchase_item(
            7, "DISTRICT", "DISTRICT_AERODROME", "YIELD_FAITH", 12, 34
        )
    )
    assert lua.eval("#REQ") == 1
    req = lua.eval("REQ[1]")
    assert req["district"] == 310
    assert req["yield"] == 1  # YIELD_FAITH
    assert req["x"] == 12 and req["y"] == 34


def test_purchase_chunk_does_not_read_the_district_back():
    text = lq.build_purchase_item(
        7, "DISTRICT", "DISTRICT_AERODROME", "YIELD_FAITH", 12, 34
    )
    assert "GetDistrictAt" not in text
    assert "district:" not in text


def test_district_purchase_reports_complete_after_buying():
    conn = _LuaConn(cost=120, balance=1000, setup="DISTRICTS['12,34'] = 'complete'")
    out = _district_buy(conn)
    assert out.startswith("PURCHASED|DISTRICT_AERODROME|cost=120f")
    assert out.endswith("|district:complete")


def test_district_left_unfinished_is_reported():
    conn = _LuaConn(cost=120, balance=1000, setup="DISTRICTS['12,34'] = 'placed'")
    assert _district_buy(conn).endswith("|district:placed_incomplete")


def test_district_missing_after_buy_is_reported():
    conn = _LuaConn(cost=120, balance=1000)
    out = _district_buy(conn)
    assert out.startswith("Error: PURCHASE_NOT_CONFIRMED|DISTRICT_AERODROME at (12,34)")
    assert "no district is on the tile" in out
    assert len([c for c in conn.sent if "GetDistrictAt" in c]) == 6


def test_district_readback_waits_until_the_district_appears():
    conn = _SeqConn(["not_found", "placed_incomplete"])
    assert _district_buy(conn).endswith("|district:placed_incomplete")
    assert conn.reads == 2


def test_district_readback_failure_is_reported_as_unreadable():
    class _Broken(_SeqConn):
        async def execute_write(self, lua: str, timeout: float = 5.0) -> list[str]:
            if "GetDistrictAt" in lua:
                raise RuntimeError("tuner gone")
            return await super().execute_write(lua, timeout)

    out = _district_buy(_Broken([]))
    assert out.startswith("Error: PURCHASE_NOT_CONFIRMED|DISTRICT_AERODROME at (12,34)")
    assert "the tile could not be read" in out


def test_readback_reports_each_state_from_the_game():
    for setup, state in (
        ("DISTRICTS['12,34'] = 'complete'", "complete"),
        ("DISTRICTS['12,34'] = 'placed'", "placed_incomplete"),
        ("", "not_found"),
    ):
        lua, lines = _runtime(DISTRICT_FAKE)
        lua.execute(setup)
        lua.execute(lq.build_district_purchase_readback(12, 34, "DISTRICT_AERODROME"))
        assert lq.parse_district_purchase_readback(lines) == state


def test_readback_parser_returns_none_without_a_line() -> None:
    assert lq.parse_district_purchase_readback(["noise", "---END---"]) is None


def test_district_without_coordinates_keeps_the_old_shape():
    lua, lines = _runtime(DISTRICT_FAKE + "STATE.faith = 1000")
    lua.execute(
        lq.build_purchase_item(7, "DISTRICT", "DISTRICT_AERODROME", "YIELD_FAITH")
    )
    assert lua.eval("REQ[1].x") is None
    assert "district:" not in lines[0]


def test_district_with_coordinates_passes_them_on():
    conn = _LuaConn(cost=550, balance=10000)
    _district_buy(conn)
    purchase = conn.sent[0]
    assert "tParams[CityCommandTypes.PARAM_X] = 12" in purchase
    assert "tParams[CityCommandTypes.PARAM_Y] = 34" in purchase


def test_a_missing_placement_key_is_a_clear_refusal_not_a_lua_crash():
    conn = _LuaConn(cost=120, balance=1000, setup="CityCommandTypes.PARAM_X = nil")
    out = _district_buy(conn)
    assert out.startswith("Error: PARAM_MISSING|CityCommandTypes.PARAM_X")
    assert conn.requests() == 0


def test_coordinates_must_be_integers():
    with pytest.raises(ValueError):
        lq.build_purchase_item(
            7, "DISTRICT", "DISTRICT_AERODROME", "YIELD_GOLD", "1; os.exit()", 2
        )


# the 25% guard, run in the purchase chunk ------------------------------------------


def test_guard_refuses_over_a_quarter_of_the_balance():
    conn = _LuaConn(cost=1200, balance=4000, turns=11)
    out = _buy(conn)
    assert out.startswith(
        "Error: NEEDS_CONFIRM|BUILDING_LIBRARY costs 1200 gold (30 percent of your 4000 gold)"
    )
    assert "balance 4000 gold" in out and "builds in 11 turns" in out
    assert "confirm=True" in out
    assert conn.requests() == 0


def test_guard_uses_faith_balance_for_faith_buys():
    conn = _LuaConn(cost=550, balance=1000, setup="FAITH_ENABLED[101] = true")
    out = _buy(conn, yield_type="YIELD_FAITH")
    assert out.startswith("Error: NEEDS_CONFIRM") and "faith" in out
    assert conn.requests() == 0


def test_guard_allows_a_purchase_at_or_under_a_quarter():
    conn = _LuaConn(cost=1000, balance=4000)
    assert _buy(conn).startswith("PURCHASED|BUILDING_LIBRARY|cost=1000g")
    assert conn.requests() == 1


def test_confirm_skips_the_price_check():
    conn = _LuaConn(cost=1200, balance=4000)
    assert _buy(conn, confirm=True).startswith("PURCHASED|")
    assert len(conn.sent) == 1
    assert conn.requests() == 1


def test_unreadable_balance_is_refused_even_when_confirmed():
    for confirm in (False, True):
        conn = _LuaConn(cost=1200, balance=-1)
        assert _buy(conn, confirm=confirm).startswith("Error: BALANCE_UNREADABLE")
        assert conn.requests() == 0


def test_nil_balance_is_refused():
    conn = _LuaConn(cost=1200, balance=None)
    assert _buy(conn).startswith("Error: BALANCE_UNREADABLE")
    assert conn.requests() == 0


def test_missing_price_is_refused_unless_confirmed():
    conn = _LuaConn(cost=None, balance=4000)
    out = _buy(conn)
    assert out.startswith(
        "Error: NEEDS_CONFIRM|BUILDING_LIBRARY price or balance could not be read"
    )
    assert conn.requests() == 0
    assert _buy(_LuaConn(cost=None, balance=4000), confirm=True).startswith(
        "PURCHASED|"
    )


def test_zero_balance_refuses_any_price():
    conn = _LuaConn(cost=80, balance=0)
    assert _buy(conn).startswith("Error: NEEDS_CONFIRM")
    assert conn.requests() == 0


def test_district_without_coordinates_is_refused_before_any_lua():
    conn = _LuaConn(cost=10, balance=100)
    out = _buy(conn, item_type="DISTRICT", item_name="DISTRICT_AERODROME")
    assert out.startswith("Error: MISSING_COORDS|DISTRICT_AERODROME")
    assert conn.sent == []


def test_quote_parses_cost_balance_and_turns():
    assert lq.parse_purchase_quote(["QUOTE|1200|4000|11", "---END---"]) == (
        1200,
        4000,
        11,
    )
    assert lq.parse_purchase_quote(["ERR:ITEM_NOT_FOUND|X"]) is None
    assert lq.parse_purchase_quote(["QUOTE|x|1|2"]) is None


def test_quote_builder_never_requests_a_purchase():
    text = lq.build_purchase_quote(7, "BUILDING", "BUILDING_LIBRARY", "YIELD_GOLD")
    assert "RequestCommand" not in text
    assert "QUOTE|" in text


# a purchase must be confirmed by the tile's district type --------------------------


def test_readback_names_a_different_district_on_the_tile():
    lua, lines = _runtime(DISTRICT_FAKE)
    lua.execute("DISTRICTS['12,34'] = 'complete'; DISTRICT_TYPES['12,34'] = 300")
    lua.execute(lq.build_district_purchase_readback(12, 34, "DISTRICT_AERODROME"))
    assert lq.parse_district_purchase_readback(lines) == "other:DISTRICT_CAMPUS"


def test_purchase_onto_a_different_district_is_not_reported_as_bought():
    conn = _LuaConn(
        cost=120,
        balance=1000,
        setup="DISTRICTS['12,34'] = 'complete'; DISTRICT_TYPES['12,34'] = 300",
    )
    out = _district_buy(conn)
    assert not out.startswith("PURCHASED|")
    assert out.startswith("Error: PURCHASE_NOT_CONFIRMED|DISTRICT_AERODROME at (12,34)")
    assert "a different district (DISTRICT_CAMPUS)" in out
    assert conn.requests() == 1


def test_purchase_onto_an_empty_tile_is_not_reported_as_bought():
    conn = _LuaConn(cost=120, balance=1000)
    out = _district_buy(conn)
    assert not out.startswith("PURCHASED|")
    assert out.startswith("Error: PURCHASE_NOT_CONFIRMED|DISTRICT_AERODROME at (12,34)")
    assert "no district is on the tile" in out
    assert conn.requests() == 1


# the guard when the turns or balance reads fail --------------------------------------


def test_guard_treats_nil_turns_as_unknown():
    conn = _LuaConn(cost=1200, balance=4000, setup="TURNS = nil")
    out = _buy(conn)
    assert out == (
        "Error: NEEDS_CONFIRM|BUILDING_LIBRARY costs 1200 gold (30 percent of your 4000 gold), "
        "over the 25 percent spending guard (balance 4000 gold); turns to build unknown. "
        "Pass confirm=True to buy anyway, or let it build."
    )
    assert conn.requests() == 0


def test_guard_treats_a_throwing_turns_read_as_unknown():
    setup = """
do
    local baseGetCity = CityManager.GetCity
    CityManager.GetCity = function(...)
        local c = baseGetCity(...)
        c.GetBuildQueue = function() error("no build queue") end
        return c
    end
end
"""
    conn = _LuaConn(cost=1200, balance=4000, setup=setup)
    out = _buy(conn)
    assert out.startswith("Error: NEEDS_CONFIRM|BUILDING_LIBRARY costs 1200 gold")
    assert "turns to build unknown" in out
    assert conn.requests() == 0


def test_nil_turns_still_buys_with_confirm():
    conn = _LuaConn(cost=1200, balance=4000, setup="TURNS = nil")
    assert _buy(conn, confirm=True).startswith(
        "PURCHASED|BUILDING_LIBRARY|cost=1200g (had 4000g"
    )
    assert conn.requests() == 1


def test_unreadable_gold_balance_refuses_even_when_confirmed():
    setup = "Players[0].GetTreasury = function() error('treasury offline') end"
    for confirm in (False, True):
        conn = _LuaConn(cost=1200, balance=4000, setup=setup)
        out = _buy(conn, confirm=confirm)
        assert out.startswith(
            "Error: BALANCE_UNREADABLE|Could not read your gold balance"
        )
        assert conn.requests() == 0


def test_unreadable_faith_balance_refuses_even_when_confirmed():
    setup = (
        "FAITH_ENABLED[101] = true; "
        "Players[0].GetReligion = function() error('religion offline') end"
    )
    conn = _LuaConn(cost=550, balance=1000, setup=setup)
    out = _buy(conn, yield_type="YIELD_FAITH", confirm=True)
    assert out.startswith("Error: BALANCE_UNREADABLE|Could not read your faith balance")
    assert conn.requests() == 0


def test_nil_balance_refuses_even_when_confirmed():
    conn = _LuaConn(cost=1200, balance=None)
    assert _buy(conn, confirm=True).startswith("Error: BALANCE_UNREADABLE")
    assert conn.requests() == 0


def test_balance_unreadable_after_the_purchase_is_reported_as_unknown():
    setup = """
do
    local reads = 0
    Players[0].GetTreasury = function()
        reads = reads + 1
        if reads > 1 then error("treasury offline") end
        return {GetGoldBalance = function() return STATE.gold end}
    end
end
"""
    conn = _LuaConn(cost=1000, balance=4000, setup=setup)
    assert (
        _buy(conn) == "PURCHASED|BUILDING_LIBRARY|cost=1000g (had 4000g, now unknown)"
    )
    assert conn.requests() == 1


# a unique replacement on the tile counts as the requested district -------------------

# DISTRICT_COTHON is the unique replacement of DISTRICT_HARBOR (hash 321 over 320)
REPLACEMENT_ROWS = """
GameInfo.Districts.DISTRICT_HARBOR = {Hash = 320, Index = 32}
GameInfo.Districts[320] = {DistrictType = "DISTRICT_HARBOR"}
GameInfo.Districts.DISTRICT_COTHON = {Hash = 321, Index = 33}
GameInfo.Districts[321] = {DistrictType = "DISTRICT_COTHON"}
"""
REPLACEMENT_TABLE = """
GameInfo.DistrictReplaces = function()
    local rows = {{CivUniqueDistrictType = "DISTRICT_COTHON", ReplacesDistrictType = "DISTRICT_HARBOR"}}
    local i = 0
    return function() i = i + 1; return rows[i] end
end
"""


@pytest.mark.parametrize(
    "tile_type, requested",
    [(321, "DISTRICT_HARBOR"), (320, "DISTRICT_COTHON")],
)
def test_readback_accepts_a_replacement_either_way(tile_type, requested):
    lua, lines = _runtime(DISTRICT_FAKE + REPLACEMENT_ROWS + REPLACEMENT_TABLE)
    lua.execute(
        f"DISTRICTS['12,34'] = 'complete'; DISTRICT_TYPES['12,34'] = {tile_type}"
    )
    lua.execute(lq.build_district_purchase_readback(12, 34, requested))
    assert lq.parse_district_purchase_readback(lines) == "complete"


@pytest.mark.parametrize(
    "tile_type, requested, state",
    [
        (300, "DISTRICT_HARBOR", "other:DISTRICT_CAMPUS"),
        (321, "DISTRICT_AERODROME", "other:DISTRICT_COTHON"),
    ],
)
def test_readback_still_rejects_an_unrelated_district(tile_type, requested, state):
    lua, lines = _runtime(DISTRICT_FAKE + REPLACEMENT_ROWS + REPLACEMENT_TABLE)
    lua.execute(
        f"DISTRICTS['12,34'] = 'complete'; DISTRICT_TYPES['12,34'] = {tile_type}"
    )
    lua.execute(lq.build_district_purchase_readback(12, 34, requested))
    assert lq.parse_district_purchase_readback(lines) == state


def test_replacements_that_cannot_be_read_mean_exact_match_only():
    lua, lines = _runtime(DISTRICT_FAKE + REPLACEMENT_ROWS)  # no DistrictReplaces table
    lua.execute("DISTRICTS['12,34'] = 'complete'; DISTRICT_TYPES['12,34'] = 321")
    lua.execute(lq.build_district_purchase_readback(12, 34, "DISTRICT_HARBOR"))
    assert lq.parse_district_purchase_readback(lines) == "other:DISTRICT_COTHON"


def test_purchase_of_a_base_district_counts_its_unique_replacement():
    conn = _LuaConn(
        cost=120,
        balance=1000,
        setup=REPLACEMENT_ROWS
        + REPLACEMENT_TABLE
        + "DISTRICTS['12,34'] = 'complete'; DISTRICT_TYPES['12,34'] = 321",
    )
    out = _district_buy(conn, item_name="DISTRICT_HARBOR", yield_type="YIELD_GOLD")
    assert out.startswith("PURCHASED|DISTRICT_HARBOR|cost=120g")
    assert out.endswith("|district:complete")


def test_purchase_of_a_unique_district_counts_the_base_on_the_tile():
    conn = _LuaConn(
        cost=120,
        balance=1000,
        setup=REPLACEMENT_ROWS
        + REPLACEMENT_TABLE
        + "DISTRICTS['12,34'] = 'complete'; DISTRICT_TYPES['12,34'] = 320",
    )
    out = _district_buy(conn, item_name="DISTRICT_COTHON", yield_type="YIELD_GOLD")
    assert out.startswith("PURCHASED|DISTRICT_COTHON|cost=120g")
    assert out.endswith("|district:complete")


def test_purchase_onto_an_unrelated_district_is_not_bought_with_replacements_known():
    conn = _LuaConn(
        cost=120,
        balance=1000,
        setup=REPLACEMENT_ROWS
        + REPLACEMENT_TABLE
        + "DISTRICTS['12,34'] = 'complete'; DISTRICT_TYPES['12,34'] = 300",
    )
    out = _district_buy(conn, item_name="DISTRICT_HARBOR", yield_type="YIELD_GOLD")
    assert out.startswith("Error: PURCHASE_NOT_CONFIRMED|DISTRICT_HARBOR at (12,34)")
    assert "a different district (DISTRICT_CAMPUS)" in out


def test_purchase_onto_a_replacement_is_not_confirmed_when_replacements_cannot_be_read():
    conn = _LuaConn(
        cost=120,
        balance=1000,
        setup=REPLACEMENT_ROWS
        + "DISTRICTS['12,34'] = 'complete'; DISTRICT_TYPES['12,34'] = 321",
    )
    out = _district_buy(conn, item_name="DISTRICT_HARBOR", yield_type="YIELD_GOLD")
    assert out.startswith("Error: PURCHASE_NOT_CONFIRMED|DISTRICT_HARBOR at (12,34)")
    assert "a different district (DISTRICT_COTHON)" in out


NIL_COMPLETE = r"""
CityManager.GetDistrictAt = function(plot)
    return {GetType = function() return 310 end, IsComplete = function() return nil end}
end
"""


def test_readback_with_unreadable_completion_is_unreadable():
    lua, lines = _runtime(DISTRICT_FAKE + NIL_COMPLETE)
    lua.execute(lq.build_district_purchase_readback(12, 34, "DISTRICT_AERODROME"))
    assert lq.parse_district_purchase_readback(lines) == "unreadable"


def test_purchase_with_unreadable_completion_is_not_confirmed():
    out = _district_buy(_LuaConn(cost=60, balance=1000, setup=NIL_COMPLETE))
    assert out.startswith("Error: PURCHASE_NOT_CONFIRMED|DISTRICT_AERODROME at (12,34)")
    assert "could not be read" in out


THROWING_CITY_GOLD = r"""
local throwGetCity = CityManager.GetCity
CityManager.GetCity = function(...)
    local c = throwGetCity(...)
    c.GetGold = function() error("no gold object") end
    return c
end
"""


@pytest.mark.parametrize("confirm", [False, True])
def test_throwing_city_gold_is_refused_cleanly(confirm):
    conn = _LuaConn(cost=60, balance=1000, setup=THROWING_CITY_GOLD)
    out = _buy(conn, confirm=confirm)
    assert "CITY_GOLD_UNREADABLE" in out
    assert conn.requests() == 0


def test_throwing_city_gold_refuses_a_faith_district():
    conn = _LuaConn(cost=60, balance=1000, setup=THROWING_CITY_GOLD)
    out = _district_buy(conn)
    assert "CITY_GOLD_UNREADABLE" in out
    assert conn.requests() == 0


# GetGold works once, then throws: the price read must reuse the first object
SECOND_GOLD_THROWS = r"""
local onceGetCity = CityManager.GetCity
CityManager.GetCity = function(...)
    local c = onceGetCity(...)
    local real, calls = c.GetGold, 0
    c.GetGold = function(self)
        calls = calls + 1
        if calls > 1 then error("second GetGold") end
        return real(self)
    end
    return c
end
"""


def test_price_read_does_not_call_get_gold_again():
    conn = _LuaConn(cost=60, balance=1000, setup=SECOND_GOLD_THROWS)
    out = _buy(conn, confirm=True)
    assert out.startswith("PURCHASED") or "cost=60" in out, out
    assert "cost=unknown" not in out
