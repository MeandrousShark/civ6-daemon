"""get_pending_trades finds AI-initiated deals even with no open session (T172 Kongo)."""

from __future__ import annotations

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402
from civ_mcp import narrate as nr  # noqa: E402

STUB = """
Game = {GetLocalPlayer = function() return 0 end}
Locale = {Lookup = function(s) return s end}
DealDirection = {INCOMING = "in"}
DealItemTypes = {GOLD = 1, RESOURCES = 2, AGREEMENTS = 3, CITIES = 4, FAVOR = 5, GREATWORK = 6}
DealAgreementTypes = {OPEN_BORDERS = 10, JOINT_WAR = 11, ALLIANCE = 12, MAKE_PEACE = 13,
    RESEARCH_AGREEMENT = 14, THIRD_PARTY_WAR = 15}
GameInfo = {Resources = {[7] = {Name = "Tobacco"}}}
PlayerConfigurations = {}
for i = 1, 2 do
    PlayerConfigurations[i] = {
        GetCivilizationShortDescription = function() return "Civ" .. i end,
        GetLeaderName = function() return "Leader" .. i end,
    }
end
local function item(from, t, sub, amount, duration, value, nameId)
    return {
        GetFromPlayerID = function() return from end, GetType = function() return t end,
        GetSubType = function() return sub end, GetAmount = function() return amount end,
        GetDuration = function() return duration end, GetValueType = function() return value end,
        GetValueTypeNameID = function() return nameId end,
    }
end
function mkdeal(items)
    return {
        GetItemCount = function() return #items end,
        Items = function()
            local k = 0
            return function() k = k + 1; return items[k] end
        end,
    }
end
DEALS = {}
SESSIONS = {}
-- Player 1 queued its deal to us (AI-initiated). A working deal we proposed and they refused is not pending.
PENDING = {[1] = true}
DealManager = {
    GetWorkingDeal = function(_, me, p) return DEALS[p] end,
    HasPendingDeal = function(me, p) return PENDING[p] == true end,
}
DiplomacyManager = {FindOpenSessionID = function(me, p) return SESSIONS[p] or -1 end}
local function player(i, major)
    return {
        IsAlive = function() return true end, IsMajor = function() return major end,
        GetCities = function() return {FindID = function(_, id) if id == 99 then return {GetName = function() return "Fallback" end} end end} end,
    }
end
Players = {[0] = {GetDiplomacy = function() return {HasMet = function() return true end} end},
           [1] = player(1, true), [2] = player(2, true)}
-- Kongo-style peace deal: peace both ways, a city, lump gold, gold per turn, a resource
DEALS[1] = mkdeal({
    item(1, 3, 13, 0, 0, -1),
    item(0, 3, 13, 0, 0, -1),
    item(1, 4, 0, 0, 0, 5, "LOC_CITY_NAME_MBANZA"),
    item(1, 4, 0, 0, 0, 99, nil),
    item(1, 1, 0, 317, 0, -1),
    item(1, 1, 0, 21, 30, -1),
    item(1, 2, 0, 2, 0, 7),
})
"""


def _scan(extra: str = "") -> list[lq.PendingDeal]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    lua.globals().print = lambda *v: lines.append("\t".join(str(x) for x in v))
    lua.execute(STUB + extra)
    lua.execute(lq.build_pending_deals_query())
    return lq.parse_pending_deals_response(lines)


def test_deal_without_open_session_is_listed_and_flagged() -> None:
    deals = _scan()
    assert [d.other_player_id for d in deals] == [1]
    assert deals[0].session_open is False


def test_open_session_is_flagged_open() -> None:
    assert _scan("SESSIONS[1] = 4")[0].session_open is True


def test_our_refused_proposal_is_skipped_without_session() -> None:
    # Gaul case: our proposal was refused, its working deal stays in the INCOMING slot.
    assert _scan("PENDING[1] = false") == []


def test_only_queued_deal_is_listed_beside_a_stale_one() -> None:
    extra = "DEALS[2] = mkdeal({item(2, 1, 0, 236, 0, -1)}); PENDING[2] = false"
    assert [d.other_player_id for d in _scan(extra)] == [1]


def test_refused_proposal_still_listed_when_session_open() -> None:
    deals = _scan("PENDING[1] = false; SESSIONS[1] = 4")
    assert [d.other_player_id for d in deals] == [1]
    assert deals[0].session_open is True


def test_missing_pending_api_skips_the_filter() -> None:
    assert [
        d.other_player_id
        for d in _scan("PENDING[1] = false; DealManager.HasPendingDeal = nil")
    ] == [1]


def test_items_are_readable() -> None:
    d = _scan()[0]
    names = [(i.item_type, i.name, i.amount, i.duration) for i in d.items_from_them]
    assert ("CITY", "LOC_CITY_NAME_MBANZA", 0, 0) in names
    assert ("CITY", "Fallback", 0, 0) in names  # name id missing: looked up by city id
    assert ("GOLD", "Gold (lump sum)", 317, 0) in names
    assert ("GOLD", "Gold per turn", 21, 30) in names
    assert ("RESOURCE", "Tobacco", 2, 0) in names
    assert [i.name for i in d.items_from_us] == ["Peace Treaty"]
    assert any(i.name == "Peace Treaty" for i in d.items_from_them)


def test_empty_and_missing_deals_are_ignored() -> None:
    assert _scan("DEALS[1] = mkdeal({}); DEALS[2] = nil") == []


def test_narration_marks_queued_deal_and_lists_cities() -> None:
    text = nr.narrate_pending_deals(_scan())
    assert "no open diplomacy session" in text
    assert "Mutual:" in text and "Peace Treaty" in text
    assert "LOC_CITY_NAME_MBANZA" in text and "Gold (lump sum) x317" in text
    assert "no open diplomacy session" not in nr.narrate_pending_deals(
        _scan("SESSIONS[1] = 4")
    )


def test_open_session_with_a_non_deal_statement_lists_no_deal() -> None:
    # Mali case: our old working deal sits in the INCOMING slot under a warning.
    log = (
        "__civmcp_dipl_log = {{from = 1, to = 0, sid = 4, "
        'stype = "WARNING_DONT_SETTLE_NEAR_ME", sub = "NONE"}}'
    )
    assert _scan(f"SESSIONS[1] = 4; {log}") == []


def test_open_session_with_a_deal_statement_is_confirmed() -> None:
    log = (
        "__civmcp_dipl_log = {{from = 1, to = 0, sid = 4, "
        'stype = "MAKE_DEAL", sub = "NONE"}}'
    )
    (deal,) = _scan(f"SESSIONS[1] = 4; {log}")
    assert deal.unconfirmed is False


def test_open_session_without_a_logged_statement_is_unconfirmed() -> None:
    (deal,) = _scan("SESSIONS[1] = 4")
    assert deal.session_open is True and deal.unconfirmed is True
