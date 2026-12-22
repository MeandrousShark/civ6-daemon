from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from civ_mcp.lua import map as lq_map
from civ_mcp.lua import models as lq
from civ_mcp.lua import religion as lq_religion
from civ_mcp.lua import units as lq_units
from civ_mcp.scripting import snapshot as sn
from lua_stub import CAPTURE_PRINT, needs_lua, run_generated


def _ov(turn=10):
    return lq.GameOverview(
        turn=turn,
        player_id=0,
        civ_name="Rome",
        leader_name="Trajan",
        gold=100.0,
        gold_per_turn=5.0,
        science_yield=10.0,
        culture_yield=4.0,
        faith=3.0,
        current_research="TECH_X",
        current_civic="CIVIC_Y",
        num_cities=2,
        num_units=3,
        era_name="Ancient",
        era_score=5,
        era_dark_threshold=9,
        era_golden_threshold=22,
        enabled_victories={"VICTORY_SCORE"},
    )


def _unit(uid, x, y, hp=100, cs=20, name="Warrior"):
    return lq.UnitInfo(
        unit_id=uid,
        unit_index=uid % 65536,
        name=name,
        unit_type="UNIT_WARRIOR",
        x=x,
        y=y,
        moves_remaining=2,
        max_moves=2,
        health=hp,
        max_health=100,
        combat_strength=cs,
    )


def _city(cid, name, x, y, **kw):
    base = dict(
        city_id=cid,
        name=name,
        x=x,
        y=y,
        population=3,
        food=0,
        production=0,
        gold=0,
        science=0,
        culture=0,
        faith=0,
        housing=0,
        amenities=0,
        turns_to_grow=5,
        currently_building="BUILDING_X",
        garrison_hp=200,
        garrison_max_hp=200,
        wall_hp=100,
        wall_max_hp=100,
    )
    base.update(kw)
    return lq.CityInfo(**base)


def _threat(uid, x, y, owner=63, name="Barbarian", cs=20, rs=0):
    return lq.ThreatInfo(
        unit_type="UNIT_SPEARMAN",
        x=x,
        y=y,
        hp=100,
        max_hp=100,
        combat_strength=cs,
        ranged_strength=rs,
        distance=3,
        owner_id=owner,
        owner_name=name,
        unit_id=uid,
    )


def _civ(pid, war=False, state="NEUTRAL", mil=100, met=True):
    return lq.CivInfo(
        player_id=pid,
        civ_name=f"Civ{pid}",
        leader_name="L",
        has_met=met,
        is_at_war=war,
        diplomatic_state=state,
        military_strength=mil,
        num_cities=4,
    )


class FakeConn:
    def __init__(self, lines):
        self.lines = lines
        self.space: list[str] = []
        self.codes: list[str] = []

    async def execute_read(self, code, timeout=5.0):
        self.codes.append(code)
        return self.lines

    async def execute_write(self, code, timeout=5.0):
        return self.space


class FakeGS:
    def __init__(self, units, cities, threats, civs, lines, turn=10):
        self._a = (units, cities, threats, civs)
        self.turn = turn
        self.conn = FakeConn(lines)

    async def get_game_identity(self):
        return ("rome", -5)

    async def get_game_overview(self):
        return _ov(self.turn)

    async def get_units(self):
        return self._a[0]

    async def get_cities(self):
        return self._a[1], ["unimproved"]

    async def get_threat_scan(self):
        return self._a[2]

    async def get_diplomacy(self):
        return self._a[3]

    async def get_notifications(self):
        return [
            lq.GameNotification(
                type_name="NOTIFICATION_X", message="hi", turn=10, x=0, y=0
            )
        ]


def test_capture_shapes_and_distances():
    gs = FakeGS(
        [_unit(65536, 5, 5), _unit(65537, 6, 6, cs=0, name="Builder")],
        [_city(1, "Rome", 4, 4)],
        [_threat(7, 8, 8)],
        [_civ(1), _civ(2, met=False)],
        ["CT|1|63:7|3", "UT|65536|63:7|4", "junk", "---END---"],
    )
    snap = asyncio.run(sn.capture(gs))
    json.dumps(snap)
    assert snap["game_id"] == "rome_-5" and snap["turn"] == 10
    assert [c["player_id"] for c in snap["civs"]] == [1]
    assert snap["threats"][0]["key"] == "63:7"
    assert snap["distances"] == {
        "city_threat": [[1, "63:7", 3]],
        "unit_threat": [[65536, "63:7", 4]],
    }
    assert snap["notifications"] == [{"type_name": "NOTIFICATION_X", "message": "hi"}]
    assert "targets" not in snap["units"][0]
    code = gs.conn.codes[0]
    assert "GetPlotDistance" in code and "---END---" in code
    # civilian excluded from the unit x threat table
    assert "65537" not in code and "65536" in code and '"63:7",8,8' in code


def test_capture_no_threats_still_reads_map_info():
    gs = FakeGS(
        [_unit(65536, 5, 5)],
        [_city(1, "Rome", 4, 4)],
        [],
        [],
        ["MAP|84|54|1", "---END---"],
    )
    snap = asyncio.run(sn.capture(gs))
    assert len(gs.conn.codes) == 1 and "GetGridSize" in gs.conn.codes[0]
    assert snap["distances"] == {"city_threat": [], "unit_threat": []}
    assert snap["map"] == {"w": 84, "h": 54, "wrap_x": True}
    assert sn.build_report(snap, None, None)["map"] == snap["map"]


def test_map_info_missing_defaults():
    assert sn.parse_map(["---END---"]) == {"w": None, "h": None, "wrap_x": True}
    assert sn.parse_map(["MAP|10|8|0"])["wrap_x"] is False


def test_capture_distance_failure_is_recorded():
    gs = FakeGS(
        [_unit(65536, 5, 5)], [_city(1, "Rome", 4, 4)], [_threat(7, 8, 8)], [], []
    )

    async def boom(code, timeout=5.0):
        raise RuntimeError("lua down")

    gs.conn.execute_read = boom
    snap = asyncio.run(sn.capture(gs))
    assert any("distances" in e for e in snap["errors"])


