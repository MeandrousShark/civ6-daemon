"""choose_spy_escape_route: presses the EspionageEscape popup's own button, step by step."""

from __future__ import annotations

import asyncio

import pytest
from lua_stub import CAPTURE_PRINT, needs_lua, run_generated

import civ_mcp.lua as lq
from civ_mcp import spy_escape
from civ_mcp.game_state import GameState
from civ_mcp.scripting.daemon import is_read_only

ESC = lq.ESCAPE_POPUP_STATE
BLOCKED = ["BLOCKING|ENDTURN_BLOCKING_SPY_CHOOSE_ESCAPE_ROUTE|Spy caught"]
CLEAR = ["NONE"]
FORBIDDEN = ("GetNextEscapingSpyID", "SET_ESCAPE_ROUTE", "SetHide")


def esc(status: str, *fields: str) -> list[str]:
    return ["|".join(["ESC", status, *fields])]


class FakeConn:
    """Scripted connection. Each reply list is consumed in order; every call is logged."""

    def __init__(
        self,
        blocker_replies: list[list[str]],
        popup_script: list[tuple[list[str], dict[int, str] | None]] = (),
        open_replies: list[list[str]] = (),
        states: dict[int, str] | None = None,
    ):
        self.lua_states = {7: "InGame", 12: ESC} if states is None else states
        self.blocker_replies = list(blocker_replies)
        self.popup_script = list(popup_script)
        self.open_replies = list(open_replies)
        self.calls: list[tuple] = []  # ("write", lua) or ("state", idx, lua)

    async def ensure_game_states(self) -> None:
        return None

    async def execute_write(self, lua: str, timeout: float = 5.0) -> list[str]:
        self.calls.append(("write", lua))
        if lua == lq.build_end_turn_blocking_query():
            return self.blocker_replies.pop(0)
        if lua == lq.build_escape_popup_open():
            return self.open_replies.pop(0)
        raise AssertionError(f"unexpected write: {lua[:80]!r}")

    async def execute_in_state(self, idx: int, lua: str, timeout: float = 5.0):
        self.calls.append(("state", idx, lua))
        reply, renumber = self.popup_script.pop(0)
        if renumber is not None:
            # A reconnect shifted the state indexes before this reply.
            self.lua_states = renumber
        return reply

    def writes(self) -> list[str]:
        return [c[1] for c in self.calls if c[0] == "write"]

    def state_indexes(self) -> list[int]:
        return [c[1] for c in self.calls if c[0] == "state"]


@pytest.fixture(autouse=True)
def no_settle(monkeypatch):
    monkeypatch.setattr(spy_escape, "SETTLE_S", 0)


def _choose(conn: FakeConn, route: str = "FOOT") -> str:
    return asyncio.run(spy_escape.choose_escape_route(conn, route))


# ---------------------------------------------------------------------------
# Route checks and the blocker read
# ---------------------------------------------------------------------------


def test_unknown_route_is_refused_before_any_game_call():
    conn = FakeConn([])
    out = _choose(conn, "SEA")
    assert out.startswith("Error: unknown escape route 'SEA'.")
    assert "AERODROME, HARBOR, COMMERCIAL_HUB, FOOT" in out
    assert conn.calls == []


def test_route_is_trimmed_and_case_insensitive():
    conn = FakeConn(
        [BLOCKED, CLEAR],
        popup_script=[(esc("VISIBLE"), None), (esc("PRESSED"), None)],
    )
    out = _choose(conn, " harbor ")
    assert out.startswith("Chose HARBOR as the spy's escape route.")
    assert conn.calls[-2] == ("state", 12, lq.build_escape_route_press("HARBOR"))


def test_no_blocker_writes_nothing_and_says_so():
    conn = FakeConn([CLEAR])
    assert _choose(conn) == (
        "No spy needs an escape route right now. Nothing was chosen."
    )
    assert conn.calls == [("write", lq.build_end_turn_blocking_query())]


