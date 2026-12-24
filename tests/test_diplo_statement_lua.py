"""The statement recorder, the session statement type and the incoming-deal baseline.

Run under lupa against a fake engine, like test_trade_deal_lua.py.
"""

from __future__ import annotations

import pytest

import civ_mcp.lua as lq
from civ_mcp.trade_flow import accepted_terms, expectation

lupa = pytest.importorskip("lupa.lua51")

FAKE_ENGINE = r"""
me = 0
Game = {GetLocalPlayer = function() return me end}
DiplomacyManager = {
    GetKeyName = function(v) return v end,
    FindOpenSessionID = function(_, p) return OPEN[p] or -1 end,
    GetSessionInfo = function() return {FromPlayer = 3} end,
    HasQueuedSession = function() return false end,
}
OPEN = {}
HANDLERS = {}
Events = {
    DiplomacyStatement = {
        Add = function(h) HANDLERS[#HANDLERS + 1] = h end,
        Remove = function(h)
            for i, x in ipairs(HANDLERS) do if x == h then table.remove(HANDLERS, i) break end end
        end,
    },
    DiplomacyIncomingDeal = {Add = function() end, Remove = function() end},
}
DealDirection = {OUTGOING = 1, INCOMING = 2}
DealItemTypes = {GOLD = 1, RESOURCES = 2, AGREEMENTS = 3, FAVOR = 4, CITIES = 5, GREATWORK = 6}
DealAgreementTypes = {OPEN_BORDERS = 11, JOINT_WAR = 12}
DealProposalAction = {ACCEPTED = 2, REJECTED = 3, EQUALIZE = 5, INSPECT = 6, PROPOSED = 1}
DiplomacyResponseTypes = {INITIAL = 0, ACKNOWLEDGE = 1, POSITIVE = 2, NEGATIVE = 3}
GameInfo = {Resources = {}, DiplomaticActions = {}}
Locale = {Lookup = function(s) return s end}
ContextPtr = {LookUpControl = function() return nil end}
PlayerConfigurations = setmetatable({}, {__index = function()
    return {
        GetCivilizationShortDescription = function() return "Mali" end,
        GetLeaderName = function() return "Mansa Musa" end,
    }
end})
Players = {}
for i = 0, 62 do
    Players[i] = {
        IsAlive = function() return i <= 7 end,
        IsMajor = function() return true end,
        GetDiplomacy = function() return {
            HasMet = function() return true end,
            IsAtWarWith = function() return false end,
            HasOpenBordersFrom = function() return false end,
        } end,
        GetTreasury = function() return {
            GetGoldBalance = function() return 500 end,
            GetGoldYield = function() return 40 end,
            GetTotalMaintenance = function() return 10 end,
        } end,
        GetFavor = function() return 45 end,
        GetResources = function() return {GetResourceAmount = function() return 0 end} end,
    }
end
DEAL = {}
DealManager = {
    GetWorkingDeal = function(_, _, p) return DEAL[p] end,
    HasPendingDeal = function() return false end,
}
"""


def _rt():
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    lua.globals().print = lambda *v: lines.append("\t".join(str(x) for x in v))
    lua.execute(FAKE_ENGINE)
    return lua, lines


def _statement(lua, frm: int, to: int, stype: str = "MAKE_DEAL", sid: int = 9) -> None:
    lua.execute(
        f'HANDLERS[#HANDLERS]({frm}, {to}, {{StatementType = "{stype}", '
        f'StatementSubType = "NONE", SessionID = {sid}}})'
    )


def _deal(items: str) -> str:
    """A Lua deal object with the given item tables (each a Lua table literal)."""
    return f"""{{
    GetItemCount = function() return #{{{items}}} end,
    Items = function()
        local list, k = {{{items}}}, 0
        return function() k = k + 1; return list[k] end
    end,
}}"""


def _item(frm: int, kind: int, amount: int, duration: int, value=None) -> str:
    return (
        f"{{GetFromPlayerID = function() return {frm} end, "
        f"GetType = function() return {kind} end, "
        f"GetSubType = function() return nil end, "
        f"GetAmount = function() return {amount} end, "
        f"GetDuration = function() return {duration} end, "
        f"GetValueType = function() return {value or -1} end}}"
    )


