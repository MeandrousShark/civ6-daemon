"""Culture victory: our total visiting tourists against the highest rival domestic count.

The game wins culture with more visiting tourists than every other civ's domestic count
(its own UI asks for one more than the highest domestic count). Tourists from one rival
are shown as info only, and per-rival DOMINANT comes from the game's flag alone.
"""

import asyncio

from civ_mcp import lua as lq
from civ_mcp import narrate as nr
from civ_mcp.end_turn import _check_victory_proximity
from civ_mcp.game_state import GameState
from lua_stub import CAPTURE_PRINT, needs_lua, run_generated


def _t(
    pid: int, name: str, visiting: int, domestic: int, turns: int = -1, us: bool = False
):
    return lq.CultureTotal(
        player_id=pid,
        name=name,
        visiting=visiting,
        staycationers=domestic,
        turns_until_victory=turns,
        is_us=us,
    )


# Live example: 145 visiting, rivals' domestic 235, 84, 291, 13, 178, 153, 140; game says 21 turns for us
LIVE = [
    _t(0, "Rome", 145, 40, turns=21, us=True),
    _t(2, "Greece", 145, 235),
    _t(3, "Egypt", 145, 84),
    _t(4, "Persia", 145, 291),
    _t(5, "Japan", 145, 13),
    _t(6, "Sweden", 145, 178),
    _t(7, "Mali", 145, 153),
    _t(8, "Zulu", 145, 140),
]


def _vp(totals, dominant=None, from_them=None):
    rows = [
        "PLAYER|0|Rome|100|0|4|0|4|150|70|5|1|40|false|2|25.5|18.5|30.0",
        "PLAYER|2|Greece|100|0|4|0|4|151|70|5|1|12|false|2|25.5|18.5|30.0",
    ]
    vp = lq.parse_victory_progress_response(rows)
    vp.culture_totals = totals
    vp.culture_dominant = dominant or {}
    vp.our_tourists_from = from_them or {}
    return vp


def _with_ours(visiting: int, rivals: list) -> list:
    return [_t(0, "Rome", visiting, 40, turns=-1, us=True), *rivals]


def _culture_section(out: str) -> str:
    start = out.index("CULTURE (")
    return out[start : out.index("RELIGION (", start)]


def _assessment(out: str, kind: str) -> str:
    # Assessment rows carry the viability bar: "  Culture      [####------] 40% - ..."
    return next(l for l in out.splitlines() if l.startswith(f"  {kind}") and "[" in l)


# Parsing ---------------------------------------------------------------------


def test_parse_culture_totals_reads_every_major_and_skips_junk() -> None:
    rows = lq.parse_culture_totals_response(
        [
            "CULTURETOT|0|Rome|145.0|40|21|1",
            "CULTURETOT|2|Greece|60|235|-1|0",
            "garbage",
            "CULTURETOT|3|Egypt|short",
            "CULTURETOT|4|Persia|x|1|-1|0",
        ]
    )
    assert [
        (r.name, r.visiting, r.staycationers, r.turns_until_victory, r.is_us)
        for r in rows
    ] == [
        ("Rome", 145, 40, 21, True),
        ("Greece", 60, 235, -1, False),
    ]


def test_parse_keeps_per_rival_tourists_and_the_game_dominance_flag() -> None:
    vp = lq.parse_victory_progress_response(
        ["CULTURE|Greece|3|12|true", "CULTURE|Egypt|5|9|false"]
    )
    assert vp.our_tourists_from == {"Greece": 3, "Egypt": 5}
    assert vp.their_staycationers == {"Greece": 12, "Egypt": 9}
    assert vp.culture_dominant == {"Greece": True, "Egypt": False}


# Narration -------------------------------------------------------------------


def test_culture_section_compares_total_visiting_with_the_highest_domestic_count() -> (
    None
):
    section = _culture_section(nr.narrate_victory_progress(_vp(LIVE)))
    assert (
        "CULTURE (your total visiting tourists > every other civ's domestic tourists)"
        in section
    )
    assert "  Our visiting tourists: 145 | our domestic: 40" in section
    assert "  Highest rival domestic: 291 (Persia) | need 147 more" in section
    assert "  Game culture countdown (ours): 21 turns" in section
    assert "  vs Greece: 145/235 visiting vs domestic (need 91 more)" in section
    assert "DOMINANT" not in section
    assert "RIVAL CULTURE COUNTDOWN" not in section


