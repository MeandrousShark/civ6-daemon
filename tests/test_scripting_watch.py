"""Tripwires for policy slots, governor points, eras, Great People, religion, walled cities and sieges."""

from __future__ import annotations

import asyncio
import json

from civ_mcp.lua import models as lq
from civ_mcp.scripting import helpers
from civ_mcp.scripting import snapshot as sn
from lua_stub import CAPTURE_PRINT, needs_lua, run_generated


class _Conn:
    def __init__(self, reads=(), writes=None):
        self.reads = list(reads)
        self.writes = dict(writes or {})
        self.codes: list[str] = []

    async def execute_read(self, code, timeout=5.0):
        self.codes.append(code)
        return self.reads

    async def execute_write(self, code, timeout=5.0):
        self.codes.append(code)
        for marker, lines in self.writes.items():
            if marker in code:
                return lines
        return []


class _GS:
    def __init__(
        self, units=(), cities=(), turn=10, era="Ancient Era", reads=(), writes=None
    ):
        self.turn = turn
        self.era = era
        self._units = list(units)
        self._cities = list(cities)
        self.conn = _Conn(reads, writes)

    async def get_game_identity(self):
        return ("rome", -5)

    async def get_game_overview(self):
        return lq.GameOverview(
            turn=self.turn,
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
            era_name=self.era,
            era_score=5,
            era_dark_threshold=9,
            era_golden_threshold=22,
            enabled_victories={"VICTORY_SCORE"},
        )

    async def get_units(self):
        return self._units

    async def get_cities(self):
        return self._cities, ["unimproved"]

    async def get_threat_scan(self):
        return []

    async def get_diplomacy(self):
        return []

    async def get_notifications(self):
        return []


def _capture(gs):
    return asyncio.run(sn.capture(gs))


