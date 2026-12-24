"""propose_peace: a MAKE_DEAL deal holding the locked white-peace agreement.

The steps are paced like form_alliance: open, wait for the acknowledge, send,
wait for the AI's answer to be processed, accept only an AI acceptance of the
deal as built, close, re-read the war state. The deal chunk runs under lupa so
its read-back guard is tested against the items the game would hold.
"""

from __future__ import annotations

import asyncio

import pytest
from trade_fakes import PROPOSED, TradeConn, ack_event, response_event

import civ_mcp.lua as lq
from civ_mcp.diplo_log import DiplomacyLogWatch
from civ_mcp.game_state import GameState

HEADER = "Game Turn, From, To, Initiator, Type, SubType, Message\n"
# The AI's answer logged as queued on turn 70, the turn the fake reports
ANSWER_PENDING_ROW = (
    "70, 3, 0, 0, MAKE_DEAL, AI_ACCEPT_DEAL, POSITIVE, Adding to pending\n"
)
ACCEPT = response_event("ACCEPTED", "AI_ACCEPT_DEAL", PROPOSED)
REFUSE = response_event("REJECTED", "AI_REFUSE_DEAL", PROPOSED)
COUNTER = response_event("ADJUSTED", "NONE", PROPOSED)
PEACE_KEY = "US|AGREEMENT|0|?|0"
MIRROR_KEY = "THEM|AGREEMENT|0|?|0"
MIRROR_LUA = (
    "local it = ADD(DealItemTypes.AGREEMENTS, 3) "
    "it.sub = DealAgreementTypes.MAKE_PEACE"
)
KEY_STEPS = {
    "check",
    "prepare",
    "request",
    "propose",
    "accept",
    "accept_declined",
    "close",
    "states",
}


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    async def fast(_s):
        return None

    monkeypatch.setattr(asyncio, "sleep", fast)


class PeaceConn(TradeConn):
    """The check, the MAKE_DEAL deal with the peace agreement, the answer, the war read.

    ``answer`` is the AI's event line, shown after ``late_polls`` polls once the
    deal is sent (None: no answer). ``queued`` logs the answer as queued in
    DiplomacyManager.csv at the send, so it is never processed (needs ``csv``).
    ``send_reply`` replaces the send chunk's reply (a refusal). ``peace`` is the
    war state the re-read after the close finds.
    """

    def __init__(
        self,
        peace: bool = False,
        answer: str | None = None,
        late_polls: int = 0,
        ack: bool = True,
        csv=None,
        queued: bool = False,
        send_reply: list[str] | None = None,
    ) -> None:
        super().__init__()
        self.peace = peace
        self.answer = answer
        self.late_polls = late_polls
        self.ack = ack
        self.csv = csv
        self.queued = queued
        self.send_reply = send_reply
        self.check_reply = ["OK:CHECKED"]
        self.sent_peace = False
        self.polls_after_send = 0

    async def execute_write(self, lua, timeout=5.0):
        if "OK:CHECKED" in lua:
            self.steps.append("check")
            self.writes.append(lua)
            return self.check_reply
        if "SendWorkingDeal" in lua and "DealAgreementTypes.MAKE_PEACE" in lua:
            self.steps.append("propose")
            self.writes.append(lua)
            if self.send_reply is not None:
                return self.send_reply
            self.sent_peace = True
            self.sends.append("peace")
            if self.queued:
                with open(self.csv, "a") as fh:
                    fh.write(ANSWER_PENDING_ROW)
            return ["TERMS|" + PEACE_KEY, f"SENT|{PROPOSED}|2"]
        if "AT_PEACE" in lua:
            self.steps.append("states")
            return ["AT_PEACE" if self.peace else "AT_WAR"]
        if 'print("EVT|"' in lua:
            self.steps.append("events")
            return self._events()
        return await super().execute_write(lua, timeout)

    def _events(self) -> list[str]:
        lines = ["REC|1", "SES|3", "SEQ|9"]
        if not self.sent_peace:
            if self.ack:
                lines.append(ack_event())
            return lines
        self.polls_after_send += 1
        if self.answer is not None and self.polls_after_send > self.late_polls:
            lines.append(self.answer)
        return lines


def _run(conn: PeaceConn, gs: GameState | None = None) -> str:
    gs = gs or GameState(conn)  # type: ignore[arg-type]
    return asyncio.run(gs.propose_peace(3))