def _snap(turn=10, units=None, cities=None, threats=None, civs=None, dist=None):
    gs = FakeGS(
        units if units is not None else [_unit(65536, 5, 5)],
        cities if cities is not None else [_city(1, "Rome", 4, 4)],
        threats or [],
        civs or [],
        [],
        turn=turn,
    )
    snap = asyncio.run(sn.capture(gs))
    snap["distances"] = dist or snap["distances"]
    return snap


def test_report_no_prev_has_no_diff():
    rep = sn.build_report(_snap(), None, None)
    assert rep["ai_turn_diff"] == [] and rep["end_turn_events"] is None
    assert rep["overview"]["gold"] == 100.0 and rep["overview"]["era_golden"] == 22


def test_report_diff_kinds():
    prev = _snap(
        turn=9,
        units=[_unit(65536, 5, 5), _unit(65537, 6, 6)],
        cities=[
            _city(1, "Rome", 4, 4, loyalty=90.0),
            _city(2, "Ostia", 9, 9),
        ],
        civs=[_civ(1, mil=100), _civ(2, state="NEUTRAL")],
    )
    cur = _snap(
        turn=10,
        units=[_unit(65536, 5, 5, hp=60)],
        cities=[
            _city(
                1,
                "Rome",
                4,
                4,
                garrison_hp=150,
                wall_hp=50,
                loyalty=80.0,
                loyalty_per_turn=-2.0,
                pillaged_districts=["DISTRICT_CAMPUS"],
            ),
        ],
        threats=[_threat(7, 8, 8)],
        civs=[_civ(1, mil=130, war=True), _civ(2, state="UNFRIENDLY")],
    )
    rep = sn.build_report(cur, prev, (9, "Turn 9 events"))
    kinds = [d["kind"] for d in rep["ai_turn_diff"]]
    for k in (
        "UNIT_LOST",
        "UNIT_DAMAGED",
        "CITY_LOST",
        "CITY_DAMAGED",
        "PILLAGED",
        "LOYALTY",
        "NEW_WAR",
        "DIPLO_STATE",
        "NEW_THREAT",
        "RIVAL_MILITARY",
    ):
        assert k in kinds, k
    assert rep["end_turn_events"] == "Turn 9 events"
    wires = {w["kind"] for w in rep["tripwires"]}
    assert {"NEW_WAR", "CITY_LOST", "CITY_DAMAGED"} <= wires


def test_report_diff_skipped_for_stale_prev_and_events():
    prev = _snap(turn=7)
    rep = sn.build_report(_snap(turn=10), prev, (7, "old"))
    assert rep["ai_turn_diff"] == [] and rep["end_turn_events"] is None


def test_rival_growth_threshold_not_tripped_at_20_percent():
    prev = _snap(turn=9, civs=[_civ(1, mil=100)])
    cur = _snap(turn=10, civs=[_civ(1, mil=120)])
    assert not [
        d
        for d in sn.build_report(cur, prev, None)["ai_turn_diff"]
        if d["kind"] == "RIVAL_MILITARY"
    ]


def test_enemy_near_city_and_hot_zones():
    cur = _snap(
        threats=[
            _threat(7, 8, 8),
            _threat(8, 9, 9, owner=1, name="Civ1"),
            _threat(9, 3, 3, cs=0, rs=0),
        ],
        civs=[_civ(1, war=False)],
        units=[_unit(65536, 5, 5, hp=40)],
        cities=[_city(1, "Rome", 4, 4, wall_hp=10)],
        dist={
            "city_threat": [[1, "63:7", 3], [1, "1:8", 2], [1, "63:9", 1]],
            "unit_threat": [[65536, "63:7", 2], [65536, "1:8", 1]],
        },
    )
    rep = sn.build_report(cur, None, None)
    near = [w for w in rep["tripwires"] if w["kind"] == "ENEMY_NEAR_CITY"]
    # peaceful civ unit ignored; civilian-like (cs 0 rs 0) ignored; barb counted
    assert (
        len(near) == 1
        and near[0]["distance"] == 3
        and (near[0]["x"], near[0]["y"]) == (8, 8)
    )
    wounded = [w for w in rep["tripwires"] if w["kind"] == "WOUNDED_EXPOSED"]
    assert len(wounded) == 1 and wounded[0]["distance"] == 2
    assert any(w["kind"] == "CITY_DAMAGED" for w in rep["tripwires"])
    zones = rep["hot_zones"]
    assert {"x": 8, "y": 8, "r": 2, "why": "Barbarian UNIT_SPEARMAN"} in zones
    assert any(z["r"] == 3 and (z["x"], z["y"]) == (4, 4) for z in zones)
    assert not any((z["x"], z["y"]) == (9, 9) for z in zones)


def test_loyalty_risk():
    cur = _snap(
        cities=[
            _city(
                1,
                "Rome",
                4,
                4,
                loyalty=40.0,
                loyalty_per_turn=-3.0,
                turns_to_loyalty_flip=6,
            )
        ]
    )
    wires = sn.build_report(cur, None, None)["tripwires"]
    assert [w["kind"] for w in wires] == ["LOYALTY_RISK"]
    cur = _snap(
        cities=[_city(1, "Rome", 4, 4, loyalty_per_turn=-3.0, turns_to_loyalty_flip=20)]
    )
    assert sn.build_report(cur, None, None)["tripwires"] == []


def test_idle_research_and_civic_tripwires():
    cur = _snap()
    assert sn.build_report(cur, None, None)["tripwires"] == []
    cur["overview"]["current_research"] = "None"
    wires = sn.build_report(cur, None, None)["tripwires"]
    assert [w["kind"] for w in wires] == ["NO_RESEARCH"]
    cur["overview"]["current_civic"] = "NONE"
    rep = sn.build_report(cur, None, None)
    assert [w["kind"] for w in rep["tripwires"]] == ["NO_RESEARCH", "NO_CIVIC"]
    lines = sn.render(rep).splitlines()
    assert lines[1].startswith("!! NO_RESEARCH") and lines[2].startswith("!! NO_CIVIC")


def test_missing_overview_research_is_not_a_tripwire():
    cur = _snap()
    cur["overview"] = {}
    assert sn.build_report(cur, None, None)["tripwires"] == []


def _era(cur, score, dark, left, lo=None, hi=None):
    cur["overview"].update(
        era_score=score,
        era_dark_threshold=dark,
        era_turns_left=left,
        era_min_turns_left=lo,
        era_max_turns_left=hi,
    )
    return sn.build_report(cur, None, None)