# ---------------------------------------------------------------------------
# Recorder: the counter in ExposedMembers and the reinstall
# ---------------------------------------------------------------------------


def test_counter_counts_only_statements_from_another_player_to_us():
    lua, _ = _rt()
    lua.execute(lq.build_recorder_install())
    _statement(lua, 3, 0)  # AI to us
    _statement(lua, 0, 3)  # our reply
    _statement(lua, 3, 4)  # AI to another AI
    _statement(lua, 5, 0, sid=2)  # another AI to us
    assert lua.eval("ExposedMembers.CivMcpDiploIn") == 2


def test_install_reports_the_recorder_and_does_not_double_register():
    lua, lines = _rt()
    lua.execute(lq.build_recorder_install())
    lua.execute(lq.build_recorder_install())
    assert "REC|1" in lines
    assert lua.eval("#HANDLERS") == 1
    _statement(lua, 3, 0)
    lua.execute(lq.build_recorder_install())  # current version: no reset
    assert lua.eval("ExposedMembers.CivMcpDiploIn") == 1


def test_a_version_2_recorder_is_replaced_cleanly():
    lua, _ = _rt()
    lua.execute(
        "__civmcp_dipl_ver = 2; __civmcp_dipl_handler = function() end; "
        "HANDLERS[1] = __civmcp_dipl_handler; OLD = HANDLERS[1]"
    )
    lua.execute(lq.build_recorder_install())
    assert lua.eval("__civmcp_dipl_ver") == 3
    assert lua.eval("#HANDLERS") == 1
    assert lua.eval("HANDLERS[1] ~= OLD")
    _statement(lua, 3, 0)
    assert lua.eval("ExposedMembers.CivMcpDiploIn") == 1


# ---------------------------------------------------------------------------
# Session query: the latest AI statement of each open session
# ---------------------------------------------------------------------------


def test_session_line_carries_the_latest_statement_of_that_session():
    lua, lines = _rt()
    lua.execute(lq.build_recorder_install())
    lua.execute("OPEN[3] = 9")
    _statement(lua, 3, 0, "MAKE_DEAL", sid=8)
    _statement(lua, 3, 0, "WARNING_DONT_SETTLE_NEAR_ME", sid=9)
    _statement(lua, 0, 3, "MAKE_DEAL", sid=9)  # our reply does not count
    _statement(lua, 3, 0, "INCOMING_DEAL", sid=9)  # pseudo statement, skipped
    lines.clear()
    lua.execute(lq.build_diplomacy_session_query())
    session = next(line for line in lines if line.startswith("SESSION|"))
    assert session.split("|")[9] == "WARNING_DONT_SETTLE_NEAR_ME"
    parsed = lq.parse_diplomacy_sessions(lines)
    assert [s.statement_type for s in parsed] == ["WARNING_DONT_SETTLE_NEAR_ME"]


def test_session_without_a_logged_statement_is_unknown():
    lua, lines = _rt()
    lua.execute("OPEN[3] = 9")  # no recorder installed: no log at all
    lua.execute(lq.build_diplomacy_session_query())
    parsed = lq.parse_diplomacy_sessions(lines)
    assert [s.statement_type for s in parsed] == [""]


# ---------------------------------------------------------------------------
# Incoming-deal baseline (read before an accept)
# ---------------------------------------------------------------------------


def test_incoming_read_prints_the_items_snapshot_and_position():
    lua, lines = _rt()
    lua.execute(lq.build_recorder_install())
    lua.execute("OPEN[3] = 9")
    lua.execute(
        "DEAL[3] = "
        + _deal(
            _item(3, 1, 18, 0) + ", " + _item(3, 1, 8, 30),
        )
    )
    lines.clear()
    lua.execute(lq.build_incoming_deal_read(3))
    assert "SES|9" in lines
    assert "AITEM|THEM|GOLD|18|0|" in lines
    assert "AITEM|THEM|GOLD|8|30|" in lines
    assert "SNAP|500|30.0|45|0" in lines
    assert "SEQ|0" in lines
    terms = accepted_terms(lines)
    exp = expectation(*terms)
    assert (exp.gold, exp.gpt) == (18, 8)


