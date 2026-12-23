"""spy_mission refuses offensive missions in a city with no Gain Sources boost."""

from __future__ import annotations

import asyncio

from civ_mcp.game_state import GameState
from civ_mcp.lua import spy_sources


class _Conn:
    def __init__(
        self, sources_lines: list[str], mission_lines: list[str] | None = None
    ) -> None:
        self.sources_lines = sources_lines
        self.mission_lines = mission_lines or ["OK:SPY_MISSION|launched"]
        self.calls: list[str] = []

    async def execute_write(self, lua: str, timeout: float = 5.0) -> list[str]:
        self.calls.append(lua)
        if "GetSourceTurnsRemaining" in lua:
            return self.sources_lines
        return self.mission_lines

    def mission_calls(self) -> list[str]:
        return [c for c in self.calls if "RequestOperation" in c]


def _run(conn: _Conn, mission: str, confirm: bool = False) -> str:
    return asyncio.run(GameState(conn).spy_mission(65562, mission, 12, 7, confirm))  # type: ignore[arg-type]


def test_offensive_mission_refused_when_no_sources_are_active() -> None:
    conn = _Conn(["SOURCES|OK|0|Gaul"])
    out = _run(conn, "STEAL_TECH_BOOST")
    assert out.startswith("Error: NO_SOURCES|No Gain Sources boost in Gaul yet.")
    assert "Run GAIN_SOURCES there first, then STEAL_TECH_BOOST." in out
    assert conn.mission_calls() == []


def test_fabricate_scandal_launches_without_sources() -> None:
    conn = _Conn(["SOURCES|OK|0|La Venta"])
    assert _run(conn, "FABRICATE_SCANDAL") == "SPY_MISSION|launched"
    assert len(conn.mission_calls()) == 1


def test_offensive_mission_launches_when_sources_are_active() -> None:
    conn = _Conn(["SOURCES|OK|4|Gaul"])
    assert _run(conn, "SIPHON_FUNDS") == "SPY_MISSION|launched"
    assert len(conn.mission_calls()) == 1


def test_unreadable_sources_launch_with_a_warning_when_confirmed() -> None:
    conn = _Conn(["SOURCES|UNKNOWN|0|Gaul|boost"])
    out = _run(conn, "SIPHON_FUNDS", confirm=True)
    assert out.startswith("SPY_MISSION|launched")
    assert "could not read the Gain Sources boost" in out
    assert len(conn.mission_calls()) == 1


def test_unreadable_boost_is_refused_without_confirm_and_names_the_city() -> None:
    conn = _Conn(["SOURCES|UNKNOWN|0|Gaul|boost"])
    out = _run(conn, "SIPHON_FUNDS")
    assert out.startswith(
        "Error: SOURCES_UNREADABLE|Not sent: could not read the Gain Sources boost in Gaul."
    )
    assert "Pass confirm=True to send the mission anyway." in out
    assert conn.mission_calls() == []


def test_unreadable_owner_is_refused_without_confirm_and_names_the_tile() -> None:
    conn = _Conn(["SOURCES|UNKNOWN|0||owner"])
    out = _run(conn, "SIPHON_FUNDS")
    assert out.startswith(
        "Error: SOURCES_UNREADABLE|Not sent: could not read which city owns the district at (12,7)."
    )
    assert "confirm=True" in out
    assert conn.mission_calls() == []


def test_unreadable_owner_launches_with_a_warning_when_confirmed() -> None:
    conn = _Conn(["SOURCES|UNKNOWN|0||owner"])
    out = _run(conn, "SIPHON_FUNDS", confirm=True)
    assert out.startswith("SPY_MISSION|launched")
    assert "could not read which city owns the district at (12,7)" in out
    assert len(conn.mission_calls()) == 1


def test_no_sources_refusal_is_not_lifted_by_confirm() -> None:
    conn = _Conn(["SOURCES|OK|0|Gaul"])
    out = _run(conn, "SIPHON_FUNDS", confirm=True)
    assert out.startswith("Error: NO_SOURCES|")
    assert conn.mission_calls() == []


def test_no_city_at_the_tile_leaves_the_game_to_decide() -> None:
    conn = _Conn(["SOURCES|NONE|"])
    assert _run(conn, "SIPHON_FUNDS") == "SPY_MISSION|launched"


def test_gain_sources_and_counterspy_skip_the_check() -> None:
    for mission in ("GAIN_SOURCES", "COUNTERSPY"):
        conn = _Conn(["SOURCES|OK|0|Gaul"])
        assert _run(conn, mission) == "SPY_MISSION|launched"
        assert not any("GetSourceTurnsRemaining" in c for c in conn.calls)


def test_parser_handles_garbage_as_unknown() -> None:
    assert spy_sources.parse_city_sources([]).status == "UNKNOWN"
    assert spy_sources.parse_city_sources(["SOURCES|OK|x|Gaul"]).status == "UNKNOWN"
    parsed = spy_sources.parse_city_sources(["SOURCES|OK|2|Gaul"])
    assert (parsed.status, parsed.turns, parsed.city) == ("OK", 2, "Gaul")


def test_unreadable_city_is_refused_without_confirm_and_names_the_tile() -> None:
    conn = _Conn(["SOURCES|UNKNOWN|0||city"])
    out = _run(conn, "SIPHON_FUNDS")
    assert out.startswith(
        "Error: SOURCES_UNREADABLE|Not sent: could not read which city is at (12,7)."
    )
    assert conn.mission_calls() == []


def test_unreadable_city_reaches_the_mission_when_confirmed() -> None:
    conn = _Conn(["SOURCES|UNKNOWN|0||city"])
    out = _run(conn, "SIPHON_FUNDS", confirm=True)
    assert out.startswith("SPY_MISSION|launched")
    assert "could not read which city is at (12,7)" in out
    assert len(conn.mission_calls()) == 1


def test_a_confirmed_mission_the_engine_refuses_gets_no_launch_warning() -> None:
    conn = _Conn(
        ["SOURCES|UNKNOWN|0|Gaul|boost"],
        mission_lines=["ERR:CANNOT_MISSION|SIPHON_FUNDS not available at (12,7)."],
    )
    out = _run(conn, "SIPHON_FUNDS", confirm=True)
    assert out == "Error: CANNOT_MISSION|SIPHON_FUNDS not available at (12,7)."
    assert len(conn.mission_calls()) == 1


def test_non_finite_boosts_are_unknown_boost() -> None:
    for value in ("inf", "-inf", "nan", "-nan"):
        parsed = spy_sources.parse_city_sources([f"SOURCES|OK|{value}|Gaul"])
        assert parsed == spy_sources.CitySources("UNKNOWN", 0, "Gaul", "boost")


def test_parser_reads_the_unreadable_field() -> None:
    assert spy_sources.parse_city_sources(["SOURCES|UNKNOWN|0||city"]) == (
        spy_sources.CitySources("UNKNOWN", 0, "", "city")
    )
    assert spy_sources.parse_city_sources(["SOURCES|UNKNOWN|0||owner"]) == (
        spy_sources.CitySources("UNKNOWN", 0, "", "owner")
    )