def _era_wires(rep):
    return [w for w in rep["tripwires"] if w["kind"] == "ERA_DARK_RISK"]


def test_era_dark_risk_countdown_message():
    rep = _era(_snap(), 161, 166, 8)
    wires = _era_wires(rep)
    assert len(wires) == 1
    assert wires[0]["msg"].startswith(
        "161 era score, 5 short of 166 (avoid Dark Age), era ends in 8 turns. Cheap moments: "
    )
    assert (
        "clear a barb camp +2/+3" in wires[0]["msg"]
        and "meet a civ +1" in wires[0]["msg"]
    )
    text = sn.render(rep)
    assert text.splitlines()[1].startswith("!! ERA_DARK_RISK")
    assert "| ends in 8 turns" in text
    assert rep["overview"]["era_turns_left"] == 8
    assert "era ends in 1 turn." in _era_wires(_era(_snap(), 160, 166, 1))[0]["msg"]


def test_era_dark_risk_window_message():
    wires = _era_wires(_era(_snap(), 161, 166, 0, lo=7, hi=27))
    assert len(wires) == 1
    assert (
        "(avoid Dark Age), era ends in 7-27 turns. Cheap moments: " in wires[0]["msg"]
    )
    assert (
        "era ends in 5 turns"
        in _era_wires(_era(_snap(), 161, 166, 0, lo=5, hi=5))[0]["msg"]
    )
    assert (
        "era ends in 0+ turns"
        in _era_wires(_era(_snap(), 161, 166, 0, lo=0, hi=None))[0]["msg"]
    )


def test_era_dark_risk_gating():
    for score, dark, left, lo, hi, fires in (
        (161, 166, 0, 25, 45, False),  # window far away, no countdown: too early
        (161, 166, 0, 11, 45, False),
        (161, 166, 0, 10, 45, True),  # earliest end within 10 turns
        (161, 166, 0, 0, 20, True),  # earliest end already passed
        (161, 166, 8, 25, 45, True),  # countdown running and short
        (161, 166, 11, 25, 45, False),  # countdown running but long
        (161, 166, 0, None, None, False),  # no window data
        (161, 166, None, None, None, False),
        (166, 166, 3, 0, 5, False),  # at the threshold
        (170, 166, 3, 0, 5, False),  # above it
        (0, 0, 5, 0, 5, False),  # ruleset without era scores
    ):
        got = bool(_era_wires(_era(_snap(), score, dark, left, lo, hi)))
        assert got == fires, (score, dark, left, lo, hi)


def test_render_era_window_in_header():
    rep = _era(_snap(turn=142), 134, 156, 0, lo=25, hi=45)
    text = sn.render(rep)
    assert "(dark<156, golden>=22, ends T167-T187)" in text
    assert "ends in" not in text
    assert "ends T" not in sn.render(_era(_snap(), 134, 156, 0))
    assert "golden>=22, ends T15)" in sn.render(
        _era(_snap(turn=10), 134, 156, 0, lo=5, hi=5)
    )


def test_parse_overview_era_window():
    from civ_mcp.lua.overview import parse_overview_response

    head = "42|0|Rome|Trajan|500.0|30.0|25.5|18.5|12.5|Pottery|Craftsmanship|2|1|100|45|5|10|35.5|5.5"

    def era(*fields):
        return parse_overview_response(
            [head, "ERA|Renaissance Era|134|156|170|" + "|".join(fields)]
        )

    ov = era("0", "25", "45")
    assert (ov.era_turns_left, ov.era_min_turns_left, ov.era_max_turns_left) == (
        0,
        25,
        45,
    )
    ov = era("0", "", "")
    assert ov.era_min_turns_left is None and ov.era_max_turns_left is None
    ov = parse_overview_response([head, "ERA|Renaissance Era|134|156|170|3"])
    assert ov.era_turns_left == 3 and ov.era_min_turns_left is None
    from civ_mcp.lua.overview import build_overview_query

    code = build_overview_query()
    assert (
        "GetCurrentEraMinimumEndTurn" in code and "GetCurrentEraMaximumEndTurn" in code
    )


def test_capture_reads_space_race_and_survives_failure():
    gs = FakeGS([_unit(65536, 5, 5)], [_city(1, "Rome", 4, 4)], [], [], [])
    gs.conn.space = ["SPACEDONE|1|Japan|1,1,0,0|0|50", "---END---"]
    snap = asyncio.run(sn.capture(gs))
    assert snap["space"][0]["name"] == "Japan" and snap["space"][0]["count"] == 2
    json.dumps(snap)

    async def boom(code, timeout=5.0):
        raise RuntimeError("lua down")

    gs.conn.execute_write = boom
    snap = asyncio.run(sn.capture(gs))
    assert snap["space"] == [] and any(e.startswith("space:") for e in snap["errors"])


def test_store_roundtrip(tmp_path):
    st = sn.SnapshotStore(tmp_path / "snaps")
    assert st.load_pre_end_turn("rome_-5") is None
    assert st.load_end_turn_result("rome_-5") is None
    snap = _snap()
    st.save_pre_end_turn("rome_-5", snap)
    assert st.load_pre_end_turn("rome_-5")["turn"] == 10
    st.save_end_turn_result("rome_-5", 10, "text")
    assert st.load_end_turn_result("rome_-5") == (10, "text")
    (tmp_path / "snaps" / "pre_end_turn_rome_-5.json").write_text("{bad")
    assert st.load_pre_end_turn("rome_-5") is None


def test_render_compact_and_tripwires_first():
    cur = _snap(
        threats=[_threat(7, 8, 8)],
        cities=[
            _city(1, "Rome", 4, 4),
            _city(2, "Ostia", 9, 9, currently_building="NONE"),
        ],
        dist={"city_threat": [[1, "63:7", 3]], "unit_threat": []},
    )
    text = sn.render(sn.build_report(cur, None, None))
    lines = text.splitlines()
    assert lines[1].startswith("!! ENEMY_NEAR_CITY")
    assert "IDLE" in text and "Hot zones:" in text
    assert len(lines) < 60