def _key_steps(conn: PeaceConn) -> list[str]:
    return [s for s in conn.steps if s in KEY_STEPS]


def _writes_with(conn: PeaceConn, text: str) -> list[str]:
    return [w for w in conn.writes if text in w]


# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------


def test_the_check_builder_sends_nothing() -> None:
    lua = lq.build_propose_peace_check(3)
    for call in ("RequestSession", "SendWorkingDeal", "CloseSession"):
        assert call not in lua
    assert "OK:CHECKED" in lua


def test_the_session_request_is_the_plain_make_deal_request() -> None:
    lua = lq.build_trade_request_session(3)
    assert '"MAKE_DEAL"' in lua
    assert "MAKE_PEACE" not in lua


# ---------------------------------------------------------------------------
# The deal chunk, run under lupa
# ---------------------------------------------------------------------------

PEACE_ENV = r"""
local me = 0
Game = {GetLocalPlayer = function() return me end}
CALLS = {}
local function note(...) CALLS[#CALLS + 1] = table.concat({...}, "|") end
DealItemTypes = {GOLD = 1, RESOURCES = 2, AGREEMENTS = 3, FAVOR = 4, CITIES = 5}
DealAgreementTypes = {OPEN_BORDERS = 11, JOINT_WAR = 12, MAKE_PEACE = 9}
DealDirection = {OUTGOING = 1, INCOMING = 2}
DealProposalAction = {PENDING = 0, PROPOSED = 2, ACCEPTED = 3, REJECTED = 4}
GameInfo = {Resources = {}}
ITEMS = {}
local function newItem(kind, from)
    local it = {kind = kind, from = from, sub = -1, amount = 0, duration = 0, value = -1, locked = false}
    it.SetSubType = function(_, v) it.sub = v end
    it.SetLocked = function(_, v) it.locked = v end
    it.SetAmount = function(_, v) it.amount = v end
    it.SetDuration = function(_, v) it.duration = v end
    it.SetValueType = function(_, v) it.value = v end
    it.GetFromPlayerID = function() return it.from end
    it.GetType = function() return it.kind end
    it.GetSubType = function() return it.sub end
    it.GetAmount = function() return it.amount end
    it.GetDuration = function() return it.duration end
    it.GetValueType = function() return it.value end
    return it
end
function ADD(kind, from)
    local it = newItem(kind, from)
    ITEMS[#ITEMS + 1] = it
    return it
end
OUT = {
    AddItemOfType = function(_, kind, from)
        if NO_ITEM then return nil end
        return ADD(kind, from)
    end,
    Items = function()
        local i = 0
        return function() i = i + 1; return ITEMS[i] end
    end,
    Validate = function() note("Validate"); VALIDATE() end,
}
DealManager = {
    HasPendingDeal = function() return PENDING or false end,
    ClearWorkingDeal = function()
        for i = #ITEMS, 1, -1 do ITEMS[i] = nil end
        note("Clear")
    end,
    GetWorkingDeal = function() return OUT end,
    SendWorkingDeal = function(action) note("Send", action) end,
}
DiplomacyManager = {
    FindOpenSessionID = function(_, other)
        if other == 3 and SESSION then return SESSION end
        return -1
    end,
    GetSessionInfo = function() return {FromPlayer = 0} end,
}
"""


def _peace_rt(
    validate: str = "",
    session: int | None = 9,
    no_item: bool = False,
    pending: bool = False,
):
    lupa = pytest.importorskip("lupa.lua51")
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    lua.globals().print = lambda *v: lines.append("\t".join(str(x) for x in v))
    lua.execute(PEACE_ENV)
    session_text = "nil" if session is None else str(session)
    lua.execute(
        f"SESSION = {session_text}\n"
        f"NO_ITEM = {str(no_item).lower()}\n"
        f"PENDING = {str(pending).lower()}\n"
        f"function VALIDATE() {validate} end\n"
    )
    return lua, lines


def _calls(lua) -> list[str]:
    return [lua.eval(f"CALLS[{i}]") for i in range(1, lua.eval("#CALLS") + 1)]


def _items(lua) -> list[tuple]:
    return [
        (
            lua.eval(f"ITEMS[{i}].kind"),
            lua.eval(f"ITEMS[{i}].from"),
            lua.eval(f"ITEMS[{i}].sub"),
            lua.eval(f"ITEMS[{i}].locked"),
        )
        for i in range(1, lua.eval("#ITEMS") + 1)
    ]


