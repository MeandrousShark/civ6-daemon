"""send_diplomatic_action reads delegation, embassy and friendship back before reporting."""

from __future__ import annotations

import asyncio

import pytest

import civ_mcp.game_state as game_state_mod
from civ_mcp.game_state import GameState
from civ_mcp.lua.diplomacy import (
    DIPLO_ACTIONS,
    build_diplo_state_read,
    build_send_diplo_action,
    diplo_action_verdict,
    parse_diplo_state,
)
from civ_mcp.scripting.rails import fixed_price, is_spending

SENT = "OK:SENT|Delegation sent to Russia"


@pytest.fixture
def events(monkeypatch):
    """Shared log: the fake conn appends send/read, the fake sleep appends its delay."""
    log: list[str] = []

    async def fake_sleep(seconds, *_a, **_k):
        log.append(f"sleep:{seconds}")

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    return log


class _Conn:
    def __init__(self, events, send_lines, post_lines=None, read_error=None):
        self.events = events
        self.send_lines = send_lines
        self.post_lines = post_lines or []
        self.read_error = read_error
        self.calls: list[str] = []

    async def execute_write(self, lua: str, timeout: float = 5.0) -> list[str]:
        self.calls.append(lua)
        if "RequestSession" in lua:
            self.events.append("send")
            return list(self.send_lines)
        if 'print("STATE|"' in lua:
            self.events.append("read")
            if self.read_error is not None:
                raise self.read_error
            return list(self.post_lines)
        return []


def _pre(gold="120", dele="0", emb="0", friend="0") -> str:
    return f"PRE|{gold}|{dele}|{emb}|{friend}|Russia"


def _state(gold="120", dele="0", emb="0", friend="0") -> list[str]:
    return [f"STATE|{gold}|{dele}|{emb}|{friend}|Russia", "---END---"]


def _run(conn, action: str, monkeypatch) -> str:
    gs = GameState(conn)  # type: ignore[arg-type]

    async def _no_close(*_a, **_k):
        return None

    monkeypatch.setattr(gs, "_close_diplomacy_view_after", _no_close)
    return asyncio.run(gs.send_diplomatic_action(2, action))


def _send_lines(pre: str | None = None, ok: str = SENT) -> list[str]:
    lines = [pre] if pre is not None else []
    return [*lines, ok, "---END---"]


def _delay() -> str:
    return f"sleep:{game_state_mod._DIPLO_VERIFY_S}"


# Delegation and embassy


def test_delegation_accepted_when_flag_and_gold_show_it(events, monkeypatch):
    conn = _Conn(events, _send_lines(_pre("120", "0")), _state("95", "1"))
    out = _run(conn, "DIPLOMATIC_DELEGATION", monkeypatch)
    assert out == "ACCEPTED|Russia accepted your delegation"
    assert events == ["send", _delay(), "read"]


def test_delegation_accepted_on_gold_drop_alone(events, monkeypatch):
    conn = _Conn(events, _send_lines(_pre("120", "0")), _state("95", "0"))
    out = _run(conn, "DIPLOMATIC_DELEGATION", monkeypatch)
    assert out == "ACCEPTED|Russia accepted your delegation"


def test_delegation_rejected_when_nothing_changed(events, monkeypatch):
    conn = _Conn(events, _send_lines(_pre("120", "0")), _state("120", "0"))
    out = _run(conn, "DIPLOMATIC_DELEGATION", monkeypatch)
    assert out == "REJECTED|Russia declined the delegation (no gold spent)"


def test_delegation_already_held_and_no_gold_spent_is_rejected(events, monkeypatch):
    conn = _Conn(events, _send_lines(_pre("120", "1")), _state("120", "1"))
    out = _run(conn, "DIPLOMATIC_DELEGATION", monkeypatch)
    assert out == "REJECTED|Russia declined the delegation (no gold spent)"


def test_delegation_unconfirmed_when_reread_raises(events, monkeypatch):
    conn = _Conn(events, _send_lines(_pre()), read_error=RuntimeError("lua gone"))
    out = _run(conn, "DIPLOMATIC_DELEGATION", monkeypatch)
    assert out == (
        "UNCONFIRMED|Could not confirm the delegation with Russia; check get_diplomacy next turn"
    )


def test_delegation_unconfirmed_when_reread_is_garbage(events, monkeypatch):
    conn = _Conn(events, _send_lines(_pre()), post_lines=["DAV|IDLE", "---END---"])
    out = _run(conn, "DIPLOMATIC_DELEGATION", monkeypatch)
    assert out.startswith("UNCONFIRMED|")