def test_prev_two_turns_back_and_end_turn_text():
    prev = _snap(turn=8, units=[_unit(65536, 5, 5), _unit(65537, 6, 6)])
    cur = _snap(turn=10, units=[_unit(65536, 5, 5)])
    rep = sn.build_report(cur, prev, (8, "events"))
    assert rep["diff_since_turn"] == 8
    assert [d["kind"] for d in rep["ai_turn_diff"]] == ["UNIT_LOST"]
    assert rep["end_turn_events"] == "events"
    assert "Since T8" in sn.render(rep)
    # three turns back is too stale; so is the same turn
    assert sn.build_report(_snap(turn=11), prev, (8, "x"))["ai_turn_diff"] == []
    assert sn.build_report(_snap(turn=11), prev, (8, "x"))["end_turn_events"] is None
    assert sn.build_report(_snap(turn=8), prev, None)["diff_since_turn"] is None
    one = sn.build_report(_snap(turn=9), prev, None)
    assert one["diff_since_turn"] == 8


# --- new tripwires: huts, pins, cavalry, new units, idle builders ---------


def _typed(uid, x, y, utype, cs=20, charges=0, moves=2, name=None):
    return lq.UnitInfo(
        unit_id=uid,
        unit_index=uid % 65536,
        name=name or utype,
        unit_type=utype,
        x=x,
        y=y,
        moves_remaining=moves,
        max_moves=2,
        health=100,
        max_health=100,
        combat_strength=cs,
        build_charges=charges,
    )


def _writes(gs, **by_marker):
    """Route execute_write by a marker found in the Lua code."""

    async def write(code, timeout=5.0):
        for marker, lines in by_marker.items():
            if marker in code:
                return lines
        return gs.conn.space

    gs.conn.execute_write = write


def test_parse_unit_classes():
    out = lq_units.parse_unit_classes(
        [
            "UCLASS|UNIT_HORSEMAN|PROMOTION_CLASS_LIGHT_CAVALRY",
            "UCLASS|UNIT_KNIGHT|PROMOTION_CLASS_HEAVY_CAVALRY",
            "UCLASS|UNIT_SPEARMAN|PROMOTION_CLASS_ANTI_CAVALRY",
            "UCLASS|UNIT_BUILDER|BUILDER",
            "UCLASS|UNIT_X|PROMOTION_CLASS_OTHER",
            "junk",
        ]
    )
    assert out == {
        "cavalry": ["UNIT_HORSEMAN", "UNIT_KNIGHT"],
        "anti_cavalry": ["UNIT_SPEARMAN"],
        "builder": ["UNIT_BUILDER"],
    }
    code = lq_units.build_unit_class_query()
    assert "PROMOTION_CLASS_ANTI_CAVALRY" in code and "BuildCharges" in code


def test_parse_huts_and_pins():
    huts = lq_map.parse_huts(
        [
            "HUT|5|6|65536|UNIT_SCOUT|2|65536|UNIT_SCOUT|2",
            "HUT|9|9|65537|UNIT_WARRIOR|7|||",
            "HUT|bad",
            "HUT|a|b|1|X|1|||",
        ]
    )
    assert huts[0] == {
        "x": 5,
        "y": 6,
        "unit_id": 65536,
        "unit_type": "UNIT_SCOUT",
        "distance": 2,
        "scout_id": 65536,
        "scout_type": "UNIT_SCOUT",
        "scout_distance": 2,
    }
    assert huts[1]["scout_id"] is None and huts[1]["distance"] == 7 and len(huts) == 2
    pins = lq_map.parse_pins(
        [
            "PIN|3|4|ICON_MAP_PIN_STRENGTH|Settle here",
            "PIN|1|2|ICON_X|odd|name",
            "PIN|x|1|i|n",
            "junk",
        ]
    )
    assert pins == [
        {"x": 3, "y": 4, "icon": "ICON_MAP_PIN_STRENGTH", "name": "Settle here"},
        {"x": 1, "y": 2, "icon": "ICON_X", "name": "odd|name"},
    ]
    assert len(lq_map.parse_pins(["PIN|1|1|i|" + "n" * 200])[0]["name"]) == 60
    hq, pq = lq_map.build_huts_query(), lq_map.build_pins_query()
    assert "IMPROVEMENT_GOODY_HUT" in hq and "IsRevealed" in hq
    assert "pairs(pins)" in pq and 'gsub("|", "/")' in pq and "#pins" not in pq


# A hut at (26,24); each land unit is (unit id, GameInfo.Units index, distance).
_HUT_PRELUDE = (
    CAPTURE_PRINT
    + """
Game = {GetLocalPlayer = function() return 0 end}
GameInfo = {
    Improvements = {IMPROVEMENT_GOODY_HUT = {Index = 7}},
    Units = {
        [1] = {Domain = "DOMAIN_LAND", UnitType = "UNIT_SKIRMISHER", PromotionClass = "PROMOTION_CLASS_RECON"},
        [2] = {Domain = "DOMAIN_LAND", UnitType = "UNIT_WARRIOR", PromotionClass = "PROMOTION_CLASS_MELEE"},
    },
}
PlayersVisibility = {[0] = {IsRevealed = function() return true end}}
local HUT = {
    GetImprovementType = function() return 7 end,
    GetX = function() return 26 end,
    GetY = function() return 24 end,
}
Map = {
    GetPlotCount = function() return 1 end,
    GetPlotByIndex = function() return HUT end,
    GetPlotDistance = function(ax, _, bx) return math.abs(bx - ax) end,
}
local UNITS = {}
local function unit(id, t, x)
    return {
        GetID = function() return id end,
        GetX = function() return x end,
        GetY = function() return 24 end,
        GetType = function() return t end,
    }
end
Players = {[0] = {GetUnits = function() return {Members = function() return ipairs(UNITS) end} end}}
"""
)


def _hut_scan_lines(units: list[tuple[int, int, int]]) -> list[str]:
    adds = "".join(
        f"UNITS[#UNITS + 1] = unit({uid}, {t}, {26 + d})\n" for uid, t, d in units
    )
    lines = run_generated(_HUT_PRELUDE + adds, lq_map.build_huts_query())
    return [line for line in lines if line.startswith("HUT|")]