def test_the_deal_is_one_locked_peace_agreement_from_us_validated_then_sent() -> None:
    lua, lines = _peace_rt()
    lua.execute(lq.build_peace_propose(3, 9))
    assert _calls(lua) == ["Clear", "Validate", "Send|2"]
    assert _items(lua) == [(3, 0, 9, True)]
    assert f"TERMS|{PEACE_KEY}" in lines
    assert "SENT|2|0" in lines


def test_the_ais_mirrored_peace_item_from_validate_is_allowed() -> None:
    lua, lines = _peace_rt(validate=MIRROR_LUA)
    lua.execute(lq.build_peace_propose(3, 9))
    assert _calls(lua) == ["Clear", "Validate", "Send|2"]
    assert f"TERMS|{PEACE_KEY};{MIRROR_KEY}" in lines
    assert "SENT|2|0" in lines


def test_an_extra_item_from_us_means_nothing_is_sent() -> None:
    lua, lines = _peace_rt(
        validate="local it = ADD(DealItemTypes.GOLD, 0) it.amount = 50"
    )
    lua.execute(lq.build_peace_propose(3, 9))
    assert not any(c.startswith("Send") for c in _calls(lua))
    assert "EXTRA|US|GOLD|50||0" in lines
    assert not any(ln.startswith("SENT|") for ln in lines)


def test_an_extra_item_from_the_ai_means_nothing_is_sent() -> None:
    lua, lines = _peace_rt(
        validate="local it = ADD(DealItemTypes.GOLD, 3) it.amount = 20"
    )
    lua.execute(lq.build_peace_propose(3, 9))
    assert not any(c.startswith("Send") for c in _calls(lua))
    assert "EXTRA|THEM|GOLD|20||0" in lines


def test_a_second_peace_item_from_the_ai_is_an_extra_and_nothing_is_sent() -> None:
    lua, lines = _peace_rt(validate=MIRROR_LUA + " " + MIRROR_LUA)
    lua.execute(lq.build_peace_propose(3, 9))
    assert not any(c.startswith("Send") for c in _calls(lua))
    assert f"EXTRA|{MIRROR_KEY}" in lines


def test_no_peace_item_means_nothing_is_sent() -> None:
    lua, lines = _peace_rt(no_item=True)
    lua.execute(lq.build_peace_propose(3, 9))
    assert "NO_PEACE_ITEM" in lines
    assert not any(c.startswith("Send") for c in _calls(lua))


def test_a_failed_validate_sends_nothing() -> None:
    lua, lines = _peace_rt(validate='error("no validate")')
    lua.execute(lq.build_peace_propose(3, 9))
    assert any(ln.startswith("ERR:VALIDATE_FAILED") for ln in lines)
    assert not any(c.startswith("Send") for c in _calls(lua))


def test_no_open_session_sends_nothing() -> None:
    lua, lines = _peace_rt(session=None)
    lua.execute(lq.build_peace_propose(3, 9))
    assert any(ln.startswith("ERR:NO_SESSION") for ln in lines)
    assert _calls(lua) == []


def test_a_pending_deal_sends_nothing() -> None:
    lua, lines = _peace_rt(pending=True)
    lua.execute(lq.build_peace_propose(3, 9))
    assert "PENDING_DEAL" in lines
    assert _calls(lua) == []


# ---------------------------------------------------------------------------
# Outcomes of the paced flow
# ---------------------------------------------------------------------------


def test_accepted_peace_is_accepted_and_reported() -> None:
    conn = PeaceConn(peace=True, answer=ACCEPT)
    out = _run(conn)
    assert out == "ACCEPTED|Peace established with Egypt"
    assert _key_steps(conn) == [
        "check",
        "prepare",
        "request",
        "propose",
        "accept",
        "close",
        "states",
    ]
    assert _writes_with(conn, 'RequestSession(me, target, "MAKE_DEAL")')
    assert not _writes_with(conn, "RequestSession(me, target, \"MAKE_PEACE\")")


def test_the_acceptance_is_checked_against_the_deal_as_built() -> None:
    conn = PeaceConn(peace=True, answer=ACCEPT)
    _run(conn)
    accept = _writes_with(conn, "ACCEPT_SENT|")
    assert accept and PEACE_KEY in accept[0]


