"""Luxury monopoly control: the Lua count, the parser and the narration.

The count runs under the ruleset stubs on a hand-built map, so the ownership
split is known exactly.
"""

from __future__ import annotations

import pytest
from ruleset_stubs import GATHERING_STORM, PROFILES, run_lua

import civ_mcp.lua as lq
from civ_mcp import narrate as nr

# Owner 0 is us. WINE is stub index 2; TOBACCO is added as luxury index 4.
_LAYOUT_LUA = """
GameInfo.Resources[4] = {ResourceType = "RESOURCE_TOBACCO", ResourceClassType = "RESOURCECLASS_LUXURY"}
local WINE, TOBACCO = GameInfo.Resources.RESOURCE_WINE.Index, 4
local layout = {
    {WINE, 0}, {WINE, 0}, {WINE, 1},
    {TOBACCO, 0}, {TOBACCO, 1}, {TOBACCO, 1}, {TOBACCO, 1},
    {-1, 0},
}
Map.GetPlotCount = function() return #layout end
Map.GetPlotByIndex = function(i)
    local res, owner = layout[i + 1][1], layout[i + 1][2]
    return {GetResourceType = function() return res end, GetOwner = function() return owner end}
end
"""


def _empire_lines(profile_name: str) -> list[str]:
    lines, _ = run_lua(
        _LAYOUT_LUA + lq.build_empire_resources_query(), PROFILES[profile_name]
    )
    assert lines[-1] == lq.SENTINEL
    return lines[:-1]


@pytest.mark.parametrize("profile_name", list(PROFILES))
def test_lua_counts_copies_across_the_whole_map(profile_name: str) -> None:
    lines = _empire_lines(profile_name)
    control = sorted(line for line in lines if line.startswith("LUXURY_CONTROL|"))
    assert control == ["LUXURY_CONTROL|TOBACCO|1|4", "LUXURY_CONTROL|WINE|2|3"]


def test_no_control_lines_when_no_luxury_is_owned() -> None:
    lines, _ = run_lua(lq.build_empire_resources_query(), GATHERING_STORM)
    assert not any(line.startswith("LUXURY_CONTROL|") for line in lines)


def test_parsed_control_and_narration_mark_only_the_monopoly() -> None:
    parsed = lq.parse_empire_resources_response(_empire_lines("gathering_storm"))
    control = parsed[4]
    assert {c.name: (c.owned, c.total) for c in control} == {
        "WINE": (2, 3),
        "TOBACCO": (1, 4),
    }

    text_lines = nr.narrate_empire_resources(*parsed).splitlines()
    header = text_lines.index("Luxury control (Monopolies mode: 60%+ = monopoly):")
    assert text_lines[header + 1 : header + 3] == [
        "  TOBACCO 1/4 (25%)",
        "  WINE 2/3 (66%) MONOPOLY (+5 gpt)",
    ]
    assert text_lines[header + 3].startswith("  Monopoly gold: 60% = +5 gpt")


@pytest.mark.parametrize(
    ("owned", "total", "line"),
    [
        (3, 5, "  X 3/5 (60%) MONOPOLY (+5 gpt)"),
        (59, 100, "  X 59/100 (59%)"),
        (2, 3, "  X 2/3 (66%) MONOPOLY (+5 gpt)"),
        (3, 4, "  X 3/4 (75%) MONOPOLY (+10 gpt)"),
        (5, 5, "  X 5/5 (100%) MONOPOLY (+25 gpt)"),
    ],
)
def test_monopoly_mark_starts_at_sixty_percent(
    owned: int, total: int, line: str
) -> None:
    text = nr.narrate_empire_resources(
        [], [], [], {}, [lq.LuxuryControl("X", owned, total)]
    )
    assert line in text.splitlines()


def test_no_control_section_without_owned_luxuries() -> None:
    text = nr.narrate_empire_resources([], [], [], {"WINE": 2}, [])
    assert "Luxury Resources:" in text
    assert "Luxury control" not in text
    assert "Monopoly gold" not in text


def test_parser_returns_no_control_without_owned_luxuries() -> None:
    parsed = lq.parse_empire_resources_response(["LUXURY_OWNED|WINE|4"])
    assert parsed[4] == []