@needs_lua
def test_hut_scan_lists_each_unit_once() -> None:
    # the nearest unit is the skirmisher (recon): it is not repeated as the scout
    assert _hut_scan_lines([(3735566, 1, 5)]) == [
        "HUT|26|24|3735566|UNIT_SKIRMISHER|5|||"
    ]
    # a second scout further away is still the scout
    assert _hut_scan_lines([(3735566, 1, 5), (3735600, 1, 7)]) == [
        "HUT|26|24|3735566|UNIT_SKIRMISHER|5|3735600|UNIT_SKIRMISHER|7"
    ]
    # a non-recon unit nearest, the skirmisher is the scout
    assert _hut_scan_lines([(100, 2, 3), (3735566, 1, 5)]) == [
        "HUT|26|24|100|UNIT_WARRIOR|3|3735566|UNIT_SKIRMISHER|5"
    ]


@needs_lua
def test_huts_line_shows_the_skirmisher_once() -> None:
    cur = _snap()
    cur["huts"] = lq_map.parse_huts(_hut_scan_lines([(3735566, 1, 5)]))
    text = sn.render(sn.build_report(cur, None, None))
    huts_line = next(line for line in text.splitlines() if line.startswith("Huts:"))
    assert huts_line == "Huts: (26,24) SKIRMISHER #3735566 5"


def test_capture_reads_classes_huts_pins_and_survives_failures():
    gs = FakeGS([_unit(65536, 5, 5)], [_city(1, "Rome", 4, 4)], [], [], [])
    _writes(
        gs,
        UCLASS=[
            "UCLASS|UNIT_BUILDER|BUILDER",
            "UCLASS|UNIT_HORSEMAN|PROMOTION_CLASS_LIGHT_CAVALRY",
        ],
        IMPROVEMENT_GOODY_HUT=["HUT|7|7|65536|UNIT_WARRIOR|2|||"],
        GetMapPins=["PIN|2|3|ICON_A|camp"],
    )
    snap = asyncio.run(sn.capture(gs))
    json.dumps(snap)
    assert snap["unit_classes"]["builder"] == ["UNIT_BUILDER"]
    assert snap["huts"][0]["distance"] == 2 and snap["pins"] == [
        {"x": 2, "y": 3, "icon": "ICON_A", "name": "camp"}
    ]
    assert snap["turn_start"] is None  # first capture of the turn is the baseline

    async def boom(code, timeout=5.0):
        raise RuntimeError("lua down")

    gs.conn.execute_write = boom
    snap = asyncio.run(sn.capture(gs))
    assert snap["huts"] == [] and snap["pins"] == []
    for what in ("unit_classes:", "huts:", "pins:"):
        assert any(e.startswith(what) for e in snap["errors"]), what


def test_capture_turn_start_baseline_is_first_capture_of_the_turn():
    gs = FakeGS(
        [_typed(65536, 5, 5, "UNIT_BUILDER", cs=0, charges=3)],
        [_city(1, "Rome", 4, 4)],
        [],
        [],
        [],
    )
    first = asyncio.run(sn.capture(gs))
    assert first["turn_start"] is None
    second = asyncio.run(sn.capture(gs))
    assert second["turn_start"] == {
        "turn": 10,
        "builders": [
            {
                "unit_id": 65536,
                "unit_type": "UNIT_BUILDER",
                "x": 5,
                "y": 5,
                "build_charges": 3,
            }
        ],
    }
    gs._a[0][0].x = 6  # moved later in the turn; baseline stays the first capture
    assert asyncio.run(sn.capture(gs))["turn_start"]["builders"][0]["x"] == 5
    gs.turn = 11
    assert asyncio.run(sn.capture(gs))["turn_start"] is None


def _wires(rep, kind):
    return [w for w in rep["tripwires"] if w["kind"] == kind]


def test_idle_builder_wire():
    start = {
        "turn": 9,
        "builders": [
            {
                "unit_id": 65536,
                "unit_type": "UNIT_BUILDER",
                "x": 5,
                "y": 5,
                "build_charges": 3,
            },
            {
                "unit_id": 65537,
                "unit_type": "UNIT_BUILDER",
                "x": 6,
                "y": 6,
                "build_charges": 3,
            },
            {
                "unit_id": 65538,
                "unit_type": "UNIT_MILITARY_ENGINEER",
                "x": 7,
                "y": 7,
                "build_charges": 2,
            },
            {
                "unit_id": 65539,
                "unit_type": "UNIT_BUILDER",
                "x": 8,
                "y": 8,
                "build_charges": 1,
            },
            {
                "unit_id": 65540,
                "unit_type": "UNIT_MILITARY_ENGINEER",
                "x": 3,
                "y": 3,
                "build_charges": 2,
            },
        ],
    }
    prev = _snap(
        turn=9,
        units=[
            _typed(65536, 5, 5, "UNIT_BUILDER", cs=0, charges=3),  # idle
            _typed(65537, 7, 6, "UNIT_BUILDER", cs=0, charges=3),  # moved
            _typed(
                65538, 7, 7, "UNIT_MILITARY_ENGINEER", cs=0, charges=1
            ),  # used a charge
            _typed(
                65540, 3, 3, "UNIT_MILITARY_ENGINEER", cs=0, charges=2
            ),  # railroad: not flagged
        ],  # 65539 is gone
    )
    prev["turn_start"] = start
    cur = _snap(turn=10, units=[_typed(65536, 5, 5, "UNIT_BUILDER", cs=0, charges=3)])
    w = _wires(sn.build_report(cur, prev, None), "IDLE_BUILDER")
    assert len(w) == 1 and (w[0]["x"], w[0]["y"]) == (5, 5)
    assert w[0]["units"] == [
        {"unit_id": 65536, "unit_type": "UNIT_BUILDER", "x": 5, "y": 5, "charges": 3}
    ]
    assert "1 builder did nothing" in w[0]["msg"] and "#65536" in w[0]["msg"]
    # no baseline, or a baseline from another turn: no wire
    prev["turn_start"] = None
    assert not _wires(sn.build_report(cur, prev, None), "IDLE_BUILDER")
    prev["turn_start"] = {**start, "turn": 8}
    assert not _wires(sn.build_report(cur, prev, None), "IDLE_BUILDER")
    # no prev at all
    assert not _wires(sn.build_report(cur, None, None), "IDLE_BUILDER")


