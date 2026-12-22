"""Hostile units out of sight keep their hot zone for a few turns; naval zones are one tile wider."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from civ_mcp.lua import models as lq
from civ_mcp.scripting import orders
from civ_mcp.scripting import snapshot as sn
from civ_mcp.scripting.daemon import ConnState
from test_scripting_fakes import make_dispatcher, req
from test_scripting_orders import FakeCiv, _b, _plan, _t
from test_scripting_snapshot import FakeGS, _city, _civ, _snap, _threat, _unit, _writes


def _ship(uid: int, x: int, y: int, owner: int = 63) -> lq.ThreatInfo:
    return lq.ThreatInfo(
        unit_type="UNIT_CARAVEL",
        x=x,
        y=y,
        hp=100,
        max_hp=100,
        combat_strength=0,
        ranged_strength=0,
        distance=3,
        owner_id=owner,
        owner_name="Barbarian",
        unit_id=uid,
    )


def _zones(cur: dict, mem: dict) -> list[dict]:
    return sn.build_report(cur, None, None, hostile_memory=mem)["hot_zones"]


def test_fogged_barbarian_keeps_its_zone_for_three_turns() -> None:
    mem = sn.update_hostile_memory(None, _snap(turn=100, threats=[_threat(7, 8, 8)]))
    assert mem["63:7"]["turn"] == 100
    for turn in (101, 102, 103):
        cur = _snap(turn=turn)
        mem = sn.update_hostile_memory(mem, cur)
        assert {
            "x": 8,
            "y": 8,
            "r": 2,
            "why": "Barbarian UNIT_SPEARMAN last seen T100",
        } in _zones(cur, mem)
    cur = _snap(turn=104)
    mem = sn.update_hostile_memory(mem, cur)
    assert mem == {}
    assert not any((z["x"], z["y"]) == (8, 8) for z in _zones(cur, mem))


def test_visible_hostile_moves_and_is_zoned_once_at_its_new_tile() -> None:
    mem = sn.update_hostile_memory(None, _snap(turn=100, threats=[_threat(7, 8, 8)]))
    cur = _snap(turn=101, threats=[_threat(7, 9, 9)])
    mem = sn.update_hostile_memory(mem, cur)
    assert (mem["63:7"]["x"], mem["63:7"]["y"], mem["63:7"]["turn"]) == (9, 9, 101)
    centres = [(z["x"], z["y"]) for z in _zones(cur, mem)]
    assert centres.count((9, 9)) == 1 and (8, 8) not in centres


def test_peaceful_civ_unit_is_never_remembered() -> None:
    cur = _snap(
        turn=100,
        threats=[_threat(9, 3, 3, owner=1, name="Civ1")],
        civs=[_civ(1, war=False)],
    )
    assert sn.update_hostile_memory(None, cur) == {}


def test_civ_at_peace_again_drops_its_zone() -> None:
    mem = sn.update_hostile_memory(
        None,
        _snap(
            turn=100,
            threats=[_threat(9, 3, 3, owner=1, name="Civ1")],
            civs=[_civ(1, war=True)],
        ),
    )
    cur = _snap(turn=101, civs=[_civ(1, war=False)])
    assert not any(
        (z["x"], z["y"]) == (3, 3)
        for z in _zones(cur, sn.update_hostile_memory(mem, cur))
    )


def test_naval_zone_is_one_tile_wider_visible_and_remembered() -> None:
    cur = _snap(turn=100, threats=[_ship(7, 8, 8)])
    cur["naval_types"] = ["UNIT_CARAVEL"]
    mem = sn.update_hostile_memory(None, cur)
    (zone,) = _zones(cur, mem)
    assert zone["r"] == 3
    fogged = _snap(turn=101)
    fogged["naval_types"] = ["UNIT_CARAVEL"]
    (zone,) = _zones(fogged, sn.update_hostile_memory(mem, fogged))
    assert zone["r"] == 3 and zone["why"] == "Barbarian UNIT_CARAVEL last seen T100"


def test_land_zone_keeps_the_threat_radius() -> None:
    cur = _snap(turn=100, threats=[_threat(7, 8, 8)])
    cur["naval_types"] = ["UNIT_CARAVEL"]
    (zone,) = _zones(cur, sn.update_hostile_memory(None, cur))
    assert zone["r"] == 2


def test_memory_dated_after_this_turn_is_dropped() -> None:
    mem = {
        "63:7": {
            "x": 8,
            "y": 8,
            "turn": 105,
            "owner_id": 63,
            "owner_name": "Barbarian",
            "unit_type": "UNIT_SPEARMAN",
            "is_city_state": False,
        }
    }
    assert sn.update_hostile_memory(mem, _snap(turn=101)) == {}


def test_store_round_trips_hostile_memory(tmp_path) -> None:
    store = sn.SnapshotStore(tmp_path)
    assert store.load_hostile_memory("rome_-5") == {}
    mem = sn.update_hostile_memory(None, _snap(turn=100, threats=[_threat(7, 8, 8)]))
    store.save_hostile_memory("rome_-5", mem)
    assert store.load_hostile_memory("rome_-5") == mem
    (tmp_path / "hostile_memory_rome_-5.json").write_text("not json", encoding="utf-8")
    assert store.load_hostile_memory("rome_-5") == {}


def test_parse_naval_types_and_capture_reports_them() -> None:
    from civ_mcp.lua import units as lq_units

    assert lq_units.parse_naval_types(
        [
            "UCLASS|UNIT_CARAVEL|DOMAIN_SEA",
            "UCLASS|UNIT_WARRIOR|PROMOTION_CLASS_MELEE",
            "junk",
        ]
    ) == ["UNIT_CARAVEL"]
    assert "DOMAIN_SEA" in lq_units.build_unit_class_query()
    gs = FakeGS([_unit(65536, 5, 5)], [_city(1, "Rome", 4, 4)], [], [], [])
    _writes(
        gs,
        UCLASS=[
            "UCLASS|UNIT_CARAVEL|DOMAIN_SEA",
            "UCLASS|UNIT_HORSEMAN|PROMOTION_CLASS_LIGHT_CAVALRY",
        ],
    )
    snap = asyncio.run(sn.capture(gs))
    assert snap["naval_types"] == ["UNIT_CARAVEL"]
    assert snap["unit_classes"]["cavalry"] == ["UNIT_HORSEMAN"]


def test_builder_task_inside_a_fogged_zone_is_skipped(tmp_path) -> None:
    mem = sn.update_hostile_memory(None, _snap(turn=100, threats=[_threat(7, 8, 8)]))
    rep = sn.build_report(_snap(turn=101), None, None, hostile_memory=mem)
    civ = FakeCiv(tasks=[_t(9, 9, pri="normal")], builders=[_b(12, 0, 0)])
    lines = orders.apply_standing_orders(civ, _plan(tmp_path), report=rep)
    assert any("SKIP builder task" in ln and "hot zone" in ln for ln in lines)
    assert not [c for c in civ.calls if c[0] == "unit_action"]


def test_snapshot_op_keeps_the_barbarian_zone_after_it_leaves_sight(tmp_path) -> None:
    store = sn.SnapshotStore(tmp_path / "snaps")
    first = _snap(turn=100, threats=[_threat(7, 8, 8)])
    second = _snap(turn=101)
    state = {"cur": first}

    async def capture(gs):
        return state["cur"]

    mod = SimpleNamespace(
        capture=capture,
        build_report=sn.build_report,
        reported_after=sn.reported_after,
        render=sn.render,
        update_hostile_memory=sn.update_hostile_memory,
    )
    disp, _ = make_dispatcher(tmp_path, store=store, snapshot_module=mod)

    def snapshot_zones() -> list[tuple[int, int]]:
        r = asyncio.run(disp.handle(req("snapshot"), ConnState()))
        return [(z["x"], z["y"]) for z in r["result"]["report"]["hot_zones"]]

    assert (8, 8) in snapshot_zones()
    state["cur"] = second
    assert (8, 8) in snapshot_zones()
    assert "63:7" in store.load_hostile_memory("rome_42")


def test_end_turn_hook_remembers_hostiles_from_the_pre_turn_capture(tmp_path) -> None:
    store = sn.SnapshotStore(tmp_path / "snaps")
    cur = _snap(turn=100, threats=[_threat(7, 8, 8)])
    mod = SimpleNamespace(
        capture=lambda gs: _async(cur),
        keep_nuke_baseline=sn.keep_nuke_baseline,
        update_hostile_memory=sn.update_hostile_memory,
    )
    disp, _ = make_dispatcher(tmp_path, store=store, snapshot_module=mod)
    refl = dict(tactical="t", strategic="s", tooling="x", planning="p", hypothesis="h")
    assert asyncio.run(disp._before_end_turn(refl)) == ("rome_42", 100)
    assert store.load_hostile_memory("rome_42")["63:7"]["turn"] == 100


async def _async(value):
    return value