def test_other_blockers_alone_are_not_an_escape_route():
    conn = FakeConn(
        [["BLOCKING|ENDTURN_BLOCKING_PRODUCTION|Rome needs production"]]
    )
    assert _choose(conn).startswith("No spy needs an escape route right now.")
    assert len(conn.calls) == 1


# ---------------------------------------------------------------------------
# Finding and opening the popup
# ---------------------------------------------------------------------------


def test_missing_popup_state_stops_before_opening():
    conn = FakeConn([BLOCKED], states={7: "InGame"})
    out = _choose(conn)
    assert out.startswith("Error: the EspionageEscape popup state is not loaded.")
    assert out.endswith("Nothing was chosen.")
    assert conn.calls == [("write", lq.build_end_turn_blocking_query())]


def test_visible_popup_is_not_reopened():
    conn = FakeConn(
        [BLOCKED, CLEAR],
        popup_script=[(esc("VISIBLE"), None), (esc("PRESSED"), None)],
    )
    assert _choose(conn).startswith("Chose FOOT as the spy's escape route.")
    assert lq.build_escape_popup_open() not in conn.writes()
    assert conn.state_indexes() == [12, 12]


def test_hidden_popup_is_opened_through_its_event_then_pressed():
    conn = FakeConn(
        [BLOCKED, CLEAR],
        popup_script=[(esc("HIDDEN"), None), (esc("PRESSED"), None)],
        open_replies=[["ESC|OPENED"]],
    )
    out = _choose(conn)
    assert out.startswith("Chose FOOT as the spy's escape route.")
    assert [c[0] for c in conn.calls] == ["write", "state", "write", "state", "write"]
    assert conn.calls[2] == ("write", lq.build_escape_popup_open())
    assert conn.calls[3][2] == lq.build_escape_route_press("FOOT")


def test_failed_open_stops_before_pressing():
    conn = FakeConn(
        [BLOCKED],
        popup_script=[(esc("HIDDEN"), None)],
        open_replies=[["ESC|OPEN_FAILED|nil value"]],
    )
    out = _choose(conn)
    assert out.startswith("Error: the escape popup could not be opened (OPEN_FAILED).")
    assert conn.state_indexes() == [12]


def test_popup_still_hidden_after_open_stops_before_pressing():
    conn = FakeConn(
        [BLOCKED],
        popup_script=[(esc("HIDDEN"), None), (esc("HIDDEN"), None)],
        open_replies=[["ESC|OPENED"]],
    )
    out = _choose(conn)
    assert out == "Error: the escape popup did not show. Nothing was chosen."
    assert len(conn.calls) == 4


def test_no_reply_from_the_popup_is_an_error():
    conn = FakeConn([BLOCKED], popup_script=[([], None)])
    out = _choose(conn)
    assert out.startswith("Error: no clear reply from the escape popup (NO_REPLY).")
    assert out.endswith("Nothing was chosen.")


# ---------------------------------------------------------------------------
# Pressing
# ---------------------------------------------------------------------------


def test_disabled_route_names_the_enabled_ones_and_presses_nothing():
    conn = FakeConn(
        [BLOCKED],
        popup_script=[(esc("VISIBLE"), None), (esc("DISABLED", "AERODROME,FOOT"), None)],
    )
    out = _choose(conn, "HARBOR")
    assert out == (
        "Error: HARBOR is not available for this city (enabled: AERODROME, FOOT). "
        "Nothing was chosen."
    )
    assert len(conn.blocker_replies) == 0 and len(conn.calls) == 3


def test_blocker_still_present_is_reported_without_a_retry():
    conn = FakeConn(
        [BLOCKED, BLOCKED],
        popup_script=[(esc("VISIBLE"), None), (esc("PRESSED"), None)],
    )
    out = _choose(conn)
    assert out.startswith("Pressed FOOT in the escape popup, but the escape-route blocker")
    assert "still there" in out and "Not retried" in out
    assert conn.state_indexes() == [12, 12]