def test_unreadable_gold_with_no_flag_is_unconfirmed(events, monkeypatch):
    conn = _Conn(events, _send_lines(_pre()), _state("?", "0"))
    out = _run(conn, "DIPLOMATIC_DELEGATION", monkeypatch)
    assert out.startswith("UNCONFIRMED|")


def test_missing_pre_line_is_unconfirmed_without_reread(events, monkeypatch):
    conn = _Conn(events, _send_lines(None), _state("95", "1"))
    out = _run(conn, "DIPLOMATIC_DELEGATION", monkeypatch)
    assert out == (
        "UNCONFIRMED|Could not confirm the delegation with player 2; check get_diplomacy next turn"
    )
    assert events == ["send"]


def test_embassy_accepted_on_its_50_gold_cost(events, monkeypatch):
    conn = _Conn(events, _send_lines(_pre("120", "0", "0")), _state("70", "0", "1"))
    out = _run(conn, "RESIDENT_EMBASSY", monkeypatch)
    assert out == "ACCEPTED|Russia accepted your embassy"


def test_embassy_rejected_when_nothing_changed(events, monkeypatch):
    conn = _Conn(events, _send_lines(_pre("120", "0", "0")), _state("120", "0", "0"))
    out = _run(conn, "RESIDENT_EMBASSY", monkeypatch)
    assert out == "REJECTED|Russia declined the embassy (no gold spent)"


# Friendship


def test_friendship_accepted_when_friend_flag_reads_true(events, monkeypatch):
    send = _send_lines(
        _pre(friend="0"), "OK:SENT|Friendship declaration sent to Russia"
    )
    conn = _Conn(events, send, _state(friend="1"))
    out = _run(conn, "DECLARE_FRIENDSHIP", monkeypatch)
    assert out == "ACCEPTED|Russia accepted your friendship declaration"


def test_friendship_rejected_when_friend_flag_is_false(events, monkeypatch):
    send = _send_lines(
        _pre(friend="0"), "OK:SENT|Friendship declaration sent to Russia"
    )
    conn = _Conn(events, send, _state(friend="0"))
    out = _run(conn, "DECLARE_FRIENDSHIP", monkeypatch)
    assert out == "REJECTED|Russia declined the friendship declaration"


def test_friendship_unconfirmed_when_flag_unreadable(events, monkeypatch):
    send = _send_lines(
        _pre(friend="0"), "OK:SENT|Friendship declaration sent to Russia"
    )
    conn = _Conn(events, send, _state(friend="?"))
    out = _run(conn, "DECLARE_FRIENDSHIP", monkeypatch)
    assert out.startswith("UNCONFIRMED|")


# Aliases and unknown names


def test_delegation_alias_runs_the_delegation_flow(events, monkeypatch):
    conn = _Conn(events, _send_lines(_pre("120", "0")), _state("95", "1"))
    out = _run(conn, "delegation", monkeypatch)
    assert out == "ACCEPTED|Russia accepted your delegation"
    assert 'RequestSession(me, target, "DIPLOMATIC_DELEGATION")' in conn.calls[0]


def test_embassy_alias_runs_the_embassy_flow(events, monkeypatch):
    conn = _Conn(events, _send_lines(_pre("120", "0", "0")), _state("70", "0", "1"))
    out = _run(conn, "EMBASSY", monkeypatch)
    assert out == "ACCEPTED|Russia accepted your embassy"
    assert 'RequestSession(me, target, "RESIDENT_EMBASSY")' in conn.calls[0]


def test_unknown_action_lists_valid_names_before_any_lua(events, monkeypatch):
    conn = _Conn(events, _send_lines())
    out = _run(conn, "DELEGATIONS", monkeypatch)
    assert out.startswith("Error: unknown action 'DELEGATIONS'. Valid actions: ")
    for name in DIPLO_ACTIONS:
        assert name in out
    assert conn.calls == []


def test_war_declaration_is_not_read_back(events, monkeypatch):
    conn = _Conn(events, ["OK:WAR_DECLARED|DECLARE_GOLDEN_AGE_WAR on Russia"])
    gs = GameState(conn)  # type: ignore[arg-type]

    async def _no_cleanup(*_a, **_k):
        return None

    monkeypatch.setattr(gs, "_cleanup_war_diplomacy", _no_cleanup)
    out = asyncio.run(gs.send_diplomatic_action(2, "DECLARE_GOLDEN_AGE_WAR"))
    assert out == "WAR_DECLARED|DECLARE_GOLDEN_AGE_WAR on Russia"
    assert "read" not in events


def test_denounce_is_not_read_back(events, monkeypatch):
    conn = _Conn(events, ["OK:SENT|Denounced Russia"])
    out = _run(conn, "DENOUNCE", monkeypatch)
    assert out == "SENT|Denounced Russia"
    assert events == ["send"]


# Verdict rules without the wait