def _trader_gs(lines, units=None):
    gs = FakeGS(
        units if units is not None else [_typed(524294, 24, 22, "UNIT_TRADER", cs=0)],
        [_city(1, "Rome", 4, 4)],
        [],
        [],
        [],
    )
    _writes(gs, TRADE_STATUS=lines)
    return gs


_ROUTED = "ROUTE|524288|Rome|Paris|Domestic|1|0|0|0|0||0||F2|F1"


def test_idle_trader_wire_names_the_trader_and_route_count():
    snap = asyncio.run(
        sn.capture(_trader_gs(["IDLE_TRADER|524294|24,22", "TRADE_STATUS|3|1|0"]))
    )
    json.dumps(snap)
    assert snap["trade"] == {
        "capacity": 3,
        "active": 1,
        "idle_traders": [{"unit_id": 524294, "x": 24, "y": 22}],
    }
    rep = sn.build_report(snap, None, None)  # no previous snapshot needed
    w = _wires(rep, "IDLE_TRADER")
    assert len(w) == 1 and (w[0]["x"], w[0]["y"]) == (24, 22)
    assert w[0]["msg"] == (
        "Trader #524294 at (24,22) not on a route, routes 1/3: "
        "get_trade_destinations then unit_action trade_route"
    )
    assert "!! IDLE_TRADER: Trader #524294" in sn.render(rep)


def test_idle_trader_wire_ignores_routed_traders_and_full_capacity():
    units = [
        _typed(524288, 4, 4, "UNIT_TRADER", cs=0),
        _typed(524294, 24, 22, "UNIT_TRADER", cs=0),
    ]
    both = _trader_gs(
        [_ROUTED, "IDLE_TRADER|524294|24,22", "TRADE_STATUS|3|1|0"], units=units
    )
    rep = sn.build_report(asyncio.run(sn.capture(both)), None, None)
    assert [w["units"][0]["unit_id"] for w in _wires(rep, "IDLE_TRADER")] == [524294]
    # the idle trader can't be routed when every slot is taken
    full = _trader_gs(["IDLE_TRADER|524294|24,22", "TRADE_STATUS|1|1|0"])
    rep = sn.build_report(asyncio.run(sn.capture(full)), None, None)
    assert not _wires(rep, "IDLE_TRADER")
    # no trader at all
    none = _trader_gs(["TRADE_STATUS|3|0|0"], units=[])
    rep = sn.build_report(asyncio.run(sn.capture(none)), None, None)
    assert not _wires(rep, "IDLE_TRADER")


def test_idle_trader_query_failure_is_recorded_not_fatal():
    gs = _trader_gs([])

    async def boom(code, timeout=5.0):
        raise RuntimeError("lua down")

    gs.conn.execute_write = boom
    snap = asyncio.run(sn.capture(gs))
    assert snap["trade"] is None and any(e.startswith("trade:") for e in snap["errors"])
    assert not _wires(sn.build_report(snap, None, None), "IDLE_TRADER")


def test_new_unit_wire_lists_military_only():
    prev = _snap(turn=9, units=[_typed(65536, 5, 5, "UNIT_WARRIOR")])
    cur = _snap(
        turn=10,
        units=[
            _typed(65536, 5, 5, "UNIT_WARRIOR"),
            _typed(65540, 4, 4, "UNIT_ARCHER", name="Archer"),
            _typed(65541, 4, 5, "UNIT_BUILDER", cs=0),
        ],
    )
    w = _wires(sn.build_report(cur, prev, None), "NEW_UNIT")
    assert len(w) == 1 and (w[0]["x"], w[0]["y"]) == (4, 4)
    assert w[0]["units"] == [
        {"unit_id": 65540, "unit_type": "UNIT_ARCHER", "x": 4, "y": 4}
    ]
    assert "Archer #65540" in w[0]["msg"] and "65541" not in w[0]["msg"]
    assert not _wires(sn.build_report(cur, None, None), "NEW_UNIT")
    same = _snap(turn=10, units=[_typed(65536, 5, 5, "UNIT_WARRIOR")])
    assert not _wires(sn.build_report(same, prev, None), "NEW_UNIT")


CLASSES = {
    "cavalry": ["UNIT_HORSEMAN"],
    "anti_cavalry": ["UNIT_SPEARMAN"],
    "builder": [],
}


def test_cavalry_exposed_wire():
    cur = _snap(
        units=[
            _typed(65536, 5, 5, "UNIT_HORSEMAN", name="Horseman"),
            _typed(65537, 6, 6, "UNIT_HORSEMAN", name="Horseman"),
            _typed(65538, 7, 7, "UNIT_WARRIOR"),
        ],
        threats=[_threat(7, 8, 8), _threat(8, 9, 9, owner=1, name="Civ1")],
        civs=[_civ(1, war=False)],
        dist={
            "city_threat": [],
            "unit_threat": [
                [65536, "63:7", 2],  # barb spearman, in range
                [65537, "63:7", 3],  # too far
                [65538, "63:7", 1],  # not cavalry
                [65537, "1:8", 1],  # spearman of a peaceful civ
            ],
        },
    )
    cur["unit_classes"] = CLASSES
    w = _wires(sn.build_report(cur, None, None), "CAVALRY_EXPOSED")
    assert len(w) == 1 and w[0]["unit_id"] == 65536 and w[0]["distance"] == 2
    assert (w[0]["x"], w[0]["y"]) == (5, 5) and "UNIT_SPEARMAN" in w[0]["msg"]
    # at war with that civ: now the second horseman is exposed too
    cur["civs"] = [dict(c, is_at_war=True) for c in cur["civs"]]
    assert cur["civs"]
    ids = {
        x["unit_id"]
        for x in _wires(sn.build_report(cur, None, None), "CAVALRY_EXPOSED")
    }
    assert ids == {65536, 65537}
    # without class data nothing fires
    cur["unit_classes"] = {}
    assert not _wires(sn.build_report(cur, None, None), "CAVALRY_EXPOSED")