def test_press_error_is_reported_and_not_retried():
    conn = FakeConn(
        [BLOCKED],
        popup_script=[(esc("VISIBLE"), None), (esc("ERROR", "bad/thing"), None)],
    )
    out = _choose(conn)
    assert out.startswith("Error: the escape popup raised an error while choosing FOOT")
    assert "bad/thing" in out and "Nothing was retried" in out
    assert conn.state_indexes() == [12, 12]


def test_unclear_press_reply_is_an_error_not_a_success():
    conn = FakeConn(
        [BLOCKED],
        popup_script=[(esc("VISIBLE"), None), ([], None)],
    )
    out = _choose(conn)
    assert out.startswith("Error: no clear reply from the escape popup while choosing FOOT")


def test_state_moved_by_a_reconnect_is_looked_up_again():
    conn = FakeConn(
        [BLOCKED, CLEAR],
        popup_script=[
            (esc("WRONG_STATE", "Other"), {15: ESC}),
            (esc("VISIBLE"), None),
            (esc("PRESSED"), None),
        ],
    )
    out = _choose(conn)
    assert out.startswith("Chose FOOT as the spy's escape route.")
    assert conn.state_indexes() == [12, 15, 15]


def test_wrong_state_twice_presses_nothing():
    conn = FakeConn(
        [BLOCKED],
        popup_script=[
            (esc("WRONG_STATE", "Other"), None),
            (esc("WRONG_STATE", "Other"), None),
        ],
    )
    out = _choose(conn)
    assert out.startswith("Error: the EspionageEscape state did not match (found Other).")
    assert conn.state_indexes() == [12, 12]


def test_no_generated_chunk_names_the_forbidden_calls():
    conn = FakeConn(
        [BLOCKED, CLEAR],
        popup_script=[(esc("HIDDEN"), None), (esc("PRESSED"), None)],
        open_replies=[["ESC|OPENED"]],
    )
    _choose(conn)
    chunks = [c[-1] for c in conn.calls]
    for route in lq.ESCAPE_ROUTE_BUTTONS:
        chunks.append(lq.build_escape_route_press(route))
    chunks += [lq.build_escape_popup_probe(), lq.build_escape_popup_open()]
    for lua in chunks:
        for token in FORBIDDEN:
            assert token not in lua, token


# ---------------------------------------------------------------------------
# Lua builders and parser (no game)
# ---------------------------------------------------------------------------


def test_press_builder_echoes_an_unknown_route_without_pressing():
    lua = lq.build_escape_route_press("SEA")
    assert lua.startswith('print("ERR:UNKNOWN_ROUTE|Unknown escape route SEA.')
    assert "OnButton" not in lua


def test_parse_takes_the_last_status_line():
    assert lq.parse_escape_popup([]) == ("NO_REPLY", [])
    assert lq.parse_escape_popup(["noise", "ESC|HIDDEN"]) == ("HIDDEN", [])
    assert lq.parse_escape_popup(
        ["ESC|DISABLED|AERODROME,FOOT", "ESC|PRESSED"]
    ) == ("PRESSED", [])
    assert lq.parse_escape_popup(["ESC|DISABLED|AERODROME,FOOT"]) == (
        "DISABLED",
        ["AERODROME,FOOT"],
    )


def test_blocker_hint_names_the_tool_next_to_the_user():
    hint = lq.BLOCKING_TOOL_MAP["ENDTURN_BLOCKING_SPY_CHOOSE_ESCAPE_ROUTE"]
    assert "user" in hint and "choose_spy_escape_route(route=...)" in hint


def test_game_state_method_delegates_to_the_module():
    gs = GameState.__new__(GameState)
    gs.conn = FakeConn(
        [BLOCKED, CLEAR],
        popup_script=[(esc("VISIBLE"), None), (esc("PRESSED"), None)],
    )
    assert asyncio.run(gs.choose_spy_escape_route("foot")).startswith(
        "Chose FOOT as the spy's escape route."
    )