def _unit(uid, utype, x, y, moves=2, max_moves=2, hp=100, mhp=100, cs=0, name=None):
    return lq.UnitInfo(
        unit_id=uid,
        unit_index=uid % 65536,
        name=name or utype.removeprefix("UNIT_").replace("_", " ").title(),
        unit_type=utype,
        x=x,
        y=y,
        moves_remaining=moves,
        max_moves=max_moves,
        health=hp,
        max_health=mhp,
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


def _watch(**kw):
    base = {
        "policy": None,
        "dedication": None,
        "cities": [],
        "guru_threats": [],
        "errors": [],
    }
    base.update(kw)
    return base


def _wires(rep, kind):
    return [w for w in rep["tripwires"] if w["kind"] == kind]


# --- GREAT_PERSON_IDLE ------------------------------------------------------


def test_great_person_idle_names_only_the_one_that_sat_still():
    prev = _capture(
        _GS(
            turn=9,
            units=[
                _unit(
                    501, "UNIT_GREAT_WRITER", 4, 4, moves=4, max_moves=4
                ),  # sat still
                _unit(
                    502, "UNIT_GREAT_GENERAL", 5, 5, moves=4, max_moves=4
                ),  # aura: skipped
                _unit(503, "UNIT_GREAT_ENGINEER", 6, 6, moves=0, max_moves=4),  # acted
                _unit(
                    504, "UNIT_GREAT_ARTIST", 7, 7, moves=4, max_moves=4
                ),  # moved away
                _unit(
                    505, "UNIT_GREAT_MUSICIAN", 8, 8, moves=4, max_moves=4
                ),  # activated
            ],
        )
    )
    cur = _capture(
        _GS(
            turn=10,
            units=[
                _unit(
                    501, "UNIT_GREAT_WRITER", 4, 4, moves=4, max_moves=4, name="Goethe"
                ),
                _unit(502, "UNIT_GREAT_GENERAL", 5, 5, moves=4, max_moves=4),
                _unit(503, "UNIT_GREAT_ENGINEER", 6, 6, moves=4, max_moves=4),
                _unit(504, "UNIT_GREAT_ARTIST", 8, 7, moves=4, max_moves=4),
                _unit(
                    506, "UNIT_GREAT_SCIENTIST", 9, 9, moves=4, max_moves=4
                ),  # new this turn
            ],
        )
    )
    w = _wires(sn.build_report(cur, prev, None), "GREAT_PERSON_IDLE")
    assert len(w) == 1
    assert w[0]["units"] == [
        {"unit_id": 501, "unit_type": "UNIT_GREAT_WRITER", "x": 4, "y": 4}
    ]
    assert (
        "1 Great Person sat idle" in w[0]["msg"] and "Goethe #501 (4,4)" in w[0]["msg"]
    )
    assert "activate each one or move it to a free slot" in w[0]["msg"]


def test_great_person_idle_counts_several_in_one_wire_and_needs_a_prev():
    units = [
        _unit(501, "UNIT_GREAT_WRITER", 4, 4, moves=4, max_moves=4),
        _unit(507, "UNIT_GREAT_ARTIST", 4, 4, moves=4, max_moves=4),
    ]
    prev = _capture(_GS(turn=9, units=units))
    cur = _capture(_GS(turn=10, units=units))
    w = _wires(sn.build_report(cur, prev, None), "GREAT_PERSON_IDLE")
    assert len(w) == 1 and w[0]["msg"].startswith("2 Great People sat idle")
    assert not _wires(sn.build_report(cur, None, None), "GREAT_PERSON_IDLE")


def test_great_person_idle_skips_a_recycled_id():
    prev = _capture(
        _GS(turn=9, units=[_unit(501, "UNIT_GREAT_WRITER", 4, 4, moves=4, max_moves=4)])
    )
    cur = _capture(
        _GS(
            turn=10, units=[_unit(501, "UNIT_GREAT_ARTIST", 4, 4, moves=4, max_moves=4)]
        )
    )
    assert not _wires(sn.build_report(cur, prev, None), "GREAT_PERSON_IDLE")


def test_great_work_units_fire_on_their_tile_whatever_their_moves():
    # Skipped every turn, so 0 moves: writers, artists and musicians still count.
    units = [
        _unit(601, "UNIT_GREAT_WRITER", 4, 4, moves=0, max_moves=4, name="Goethe"),
        _unit(602, "UNIT_GREAT_MUSICIAN", 5, 5, moves=0, max_moves=4),
    ]
    prev = _capture(_GS(turn=9, units=units))
    cur = _capture(_GS(turn=10, units=units))
    w = _wires(sn.build_report(cur, prev, None), "GREAT_PERSON_IDLE")
    assert len(w) == 1 and w[0]["msg"].startswith("2 Great People sat idle")
    assert "Goethe #601 (4,4)" in w[0]["msg"]
    assert "still on the map has works left" in w[0]["msg"]
    assert "one work per turn" in w[0]["msg"]


def test_great_work_unit_that_moved_does_not_fire():
    prev = _capture(
        _GS(turn=9, units=[_unit(603, "UNIT_GREAT_ARTIST", 4, 4, moves=0, max_moves=4)])
    )
    cur = _capture(
        _GS(turn=10, units=[_unit(603, "UNIT_GREAT_ARTIST", 4, 5, moves=4, max_moves=4)])
    )
    assert not _wires(sn.build_report(cur, prev, None), "GREAT_PERSON_IDLE")


def test_other_great_people_keep_the_full_moves_rule_and_no_works_note():
    prev = _capture(
        _GS(
            turn=9,
            units=[
                _unit(604, "UNIT_GREAT_SCIENTIST", 4, 4, moves=0, max_moves=4),
                _unit(605, "UNIT_GREAT_ENGINEER", 5, 5, moves=4, max_moves=4),
            ],
        )
    )
    cur = _capture(
        _GS(
            turn=10,
            units=[
                _unit(604, "UNIT_GREAT_SCIENTIST", 4, 4, moves=4, max_moves=4),
                _unit(605, "UNIT_GREAT_ENGINEER", 5, 5, moves=4, max_moves=4),
            ],
        )
    )
    w = _wires(sn.build_report(cur, prev, None), "GREAT_PERSON_IDLE")
    assert len(w) == 1 and w[0]["msg"].startswith("1 Great Person sat idle")
    assert "works left" not in w[0]["msg"]
    cur = _capture(
        _GS(
            turn=10,
            units=[_unit(604, "UNIT_GREAT_SCIENTIST", 4, 4, moves=0, max_moves=4)],
        )
    )
    assert not _wires(sn.build_report(cur, prev, None), "GREAT_PERSON_IDLE")


def test_great_person_idle_needs_a_turn_gap_so_same_turn_snapshots_never_fire():
    units = [_unit(606, "UNIT_GREAT_WRITER", 4, 4, moves=0, max_moves=4)]
    same_turn = _capture(_GS(turn=10, units=units))
    cur = _capture(_GS(turn=10, units=units))
    assert not _wires(sn.build_report(cur, same_turn, None), "GREAT_PERSON_IDLE")


# --- EMPTY_POLICY_SLOT ------------------------------------------------------


def _policy(empty_slots, cost=0, slots_total=2):
    slots = [
        {"index": i, "slot_type": t, "empty": i in empty_slots}
        for i, t in enumerate(
            ["SLOT_ECONOMIC", "SLOT_MILITARY", "SLOT_WILDCARD"][:slots_total]
        )
    ]
    change = {
        "civic_done": False,
        "gov_changed": False,
        "change_made": False,
        "cost": cost,
        "slots_open": 1,
    }
    return {"slots": slots, "change": change}


def test_empty_policy_slot_says_whether_changes_are_free():
    snap = _capture(_GS())
    snap["watch"] = _watch(policy=_policy({0}, cost=0))
    w = _wires(sn.build_report(snap, None, None), "EMPTY_POLICY_SLOT")
    assert len(w) == 1
    assert w[0]["msg"] == "1 empty policy slot: Economic #0; changes are free this turn"
    snap["watch"] = _watch(policy=_policy({0, 1}, cost=12))
    w = _wires(sn.build_report(snap, None, None), "EMPTY_POLICY_SLOT")
    assert (
        w[0]["count"] == 2
        and "Military #1" in w[0]["msg"]
        and "cost gold" in w[0]["msg"]
    )


def test_empty_policy_slot_quiet_when_full_or_unread():
    snap = _capture(_GS())
    snap["watch"] = _watch(policy=_policy(set()))
    assert not _wires(sn.build_report(snap, None, None), "EMPTY_POLICY_SLOT")
    snap["watch"] = _watch(policy=None)
    assert not _wires(sn.build_report(snap, None, None), "EMPTY_POLICY_SLOT")
    snap["watch"] = _watch(policy=_policy({0}, cost=None))
    snap["watch"]["policy"]["change"] = None
    msg = _wires(sn.build_report(snap, None, None), "EMPTY_POLICY_SLOT")[0]["msg"]
    assert msg.endswith("change cost unknown")


ECON_CARD = 'GameInfo.Policies[7] = {Index = 7, PolicyType = "POLICY_CARD_E", Name = "Card E", GovernmentSlotType = "SLOT_ECONOMIC"}'
MIL_CARD = 'GameInfo.Policies[8] = {Index = 8, PolicyType = "POLICY_CARD_M", Name = "Card M", GovernmentSlotType = "SLOT_MILITARY"}'


def _fit_scan(slots: str, rows: str = "", unlocked: str = ""):
    """Run the war-watch Lua with the given policy slots and unlocked cards."""
    lines = _run_war(WAR_SCENE + f"POLICY_SLOTS = {slots}\n" + rows + unlocked)
    return sn.parse_war_watch(lines), lines


def _policy_report(watch: dict):
    snap = _capture(_GS())
    snap["watch"] = watch
    return sn.build_report(snap, None, None)


@needs_lua
def test_empty_policy_slot_quiet_before_any_card_is_unlocked():
    # The turn 1-5 state: Economic empty, nothing unlocked yet.
    parsed, _ = _fit_scan("{{0, -1}, {1, 5}}")
    assert parsed["policy"]["fill_slots"] == []
    assert not _wires(_policy_report(parsed), "EMPTY_POLICY_SLOT")


@needs_lua
def test_empty_policy_slot_fires_for_an_unlocked_card_of_its_type():
    parsed, _ = _fit_scan(
        "{{0, -1}, {1, 5}}", rows=ECON_CARD, unlocked="UNLOCKED[7] = true"
    )
    assert parsed["policy"]["fill_slots"] == [0]
    w = _wires(_policy_report(parsed), "EMPTY_POLICY_SLOT")
    assert w[0]["msg"].startswith("1 empty policy slot: Economic #0")


@needs_lua
def test_empty_policy_slot_names_only_the_slots_a_card_fits():
    # Both slots empty, only a military card unlocked: Economic stays quiet.
    parsed, _ = _fit_scan(
        "{{0, -1}, {1, -1}}", rows=MIL_CARD, unlocked="UNLOCKED[8] = true"
    )
    assert parsed["policy"]["fill_slots"] == [1]
    msg = _wires(_policy_report(parsed), "EMPTY_POLICY_SLOT")[0]["msg"]
    assert msg.startswith("1 empty policy slot: Military #1")


@needs_lua
def test_wildcard_slot_takes_any_unlocked_card():
    # Slot 0 is Economic (no fit for a military card); slot 1 is the wildcard.
    parsed, _ = _fit_scan(
        "{{0, -1}, {3, -1}}", rows=MIL_CARD, unlocked="UNLOCKED[8] = true"
    )
    assert parsed["policy"]["fill_slots"] == [1]


@needs_lua
def test_card_already_slotted_elsewhere_does_not_fill_an_empty_slot():
    # Card 7 (Economic type) sits in the Wildcard slot; Economic 0 is empty.
    parsed, _ = _fit_scan(
        "{{0, -1}, {3, 7}}", rows=ECON_CARD, unlocked="UNLOCKED[7] = true"
    )
    assert parsed["policy"]["fill_slots"] == [] and parsed["errors"] == []


@needs_lua
def test_card_the_engine_will_not_slot_does_not_fill_an_empty_slot():
    parsed, _ = _fit_scan(
        "{{0, -1}, {1, 5}}",
        rows=ECON_CARD,
        unlocked="UNLOCKED[7] = true; CAN_SLOT[7] = false",
    )
    assert parsed["policy"]["fill_slots"] == []


@needs_lua
def test_unreadable_fit_scan_keeps_the_empty_slot_warning():
    parsed, _ = _fit_scan("{{0, -1}, {1, 5}}", unlocked="GameInfo.Policies = nil")
    assert parsed["policy"]["fill_slots"] is None and "policy_fit" in parsed["errors"]
    assert _wires(_policy_report(parsed), "EMPTY_POLICY_SLOT")


# --- ERA_CHANGED and ERA_ENDING_SOON -----------------------------------------


def _era_snap(turn, era, **ov):
    snap = _capture(_GS(turn=turn, era=era))
    snap["overview"].update(ov)
    return snap


def test_era_changed_leads_and_lists_what_is_pending():
    prev = _era_snap(9, "Ancient Era")
    cur = _era_snap(10, "Classical Era", current_civic="NONE")
    cur["watch"] = _watch(
        dedication={"allowed": 1, "choices": 2},
        policy=_policy({1}, cost=0),
    )
    rep = sn.build_report(cur, prev, None)
    assert rep["tripwires"][0]["kind"] == "ERA_CHANGED"
    assert rep["tripwires"][0]["priority"] == "high"
    msg = rep["tripwires"][0]["msg"]
    assert msg.startswith("new era Classical Era (was Ancient Era): ")
    assert "dedication to choose (get_dedications, then choose_dedication)" in msg
    assert "1 empty policy slot" in msg and "no civic queued" in msg
    assert "NO_CIVIC" in [w["kind"] for w in rep["tripwires"]]
    text = sn.render(rep)
    assert text.splitlines()[1].startswith("!! ERA_CHANGED")


def test_era_changed_quiet_without_change_or_prev():
    prev = _era_snap(9, "Ancient Era")
    same = _era_snap(10, "Ancient Era")
    assert not _wires(sn.build_report(same, prev, None), "ERA_CHANGED")
    assert not _wires(
        sn.build_report(_era_snap(10, "Classical Era"), None, None), "ERA_CHANGED"
    )


def test_era_changed_nothing_pending_reads_plainly():
    prev = _era_snap(9, "Ancient Era")
    cur = _era_snap(10, "Classical Era")
    msg = _wires(sn.build_report(cur, prev, None), "ERA_CHANGED")[0]["msg"]
    assert msg.endswith(": nothing pending")


def _soon_wires(score, dark, golden, lo, hi=None, left=0):
    cur = _era_snap(10, "Classical Era")
    cur["overview"].update(
        era_score=score,
        era_dark_threshold=dark,
        era_golden_threshold=golden,
        era_turns_left=left,
        era_min_turns_left=lo,
        era_max_turns_left=hi,
    )
    return _wires(sn.build_report(cur, None, None), "ERA_ENDING_SOON")


def test_era_ending_soon_is_the_normal_band_below_golden():
    w = _soon_wires(15, 14, 28, lo=6, hi=20)
    assert len(w) == 1
    assert w[0]["msg"].startswith(
        "15 era score, 13 short of Golden Age (28), era ends in 6-20 turns."
    )
    assert "clear a barb camp" in w[0]["msg"]


def test_era_ending_soon_gating():
    assert _soon_wires(15, 14, 28, lo=11, hi=30) == []  # earliest end too far
    assert len(_soon_wires(15, 14, 28, lo=20, hi=30, left=8)) == 1  # countdown running
    assert _soon_wires(28, 14, 28, lo=3, hi=5) == []  # Golden already
    assert _soon_wires(10, 14, 28, lo=3, hi=5) == []  # Dark: ERA_DARK_RISK covers it
    assert _soon_wires(15, 14, 0, lo=3, hi=5) == []  # ruleset without era scores


def test_era_dark_risk_still_fires_below_dark_only():
    cur = _era_snap(10, "Classical Era")
    cur["overview"].update(
        era_score=10,
        era_dark_threshold=14,
        era_golden_threshold=28,
        era_min_turns_left=3,
        era_max_turns_left=5,
    )
    kinds = [w["kind"] for w in sn.build_report(cur, None, None)["tripwires"]]
    assert kinds == ["ERA_DARK_RISK"]


# --- CITY_NOT_OUR_RELIGION --------------------------------------------------


def _with_religion(snap, founded, cities):
    snap["religion"] = {
        "founded": founded,
        "cities": [{"city_id": c, "majority": m} for c, m in cities],
        "units": [],
    }
    return snap


def _two_cities(turn=10):
    return _capture(
        _GS(
            turn=turn,
            cities=[
                _city(1, "Rome", 4, 4),
                _city(2, "Ostia", 9, 9),
                _city(3, "Antium", 12, 4),
            ],
        )
    )


def test_city_not_our_religion_lists_each_city_once():
    cur = _with_religion(
        _two_cities(),
        "RELIGION_HINDUISM",
        [
            (1, "RELIGION_HINDUISM"),
            (2, "RELIGION_ISLAM"),
            (3, ""),
            (99, "RELIGION_ISLAM"),
        ],
    )
    w = _wires(sn.build_report(cur, None, None), "CITY_NOT_OUR_RELIGION")
    assert len(w) == 1 and w[0]["count"] == 2
    assert w[0]["msg"] == (
        "2 cities not on our religion HINDUISM: Ostia (ISLAM), Antium (no majority)"
    )


def test_city_not_our_religion_caps_the_list_at_eight():
    cities = [_city(i, f"C{i}", i, 0) for i in range(1, 11)]
    snap = _capture(_GS(cities=cities))
    snap = _with_religion(snap, "RELIGION_X", [(i, "RELIGION_Y") for i in range(1, 11)])
    msg = _wires(sn.build_report(snap, None, None), "CITY_NOT_OUR_RELIGION")[0]["msg"]
    assert msg.startswith("10 cities not on our religion X: C1 (Y), ")
    assert (
        msg.endswith("(+2 more)")
        and "C8 (Y)" in msg
        and "C9" not in msg.split(":")[1].split("(+")[0]
    )


def test_city_not_our_religion_skips_converted_and_no_religion():
    prev = _with_religion(
        _two_cities(9),
        "RELIGION_HINDUISM",
        [(2, "RELIGION_HINDUISM"), (3, "RELIGION_ISLAM")],
    )
    cur = _with_religion(
        _two_cities(),
        "RELIGION_HINDUISM",
        [(2, "RELIGION_ISLAM"), (3, "RELIGION_ISLAM")],
    )
    rep = sn.build_report(cur, prev, None)
    assert [w["city_id"] for w in _wires(rep, "OWN_CITY_CONVERTED")] == [2]
    msg = _wires(rep, "CITY_NOT_OUR_RELIGION")[0]["msg"]
    assert msg.startswith("1 city not on our religion HINDUISM: Antium (ISLAM)")
    no_faith = _with_religion(_two_cities(), "", [(2, "RELIGION_ISLAM")])
    assert not _wires(sn.build_report(no_faith, None, None), "CITY_NOT_OUR_RELIGION")
    assert not _wires(
        sn.build_report(_two_cities(), None, None), "CITY_NOT_OUR_RELIGION"
    )


# --- WOUNDED_EXPOSED next to a walled enemy city ----------------------------


def _wounded_snap(hp, walls_hp, threat=None):
    snap = _capture(
        _GS(units=[_unit(65536, "UNIT_WARRIOR", 5, 5, hp=hp, mhp=100, cs=20)])
    )
    snap["watch"] = _watch(
        cities=[
            {
                "player_id": 1,
                "owner": "Kongo",
                "city_id": 7,
                "name": "Tarsus",
                "x": 7,
                "y": 5,
                "walls_hp": walls_hp,
                "walls_max": 200,
                "units": [[65536, 2]],
            }
        ]
    )
    if threat is not None:
        snap["distances"] = {
            "city_threat": [],
            "unit_threat": [[65536, "63:7", threat]],
        }
        snap["threats"] = [
            {
                "key": "63:7",
                "unit_type": "UNIT_SPEARMAN",
                "owner_id": 63,
                "owner_name": "Barbarian",
                "x": 8,
                "y": 5,
                "hp": 100,
                "max_hp": 100,
                "combat_strength": 20,
                "ranged_strength": 0,
                "unit_id": 7,
            }
        ]
    return snap


def test_wounded_unit_by_walls_names_the_city():
    rep = sn.build_report(_wounded_snap(40, 150), None, None)
    w = _wires(rep, "WOUNDED_EXPOSED")
    assert len(w) == 1
    assert (
        w[0]["msg"] == "Warrior 40/100HP at (5,5), 2 from the walls of Tarsus (Kongo)"
    )
    assert w[0]["city_id"] == 7 and w[0]["distance"] == 2


def test_wounded_unit_by_walls_needs_low_hp_and_standing_walls():
    assert not _wires(
        sn.build_report(_wounded_snap(70, 150), None, None), "WOUNDED_EXPOSED"
    )
    assert not _wires(
        sn.build_report(_wounded_snap(40, 0), None, None), "WOUNDED_EXPOSED"
    )


def test_wounded_unit_by_threat_and_walls_is_one_wire():
    rep = sn.build_report(_wounded_snap(40, 150, threat=1), None, None)
    w = _wires(rep, "WOUNDED_EXPOSED")
    assert len(w) == 1 and "SPEARMAN 1 away, 2 from walls of Tarsus" in w[0]["msg"]


# --- Guru near rival religious units ----------------------------------------


def test_guru_near_rival_religious_unit_fires_once_per_guru():
    snap = _capture(_GS())
    snap["watch"] = _watch(
        guru_threats=[
            {
                "guru_id": 65537,
                "owner_id": 1,
                "owner": "Kongo",
                "unit_type": "UNIT_MISSIONARY",
                "x": 13,
                "y": 10,
                "distance": 3,
                "guru_x": 10,
                "guru_y": 10,
            },
            {
                "guru_id": 65537,
                "owner_id": 1,
                "owner": "Kongo",
                "unit_type": "UNIT_APOSTLE",
                "x": 12,
                "y": 10,
                "distance": 2,
                "guru_x": 10,
                "guru_y": 10,
            },
        ]
    )
    w = _wires(sn.build_report(snap, None, None), "RELIGIOUS_UNIT_NEAR")
    assert len(w) == 1
    assert (
        w[0]["unit_id"] == 65537
        and w[0]["distance"] == 2
        and (w[0]["x"], w[0]["y"]) == (10, 10)
    )
    assert w[0]["msg"].startswith(
        "Guru #65537 at (10,10): Kongo APOSTLE at (12,10), 2 away (+1 more)"
    )
    snap["watch"] = _watch()
    assert not _wires(sn.build_report(snap, None, None), "RELIGIOUS_UNIT_NEAR")


# --- SIEGE_RING_GAP ---------------------------------------------------------

_WALLED_TARSUS = [
    "POLSLOTS|0",
    "WCITY|1|Kongo|500|Tarsus|20|20|150|200",
    "WUNIT|500|65537|1",
    "WUNIT|500|65538|2",
    "WUNIT|500|65539|2",
    "WATCH_END|1",
]


def test_siege_ring_gap_runs_the_helper_for_three_or_more_of_ours():
    gs = _GS(
        units=[_unit(65537, "UNIT_SPEARMAN", 21, 20, cs=25)],
        writes={
            "WATCH_END": _WALLED_TARSUS,
            "GetAdjacentPlot": ["GAP|19|20", "GAP|21|21", "---END---"],
        },
    )
    snap = _capture(gs)
    assert snap["siege"] == [
        {
            "city_id": 500,
            "city": "Tarsus",
            "owner": "Kongo",
            "x": 20,
            "y": 20,
            "count": 3,
            "gaps": [[19, 20], [21, 21]],
            "under_siege": None,
        }
    ]
    assert sum("GetAdjacentPlot" in c for c in gs.conn.codes) == 1
    w = _wires(sn.build_report(snap, None, None), "SIEGE_RING_GAP")
    assert len(w) == 1 and w[0]["count"] == 1
    assert w[0]["msg"].startswith(
        "1 siege ring not holding: Tarsus (Kongo) with 3 of ours within 2, open (19,20), (21,21)"
    )


def test_siege_ring_gap_needs_three_and_reports_failures():
    gs = _GS(
        writes={
            "WATCH_END": [
                l for l in _WALLED_TARSUS if not l.startswith("WUNIT|500|65539")
            ]
        }
    )
    snap = _capture(gs)
    assert snap["siege"] == []
    assert not any("GetAdjacentPlot" in c for c in gs.conn.codes)

    gs = _GS(writes={"WATCH_END": _WALLED_TARSUS})

    async def boom(code, timeout=5.0):
        if "GetAdjacentPlot" in code:
            raise RuntimeError("ring down")
        return _WALLED_TARSUS

    gs.conn.execute_write = boom
    snap = _capture(gs)
    assert snap["siege"] == [] and "siege: ring down" in snap["errors"]
    assert not _wires(sn.build_report(snap, None, None), "SIEGE_RING_GAP")


def test_siege_ring_fully_zoned_is_quiet():
    gs = _GS(writes={"WATCH_END": _WALLED_TARSUS, "GetAdjacentPlot": ["---END---"]})
    snap = _capture(gs)
    assert snap["siege"][0]["gaps"] == [] and snap["siege"][0]["count"] == 3
    assert not _wires(sn.build_report(snap, None, None), "SIEGE_RING_GAP")


def test_parse_siege_gaps_ignores_other_lines():
    assert helpers.parse_siege_gaps(["GAP|1|2", "junk", "GAP|x|y", "---END---"]) == [
        (1, 2)
    ]


def _siege_report(ring_lines):
    snap = _capture(
        _GS(writes={"WATCH_END": _WALLED_TARSUS, "GetAdjacentPlot": ring_lines})
    )
    return snap, sn.build_report(snap, None, None)


def test_siege_ring_engine_under_siege_suppresses_the_wire():
    snap, rep = _siege_report(["GAP|19|20", "SIEGE|1", "---END---"])
    assert snap["siege"][0]["under_siege"] is True and snap["siege"][0]["gaps"] == [
        [19, 20]
    ]
    assert not _wires(rep, "SIEGE_RING_GAP")


def test_siege_ring_engine_not_besieged_with_gaps_wires_as_before():
    snap, rep = _siege_report(["GAP|19|20", "SIEGE|0", "---END---"])
    assert snap["siege"][0]["under_siege"] is False
    w = _wires(rep, "SIEGE_RING_GAP")
    assert len(w) == 1
    assert w[0]["msg"].startswith(
        "1 siege ring not holding: Tarsus (Kongo) with 3 of ours within 2, open (19,20)"
    )
    assert "unreadable" not in w[0]["msg"]


def test_siege_ring_engine_not_besieged_without_gaps_still_wires():
    snap, rep = _siege_report(["SIEGE|0", "---END---"])
    assert snap["siege"][0]["gaps"] == [] and snap["siege"][0]["under_siege"] is False
    w = _wires(rep, "SIEGE_RING_GAP")
    assert len(w) == 1
    assert (
        "no open tile found, yet the engine says not besieged (check river edges and naval-only cover)"
        in w[0]["msg"]
    )


def test_siege_ring_unreadable_engine_keeps_the_old_rule_and_says_so():
    snap, rep = _siege_report(["GAP|19|20", "SIEGE|?", "---END---"])
    assert snap["siege"][0]["under_siege"] is None
    w = _wires(rep, "SIEGE_RING_GAP")
    assert len(w) == 1 and "(engine siege state unreadable)" in w[0]["msg"]

    snap, rep = _siege_report(["SIEGE|?", "---END---"])
    assert snap["siege"][0]["gaps"] == []
    assert not _wires(rep, "SIEGE_RING_GAP")


# --- capture reads the watch scan -------------------------------------------


def test_capture_reads_the_watch_and_records_failed_sections():
    gs = _GS(writes={"WATCH_END": ["POLSLOTS|1", "WERR|dedication", "WATCH_END|1"]})
    snap = _capture(gs)
    assert snap["watch"]["dedication"] is None
    assert snap["watch"]["policy"]["slots"] == []
    assert "watch: dedication section failed" in snap["errors"]
    json.dumps(snap)


def test_capture_watch_scan_that_did_not_finish_is_an_error():
    snap = _capture(
        _GS(writes={"WATCH_END": ["POLSLOTS|1", "SLOT|0|SLOT_ECONOMIC|NONE|Empty||"]})
    )
    assert snap["watch"] is None and "watch: scan did not finish" in snap["errors"]


# --- the Lua, run against a stub engine -------------------------------------

WAR_PRELUDE = (
    CAPTURE_PRINT
    + """
Game = {GetLocalPlayer = function() return 0 end, GetEras = function() return ERAS end}
ERAS = {
    GetPlayerNumAllowedCommemorations = function() return 1 end,
    GetPlayerCommemorateChoices = function() return {3, 4} end,
}
POLICY_SLOTS = {{0, -1}, {1, 5}}
POLICY_COST = 0
UNLOCKED = {}
CAN_SLOT = {}
Locale = {Lookup = function(s) return s end}
PlayerConfigurations = {
    [0] = {GetCivilizationShortDescription = function() return "Rome|x" end},
    [1] = {GetCivilizationShortDescription = function() return "Kongo" end},
}
GameInfo = {
    Policies = setmetatable({[5] = {PolicyType = "POLICY_AGOGE", Name = "Agoge"}}, {__call = function(rows)
        local list = {}
        for _, row in pairs(rows) do list[#list + 1] = row end
        local i = 0
        return function() i = i + 1 return list[i] end
    end}),
    Units = {
        [1] = {UnitType = "UNIT_GURU", Combat = 0, RangedCombat = 0},
        [2] = {UnitType = "UNIT_SPEARMAN", Combat = 25, RangedCombat = 0},
        [3] = {UnitType = "UNIT_APOSTLE", Combat = 0, RangedCombat = 0},
        [4] = {UnitType = "UNIT_GREAT_WRITER", Combat = 0, RangedCombat = 0},
    },
    Districts = {[0] = {DistrictType = "DISTRICT_CITY_CENTER"}},
}
DefenseTypes = {DISTRICT_GARRISON = 0, DISTRICT_OUTER = 1}
PlayersVisibility = {[0] = {IsVisible = function() return true end}}
Map = {GetPlotDistance = function(ax, ay, bx, by)
    return math.max(math.abs(ax - bx), math.abs(ay - by))
end}
local function listOf(t) return {Members = function() return ipairs(t) end} end
local function culture()
    return {
        GetNumPolicySlots = function() return #POLICY_SLOTS end,
        GetSlotType = function(_, s) return POLICY_SLOTS[s + 1][1] end,
        GetSlotPolicy = function(_, s) return POLICY_SLOTS[s + 1][2] end,
        CivicCompletedThisTurn = function() return false end,
        GovernmentChangeMade = function() return false end,
        PolicyChangeMade = function() return false end,
        GetCostToUnlockPolicies = function() return POLICY_COST end,
        GetNumPolicySlotsOpen = function() return 0 end,
        IsPolicyUnlocked = function(_, idx) return UNLOCKED[idx] == true end,
        CanSlotPolicy = function(_, idx) return CAN_SLOT[idx] ~= false end,
    }
end
local function unit(id, t, x, y, rel)
    return {
        GetID = function() return id end,
        GetX = function() return x end,
        GetY = function() return y end,
        GetType = function() return t end,
        GetReligionType = function() return rel or -1 end,
    }
end
local function city(id, name, x, y, wallMax, wallDmg)
    return {
        GetID = function() return id end,
        GetName = function() return name end,
        GetX = function() return x end,
        GetY = function() return y end,
        GetDistricts = function()
            return listOf({{
                GetType = function() return 0 end,
                GetMaxDamage = function() return wallMax end,
                GetDamage = function() return wallDmg end,
            }})
        end,
    }
end
AT_WAR = {}
UNITS = {}
CITIES = {}
local dip = {IsAtWarWith = function(_, pid) return AT_WAR[pid] == true end}
Players = {}
for pid = 0, 62 do
    Players[pid] = {
        IsAlive = function() return true end,
        GetUnits = function() return listOf(UNITS[pid] or {}) end,
        GetCities = function() return listOf(CITIES[pid] or {}) end,
    }
end
Players[0].GetCulture = function() return culture() end
Players[0].GetDiplomacy = function() return dip end
"""
)

# Our Guru (65539) at (10,11), a spearman in Tarsus's reach (65537), a far spearman (65538).
# Kongo (1) at war: a city at (20,20) with 150/200 walls, an apostle at (12,10).
WAR_SCENE = """
AT_WAR[1] = true
UNITS[0] = {unit(65536, 4, 10, 10), unit(65537, 2, 21, 20), unit(65538, 2, 30, 30), unit(65539, 1, 10, 11, 1)}
CITIES[1] = {city(500, "Tarsus", 20, 20, 200, 50)}
UNITS[1] = {unit(70001, 3, 12, 10, 2)}
"""


def _run_war(extra: str) -> list[str]:
    return run_generated(WAR_PRELUDE + extra, sn.build_war_watch_query())


@needs_lua
def test_war_watch_lua_reads_policy_dedication_cities_units_and_guru():
    lines = _run_war(WAR_SCENE)
    assert "WCITY|1|Kongo|500|Tarsus|20|20|150|200" in lines
    assert "WUNIT|500|65537|1|1" in lines and "WUNIT|500|65538|2|1" not in lines
    assert "GFOE|65539|1|Kongo|UNIT_APOSTLE|12|10|2|10|11" in lines
    assert "POLSLOTS|2" in lines and "DED|1|2" in lines
    parsed = sn.parse_war_watch(lines)
    assert parsed["errors"] == []
    assert parsed["dedication"] == {"allowed": 1, "choices": 2}
    assert [s["empty"] for s in parsed["policy"]["slots"]] == [True, False]
    assert parsed["policy"]["slots"][0]["slot_type"] == "SLOT_ECONOMIC"
    assert parsed["policy"]["change"]["cost"] == 0
    assert parsed["cities"] == [
        {
            "player_id": 1,
            "owner": "Kongo",
            "city_id": 500,
            "name": "Tarsus",
            "x": 20,
            "y": 20,
            "walls_hp": 150,
            "walls_max": 200,
            "units": [[65537, 1]],
        }
    ]
    assert parsed["guru_threats"] == [
        {
            "guru_id": 65539,
            "owner_id": 1,
            "owner": "Kongo",
            "unit_type": "UNIT_APOSTLE",
            "x": 12,
            "y": 10,
            "distance": 2,
            "guru_x": 10,
            "guru_y": 11,
        }
    ]


@needs_lua
def test_war_watch_lua_ignores_players_not_at_war():
    lines = _run_war(WAR_SCENE.replace("AT_WAR[1] = true", "AT_WAR[1] = false"))
    # Walled-city reads need war; theological threats to a Guru don't.
    assert not any(line.startswith("WCITY|") for line in lines)
    parsed = sn.parse_war_watch(lines)
    assert parsed["cities"] == [] and len(parsed["guru_threats"]) == 1


@needs_lua
def test_war_watch_lua_failed_section_does_not_stop_the_rest():
    lines = _run_war(WAR_SCENE + 'Game.GetEras = function() error("no eras") end\n')
    assert "WERR|dedication" in lines and lines[-2] == "WATCH_END|1"
    parsed = sn.parse_war_watch(lines)
    assert parsed["dedication"] is None and parsed["errors"] == ["dedication"]
    assert parsed["cities"] and parsed["guru_threats"]


@needs_lua
def test_war_watch_lua_no_guru_means_no_rival_scan():
    lines = _run_war(
        WAR_SCENE.replace("unit(65539, 1, 10, 11, 1)", "unit(65539, 2, 10, 11, 1)")
    )
    assert not any(line.startswith("GFOE|") for line in lines)
    assert sn.parse_war_watch(lines)["guru_threats"] == []


def test_parse_war_watch_none_without_end_marker():
    assert sn.parse_war_watch(["POLSLOTS|2", "WCITY|1|Kongo|5|T|1|1|0|0"]) is None


@needs_lua
def test_guru_watch_needs_no_war_but_a_different_religion():
    peace = WAR_SCENE.replace("AT_WAR[1] = true", "AT_WAR[1] = false")
    lines = _run_war(peace)
    assert "GFOE|65539|1|Kongo|UNIT_APOSTLE|12|10|2|10|11" in lines
    same = WAR_SCENE.replace("unit(70001, 3, 12, 10, 2)", "unit(70001, 3, 12, 10, 1)")
    lines = _run_war(same)
    assert not any(line.startswith("GFOE|") for line in lines)


def test_parse_war_watch_keys_cities_by_owner_and_city_id():
    lines = [
        "WCITY|1|Kongo|500|Tarsus|20|20|150|200",
        "WCITY|2|Gaul|500|Lutetia|40|40|100|200",
        "WUNIT|500|65537|1|1",
        "WUNIT|500|65538|2|2",
        "WATCH_END|1",
    ]
    cities = {c["name"]: c for c in sn.parse_war_watch(lines)["cities"]}
    assert set(cities) == {"Tarsus", "Lutetia"}
    assert cities["Tarsus"]["units"] == [[65537, 1]]
    assert cities["Lutetia"]["units"] == [[65538, 2]]


# --- GOVERNOR_POINT_IDLE ----------------------------------------------------


def _gov_points_scene(total="3", spent="2"):
    """Stub GetGovernors with the given point totals (Lua expressions)."""
    return (
        "GameInfo.Governors = {}\n"
        "Players[0].GetGovernors = function() return {\n"
        f"    GetGovernorPoints = function() return {total} end,\n"
        f"    GetGovernorPointsSpent = function() return {spent} end,\n"
        "} end\n"
    )


def test_governor_point_idle_fires_with_an_unspent_point():
    w = _wires(_policy_report(_watch(governor_points=1)), "GOVERNOR_POINT_IDLE")
    assert len(w) == 1 and w[0]["count"] == 1
    assert (
        w[0]["msg"] == "1 unspent governor point: appoint_governor or promote_governor"
    )
    w = _wires(_policy_report(_watch(governor_points=2)), "GOVERNOR_POINT_IDLE")
    assert w[0]["msg"].startswith("2 unspent governor points: ")


def test_governor_point_idle_quiet_with_none_spare_or_unread():
    assert not _wires(_policy_report(_watch(governor_points=0)), "GOVERNOR_POINT_IDLE")
    assert not _wires(
        _policy_report(_watch(governor_points=None)), "GOVERNOR_POINT_IDLE"
    )
    assert not _wires(_policy_report(_watch()), "GOVERNOR_POINT_IDLE")


def test_parse_war_watch_reads_governor_points():
    assert sn.parse_war_watch(["GOVPTS|2", "WATCH_END|1"])["governor_points"] == 2
    assert sn.parse_war_watch(["WATCH_END|1"])["governor_points"] is None


def test_capture_governor_points_and_a_failed_read():
    snap = _capture(_GS(writes={"WATCH_END": ["GOVPTS|1", "WATCH_END|1"]}))
    assert snap["watch"]["governor_points"] == 1
    assert _wires(sn.build_report(snap, None, None), "GOVERNOR_POINT_IDLE")
    snap = _capture(_GS(writes={"WATCH_END": ["WERR|governor", "WATCH_END|1"]}))
    assert snap["watch"]["governor_points"] is None
    assert "watch: governor section failed" in snap["errors"]
    assert not _wires(sn.build_report(snap, None, None), "GOVERNOR_POINT_IDLE")


@needs_lua
def test_governor_points_lua_fires_with_one_unspent():
    lines = _run_war(WAR_SCENE + _gov_points_scene(total="3", spent="2"))
    assert "GOVPTS|1" in lines
    parsed = sn.parse_war_watch(lines)
    assert parsed["governor_points"] == 1 and parsed["errors"] == []
    assert _wires(_policy_report(parsed), "GOVERNOR_POINT_IDLE")


@needs_lua
def test_governor_points_lua_quiet_with_none_spare():
    lines = _run_war(WAR_SCENE + _gov_points_scene(total="2", spent="2"))
    assert "GOVPTS|0" in lines
    assert not _wires(_policy_report(sn.parse_war_watch(lines)), "GOVERNOR_POINT_IDLE")


@needs_lua
def test_governor_points_lua_unreadable_does_not_fire_or_stop_the_scan():
    raising = (
        WAR_SCENE
        + _gov_points_scene()
        + 'Players[0].GetGovernors = function() error("no governors") end\n'
    )
    nil_points = WAR_SCENE + _gov_points_scene(total="nil", spent="0")
    for scene in (raising, nil_points):
        lines = _run_war(scene)
        assert "WERR|governor" in lines and lines[-2] == "WATCH_END|1"
        parsed = sn.parse_war_watch(lines)
        assert parsed["governor_points"] is None and parsed["errors"] == ["governor"]
        assert parsed["cities"] and parsed["guru_threats"]
        assert not _wires(_policy_report(parsed), "GOVERNOR_POINT_IDLE")


@needs_lua
def test_governor_points_lua_quiet_on_a_ruleset_without_governors():
    # The prelude's GameInfo has no Governors table, so the read is skipped, not failed.
    lines = _run_war(WAR_SCENE)
    assert not any(line.startswith(("GOVPTS|", "WERR|governor")) for line in lines)
    parsed = sn.parse_war_watch(lines)
    assert parsed["governor_points"] is None and parsed["errors"] == []