def _st(gold, dele=None, emb=None, friend=None):
    return parse_diplo_state([f"STATE|{gold}|{dele}|{emb}|{friend}|Russia"], "STATE")


def test_verdict_unconfirmed_when_pre_gold_unreadable_and_flag_unchanged():
    pre = _st(None, 0, 0, 0)
    post = _st(None, 0, 0, 0)
    out = diplo_action_verdict("DIPLOMATIC_DELEGATION", "Russia", pre, post)
    assert out.startswith("UNCONFIRMED|")


def test_verdict_without_pre_state_is_unconfirmed():
    post = _st(95, 1, 0, 0)
    out = diplo_action_verdict("DIPLOMATIC_DELEGATION", "Russia", None, post)
    assert out.startswith("UNCONFIRMED|")


# Lua builders


def test_send_chunk_prints_pre_state_only_for_verified_actions():
    assert 'print("PRE|"' in build_send_diplo_action(2, "DIPLOMATIC_DELEGATION")
    assert 'print("PRE|"' in build_send_diplo_action(2, "RESIDENT_EMBASSY")
    assert 'print("PRE|"' in build_send_diplo_action(2, "DECLARE_FRIENDSHIP")
    assert 'print("PRE|"' not in build_send_diplo_action(2, "DENOUNCE")
    assert 'print("PRE|"' not in build_send_diplo_action(2, "DECLARE_SURPRISE_WAR")


def test_send_chunk_prints_one_sentinel_from_the_pre_block():
    lua = build_send_diplo_action(2, "DIPLOMATIC_DELEGATION")
    # The validation bail and the final print; the PRE block must not add one.
    assert lua.count("---END---") == 2


def test_read_builder_prints_one_state_line_and_sentinel():
    lua = build_diplo_state_read(2)
    assert lua.count('print("STATE|"') == 1
    assert lua.count("---END---") == 1


def _lua_syntax_error(src: str) -> str | None:
    lupa = pytest.importorskip("lupa.lua51")
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    check = lua.eval("function(s) local f, err = loadstring(s); return err end")
    return check(src)


@pytest.mark.parametrize(
    "src",
    [
        build_send_diplo_action(2, "DIPLOMATIC_DELEGATION"),
        build_send_diplo_action(2, "RESIDENT_EMBASSY"),
        build_send_diplo_action(2, "DECLARE_FRIENDSHIP"),
        build_send_diplo_action(2, "DENOUNCE"),
        build_send_diplo_action(2, "DECLARE_SURPRISE_WAR"),
        build_diplo_state_read(2),
    ],
)
def test_generated_lua_compiles(src):
    assert _lua_syntax_error(src) is None


_FAKE_ENGINE = r"""
Game = {GetLocalPlayer = function() return 0 end}
Locale = {Lookup = function(s) return s end}
PlayerConfigurations = {[2] = {GetCivilizationShortDescription = function() return "Russia|X" end}}
local function ai(idx) return {GetDiplomaticStateIndex = function() return idx end} end
local dipl = {
    HasDelegationAt = function() return __DEL__ end,
    HasEmbassyAt = function() return false end,
}
Players = {
    [0] = {GetTreasury = function() return {GetGoldBalance = function() return __GOLD__ end} end,
           GetDiplomacy = function() return dipl end},
    [2] = {GetDiplomaticAI = function() return ai(__FRIEND__) end},
}
"""


def test_state_read_runs_against_fake_engine_and_parses(monkeypatch):
    lupa = pytest.importorskip("lupa.lua51")
    src = (
        _FAKE_ENGINE.replace("__GOLD__", "120.7")
        .replace("__DEL__", "true")
        .replace("__FRIEND__", "1")
    )
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    lua.globals().print = lambda *v: lines.append("\t".join(str(x) for x in v))
    lua.execute(src)
    lua.execute(build_diplo_state_read(2))
    assert lines == ["STATE|120|1|0|1|Russia/X", "---END---"]
    state = parse_diplo_state(lines)
    assert state is not None
    assert (state.gold, state.delegation, state.embassy, state.friend) == (
        120,
        True,
        False,
        True,
    )
    assert state.name == "Russia/X"


# Rails: aliases must not slip past the gold cap


def test_rails_price_the_delegation_alias():
    params = {"action": "DELEGATION"}
    assert is_spending("send_diplomatic_action", params)
    assert fixed_price("send_diplomatic_action", params) == 25


def test_rails_price_the_embassy_alias():
    params = {"action": "embassy"}
    assert is_spending("send_diplomatic_action", params)
    assert fixed_price("send_diplomatic_action", params) == 50


def test_rails_do_not_price_friendship():
    assert not is_spending("send_diplomatic_action", {"action": "DECLARE_FRIENDSHIP"})