def test_tool_is_a_write_that_dry_run_refuses():
    from civ_mcp.server import mcp

    tool = next(
        t for t in mcp._tool_manager.list_tools() if t.name == "choose_spy_escape_route"
    )
    assert not is_read_only(tool)
    assert tool.parameters["properties"]["route"]["default"] == "FOOT"


# ---------------------------------------------------------------------------
# The generated Lua, run under a stub popup
# ---------------------------------------------------------------------------

_POPUP_PRELUDE = (
    CAPTURE_PRINT
    + """
ContextPtr = {hidden = false, id = "EspionageEscape"}
function ContextPtr:IsHidden() return self.hidden end
function ContextPtr:GetID() return self.id end
local function button(disabled)
    return {IsDisabled = function() return disabled end}
end
Controls = {
    Button1 = button(false), Button2 = button(false),
    Button3 = button(false), Button4 = button(false),
}
function OnButton1() print("PRESS|1") end
function OnButton2() print("PRESS|2") end
function OnButton3() print("PRESS|3") end
function OnButton4() print("PRESS|4") end
LuaEvents = {
    NotificationPanel_OpenEspionageEscape = function(p) print("EVENT|" .. tostring(p)) end,
}
"""
)


def _lua(extra: str, body: str) -> list[str]:
    lines = run_generated(_POPUP_PRELUDE + extra, body)
    return [line for line in lines if line != "---END---"]


@needs_lua
def test_lua_probe_reports_visible_hidden_and_wrong_state():
    body = lq.build_escape_popup_probe()
    assert _lua("", body) == ["ESC|VISIBLE"]
    assert _lua("ContextPtr.hidden = true", body) == ["ESC|HIDDEN"]
    assert _lua('ContextPtr.id = "Other"', body) == ["ESC|WRONG_STATE|Other"]
    assert _lua("Controls.Button4 = nil", body) == ["ESC|WRONG_STATE|EspionageEscape"]


@needs_lua
def test_lua_press_calls_only_the_chosen_button():
    lines = _lua("", lq.build_escape_route_press("FOOT"))
    assert lines == ["PRESS|4", "ESC|PRESSED"]


@needs_lua
def test_lua_press_refuses_a_disabled_button_without_calling_anything():
    lines = _lua(
        "Controls.Button2 = {IsDisabled = function() return true end}",
        lq.build_escape_route_press("HARBOR"),
    )
    assert lines == ["ESC|DISABLED|AERODROME,COMMERCIAL_HUB,FOOT"]


@needs_lua
def test_lua_press_does_nothing_when_hidden_or_wrong_state():
    body = lq.build_escape_route_press("COMMERCIAL_HUB")
    assert _lua("ContextPtr.hidden = true", body) == ["ESC|HIDDEN"]
    assert _lua('ContextPtr.id = "Other"', body) == ["ESC|WRONG_STATE|Other"]


@needs_lua
def test_lua_press_reports_an_error_from_the_popup():
    lines = _lua(
        'function OnButton1() error("bad|thing") end',
        lq.build_escape_route_press("AERODROME"),
    )
    status, fields = lq.parse_escape_popup(lines)
    assert status == "ERROR" and "bad/thing" in fields[0]


@needs_lua
def test_lua_open_fires_the_notification_event_with_the_game_param():
    assert _lua("", lq.build_escape_popup_open()) == ["EVENT|23", "ESC|OPENED"]


@needs_lua
def test_lua_open_reports_a_failed_event():
    lines = _lua(
        'LuaEvents.NotificationPanel_OpenEspionageEscape = function() error("nope|x") end',
        lq.build_escape_popup_open(),
    )
    assert lq.parse_escape_popup(lines)[0] == "OPEN_FAILED"