def test_rival_is_not_dominant_when_only_its_own_tourists_are_high() -> None:
    # Tourists from Greece (200) beat its domestic count (145 visiting vs 235 domestic)
    totals = _with_ours(145, [_t(2, "Greece", 145, 235)])
    section = _culture_section(
        nr.narrate_victory_progress(_vp(totals, from_them={"Greece": 200}))
    )
    assert (
        "vs Greece: 145/235 visiting vs domestic (need 91 more); tourists from them: 200"
        in section
    )
    assert "DOMINANT" not in section


def test_rival_shows_dominant_only_when_the_game_flag_says_so() -> None:
    totals = _with_ours(145, [_t(2, "Greece", 145, 235)])
    section = _culture_section(
        nr.narrate_victory_progress(_vp(totals, dominant={"Greece": True}))
    )
    assert "vs Greece: 145/235 visiting vs domestic (DOMINANT (game flag))" in section


def test_rival_countdown_is_a_clear_warning() -> None:
    totals = _with_ours(
        145, [_t(2, "Greece", 145, 235), _t(3, "Egypt", 145, 84, turns=4)]
    )
    section = _culture_section(nr.narrate_victory_progress(_vp(totals)))
    assert (
        "  !! RIVAL CULTURE COUNTDOWN: Egypt has 4 turns left on the game's culture victory"
        in section
    )
    assert "Game culture countdown (ours)" not in section


def test_culture_section_says_when_totals_are_missing() -> None:
    section = _culture_section(nr.narrate_victory_progress(_vp([])))
    assert "  Culture totals unavailable this turn." in section
    assert "vs " not in section


# Assessment ------------------------------------------------------------------


def test_assessment_uses_the_gap_to_the_highest_domestic_count() -> None:
    # Strictly more than 291 is needed, so 292 visiting is already dominant
    out = nr.narrate_victory_progress(_vp(_with_ours(292, [_t(4, "Persia", 292, 291)])))
    assert "CULTURALLY DOMINANT over all civs!" in _assessment(out, "Culture")
    assert " 95%" in _assessment(out, "Culture")

    out = nr.narrate_victory_progress(_vp(_with_ours(291, [_t(4, "Persia", 291, 291)])))
    assert "Close to cultural victory (gap: 1)" in _assessment(out, "Culture")
    assert " 70%" in _assessment(out, "Culture")

    out = nr.narrate_victory_progress(_vp(LIVE))
    assert "Large tourism gap (gap: 147) (game countdown 21 turns)" in _assessment(
        out, "Culture"
    )
    assert " 15%" in _assessment(out, "Culture")


def test_assessment_without_totals_says_no_tourism_data() -> None:
    out = nr.narrate_victory_progress(_vp([]))
    assert "No tourism data" in _assessment(out, "Culture")


# Lua ---------------------------------------------------------------------------

_TOTALS_PRELUDE = (
    CAPTURE_PRINT
    + """
local ME = 0
Game = {GetLocalPlayer = function() return ME end}
Locale = {Lookup = function(s) return tostring(s) end}
local NAMES = {[0] = "Rome", [2] = "Greece", [3] = "Egypt", [4] = "Persia", [8] = "Mauritania"}
PlayerConfigurations = {}
for id, n in pairs(NAMES) do
    PlayerConfigurations[id] = {GetCivilizationShortDescription = function() return n end}
end
local function culture(visiting, domestic, turns)
    return {
        GetTouristsTo = function() return visiting end,
        GetStaycationers = function() return domestic end,
        GetTurnsUntilVictory = turns and function() return turns end or nil,
    }
end
local function player(major, alive, cul)
    return {
        IsMajor = function() return major end,
        IsAlive = function() return alive end,
        GetCulture = function() return cul end,
    }
end
Players = {
    [0] = player(true, true, culture(145, 40, 21)),
    [2] = player(true, true, culture(60, 235, -1)),
    [3] = player(true, false, culture(9, 5, 2)),
    [4] = player(true, true, culture(7, 84, nil)),
    [8] = player(false, true, culture(1, 1, 3)),
}
"""
)


@needs_lua
def test_lua_totals_cover_every_living_major_with_a_guarded_countdown() -> None:
    body = lq.build_culture_totals_query().replace(lq.SENTINEL, "---END---")
    lines = [
        l for l in run_generated(_TOTALS_PRELUDE, body) if l.startswith("CULTURETOT|")
    ]
    assert lines == [
        "CULTURETOT|0|Rome|145|40|21|1",
        "CULTURETOT|2|Greece|60|235|-1|0",
        "CULTURETOT|4|Persia|7|84|-1|0",
    ]