def test_refused_peace_is_closed_and_reported_rejected() -> None:
    conn = PeaceConn(peace=False, answer=REFUSE)
    out = _run(conn)
    assert out == "REJECTED|Egypt rejected your peace offer"
    assert "accept" not in conn.steps
    assert "close" in conn.steps


def test_a_counter_is_not_accepted_and_its_terms_are_listed() -> None:
    conn = PeaceConn(peace=False, answer=COUNTER)
    out = _run(conn)
    assert out.startswith(
        "Error: Egypt did not accept the proposal as made and countered; "
        "nothing was accepted."
    )
    assert "We give: 7 gold" in out
    assert "They give: 1x Wine" in out
    assert "No peace was made" in out
    assert "accept" not in conn.steps
    assert "accept_declined" in conn.steps


def test_an_accepted_answer_with_changed_terms_is_not_accepted() -> None:
    conn = PeaceConn(peace=False, answer=ACCEPT)
    conn.terms_differ = True
    out = _run(conn)
    assert out.startswith(
        "Error: Egypt did not accept the proposal as made and countered"
    )
    assert "accept" not in conn.steps
    assert "accept_declined" in conn.steps


def test_a_late_answer_is_waited_for_before_the_close() -> None:
    conn = PeaceConn(peace=True, answer=ACCEPT, late_polls=5)
    out = _run(conn)
    assert out == "ACCEPTED|Peace established with Egypt"
    after_send = conn.steps[conn.steps.index("propose") :]
    # Five polls with no answer, then the poll that shows it, before the accept
    assert after_send[: after_send.index("accept")].count("events") >= 6


def test_an_answer_queued_and_never_processed_is_never_closed_over(tmp_path) -> None:
    csv = tmp_path / "DiplomacyManager.csv"
    csv.write_text(HEADER)
    conn = PeaceConn(answer=None, csv=csv, queued=True)
    gs = GameState(conn)  # type: ignore[arg-type]
    gs._diplo_log = DiplomacyLogWatch(csv)
    out = _run(conn, gs)
    assert out.startswith("Error: Egypt did not answer the peace proposal in time")
    assert "left open on purpose" in out
    assert "close" not in conn.steps
    assert "states" in conn.steps  # the re-read still runs; nothing is closed


def test_no_answer_and_no_queued_reply_is_an_error_after_the_close() -> None:
    conn = PeaceConn(peace=False, answer=None)
    out = _run(conn)
    assert out == (
        "Error: Egypt did not answer the peace proposal in time; "
        "the peace was not confirmed"
    )
    assert _key_steps(conn)[-2:] == ["close", "states"]


def test_no_answer_reports_accepted_when_the_reread_shows_peace() -> None:
    conn = PeaceConn(peace=True, answer=None)
    out = _run(conn)
    assert out == (
        "ACCEPTED|Peace established with Egypt\n"
        "The AI did not answer in time, but the state re-read shows peace."
    )


def test_an_unacknowledged_session_sends_nothing() -> None:
    conn = PeaceConn(ack=False)
    out = _run(conn)
    assert out.startswith("Error: the game did not acknowledge the peace session")
    assert "propose" not in conn.steps


def test_an_extra_item_is_refused_before_anything_is_sent() -> None:
    conn = PeaceConn(
        send_reply=["TERMS|US|AGREEMENT|0|?|0;US|GOLD|50||0", "EXTRA|US|GOLD|50||0"]
    )
    out = _run(conn)
    assert out == (
        "Error: the deal held items other than the white peace agreement "
        "(US|GOLD|50||0); nothing was sent"
    )
    assert conn.sent_peace is False
    assert conn.polls_after_send == 0


def test_a_missing_peace_item_is_refused_before_anything_is_sent() -> None:
    conn = PeaceConn(send_reply=["NO_PEACE_ITEM"])
    out = _run(conn)
    assert out == (
        "Error: the game did not add the white peace agreement to the deal; "
        "nothing was sent"
    )
    assert conn.polls_after_send == 0


# ---------------------------------------------------------------------------
# Checks send nothing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "code",
    [
        "ERR:NOT_AT_WAR|Not at war with player 3",
        "ERR:CANNOT_MAKE_PEACE|10-turn war cooldown or other restriction",
    ],
)
def test_a_failed_check_reports_the_error_and_sends_nothing(code: str) -> None:
    conn = PeaceConn()
    conn.check_reply = [code]
    out = _run(conn)
    assert out == "Error: " + code[len("ERR:") :]
    assert conn.steps == ["check"]