def test_incoming_read_without_a_session_says_so():
    lua, lines = _rt()
    lua.execute(lq.build_incoming_deal_read(3))
    assert lines[0] == "NO_SESSION"


def test_incoming_read_with_no_deal_has_a_snapshot_and_no_items():
    lua, lines = _rt()
    lua.execute("OPEN[3] = 9")
    lua.execute("DEAL[3] = nil")
    lines.clear()
    lua.execute(lq.build_incoming_deal_read(3))
    assert not any(line.startswith("AITEM|") for line in lines)
    assert "SNAP|500|30.0|45|0" in lines


# ---------------------------------------------------------------------------
# Parsing: a deal is shown only when its session's statement allows it
# ---------------------------------------------------------------------------

SESSION = "SESSION|9|3|Mali|Mansa Musa|Greetings|||0|{stype}"
DEAL_LINE = "DEAL_ITEM|3|THEM|GOLD|Gold (lump sum)|18|0"


def test_deal_under_a_known_non_deal_statement_is_dropped():
    lines = [SESSION.format(stype="WARNING_DONT_SETTLE_NEAR_ME"), DEAL_LINE]
    (s,) = lq.parse_diplomacy_sessions(lines)
    assert s.deal_summary == ""
    assert s.statement_type == "WARNING_DONT_SETTLE_NEAR_ME"


def test_deal_under_a_deal_statement_is_shown_and_confirmed():
    lines = [SESSION.format(stype="MAKE_DEAL"), DEAL_LINE]
    (s,) = lq.parse_diplomacy_sessions(lines)
    assert s.deal_summary == "They offer: Gold (lump sum) x18"
    assert s.deal_unconfirmed is False


def test_deal_under_an_unknown_statement_is_shown_but_unconfirmed():
    lines = [SESSION.format(stype="?"), DEAL_LINE]
    (s,) = lq.parse_diplomacy_sessions(lines)
    assert s.statement_type == ""
    assert s.deal_summary == "They offer: Gold (lump sum) x18"
    assert s.deal_unconfirmed is True


def test_session_lines_without_the_statement_field_still_parse():
    (s,) = lq.parse_diplomacy_sessions(["SESSION|9|3|Mali|Mansa Musa|x|y|a|0"])
    assert s.statement_type == "" and s.is_at_war is False


def test_pending_deal_under_a_known_non_deal_session_is_not_listed():
    lines = [
        "DEAL|3|Mali|Mansa Musa|1|WARNING_DONT_SETTLE_NEAR_ME",
        "ITEM|3|THEM|GOLD|Gold (lump sum)|18|0",
    ]
    assert lq.parse_pending_deals_response(lines) == []


def test_pending_deal_under_an_unknown_open_session_is_listed_unconfirmed():
    deals = lq.parse_pending_deals_response(
        ["DEAL|3|Mali|Mansa Musa|1|?", "ITEM|3|THEM|GOLD|Gold (lump sum)|18|0"]
    )
    assert [d.other_player_id for d in deals] == [3]
    assert deals[0].unconfirmed is True and deals[0].session_open is True


def test_queued_deal_without_a_session_is_listed_as_before():
    (d,) = lq.parse_pending_deals_response(
        ["DEAL|3|Mali|Mansa Musa|0|?", "ITEM|3|THEM|GOLD|Gold (lump sum)|18|0"]
    )
    assert d.session_open is False and d.unconfirmed is False


def test_statement_sets_are_the_game_names():
    assert lq.DEAL_STATEMENTS >= {"MAKE_DEAL", "MAKE_PEACE"}
    assert lq.WAR_DECLARATIONS >= {"DECLARE_SURPRISE_WAR", "DECLARE_FORMAL_WAR"}
    assert not (lq.DEAL_STATEMENTS & lq.WAR_DECLARATIONS)
    assert lq.is_known_non_deal("WARNING_DONT_SETTLE_NEAR_ME")
    assert not lq.is_known_non_deal("MAKE_DEAL")
    assert not lq.is_known_non_deal("")
