"""get_war_options: the war-type query under the lua binary, then parse and narrate.

The stub diplomacy object answers validity and warmonger points per action, so
the output lines and the cheapest-option pick are fixed.
"""

import pytest

from civ_mcp import lua as lq
from civ_mcp import narrate as nr
from lua_stub import CAPTURE_PRINT, needs_lua, run_generated

# Surprise (35 grievances) and Formal (0) are valid; Holy War exists but is not
# valid; the expansion-only types have no diplomatic action row here.
_PRELUDE = (
    CAPTURE_PRINT
    + """
local ME = 0
Game = {GetLocalPlayer = function() return ME end}
Locale = {Lookup = function(s) return tostring(s) end}
GlobalParameters = {GRIEVANCES_FOR_DENOUNCEMENT = 10}
PlayerConfigurations = {[2] = {GetCivilizationShortDescription = function() return "America" end}}
local VALID = {
    DIPLOACTION_DECLARE_SURPRISE_WAR = true,
    DIPLOACTION_DECLARE_FORMAL_WAR = true,
    DIPLOACTION_DENOUNCE = true,
}
local COST = {[0] = 35, [1] = 0, [2] = 90}
local DIPLO = {
    IsAtWarWith = function() return false end,
    HasMet = function() return true end,
    CanDeclareWarOn = function() return true end,
    IsDiplomaticActionValid = function(_, action) return VALID[action] == true, {} end,
    ComputeDOWWarmongerPoints = function(_, target, wt) return COST[wt] end,
}
Players = {
    [0] = {GetDiplomacy = function() return DIPLO end, IsAlive = function() return true end},
    [2] = {IsAlive = function() return true end},
}
WarTypes = {SURPRISE_WAR = 0, FORMAL_WAR = 1, HOLY_WAR = 2}
GameInfo = {DiplomaticActions = {
    DIPLOACTION_DECLARE_SURPRISE_WAR = {Type = "DIPLOACTION_DECLARE_SURPRISE_WAR"},
    DIPLOACTION_DECLARE_FORMAL_WAR = {Type = "DIPLOACTION_DECLARE_FORMAL_WAR"},
    DIPLOACTION_DECLARE_HOLY_WAR = {Type = "DIPLOACTION_DECLARE_HOLY_WAR"},
    DIPLOACTION_DENOUNCE = {Type = "DIPLOACTION_DENOUNCE"},
}}
"""
)

_WAR_TYPES = [
    "SURPRISE_WAR",
    "FORMAL_WAR",
    "HOLY_WAR",
    "LIBERATION_WAR",
    "RECONQUEST_WAR",
    "PROTECTORATE_WAR",
    "COLONIAL_WAR",
    "TERRITORIAL_WAR",
    "GOLDEN_AGE_WAR",
    "WAR_OF_RETRIBUTION",
    "IDEOLOGICAL_WAR",
]


def _run(target: int, prelude: str = _PRELUDE) -> list[str]:
    body = lq.build_war_options_query(target).replace(lq.SENTINEL, "---END---")
    return run_generated(prelude, body)


@needs_lua
def test_lua_prints_target_each_war_type_and_denounce():
    lines = [
        line for line in _run(2) if line.split("|")[0] in {"TARGET", "WAR", "DENOUNCE"}
    ]
    assert lines[0] == "TARGET|2|America|0|1|1"
    assert lines[1:-1] == [
        "WAR|SURPRISE_WAR|1|35|1",
        "WAR|FORMAL_WAR|1|0|1",
        "WAR|HOLY_WAR|0|90|1",
        "WAR|LIBERATION_WAR|0|-1|0",
        "WAR|RECONQUEST_WAR|0|-1|0",
        "WAR|PROTECTORATE_WAR|0|-1|0",
        "WAR|COLONIAL_WAR|0|-1|0",
        "WAR|TERRITORIAL_WAR|0|-1|0",
        "WAR|GOLDEN_AGE_WAR|0|-1|0",
        "WAR|WAR_OF_RETRIBUTION|0|-1|0",
        "WAR|IDEOLOGICAL_WAR|0|-1|0",
    ]
    assert lines[-1] == "DENOUNCE|1|10"


@needs_lua
def test_parse_marks_cheapest_valid_and_reads_denounce():
    opts = lq.parse_war_options_response(_run(2))
    assert (opts.player_id, opts.civ_name, opts.met) == (2, "America", True)
    assert (opts.at_war, opts.can_declare_war) == (False, True)
    assert (opts.can_denounce, opts.denounce_grievances) == (True, 10)
    assert [o.war_type for o in opts.options] == _WAR_TYPES
    cheapest = [o.war_type for o in opts.options if o.cheapest]
    assert cheapest == ["FORMAL_WAR"]  # 0 grievances beats Surprise's 35
    holy = next(o for o in opts.options if o.war_type == "HOLY_WAR")
    assert holy.valid is False and holy.grievances == 90 and holy.available


@needs_lua
def test_action_missing_from_ruleset_is_flagged_not_valid():
    opts = lq.parse_war_options_response(_run(2))
    gone = next(o for o in opts.options if o.war_type == "GOLDEN_AGE_WAR")
    assert (gone.valid, gone.available, gone.grievances) == (False, False, -1)


@needs_lua
def test_own_player_and_unknown_player_are_refused():
    with pytest.raises(ValueError, match="your own player id"):
        lq.parse_war_options_response(_run(0))
    with pytest.raises(ValueError, match="No living civ with id 7"):
        lq.parse_war_options_response(_run(7))


def test_parse_reports_missing_target_line():
    with pytest.raises(ValueError, match="no war options"):
        lq.parse_war_options_response(["---END---"])


def test_narrate_lists_valid_then_invalid_and_marks_cheapest():
    opts = lq.WarOptions(
        player_id=2,
        civ_name="America",
        met=True,
        at_war=False,
        can_declare_war=True,
        can_denounce=True,
        denounce_grievances=10,
        options=[
            lq.WarOption("SURPRISE_WAR", valid=True, grievances=35),
            lq.WarOption("FORMAL_WAR", valid=True, grievances=0, cheapest=True),
            lq.WarOption("HOLY_WAR", valid=False, grievances=90),
            lq.WarOption("GOLDEN_AGE_WAR", valid=False, grievances=-1, available=False),
        ],
    )
    text = nr.narrate_war_options(opts)
    assert text.splitlines()[0] == "WAR OPTIONS vs America (player 2)"
    assert "  Denounce: valid, 10 grievances" in text
    assert "    DECLARE_FORMAL_WAR: 0 grievances <-- cheapest" in text
    assert text.index("DECLARE_FORMAL_WAR") < text.index("DECLARE_SURPRISE_WAR")
    assert "  Not valid now: HOLY_WAR" in text
    assert "  Not in this ruleset: GOLDEN_AGE_WAR" in text


def test_narrate_at_war_with_nothing_valid():
    opts = lq.WarOptions(
        player_id=2,
        civ_name="America",
        met=True,
        at_war=True,
        can_declare_war=False,
        can_denounce=False,
        denounce_grievances=-1,
        options=[lq.WarOption("FORMAL_WAR", valid=False, grievances=-1)],
    )
    text = nr.narrate_war_options(opts)
    assert "  At war: yes | met: yes | can declare war: no" in text
    assert "  Denounce: not valid" in text
    assert "  Valid now: none" in text
    assert "  Not valid now: FORMAL_WAR" in text