# ---------------------------------------------------------------------------
# The at-war guard: peace is proposed at war, trades and alliances keep it
# ---------------------------------------------------------------------------

AT_WAR_BAIL = "ERR:AT_WAR|Cannot trade while at war"


def test_the_peace_session_builders_have_no_at_war_bail() -> None:
    for lua in (
        lq.build_trade_prepare(3, allow_war=True),
        lq.build_trade_request_session(3, allow_war=True),
    ):
        assert "IsAtWarWith" not in lua
        assert AT_WAR_BAIL not in lua
        assert "HasMet(target)" in lua
        assert "ERR:NOT_MET" in lua


def test_the_trade_session_builders_keep_the_at_war_bail() -> None:
    for lua in (
        lq.build_trade_prepare(3),
        lq.build_trade_request_session(3),
    ):
        assert "if pDiplo:IsAtWarWith(target) then" in lua
        assert AT_WAR_BAIL in lua


def test_the_rest_of_the_peace_path_has_no_at_war_bail() -> None:
    for lua in (
        lq.build_trade_events(3, 0),
        lq.build_peace_propose(3, 9),
        lq.build_trade_accept(3, 9, ["US|AGREEMENT|0|?|0"]),
        lq.build_close_own_session(3, 9),
        lq.build_clear_trade_deal(3),
        lq.build_incoming_deal_read(3),
    ):
        assert "IsAtWarWith" not in lua
        assert AT_WAR_BAIL not in lua


def test_the_peace_check_is_the_one_builder_that_needs_war() -> None:
    lua = lq.build_propose_peace_check(3)
    assert "IsAtWarWith" in lua
    assert "ERR:NOT_AT_WAR" in lua


REQUEST_ENV = r"""
local me = 0
Game = {GetLocalPlayer = function() return me end}
Players = {[0] = {GetDiplomacy = function()
    return {HasMet = function() return true end,
            IsAtWarWith = function() return AT_WAR end}
end}}
CALLS = {}
DiplomacyManager = {
    FindOpenSessionID = function() return -1 end,
    RequestSession = function(_, _, kind) CALLS[#CALLS + 1] = "Request|" .. kind end,
}
"""


def _request_rt(at_war: bool):
    lupa = pytest.importorskip("lupa.lua51")
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    lua.globals().print = lambda *v: lines.append("\t".join(str(x) for x in v))
    lua.execute(REQUEST_ENV)
    lua.execute(f"AT_WAR = {str(at_war).lower()}")
    return lua, lines


def test_a_peace_session_request_goes_out_while_at_war() -> None:
    lua, lines = _request_rt(at_war=True)
    lua.execute(lq.build_trade_request_session(3, allow_war=True))
    assert _calls(lua) == ["Request|MAKE_DEAL"]
    assert "REQUESTED" in lines
    assert AT_WAR_BAIL not in lines


def test_a_trade_session_request_is_refused_while_at_war() -> None:
    lua, lines = _request_rt(at_war=True)
    lua.execute(lq.build_trade_request_session(3))
    assert _calls(lua) == []
    assert AT_WAR_BAIL in lines


def _record_session_builders(monkeypatch) -> list[tuple[str, bool]]:
    calls: list[tuple[str, bool]] = []

    def recorder(name: str):
        real = getattr(lq, name)

        def spy(player: int, **kwargs):
            calls.append((name, kwargs.get("allow_war", False)))
            return real(player, **kwargs)

        return spy

    for name in ("build_trade_prepare", "build_trade_request_session"):
        monkeypatch.setattr(lq, name, recorder(name))
    return calls


def test_the_peace_flow_opens_its_session_with_allow_war(monkeypatch) -> None:
    calls = _record_session_builders(monkeypatch)
    conn = PeaceConn(peace=True, answer=ACCEPT)
    assert _run(conn) == "ACCEPTED|Peace established with Egypt"
    assert calls == [
        ("build_trade_prepare", True),
        ("build_trade_request_session", True),
    ]


def test_a_trade_flow_opens_its_session_with_the_at_war_guard(monkeypatch) -> None:
    calls = _record_session_builders(monkeypatch)
    gold = [{"type": "GOLD", "amount": 10}]
    gs = GameState(TradeConn())  # type: ignore[arg-type]
    asyncio.run(gs.propose_trade(3, gold, []))
    assert calls[:2] == [
        ("build_trade_prepare", False),
        ("build_trade_request_session", False),
    ]