def test_goody_hut_wire_and_render_lines():
    cur = _snap()
    cur["huts"] = [
        {
            "x": 7,
            "y": 7,
            "unit_id": 65536,
            "unit_type": "UNIT_SCOUT",
            "distance": 3,
            "scout_id": 65536,
            "scout_type": "UNIT_SCOUT",
            "scout_distance": 3,
        },
        {
            "x": 9,
            "y": 9,
            "unit_id": 65537,
            "unit_type": "UNIT_WARRIOR",
            "distance": 6,
            "scout_id": None,
            "scout_type": None,
            "scout_distance": None,
        },
    ]
    cur["pins"] = [
        {"x": 3, "y": 4, "icon": "ICON_MAP_PIN_STRENGTH", "name": "Settle here"}
    ]
    rep = sn.build_report(cur, None, None)
    w = _wires(rep, "GOODY_HUT")
    assert len(w) == 1 and (w[0]["x"], w[0]["y"]) == (7, 7) and w[0]["distance"] == 3
    assert "scout UNIT_SCOUT #65536 3 away" in w[0]["msg"]
    text = sn.render(rep)
    assert "!! GOODY_HUT:" in text
    assert "Huts: (7,7) SCOUT #65536 3, scout #65536 3; (9,9) WARRIOR #65537 6" in text
    assert "Pins: (3,4) Settle here" in text
    assert rep["huts"] == cur["huts"] and rep["pins"] == cur["pins"]
    assert "Huts:" not in sn.render(sn.build_report(_snap(), None, None))


def test_report_carries_unit_classes_for_idle_builders_helper():
    from civ_mcp.scripting import helpers

    cur = _snap(units=[_typed(65536, 5, 5, "UNIT_MODDED_BUILDER", cs=0, charges=2)])
    cur["unit_classes"] = {
        "cavalry": [],
        "anti_cavalry": [],
        "builder": ["UNIT_MODDED_BUILDER"],
    }
    rep = sn.build_report(cur, None, None)
    assert rep["unit_classes"]["builder"] == ["UNIT_MODDED_BUILDER"]
    cur["units"][0]["moves_remaining"] = 2
    assert len(helpers.idle_builders(cur)) == 1
    rep_units = [dict(u, charges=u["build_charges"], moves=2) for u in cur["units"]]
    assert (
        len(
            helpers.idle_builders(
                {"units": rep_units, "unit_classes": rep["unit_classes"]}
            )
        )
        == 1
    )


def test_game_state_clears_turn_start_baseline_on_forget_turn_state():
    from civ_mcp.game_state import GameState

    gs = GameState(object())
    assert gs._snapshot_turn_start is None
    gs._snapshot_turn_start = {"turn": 5, "builders": []}
    gs.forget_turn_state()
    assert gs._snapshot_turn_start is None


def _fmt(u, formation):
    u.formation = formation
    return u


def test_diff_reports_a_merge_instead_of_a_lost_unit():
    prev = _snap(
        turn=9,
        units=[
            _typed(65536, 5, 5, "UNIT_MUGHAL_SOWAR"),
            _typed(65537, 6, 5, "UNIT_MUGHAL_SOWAR"),
        ],
    )
    cur = _snap(
        turn=10, units=[_fmt(_typed(65536, 5, 5, "UNIT_MUGHAL_SOWAR"), "Corps")]
    )
    diff = sn.build_report(cur, prev, None)["ai_turn_diff"]
    assert [d["kind"] for d in diff] == ["UNIT_MERGED"]
    assert "merged into a corps/army" in diff[0]["msg"] and diff[0]["unit_id"] == 65537


def test_diff_merge_needs_a_nearby_formation_change():
    prev = _snap(
        turn=9,
        units=[
            _typed(65536, 5, 5, "UNIT_MUGHAL_SOWAR"),
            _typed(65537, 9, 9, "UNIT_MUGHAL_SOWAR"),
        ],
    )
    cur = _snap(
        turn=10, units=[_fmt(_typed(65536, 5, 5, "UNIT_MUGHAL_SOWAR"), "Corps")]
    )
    assert [d["kind"] for d in sn.build_report(cur, prev, None)["ai_turn_diff"]] == [
        "UNIT_LOST"
    ]
    # same type next to it but the formation did not change: still lost
    cur = _snap(turn=10, units=[_typed(65536, 5, 5, "UNIT_MUGHAL_SOWAR")])
    prev = _snap(
        turn=9,
        units=[
            _typed(65536, 5, 5, "UNIT_MUGHAL_SOWAR"),
            _typed(65537, 6, 5, "UNIT_MUGHAL_SOWAR"),
        ],
    )
    assert [d["kind"] for d in sn.build_report(cur, prev, None)["ai_turn_diff"]] == [
        "UNIT_LOST"
    ]


def test_diff_reports_a_spent_missionary_as_used_up():
    prev = _snap(
        turn=9, units=[_typed(65536, 5, 5, "UNIT_MISSIONARY", cs=0, charges=1)]
    )
    cur = _snap(turn=10, units=[])
    diff = sn.build_report(cur, prev, None)["ai_turn_diff"]
    assert [d["kind"] for d in diff] == ["UNIT_USED"] and "used up" in diff[0]["msg"]
    # a hostile within 2 tiles of where it vanished keeps it a loss
    cur = _snap(turn=10, units=[], threats=[_threat(7, 6, 6)])
    diff = sn.build_report(cur, prev, None)["ai_turn_diff"]
    assert "UNIT_LOST" in [d["kind"] for d in diff]
    # charges left: a plain loss
    prev = _snap(
        turn=9, units=[_typed(65536, 5, 5, "UNIT_MISSIONARY", cs=0, charges=2)]
    )
    cur = _snap(turn=10, units=[])
    assert [d["kind"] for d in sn.build_report(cur, prev, None)["ai_turn_diff"]] == [
        "UNIT_LOST"
    ]


def test_cavalry_in_our_city_center_is_not_exposed():
    cur = _snap(
        units=[
            _typed(65536, 4, 4, "UNIT_HORSEMAN", name="Garrison"),  # in Rome (4,4)
            _typed(65537, 5, 5, "UNIT_HORSEMAN", name="Outside"),
        ],
        threats=[_threat(7, 8, 8)],
        dist={
            "city_threat": [],
            "unit_threat": [[65536, "63:7", 1], [65537, "63:7", 2]],
        },
    )
    cur["unit_classes"] = CLASSES
    w = _wires(sn.build_report(cur, None, None), "CAVALRY_EXPOSED")
    assert [x["unit_id"] for x in w] == [65537]


