"""The game offers promotions only while a unit has moves left. promote_unit says so and sends nothing; the listing marks it too."""

from __future__ import annotations

import asyncio

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402
from civ_mcp.game_state import GameState  # noqa: E402
from civ_mcp.lua.governance import build_promote_unit, build_unit_promotions_query  # noqa: E402
from civ_mcp.narrate import narrate_unit_promotions  # noqa: E402

FAKE = r"""
REQUESTS = {}
local rows = {
    {UnitPromotionType = "PROMOTION_LONG_RANGE", Index = 4, Hash = 1004, Name = "Long Range", Description = "Range desc", PromotionClass = "PROMOTION_CLASS_AIR"},
    {UnitPromotionType = "PROMOTION_BOX_FORMATION", Index = 5, Hash = 1005, Name = "Box Formation", Description = "Box desc", PromotionClass = "PROMOTION_CLASS_AIR"},
}
local function each(list)
    local i = 0
    return function()
        i = i + 1
        return list[i]
    end
end
GameInfo = {
    UnitPromotions = setmetatable({}, {__call = function() return each(rows) end}),
    Units = {[7] = {UnitType = "UNIT_JET_BOMBER", PromotionClass = "PROMOTION_CLASS_AIR"}},
}
for _, r in ipairs(rows) do
    GameInfo.UnitPromotions[r.UnitPromotionType] = r
    GameInfo.UnitPromotions[r.Index] = r
end
Locale = {Lookup = function(s) return s end}
Game = {GetLocalPlayer = function() return 0 end}
UnitCommandTypes = {PROMOTE = 77, PARAM_PROMOTION_TYPE = "ptype"}
UnitCommandResults = {PROMOTIONS = "promos"}
local exp = {
    HasPromotion = function(self, i) return HAS[i] == true end,
    GetLevel = function() return 2 end,
    GetExperiencePoints = function() return XP end,
    GetExperienceForNextLevel = function() return 90 end,
}
local unit = {
    GetX = function() return 5 end,
    GetID = function() return 17694746 end,
    GetType = function() return 7 end,
    GetExperience = function() return exp end,
    GetDamage = function() return 0 end,
    GetMovesRemaining = function() return MOVES end,
}
UnitManager = {
    GetUnit = function() return unit end,
    CanStartCommand = function()
        -- The game lists nothing for a unit without moves
        if MOVES <= 0 then return false, nil end
        return true, {promos = OFFERED}
    end,
    GetCommandTargets = function() return {} end,
    RequestCommand = function(u, cmd, params)
        REQUESTS[#REQUESTS + 1] = params.ptype
    end,
}
"""


def _promote(
    *, moves: int, offered: str = "{}", has: str = "{}"
) -> tuple[list[str], int]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    lua.globals().print = lambda *v: lines.append("\t".join(str(x) for x in v))
    lua.execute(f"MOVES = {moves}; OFFERED = {offered}; HAS = {has}; XP = 90")
    lua.execute(FAKE)
    lua.execute(build_promote_unit(26, "PROMOTION_LONG_RANGE"))
    return lines, lua.eval("#REQUESTS")


def test_promote_with_no_moves_says_to_promote_next_turn_and_sends_nothing() -> None:
    lines, sent = _promote(moves=0)
    assert sent == 0
    assert lines[0].startswith(
        "ERR:NO_MOVES|PROMOTION_LONG_RANGE is not offered while the unit has no moves left"
    )
    assert lines[0].endswith("promote it next turn.")


def test_promote_with_no_moves_still_reports_a_promotion_it_already_has() -> None:
    _, sent = _promote(moves=0, has="{[4] = true}")
    assert sent == 0


def test_promote_with_moves_and_the_promotion_offered_is_sent() -> None:
    lines, sent = _promote(moves=3, offered="{4}")
    assert sent == 1
    assert lines[0].startswith("OK:PROMOTE_REQUESTED|")


def test_promote_with_moves_but_not_offered_keeps_the_offered_message() -> None:
    lines, sent = _promote(moves=3, offered="{5}")
    assert sent == 0
    assert lines[0] == (
        "ERR:CANNOT_PROMOTE|PROMOTION_LONG_RANGE is not offered by the game. Offered: "
        "PROMOTION_BOX_FORMATION"
    )


class FakeConn:
    def __init__(self, reply: list[str]):
        self.reply = reply
        self.writes: list[str] = []

    async def execute_write(self, lua: str, timeout: float = 5.0):
        self.writes.append(lua)
        return self.reply


def test_promote_unit_refusal_for_no_moves_makes_no_second_call() -> None:
    conn = FakeConn(
        [
            "ERR:NO_MOVES|PROMOTION_LONG_RANGE is not offered while the unit has no moves left this turn."
        ]
    )
    out = asyncio.run(GameState(conn).promote_unit(17694746, "PROMOTION_LONG_RANGE"))  # type: ignore[arg-type]
    assert out.startswith("Error: NO_MOVES|PROMOTION_LONG_RANGE is not offered")
    assert len(conn.writes) == 1


# ---------------------------------------------------------------------------
# Listing: get_unit_promotions marks the no-moves case
# ---------------------------------------------------------------------------


def _listing(*, moves: int | None, xp: int, offered: str = "{}") -> list[str]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    lua.globals().print = lambda *v: lines.append("\t".join(str(x) for x in v))
    lua.execute(
        f"MOVES = {moves if moves is not None else 0}; OFFERED = {offered}; HAS = {{}}; XP = {xp}"
    )
    src = FAKE
    if moves is None:
        # A unit build without GetMovesRemaining: the listing must not guess
        src = src.replace("    GetMovesRemaining = function() return MOVES end,\n", "")
    lua.execute(src)
    lua.execute(build_unit_promotions_query(26))
    return lines


def test_listing_at_the_threshold_with_no_moves_is_marked() -> None:
    lines = _listing(moves=0, xp=90)
    assert "MOVES|0" in lines
    assert not any(l.startswith("PROMO|") for l in lines)
    status = lq.parse_unit_promotions_response(lines)
    assert (status.xp, status.xp_needed, status.moves) == (90, 90, 0)
    text = narrate_unit_promotions(status)
    assert "no moves left this turn" in text
    assert "Promote next turn." in text


def test_listing_at_the_threshold_with_moves_and_nothing_offered_keeps_the_old_text() -> (
    None
):
    lines = _listing(moves=2, xp=90)
    assert "MOVES|2" in lines
    status = lq.parse_unit_promotions_response(lines)
    assert status.moves == 2
    assert "offers no promotion" in narrate_unit_promotions(status)


def test_listing_without_a_moves_reading_leaves_moves_unknown() -> None:
    lines = _listing(moves=None, xp=90)
    assert not any(l.startswith("MOVES|") for l in lines)
    status = lq.parse_unit_promotions_response(lines)
    assert status.moves is None
    assert "offers no promotion" in narrate_unit_promotions(status)


def test_listing_below_the_threshold_does_not_say_no_moves() -> None:
    lines = _listing(moves=0, xp=40)
    status = lq.parse_unit_promotions_response(lines)
    text = narrate_unit_promotions(status)
    assert "XP 40/90" in text
    assert "no moves left" not in text