_PROXIMITY_PRELUDE = (
    CAPTURE_PRINT
    + """
local ME = 0
Game = {GetLocalPlayer = function() return ME end}
Locale = {Lookup = function(s) return tostring(s) end}
GameInfo = {Victories = {}, Religions = {}}
PlayerConfigurations = {}
local NAMES = {[0] = "Rome", [2] = "Greece"}
for id, n in pairs(NAMES) do
    PlayerConfigurations[id] = {GetCivilizationShortDescription = function() return n end}
end
local function player(turns)
    return {
        IsMajor = function() return true end,
        IsAlive = function() return true end,
        GetDiplomacy = function() return {HasMet = function() return true end} end,
        GetReligion = function()
            return {GetReligionInMajorityOfCities = function() return -1 end,
                    GetReligionTypeCreated = function() return -1 end}
        end,
        GetStats = function() return {GetDiplomaticVictoryPoints = function() return 0 end} end,
        GetCulture = function()
            return {GetTurnsUntilVictory = turns and function() return turns end or nil}
        end,
    }
end
Players = {[0] = player(21), [2] = player(4)}
"""
)


@needs_lua
def test_lua_proximity_warns_only_about_rival_culture_countdowns() -> None:
    body = lq.build_victory_proximity_query().replace(lq.SENTINEL, "---END---")
    lines = [
        l
        for l in run_generated(_PROXIMITY_PRELUDE, body)
        if l.startswith("CULT_THREAT|")
    ]
    assert lines == ["CULT_THREAT|Greece|4"]


@needs_lua
def test_lua_proximity_hides_the_name_of_an_unmet_civ() -> None:
    prelude = _PROXIMITY_PRELUDE.replace(
        "HasMet = function() return true end", "HasMet = function() return false end"
    )
    body = lq.build_victory_proximity_query().replace(lq.SENTINEL, "---END---")
    lines = [
        l for l in run_generated(prelude, body) if l.startswith("CULT_THREAT|")
    ]
    assert lines == ["CULT_THREAT|Unknown civilization|4"]


class _ProximityGS:
    def __init__(self, lines):
        self.conn = _Lines(lines)

    async def get_space_race(self):
        return []


class _Lines:
    def __init__(self, lines):
        self.lines = lines

    async def execute_write(self, code, timeout=5.0):
        return self.lines


def _proximity(lines):
    return asyncio.run(_check_victory_proximity(_ProximityGS(lines)))


def test_end_turn_warns_when_a_rival_culture_countdown_runs() -> None:
    ev = _proximity(["CULT_THREAT|Greece|4", "VENABLED|VICTORY_CULTURE"])
    assert len(ev) == 1 and ev[0].priority == 1
    assert "CULTURE VICTORY COUNTDOWN: Greece has 4 turns left" in ev[0].message


def test_end_turn_culture_warning_respects_enabled_victories() -> None:
    assert _proximity(["CULT_THREAT|Greece|4", "VENABLED|VICTORY_SCORE"]) == []


# GameState merge ---------------------------------------------------------------


class _Conn:
    def __init__(self, totals_fail: bool) -> None:
        self.totals_fail = totals_fail

    async def execute_write(self, code: str, timeout: float = 5.0) -> list[str]:
        if "GetTouristsTo" in code:
            if self.totals_fail:
                raise RuntimeError("tuner dropped")
            return ["CULTURETOT|0|Rome|145|40|21|1", "CULTURETOT|2|Greece|60|235|-1|0"]
        return [
            "PLAYER|0|Rome|100|0|4|0|4|150|70|5|1|40|false|2|25.5|18.5|30.0",
            "CULTURE|Greece|3|12|false",
        ]


class _GS(GameState):
    async def get_space_race(self) -> list[dict]:
        return []


def test_game_state_merges_culture_totals_into_victory_progress() -> None:
    vp = asyncio.run(_GS(_Conn(totals_fail=False)).get_victory_progress())
    assert [(c.name, c.visiting, c.is_us) for c in vp.culture_totals] == [
        ("Rome", 145, True),
        ("Greece", 60, False),
    ]
    assert vp.our_tourists_from == {"Greece": 3}


def test_game_state_keeps_going_when_the_culture_query_fails(caplog) -> None:
    vp = asyncio.run(_GS(_Conn(totals_fail=True)).get_victory_progress())
    assert vp.culture_totals == []
    assert vp.players and vp.our_tourists_from == {"Greece": 3}
    assert "Culture totals read failed" in caplog.text