def test_parse_religion_watch():
    out = lq_religion.parse_religion_watch(
        [
            "RELFOUNDED|RELIGION_HINDUISM",
            "RELCITY|1|RELIGION_HINDUISM",
            "RELCITY|2|",
            "RELUNIT|3|Kongo|UNIT_APOSTLE|7|8|RELIGION_BUDDHISM|1|2",
            "junk",
            "RELWATCH|1",
        ]
    )
    assert out == {
        "founded": "RELIGION_HINDUISM",
        "cities": [
            {"city_id": 1, "majority": "RELIGION_HINDUISM"},
            {"city_id": 2, "majority": ""},
        ],
        "units": [
            {
                "owner_id": 3,
                "owner": "Kongo",
                "unit_type": "UNIT_APOSTLE",
                "x": 7,
                "y": 8,
                "religion": "RELIGION_BUDDHISM",
                "city_id": 1,
                "distance": 2,
            }
        ],
    }
    assert lq_religion.parse_religion_watch(["RELFOUNDED|X"]) is None  # unfinished scan
    code = lq_religion.build_religion_watch_query()
    assert (
        "GetMajorityReligion" in code
        and "ReligiousStrength" in code
        and "---END---" in code
    )


def _rel(founded, cities, units=()):
    return {
        "founded": founded,
        "cities": [{"city_id": c, "majority": m} for c, m in cities],
        "units": list(units),
    }


def _with_rel(snap, rel):
    snap["religion"] = rel
    return snap


def test_capture_reads_the_religion_watch_and_survives_failure():
    gs = FakeGS([_unit(65536, 5, 5)], [_city(1, "Rome", 4, 4)], [], [], [])
    _writes(
        gs,
        GetMajorityReligion=[
            "RELFOUNDED|RELIGION_X",
            "RELCITY|1|RELIGION_X",
            "RELWATCH|1",
        ],
    )
    snap = asyncio.run(sn.capture(gs))
    json.dumps(snap)
    assert snap["religion"]["founded"] == "RELIGION_X"

    async def boom(code, timeout=5.0):
        raise RuntimeError("lua down")

    gs.conn.execute_write = boom
    snap = asyncio.run(sn.capture(gs))
    assert snap["religion"] is None and any(
        e.startswith("religion:") for e in snap["errors"]
    )


def test_own_city_converted_wire():
    prev = _with_rel(
        _snap(turn=9), _rel("RELIGION_HINDUISM", [(1, "RELIGION_HINDUISM")])
    )
    cur = _with_rel(
        _snap(turn=10), _rel("RELIGION_HINDUISM", [(1, "RELIGION_BUDDHISM")])
    )
    w = _wires(sn.build_report(cur, prev, None), "OWN_CITY_CONVERTED")
    assert len(w) == 1 and w[0]["city_id"] == 1 and (w[0]["x"], w[0]["y"]) == (4, 4)
    assert "HINDUISM -> BUDDHISM" in w[0]["msg"] and "Rome" in w[0]["msg"]
    # lost to no majority at all
    cur = _with_rel(_snap(turn=10), _rel("RELIGION_HINDUISM", [(1, "")]))
    assert len(_wires(sn.build_report(cur, prev, None), "OWN_CITY_CONVERTED")) == 1
    # no change, no prev, or an unreadable scan: quiet
    same = _with_rel(
        _snap(turn=10), _rel("RELIGION_HINDUISM", [(1, "RELIGION_HINDUISM")])
    )
    assert not _wires(sn.build_report(same, prev, None), "OWN_CITY_CONVERTED")
    assert not _wires(sn.build_report(cur, None, None), "OWN_CITY_CONVERTED")
    cur["religion"] = None
    assert not _wires(sn.build_report(cur, prev, None), "OWN_CITY_CONVERTED")


def test_own_city_converted_to_a_rival_and_back():
    prev = _with_rel(_snap(turn=9), _rel("RELIGION_HINDUISM", [(1, "")]))
    cur = _with_rel(_snap(turn=10), _rel("RELIGION_HINDUISM", [(1, "RELIGION_ISLAM")]))
    assert len(_wires(sn.build_report(cur, prev, None), "OWN_CITY_CONVERTED")) == 1
    # a city returning to our religion, or a rival losing its majority, is not a wire
    back = _with_rel(
        _snap(turn=10), _rel("RELIGION_HINDUISM", [(1, "RELIGION_HINDUISM")])
    )
    prev = _with_rel(_snap(turn=9), _rel("RELIGION_HINDUISM", [(1, "RELIGION_ISLAM")]))
    assert not _wires(sn.build_report(back, prev, None), "OWN_CITY_CONVERTED")
    gone = _with_rel(_snap(turn=10), _rel("RELIGION_HINDUISM", [(1, "")]))
    assert not _wires(sn.build_report(gone, prev, None), "OWN_CITY_CONVERTED")


def test_own_city_converted_without_a_founded_religion():
    prev = _with_rel(_snap(turn=9), _rel("", [(1, "")]))
    cur = _with_rel(_snap(turn=10), _rel("", [(1, "RELIGION_ISLAM")]))
    w = _wires(sn.build_report(cur, prev, None), "OWN_CITY_CONVERTED")
    assert len(w) == 1 and "no religion" in w[0]["msg"]


def test_rival_religious_unit_near_city_wire():
    unit = {
        "owner_id": 3,
        "owner": "Kongo",
        "unit_type": "UNIT_APOSTLE",
        "x": 6,
        "y": 4,
        "religion": "RELIGION_BUDDHISM",
        "city_id": 1,
        "distance": 2,
    }
    ours = dict(unit, religion="RELIGION_HINDUISM", y=5)
    far = dict(unit, distance=3)
    cur = _with_rel(
        _snap(turn=10),
        _rel("RELIGION_HINDUISM", [(1, "RELIGION_HINDUISM")], [unit, ours, far]),
    )
    w = _wires(sn.build_report(cur, None, None), "RELIGIOUS_UNIT_NEAR")
    assert len(w) == 1 and (w[0]["x"], w[0]["y"]) == (6, 4) and w[0]["distance"] == 2
    assert "Kongo APOSTLE" in w[0]["msg"] and "from Rome" in w[0]["msg"]
