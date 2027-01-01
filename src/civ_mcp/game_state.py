"""High-level game state API with server-side narration.

Wraps GameConnection + lua into typed async methods that return
both structured data and human-readable narrated text. Has ZERO MCP
dependency — enabling multi-agent architectures where specialist servers
import the same GameState class but expose different tool subsets.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from dataclasses import dataclass

from typing import TYPE_CHECKING

from civ_mcp import lua as lq
from civ_mcp import spy_escape
from civ_mcp.lua import spy_sources
from civ_mcp.lua.cities import build_floodplain_guard, parse_floodplain_guard
from civ_mcp.lua.diplomacy import (
    DIPLO_ACTION_ALIASES,
    DIPLO_ACTIONS,
    VERIFIED_DIPLO_ACTIONS,
    build_defensive_pacts_query,
    build_diplo_state_read,
    diplo_action_verdict,
    parse_defensive_pacts,
    parse_diplo_state,
)
from civ_mcp.city_ref import as_city_id, resolve_city_in, resolve_city_ref
from civ_mcp.connection import GameConnection
from civ_mcp.diplo_log import (
    DiplomacyLogWatch,
    PendingStatement,
    describe_pending,
    latest_unanswered_opener,
)
from civ_mcp.run_id import safe_filename_part
from civ_mcp.unit_fate import (
    hostile_near,
    merged_survivor,
    reused_by,
    unexplained_losses,
    used_last_charge,
)
from civ_mcp.nukes import valid as nuke_watch_valid
from civ_mcp.narrate import (
    narrate_city_combat_estimate,
    narrate_combat_estimate,
    narrate_move_discoveries,
    narrate_settle_candidates,
    narrate_test_trade,
)

if TYPE_CHECKING:
    from civ_mcp.lua.great_people import OwnedGreatPerson
    from civ_mcp.spatial import SpatialTracker

log = logging.getLogger(__name__)

# Luxury builder tasks go first when this many cities are below amenity need
AMENITY_FIRST_CITIES = 2


@dataclass(frozen=True)
class QueueRisk:
    """An AI session queued toward us; ``blocking`` means refuse to end the turn."""

    text: str
    blocking: bool
    stuck_reply: bool = False  # an AI statement was queued and never processed


class GameState:
    """High-level async API for Civ 6 game state + actions."""

    def __init__(self, connection: GameConnection):
        self.conn = connection
        self.spatial: SpatialTracker | None = None
        self._last_snapshot: lq.TurnSnapshot | None = None
        # Cities whose production we set since the last end_turn diff
        self._production_touched: set[int] = set()
        self._nuke_baseline: dict | None = None  # last valid fallout scan
        self._game_identity: tuple[str, int] | None = None  # (civ_type, seed)
        self._diary_written_turn: int | None = (
            None  # guard against double-write per turn
        )
        self._end_turn_blocked: bool = False  # last end_turn hit a blocker (diplo/WC)
        self._known_unit_ids: set[int] | None = (
            None  # our unit ids before the last ACTION_ENDTURN
        )
        self._pending_unit_ids: set[int] | None = (
            None  # same, staged for an in-flight ACTION_ENDTURN
        )
        self._pending_end_turn: bool = False  # ACTION_ENDTURN already in flight
        # The connection dropped before the game answered that request
        self._end_turn_unconfirmed: bool = False
        # A special session vote resumed the congress, finishing the paused end_turn
        self._special_resumed: bool = False
        self._snapshot_turn_start: dict | None = (
            None  # daemon snapshot's builder baseline
        )
        self._war_cleanup_task: asyncio.Task | None = None
        self._war_cleanup_player: int | None = None
        self._pending_end_turn_from: int | None = (
            None  # turn number when ACTION_ENDTURN was sent
        )
        self._high_water_turn: int = 0  # highest turn seen (for regression detection)
        self._local_player_id: int = 0  # human player (always 0 in single-player)
        self._hang_retry_active: bool = False  # guard against recursive hang recovery
        # spy unit_index -> (name, composite spy id) from the last get_spies calls
        self._spy_seen: dict[int, tuple[str, int]] = {}
        self._last_game_over: lq.GameOverStatus | None = (
            None  # captured by execute_end_turn for server.py
        )
        # (ts, turn, save_name) for each successful save load — used to detect
        # save scumming in _check_save_scumming(). Bounded to last 50 entries.
        self._save_load_history: list[tuple[float, int, str]] = []
        self._run_aborted: bool = False  # set when save scumming threshold is exceeded
        # Per-turn advisor call budget — prevents compulsive advisor loops
        # (e.g. Gemini Pro's 1,567 get_wonder_advisor calls in a single turn).
        # Reset in execute_end_turn on successful turn advance.
        self._advisor_calls_this_turn: int = 0
        # One-shot warning from the most recent advisor call, consumed and
        # cleared by the server wrapper.
        self._advisor_budget_warning: str | None = None
        # Queued-AI-session evidence is only read from what the game logs after this.
        # Not marked here on purpose: a fresh process has never armed the watch,
        # so a stuck reply from before an MCP restart is still seen (see
        # ``_stuck_statements``). Trade calls and loads mark it.
        self._diplo_log = DiplomacyLogWatch()
        self._diplo_gen: str | None = None
        # AI statements to us counted by the recorder, as last handled by end_turn
        self._diplo_counter_seen: int | None = None

    async def get_game_identity(self) -> tuple[str, int]:
        """Return (civ_type_lower, random_seed) for the current game.

        Always queries the game so we detect new-game loads.  When the
        identity changes, all per-game cached state is reset.
        """
        code = (
            "local me = Game.GetLocalPlayer() "
            "local cfg = PlayerConfigurations[me] "
            'print("GAMESEED|" .. cfg:GetCivilizationTypeName() '
            '.. "|" .. tostring(GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED"))) '
            'print("---END---")'
        )
        lines = await self.conn.execute_write(code)
        for line in lines:
            if line.startswith("GAMESEED|"):
                parts = line.split("|")
                # civ ends up in diary/log file names — keep it a plain name
                civ = safe_filename_part(parts[1].replace("CIVILIZATION_", "").lower())
                seed = int(parts[2])
                new_id = (civ, seed)
                if self._game_identity is not None and new_id != self._game_identity:
                    log.info("Game changed: %s → %s", self._game_identity, new_id)
                    self._last_snapshot = None
                    self._nuke_baseline = None
                    self._diary_written_turn = None
                    self._last_game_over = None
                    self._save_load_history = []
                    self._run_aborted = False
                    self._advisor_calls_this_turn = 0
                    self._advisor_budget_warning = None
                self._game_identity = new_id
                return self._game_identity
        return ("unknown", 0)

    # ------------------------------------------------------------------
    # Query methods
    # ------------------------------------------------------------------

    async def get_game_overview(self) -> lq.GameOverview:
        # InGame context needed for GetFavor() (nil in GameCore)
        lines = await self.conn.execute_write(lq.build_overview_query())
        ov = lq.parse_overview_response(lines)
        # Bootstrap: capture baseline snapshot for first end_turn diff
        if self._last_snapshot is None:
            try:
                self._last_snapshot = await self._take_snapshot(ov)
            except Exception:
                log.debug("Failed to bootstrap snapshot", exc_info=True)
        return ov

    async def get_diary_snapshot(self) -> lq.DiarySnapshot:
        """Full per-turn snapshot for diary JSONL. InGame context."""
        lines = await self.conn.execute_write(lq.build_diary_full_query())
        return lq.parse_diary_full_response(lines)

    async def get_rival_snapshot(self) -> list[lq.RivalSnapshot]:
        """Lightweight per-rival stats for diary entries."""
        lines = await self.conn.execute_write(lq.build_rival_snapshot_query())
        return lq.parse_rival_snapshot_response(lines)

    async def check_game_over(self) -> lq.GameOverStatus | None:
        """Check if the game has ended (victory/defeat screen showing).

        Tries InGame context first (full detection with UI checks).
        Falls back to GameCore context (read-only, survives defeat screen)
        when InGame fails — this catches victories that freeze the InGame UI.
        """
        try:
            lines = await self.conn.execute_write(lq.build_gameover_check())
            return lq.parse_gameover_response(lines)
        except Exception:
            log.debug("Game-over check failed in InGame, trying GameCore")
        # Fallback: GameCore-only check (survives defeat screen)
        try:
            lines = await self.conn.execute_read(lq.build_gameover_check_gamecore())
            return lq.parse_gameover_response(lines)
        except Exception:
            log.debug("Game-over check failed in GameCore too", exc_info=True)
            return None

    async def get_units(self) -> list[lq.UnitInfo]:
        lines = await self.conn.execute_write(lq.build_units_query())
        return lq.parse_units_response(lines)

    async def get_builder_tasks(
        self,
    ) -> tuple[list[lq.BuilderTask], list[lq.BuilderInfo]]:
        lines = await self.conn.execute_write(lq.build_builder_tasks_query())
        tasks, builders = lq.parse_builder_tasks(lines)
        tasks = await self._apply_placement(
            tasks, lq.parse_resource_alternatives(lines)
        )
        if any(t.resource_class == "luxury" for t in tasks):
            try:
                status = lq.parse_city_status(
                    await self.conn.execute_write(lq.build_city_status_query())
                )
            except Exception:
                log.debug("City status query failed for builder tasks", exc_info=True)
                status = {}
            short = sum(1 for s in status.values() if lq.amenity_shortfall(s) > 0)
            if short >= AMENITY_FIRST_CITIES:
                for t in tasks:
                    if (
                        t.resource_class == "luxury"
                        and t.priority not in lq.UNWORKABLE_PRIORITIES
                    ):
                        t.priority = "amenity"
        return tasks, builders

    async def _apply_placement(
        self, tasks: list[lq.BuilderTask], alts: dict[str, list[str]]
    ) -> list[lq.BuilderTask]:
        """Drop or swap improvement tasks the game refuses (one GameCore call).

        Candidates per task: its improvement, then the tech-ready alternatives for
        its resource. A verdict of ? (or no verdict) keeps the task unchanged. Tasks
        that replace an improvement are never checked: the game refuses any new
        improvement on an improved tile, so they are always kept.
        """
        cands: list[tuple[int, int, list[str]]] = []
        for t in tasks:
            if (
                t.priority in lq.UNWORKABLE_PRIORITIES
                or t.replaces
                or not t.improvement.startswith("IMPROVEMENT_")
            ):
                continue
            extra = [a for a in alts.get(t.resource, []) if a != t.improvement]
            cands.append((t.x, t.y, [t.improvement, *extra]))
        if not cands:
            return tasks
        try:
            verdicts = lq.parse_placement_check(
                await self.conn.execute_read(lq.build_placement_check_query(cands))
            )
        except Exception:
            log.warning(
                "Placement check failed; builder tasks unfiltered", exc_info=True
            )
            return tasks
        kept: list[lq.BuilderTask] = []
        for t in tasks:
            if t.replaces:
                kept.append(t)
                continue
            verdict = verdicts.get((t.x, t.y), "?")
            if verdict == "NONE":
                continue
            if verdict not in ("?", t.improvement):
                t.improvement = verdict
            kept.append(t)
        return kept

    async def get_spies(self) -> list[lq.SpyInfo]:
        return (await self.get_spies_with_capacity())[0]

    async def get_spies_with_capacity(
        self,
    ) -> tuple[list[lq.SpyInfo], tuple[int, int] | None]:
        """Spies plus (spy count, capacity); capacity is None if unreadable."""
        lines = await self.conn.execute_write(lq.build_get_spies_query())
        spies = lq.parse_spies_response(lines)
        for s in spies:
            self._spy_seen[s.unit_index] = (s.name, s.unit_id)
        return spies, lq.parse_spy_capacity(lines)

    async def spy_travel(self, unit_index: int, target_x: int, target_y: int) -> str:
        lua = lq.build_spy_travel(unit_index, target_x, target_y)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)
        if result.startswith("Error: UNIT_NOT_FOUND"):
            return await self._stale_spy_error(unit_index)
        if result.startswith("SPY_TRAVEL|"):
            result += (
                ". The spy's id can change when it arrives, so re-read get_spies"
                " before the next spy_action."
            )
        return result

    async def spy_mission(
        self,
        unit_index: int,
        mission_type: str,
        target_x: int,
        target_y: int,
        confirm: bool = False,
    ) -> str:
        note = ""
        if mission_type.upper() not in spy_sources.NO_SOURCES_NEEDED:
            sources = spy_sources.parse_city_sources(
                await self.conn.execute_write(
                    spy_sources.build_city_sources_query(target_x, target_y)
                )
            )
            if sources.status == "OK" and sources.turns <= 0:
                return (
                    f"Error: NO_SOURCES|No Gain Sources boost in {sources.city} yet. "
                    f"Run GAIN_SOURCES there first, then {mission_type.upper()}."
                )
            if sources.status == "UNKNOWN":
                if sources.unreadable == "city":
                    what = f"could not read which city is at ({target_x},{target_y})"
                elif sources.unreadable == "owner":
                    what = f"could not read which city owns the district at ({target_x},{target_y})"
                elif sources.unreadable == "boost":
                    what = f"could not read the Gain Sources boost in {sources.city}"
                else:
                    what = f"could not read the Gain Sources state at ({target_x},{target_y})"
                if not confirm:
                    return (
                        f"Error: SOURCES_UNREADABLE|Not sent: {what}. "
                        "Pass confirm=True to send the mission anyway."
                    )
                note = f"\nWarning: {what}; the mission was launched without the Gain Sources check."
        lua = lq.build_spy_mission(unit_index, mission_type, target_x, target_y)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)
        if result.startswith("Error: UNIT_NOT_FOUND"):
            return await self._stale_spy_error(unit_index)
        if result.startswith("SPY_MISSION|"):
            return result + note
        return result

    async def choose_spy_escape_route(self, route: str) -> str:
        return await spy_escape.choose_escape_route(self.conn, route)

    async def _stale_spy_error(self, unit_index: int) -> str:
        """Explain a spy id that no longer resolves, by name when we saw it before."""
        seen = self._spy_seen.get(unit_index)
        if seen is None:
            return (
                "Error: UNIT_NOT_FOUND|No spy has that id. Re-read get_spies"
                " for current spy ids."
            )
        name, old_id = seen
        try:
            spies = await self.get_spies()
        except Exception:
            log.debug("Spy lookup for stale id failed", exc_info=True)
            spies = []
        same_name = [s for s in spies if s.name == name]
        if len(same_name) == 1:
            return (
                f"Error: SPY_ID_CHANGED|Spy {name} was id {old_id} and is now id"
                f" {same_name[0].unit_id}. Spy ids change after travel; use the"
                " new id (re-read get_spies to confirm)."
            )
        return (
            f"Error: SPY_ID_CHANGED|Spy {name} (id {old_id}) is no longer at that"
            " id. Spy ids change after travel; re-read get_spies for current ids."
        )

    async def resolve_city_id(self, ref: int | str) -> int:
        """City id from an id or one of our city names (ValueError if unknown)."""
        cid = as_city_id(ref)
        if cid is not None:
            return cid
        lines = await self.conn.execute_write(lq.build_city_names_query())
        return resolve_city_ref(str(ref), lq.parse_city_names(lines))

    async def get_project_sites(self) -> dict:
        """Cities building a project, its district tile, and builders with charges."""
        return lq.parse_project_sites(
            await self.conn.execute_write(lq.build_project_sites_query())
        )

    async def get_threat_scan(self) -> list[lq.ThreatInfo]:
        lines = await self.conn.execute_read(lq.build_threat_scan_query())
        threats = lq.parse_threat_scan_response(lines)
        # Allies and declared friends cannot declare war on us. Their state
        # is only readable in InGame, so it is fetched separately.
        try:
            friends = lq.parse_friendly_players(
                await self.conn.execute_write(lq.build_friendly_players_query())
            )
        except Exception:
            log.debug("Friendly player lookup failed", exc_info=True)
            return threats
        return [t for t in threats if t.owner_id not in friends]

    async def get_pathing_estimate(
        self, unit_index: int, target_x: int, target_y: int
    ) -> lq.PathingEstimate:
        est, _ = await self.get_pathing_estimate_with_moves(
            unit_index, target_x, target_y
        )
        return est

    async def get_pathing_estimate_with_moves(
        self, unit_index: int, target_x: int, target_y: int
    ) -> tuple[lq.PathingEstimate, float | None]:
        """The estimate plus the moves left on arrival at the final turn (None when unknown)."""
        lines = await self.conn.execute_write(
            lq.build_pathing_estimate_query(unit_index, target_x, target_y)
        )
        return lq.parse_pathing_estimate(lines), lq.parse_pathing_arrival_moves(lines)

    async def naval_city_warning(self, city_id: int, unit_name: str) -> str:
        """A warning line when a ship queued in this city can't leave its water ("" otherwise)."""
        try:
            lines = await self.conn.execute_read(
                lq.build_city_naval_water_query(city_id, unit_name)
            )
            water = lq.parse_city_naval_water(lines)
        except Exception:
            log.debug("Naval water check failed", exc_info=True)
            return ""
        failed = next((l for l in lines if l.startswith("NAVAL|ERR|")), None)
        if failed is not None:
            log.warning(
                "Naval water check failed in Lua: %s", failed[len("NAVAL|ERR|") :]
            )
            return ""
        warning = lq.naval_water_warning(water)
        return f"\n{warning}" if warning else ""

    async def set_map_pin(
        self,
        x: int,
        y: int,
        name: str,
        icon: str = "ICON_MAP_PIN_STRENGTH",
        overwrite: bool = False,
    ) -> str:
        lines = await self.conn.execute_write(
            lq.build_set_map_pin(x, y, name, icon, overwrite)
        )
        return _action_result(lines)

    async def get_pathing_estimates(self, pairs: str) -> list[dict]:
        """Batch turn estimates; ``pairs`` is "unit_index:x:y,..." (ValueError if cut off)."""
        rows = []
        for item in pairs.split(","):
            if item.strip():
                u, x, y = (int(v) for v in item.split(":"))
                rows.append((u, x, y))
        if not rows:
            return []
        return lq.parse_pathing_estimates(
            await self.conn.execute_write(lq.build_pathing_estimates_query(rows))
        )

    async def get_unit_ids(self) -> list[int]:
        """Our unit ids, only when the reply confirms the full list (else ValueError)."""
        return lq.parse_unit_ids(
            await self.conn.execute_write(lq.build_unit_ids_query())
        )

    async def get_space_race(self) -> list[dict]:
        from civ_mcp.space_race import fetch_space_race

        return await fetch_space_race(self.conn)

    async def get_victory_progress(self) -> lq.VictoryProgress:
        lines = await self.conn.execute_write(lq.build_victory_progress_query())
        vp = lq.parse_victory_progress_response(lines)
        # Original capitals come from a second query: the victory query's CAPITAL
        # lines are a golden fixture, and they only see each civ's current capital.
        try:
            caps = lq.parse_original_capitals(
                await self.conn.execute_write(lq.build_original_capitals_query())
            )
        except Exception:
            log.warning("Original capitals read failed", exc_info=True)
        else:
            vp.original_capitals = caps
            vp.capitals_held = lq.original_capital_holders(caps)
        # Culture totals are a separate query too: the victory query's output is a golden fixture.
        try:
            vp.culture_totals = lq.parse_culture_totals_response(
                await self.conn.execute_write(lq.build_culture_totals_query())
            )
        except Exception:
            log.warning("Culture totals read failed", exc_info=True)
        # Only met civs get a PLAYER line in the victory query
        met_names = {p.name for p in vp.players}
        for c in vp.culture_totals:
            c.met = c.is_us or c.name in met_names
        # Project flags come from a state that has GetNumProjectsAdvanced.
        try:
            rows = {r["player_id"]: r for r in await self.get_space_race()}
        except Exception:
            log.warning("Space race read failed", exc_info=True)
            rows = {}
        if lq.space_flags_known(list(rows.values())):
            for p in vp.players:
                r = rows.get(p.player_id)
                if r is not None:
                    p.space_done = r["done"]
            me = next((r for r in rows.values() if r.get("me")), None)
            if me is not None:
                flag_of = {"SATELLITE": 0, "MOON": 1, "MARS": 2, "EXOPLANET": 3}
                for sp in vp.space_projects:
                    for key, i in flag_of.items():
                        if key in sp.project_type and me["done"][i] is True:
                            sp.status = "completed"
        return vp

    async def get_cities(self) -> tuple[list[lq.CityInfo], list[str]]:
        lines = await self.conn.execute_write(lq.build_cities_query())
        cities, distances = lq.parse_cities_response(lines)
        try:
            status = lq.parse_city_status(
                await self.conn.execute_write(lq.build_city_status_query())
            )
            lq.apply_city_status(cities, status)
        except Exception:
            log.debug("City status query failed", exc_info=True)
        return cities, distances

    async def get_nuke_watch(self) -> dict:
        """WMD stock, wars between met civs and fallout tiles (see nukes.py)."""
        return lq.parse_nuke_watch(
            await self.conn.execute_write(lq.build_nuke_watch_query())
        )

    async def get_fuel_stock(self) -> dict[str, int]:
        """Coal, oil and uranium in stock."""
        lines = await self.conn.execute_write(lq.build_stockpile_query())
        return lq.fuel_stock(lq.parse_stockpile_response(lines))

    async def get_map_area(
        self, center_x: int, center_y: int, radius: int = 2
    ) -> list[lq.TileInfo]:
        lines = await self.conn.execute_read(
            lq.build_map_area_query(center_x, center_y, radius)
        )
        return lq.parse_map_response(lines)

    async def get_strategic_map(self) -> lq.StrategicMapData:
        lines = await self.conn.execute_read(lq.build_strategic_map_query())
        return lq.parse_strategic_map_response(lines)

    async def get_diplomacy(self) -> list[lq.CivInfo]:
        # Uses InGame context for GetDiplomaticAI access
        lines = await self.conn.execute_write(lq.build_diplomacy_query())
        return lq.parse_diplomacy_response(lines)

    async def get_tech_civics(self) -> lq.TechCivicStatus:
        lines = await self.conn.execute_read(lq.build_tech_civics_query())
        status = lq.parse_tech_civics_response(lines)
        # The UI's CanProgress/CanResearch (InGame) is the real gate; GameCore
        # lists Future-era civics the game refuses.
        try:
            civics, techs = lq.parse_progressable(
                await self.conn.execute_write(lq.build_progressable_query())
            )
        except Exception:
            log.warning("Progressable check failed; listing unfiltered", exc_info=True)
            return status
        return lq.filter_progressable(status, civics, techs)

    async def get_empire_resources(
        self,
    ) -> tuple[
        list[lq.ResourceStockpile],
        list[lq.OwnedResource],
        list[lq.NearbyResource],
        dict[str, int],
        list[lq.LuxuryControl],
    ]:
        # InGame context needed for GetResourceStockpileCap etc.
        lines = await self.conn.execute_write(lq.build_empire_resources_query())
        return lq.parse_empire_resources_response(lines)

    # ------------------------------------------------------------------
    # Action methods (run in InGame context for UnitManager access)
    # ------------------------------------------------------------------

    async def move_unit(
        self,
        unit_index: int,
        target_x: int,
        target_y: int,
        allow_embark: bool = False,
        leave_city_empty: bool = False,
    ) -> str:
        # Pre-dismiss any blocking popups that would silently eat the move
        try:
            await self.dismiss_popup()
        except Exception:
            pass
        lua = lq.build_move_unit(
            unit_index, target_x, target_y, allow_embark, leave_city_empty
        )
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)
        if result.startswith("Error: BLOCKED|"):
            # Refused before MOVE_TO was sent, so the unit still has its moves
            reason = "unit did not move - impassable terrain, border, or no path"
            try:
                diag_lines = await self.conn.execute_read(
                    lq.build_unit_position_query(
                        unit_index, move_target_x=target_x, move_target_y=target_y
                    )
                )
                reason = await self._refine_border_reason(
                    lq.parse_blocked_diagnostic(diag_lines), target_x, target_y
                )
            except Exception:
                log.debug("Blocked-move diagnostic read failed", exc_info=True)
            return f"{result} Reason: {reason}. Unit keeps its moves."
        # Post-move: read actual position from GameCore (move is async in InGame)
        if result.startswith("MOVING_TO") or result.startswith("CAPTURE_MOVE"):
            try:
                pos_lines = await self.conn.execute_read(
                    lq.build_unit_position_query(
                        unit_index,
                        move_target_x=target_x,
                        move_target_y=target_y,
                    )
                )
                for line in pos_lines:
                    if line.startswith("POS|") and "GONE" not in line:
                        parts = line.split("|")
                        now_x, now_y = int(parts[1]), int(parts[2])
                        result += f"|now_at:{now_x},{now_y}"
                        from_match = re.search(r"\|from:(\d+),(\d+)", result)
                        if from_match:
                            from_x = int(from_match.group(1))
                            from_y = int(from_match.group(2))
                            if now_x == from_x and now_y == from_y:
                                reason = await self._refine_border_reason(
                                    lq.parse_blocked_diagnostic(pos_lines),
                                    target_x,
                                    target_y,
                                )
                                result += f"|BLOCKED ({reason})"
                            else:
                                dx = now_x - from_x
                                dy = (
                                    now_y - from_y
                                )  # positive dy = north (higher Y = north in Civ 6)
                                result += f"|(moved dx:{dx:+d} dy:{dy:+d})"
                                tgt_match = re.search(
                                    r"(?:MOVING_TO|CAPTURE_MOVE)\|(\d+),(\d+)", result
                                )
                                if tgt_match:
                                    tx, ty = (
                                        int(tgt_match.group(1)),
                                        int(tgt_match.group(2)),
                                    )
                                    if (now_x, now_y) != (tx, ty):
                                        result += f"|STOPPED_MID_PATH (moves exhausted)"
                        break
            except Exception:
                pass
        # Post-move: warn when the unit ends next to visible enemy military (warning only)
        if "|BLOCKED" not in result and result.startswith(
            ("MOVING_TO", "CAPTURE_MOVE")
        ):
            try:
                exposure = lq.parse_move_exposure(
                    await self.conn.execute_write(
                        lq.build_move_exposure_query(unit_index)
                    )
                )
                if exposure:
                    result += "\n" + exposure
            except Exception:
                log.debug("Post-move exposure check failed", exc_info=True)
        # Post-move: visibility diff for discovery feedback
        blocked = "|BLOCKED" in result
        if not blocked and self.spatial is not None and self.spatial._revealed_seeded:
            try:
                # Extract actual position from result
                now_match = re.search(r"now_at:(\d+),(\d+)", result)
                if now_match:
                    vis_x, vis_y = int(now_match.group(1)), int(now_match.group(2))
                    vis_lines = await self.conn.execute_read(
                        lq.build_post_move_visibility_query(vis_x, vis_y)
                    )
                    vis_tiles = lq.parse_post_move_visibility(vis_lines)
                    all_revealed = {(x, y) for x, y, _ in vis_tiles}
                    newly_revealed = self.spatial.mark_revealed(all_revealed)
                    if newly_revealed:
                        new_tile_data = [
                            (x, y, m)
                            for x, y, m in vis_tiles
                            if (x, y) in newly_revealed
                        ]
                        discovery_text = narrate_move_discoveries(
                            new_tile_data, len(newly_revealed)
                        )
                        if discovery_text:
                            result += "\n" + discovery_text
                        # Record discovery event in spatial tracker
                        await self.spatial.record_discovery(
                            "unit_action",
                            (vis_x, vis_y),
                            newly_revealed,
                            0,
                        )
            except Exception:
                log.debug("Post-move visibility diff failed", exc_info=True)
        return result

    async def _poll_attack_followup(
        self,
        target_x: int,
        target_y: int,
        local_id: int,
        *,
        attacker_index: int | None = None,
        pre_enemy_hp: int | None = None,
        pre_my_hp: int | None = None,
        origin: tuple[int, int] | None = None,
        city_target: bool = False,
    ) -> tuple[list[str], bool]:
        """Re-read the target tile until combat shows up, up to ~1s.

        Returns (followup lines, resolved). Resolved means the attacker's HP
        or tile changed, the attacker is gone, the target is gone, or the
        target's HP changed.
        """
        followup: list[str] = []
        waited = 0.0
        while True:
            try:
                lines = await self.conn.execute_write(
                    lq.build_attack_followup_query(target_x, target_y, attacker_index)
                )
                if lines:
                    followup = lines
                    if _attack_resolved(
                        followup,
                        local_id,
                        pre_enemy_hp,
                        pre_my_hp,
                        origin,
                        city_target=city_target,
                    ):
                        return followup, True
            except Exception as e:
                log.debug("Attack followup read failed: %s", e)
            if waited >= _ATTACK_POLL_MAX:
                return followup, False
            await asyncio.sleep(_ATTACK_POLL_STEP)
            waited += _ATTACK_POLL_STEP

    async def attack_unit(
        self,
        unit_index: int,
        target_x: int,
        target_y: int,
        preview: bool = False,
        melee: bool = False,
    ) -> str:
        # Pre-attack: dismiss any blocking popups that would silently eat the attack.
        # A preview sends no order, so it leaves the UI alone.
        if not preview:
            try:
                await self.dismiss_popup()
            except Exception:
                pass
        # Pre-attack: run combat estimator
        estimate_str = ""
        est: lq.CombatEstimate | None = None
        try:
            est_lua = lq.build_combat_estimate_query(
                unit_index, target_x, target_y, melee
            )
            est_lines = await self.conn.execute_write(est_lua)
            est = lq.parse_combat_estimate(est_lines, 0, 0)
            city_est = lq.parse_city_combat_estimate(est_lines)
            if est:
                estimate_str = narrate_combat_estimate(est) + "\n"
            elif city_est:
                estimate_str = narrate_city_combat_estimate(city_est) + "\n"
        except Exception as e:
            log.debug("Combat estimate failed: %s", e)
        lua = lq.build_attack_unit(unit_index, target_x, target_y, preview, melee)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)
        if preview:
            # Refusals pass through unchanged, as they would for a real attack
            if not result.startswith("ATTACK_PREVIEW|"):
                return estimate_str + result
            if not estimate_str:
                estimate_str = "No combat estimate for this target.\n"
            detail = result.removeprefix("ATTACK_PREVIEW|")
            return f"{estimate_str}Would attack: {detail}\nPREVIEW|no attack made"
        if result.startswith("Error: STOPPED_SHORT"):
            result = await self._explain_stopped_short(
                unit_index, target_x, target_y, result
            )
        # A strike on a district with no unit on it (air, or melee and ranged on garrison HP)
        # reads back the district; the melee and ranged path also reads our unit's HP
        if (
            result.startswith(("AIR_ATTACK", "MELEE_ATTACK", "RANGE_ATTACK"))
            and "target:DISTRICT_" in result
        ):
            pre_state = lq.parse_district_state(lines, "PRE_STATE")
            ground = not result.startswith("AIR_ATTACK")
            return estimate_str + await self._district_strike_report(
                target_x,
                target_y,
                result,
                pre_state,
                attacker_index=unit_index if ground else None,
            )
        # Combat followup: the engine resolves combat asynchronously after
        # RequestOperation, so the attack call's own HP values are pre-combat.
        # Poll a separate read until the attacker or target changes.
        # Theological combat reads back like melee: both sides take damage
        is_melee = result.startswith(("MELEE_ATTACK", "THEOLOGICAL_ATTACK"))
        is_air = result.startswith("AIR_ATTACK")
        if result.startswith("RANGE_ATTACK") or is_melee or is_air:
            pre_hp = _extract_pre_hp(result)
            pre_my_hp = _extract_attacker_hp(result)
            origin = _extract_origin(result)
            est_dmg = est.expected_damage_to_defender if est else None
            local_id = self._local_player_id

            city_target = "target:CITY_CENTER" in result
            followup, resolved = await self._poll_attack_followup(
                target_x,
                target_y,
                local_id,
                attacker_index=unit_index,
                pre_enemy_hp=pre_hp,
                pre_my_hp=pre_my_hp,
                origin=origin,
                city_target=city_target,
            )

            try:
                # A strike on a city reports the city, not the unit garrisoned in it
                shown = (
                    [l for l in followup if not l.startswith("UNIT|")]
                    if city_target
                    else followup
                )
                followup_str = _format_attack_followup(shown, local_id)
                city_def = _extract_city_defense(followup)
                attacker = _parse_attacker(followup)

                # Check if target was eliminated (no enemy units on tile)
                enemy_units = [
                    l
                    for l in followup
                    if l.startswith("UNIT|") and f"owner:{local_id}" not in l
                ]
                # An empty city has no units to kill; its garrison is the target
                eliminated = bool(followup) and not enemy_units and not city_target

                # Build damage report from the real readback or, if combat
                # never showed up in the poll window, the estimate
                post_hp = _extract_post_hp(followup, local_id)
                damage_info = ""
                owner_info = ""
                if city_target:
                    garrison = _extract_city_defense(followup)
                    post_hp = garrison[2] if garrison else None
                    owner_before = _extract_city_owner_before(result)
                    owner_after = _extract_city_owner(followup)
                    if owner_before is not None and owner_after is not None:
                        if owner_after == owner_before:
                            owner_info = f"|city owner unchanged ({owner_after})"
                        elif owner_after == local_id:
                            owner_info = f"|CITY CAPTURED (owner {owner_before} -> {owner_after})"
                        else:
                            owner_info = (
                                f"|CITY OWNER CHANGED ({owner_before} -> {owner_after})"
                            )
                if eliminated and pre_hp is not None:
                    damage_info = f"|damage dealt:{pre_hp} (killed)"
                    followup_str = "Target eliminated"
                elif pre_hp is not None and post_hp is not None and post_hp < pre_hp:
                    damage_info = f"|damage dealt:{pre_hp - post_hp}"
                elif (
                    est_dmg
                    and est_dmg > 0
                    and pre_hp is not None
                    and (resolved or (city_def and city_def[1] > 0))
                ):
                    # No HP change on the target but combat did happen (walls
                    # soaked it, or only the attacker changed): use the estimate
                    capped_dmg = min(est_dmg, pre_hp)
                    est_post = pre_hp - capped_dmg
                    damage_info = f"|est damage dealt:~{capped_dmg}"
                    followup_str = (
                        f"~{est_post}/{pre_hp} (estimate — verify with get_units)"
                    )

                if is_melee:
                    result = _fill_melee_readback(
                        result, resolved, eliminated, post_hp, attacker, origin
                    )
                elif attacker is not None:
                    damage_info += _attacker_status(attacker)

                if city_def:
                    w_hp, w_max, g_hp, g_max = city_def
                    if w_max > 0:
                        damage_info += (
                            f"|city walls: {w_hp}/{w_max}, garrison: {g_hp}/{g_max}"
                        )
                walls_up = bool(city_def and city_def[1] > 0)
                if not resolved and not eliminated and not walls_up:
                    damage_info += (
                        "|WARNING: attack did not resolve - the target's HP and our "
                        "unit are unchanged after ~1s, so the target may have been a "
                        "dead unit record or the order was dropped. Re-read get_units."
                    )
                damage_info += owner_info

                result += damage_info + "\n  Post-combat: " + followup_str
            except Exception as e:
                log.debug("Attack followup formatting failed: %s", e)
        return estimate_str + result

    async def _poll_district_state(
        self, target_x: int, target_y: int, pre: lq.DistrictState
    ) -> tuple[lq.DistrictState | None, bool]:
        """Re-read a district until its garrison, walls or pillage change, up to ~1s.

        Returns (latest state, changed).
        """
        post: lq.DistrictState | None = None
        waited = 0.0
        while True:
            try:
                state = lq.parse_district_state(
                    await self.conn.execute_write(
                        lq.build_district_state_query(target_x, target_y)
                    )
                )
                if state is not None:
                    post = state
                    if state != pre:
                        return state, True
            except Exception as e:
                log.debug("District state read failed: %s", e)
            if waited >= _ATTACK_POLL_MAX:
                return post, False
            await asyncio.sleep(_ATTACK_POLL_STEP)
            waited += _ATTACK_POLL_STEP

    async def _district_strike_report(
        self,
        target_x: int,
        target_y: int,
        result: str,
        pre: lq.DistrictState | None,
        attacker_index: int | None = None,
    ) -> str:
        """Append the garrison, walls and pillage change after a strike on a district.

        With ``attacker_index`` (melee or ranged) it also reads our unit's HP once the district has settled.
        """
        if pre is None:
            return (
                result
                + "\n  Post-combat: district state was not read before the strike; "
                "re-read get_cities for pillage."
            )
        post, changed = await self._poll_district_state(target_x, target_y, pre)
        if post is None:
            return (
                result
                + "\n  Post-combat: district state could not be read after the strike."
            )
        attacker_text = None
        if attacker_index is not None:
            attacker_text = _attacker_text(
                await self._read_attacker(attacker_index, target_x, target_y)
            )
        return (
            result
            + "\n  Post-combat: "
            + _describe_district_strike(pre, post, changed, attacker_text)
        )

    async def _read_attacker(
        self, unit_index: int, target_x: int, target_y: int
    ) -> tuple[int, int, tuple[int, int]] | str | None:
        """Our unit's state from the attack followup read: (hp, max, pos), "gone", or None if unread."""
        try:
            lines = await self.conn.execute_write(
                lq.build_attack_followup_query(target_x, target_y, unit_index)
            )
        except Exception as e:
            log.debug("Attacker read after district strike failed: %s", e)
            return None
        return _parse_attacker(lines)

    async def rebase_unit(self, unit_index: int, target_x: int, target_y: int) -> str:
        """Rebase an air unit to a base the game lists for it, then confirm it moved."""
        lines = await self.conn.execute_write(
            lq.build_rebase_unit(unit_index, target_x, target_y)
        )
        result = _action_result(lines)
        if result.startswith("Error"):
            return result
        origin = _extract_origin(result)
        here = origin
        waited = 0.0
        while True:
            try:
                here = (
                    lq.parse_unit_position(
                        await self.conn.execute_read(
                            lq.build_unit_position_query(unit_index)
                        )
                    )
                    or here
                )
            except Exception as e:
                log.debug("Rebase position read failed: %s", e)
            if here != origin or waited >= _ATTACK_POLL_MAX:
                break
            await asyncio.sleep(_ATTACK_POLL_STEP)
            waited += _ATTACK_POLL_STEP
        if here is None or origin is None:
            return (
                result
                + "\n  Post-rebase: unit position could not be read; re-read get_units."
            )
        if here == origin:
            return (
                f"Error: REBASE_NOT_APPLIED|{result} The unit is still at "
                f"({origin[0]},{origin[1]}) about 1s after the request. The base did not "
                "take it (no Aerodrome or Airstrip room, or the game refused). Re-read get_units."
            )
        if here != (target_x, target_y):
            return (
                f"Error: REBASE_WRONG_BASE|{result} The unit ended at "
                f"({here[0]},{here[1]}), not the requested base ({target_x},{target_y})."
            )
        return f"{result}|now_at:{here[0]},{here[1]}"

    async def _explain_stopped_short(
        self, unit_index: int, target_x: int, target_y: int, result: str
    ) -> str:
        """Settle a STOPPED_SHORT attack, then report what really happened.

        The move-and-attack can resolve after the attack call read the unit
        (that read was mid-path). If the attack shows up while we wait, return
        the normal attack line. Otherwise replace the text with the unit's real
        stop tile and the reason it stopped.
        """
        origin = _extract_origin(result)
        if origin is None:
            return result
        target = (target_x, target_y)
        stop = None
        waited = 0.0
        while True:
            try:
                stop = lq.parse_attack_stop(
                    await self.conn.execute_write(
                        lq.build_attack_stop_query(unit_index, target_x, target_y)
                    )
                )
            except Exception as e:
                log.debug("Stop position read failed: %s", e)
            if (stop and (stop[0], stop[1]) != origin) or waited >= _ATTACK_POLL_MAX:
                break
            await asyncio.sleep(_ATTACK_POLL_STEP)
            waited += _ATTACK_POLL_STEP
        first_stop = stop
        pending = result.partition("|pending:")[2]
        if pending:
            landed = await self._stop_attack_landed(unit_index, target, pending)
            if not landed:
                try:
                    fresh = lq.parse_attack_stop(
                        await self.conn.execute_write(
                            lq.build_attack_stop_query(unit_index, target_x, target_y)
                        )
                    )
                except Exception as e:
                    log.debug("Stop position re-read failed: %s", e)
                    fresh = None
                if fresh is not None:
                    stop = fresh
                    landed = (fresh[0], fresh[1]) == target
            if landed:
                seen = (first_stop[0], first_stop[1]) if first_stop else origin
                if seen == target:
                    seen = origin
                return re.sub(
                    r"from:-?\d+,-?\d+", f"from:{seen[0]},{seen[1]}", pending, count=1
                )
        if stop is None:
            return result.partition("|pending:")[0]
        text = lq.describe_stopped_short(origin, target, stop)
        return f"Error: STOPPED_SHORT|{text}"

    async def _stop_attack_landed(
        self, unit_index: int, target: tuple[int, int], pending: str
    ) -> bool:
        """Poll the followup read until the move-attack's effect shows, or time out."""
        pre_my_hp = _extract_attacker_hp(pending)
        pre_enemy_hp = _extract_pre_hp(pending)
        owner_before = _extract_city_owner_before(pending)
        waited = 0.0
        while True:
            try:
                followup = await self.conn.execute_write(
                    lq.build_attack_followup_query(target[0], target[1], unit_index)
                )
                if _stopped_short_landed(
                    followup,
                    target,
                    self._local_player_id,
                    pre_my_hp=pre_my_hp,
                    pre_enemy_hp=pre_enemy_hp,
                    owner_before=owner_before,
                ):
                    return True
            except Exception as e:
                log.debug("Attack settle read failed: %s", e)
            if waited >= _ATTACK_POLL_MAX:
                return False
            await asyncio.sleep(_ATTACK_POLL_STEP)
            waited += _ATTACK_POLL_STEP

    async def _refine_border_reason(self, reason: str, x: int, y: int) -> str:
        """A city-state border hint is wrong when we are its suzerain (the
        GameCore diagnostic may not see influence); re-check in InGame."""
        if "need suzerainty" not in reason:
            return reason
        try:
            civ = lq.parse_suzerain_check(
                await self.conn.execute_write(lq.build_suzerain_check_query(x, y))
            )
        except Exception:
            log.debug("Suzerain check failed", exc_info=True)
            return reason
        return lq.suzerain_border_reason(civ) if civ else reason

    async def city_attack(self, city_id: int, target_x: int, target_y: int) -> str:
        lua = lq.build_city_attack(city_id, target_x, target_y)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)
        if result.startswith("CITY_RANGE_ATTACK"):
            pre_hp = _extract_pre_hp(result)
            local_id = self._local_player_id
            followup, _ = await self._poll_attack_followup(
                target_x,
                target_y,
                local_id,
                pre_enemy_hp=pre_hp,
            )
            try:
                followup_str = _format_attack_followup(followup, local_id)
                post_hp = _extract_post_hp(followup, local_id)
                damage_info = ""
                if pre_hp is not None and post_hp is not None and post_hp < pre_hp:
                    damage_info = f"|damage dealt:{pre_hp - post_hp}"
                elif followup and not any(l.startswith("UNIT|") for l in followup):
                    if pre_hp is not None:
                        damage_info = f"|damage dealt:{pre_hp} (killed)"
                    followup_str = "Target eliminated"

                result += damage_info + "\n  Post-combat: " + followup_str
            except Exception as e:
                log.debug("City attack followup failed: %s", e)
        return result

    async def get_war_options(self, player_id: int) -> lq.WarOptions:
        lines = await self.conn.execute_write(lq.build_war_options_query(player_id))
        return lq.parse_war_options_response(lines)

    async def resolve_city_capture(
        self, action: str, city_id: int | str | None = None
    ) -> str:
        lua = lq.build_resolve_city_capture(action, as_city_id(city_id))
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    async def found_city(self, unit_index: int) -> str:
        # Pre-dismiss any blocking popups (tech completion, era change, etc.)
        try:
            await self.dismiss_popup()
        except Exception:
            pass

        lua = lq.build_found_city(unit_index)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)

        if result.startswith("FOUNDED|"):
            # Extract coordinates from "FOUNDED|x,y"
            parts = result.split("|")[1].split(",")
            x, y = int(parts[0]), int(parts[1])
            # Verify city was actually created (RequestOperation is async)
            verify_lua = lq.build_verify_city_at(x, y)
            verify_lines = await self.conn.execute_read(verify_lua)
            verified = lq.parse_verify_city_at(verify_lines)
            if not verified:
                # Retry once — popup may have blocked the async operation
                try:
                    await self.dismiss_popup()
                    lines = await self.conn.execute_write(lua)
                    retry_result = _action_result(lines)
                    if retry_result.startswith("FOUNDED|"):
                        verify_lines = await self.conn.execute_read(verify_lua)
                        if lq.parse_verify_city_at(verify_lines):
                            result = retry_result
                            verified = True
                except Exception:
                    log.debug(
                        "found_city retry after popup dismiss failed", exc_info=True
                    )
                if not verified:
                    result = (
                        f"Error: FOUND_FAILED|Founding at {x},{y} was requested but "
                        "city did not appear despite popup dismissal."
                    )

        # On settle failure, run the settle advisor to suggest alternatives
        if result.startswith("Error: CANNOT_FOUND") or result.startswith(
            "Error: FOUND_FAILED"
        ):
            try:
                advisor_result = await self.get_settle_advisor(unit_index)
                result += "\n\n" + advisor_result
            except Exception as e:
                log.debug("Settle advisor failed: %s", e)
        return result

    async def get_settle_advisor(self, unit_index: int) -> str:
        lua = lq.build_settle_advisor_query(unit_index)
        lines = await self.conn.execute_read(lua)
        candidates = lq.parse_settle_advisor_response(lines)
        if candidates:
            return narrate_settle_candidates(candidates)
        # Auto-fallback to global scan when no local candidates
        try:
            global_candidates = await self.get_global_settle_scan()
            if global_candidates:
                header = "No valid settle locations within 5 tiles. Best sites on revealed map:\n"
                return header + narrate_settle_candidates(global_candidates[:5])
        except Exception:
            log.debug("Global settle fallback failed", exc_info=True)
        return "No valid settle locations found within 5 tiles or on revealed map."

    async def get_global_settle_scan(self) -> list[lq.SettleCandidate]:
        lua = lq.build_global_settle_scan()
        lines = await self.conn.execute_read(lua)
        return lq.parse_settle_advisor_response(lines)

    async def fortify_unit(self, unit_index: int) -> str:
        lua = lq.build_fortify_unit(unit_index)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)
        if result.startswith("SLEEPING"):
            return "Unit is sleeping (this unit type cannot fortify)"
        return result

    async def skip_unit(self, unit_index: int) -> str:
        lua = lq.build_skip_unit(unit_index)
        lines = await self.conn.execute_read(lua)
        return _action_result(lines)

    async def skip_remaining_units(
        self, exclude_ids: str = "", allow_new: bool = False
    ) -> str:
        """Fortify/skip units with moves left, leaving exclude_ids alone.

        exclude_ids: comma-separated unit ids (the ones get_units shows).
        allow_new: skip military units built since the last end_turn too.
        """
        excluded = _parse_id_list(exclude_ids, "exclude_ids")
        # Ids staged before ACTION_ENDTURN are the right baseline even if the
        # turn advanced outside end_turn (a special session resuming it).
        # An empty set is a failed read, so it falls back.
        known = self._pending_unit_ids or self._known_unit_ids
        if not allow_new and known is not None:
            try:
                units = lq.parse_our_units(
                    await self.conn.execute_write(lq.build_our_units_list())
                )
            except Exception:
                log.debug("New-unit check failed", exc_info=True)
                units = []
            fresh = [
                u
                for u in units
                if u.military
                and u.moves > 0
                and u.full_moves
                and u.awake
                and u.x != -9999
                and u.unit_id not in known
                and u.unit_id not in excluded
            ]
            if fresh:
                listed = ", ".join(
                    f"{u.unit_id} {u.unit_type} ({u.x},{u.y})" for u in fresh
                )
                return (
                    f"Refused: new military unit(s) not given orders yet (full moves): {listed}. "
                    "Give them orders, pass their ids in exclude_ids, or call with allow_new=true."
                )
        # First try to fortify/heal combat units (InGame context)
        fortify_result = ""
        try:
            lua_fort = lq.build_fortify_remaining_units(excluded)
            fort_lines = await self.conn.execute_write(lua_fort)
            fortify_result = _action_result(fort_lines)
        except Exception as e:
            log.debug("Fortify remaining failed: %s", e)
        # Then skip anything still with moves (GameCore context)
        route_ids, protect_all = await self.route_trader_protection()
        lua = lq.build_skip_remaining_units(excluded, route_ids, protect_all)
        lines = await self.conn.execute_read(lua)
        skip_result = _action_result(lines)
        if fortify_result and not fortify_result.startswith("Error"):
            return f"{fortify_result}\n{skip_result}"
        return skip_result

    async def automate_explore(self, unit_index: int) -> str:
        lua = lq.build_automate_explore(unit_index)
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    async def heal_unit(self, unit_index: int) -> str:
        lua = lq.build_heal_unit(unit_index)
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    async def alert_unit(self, unit_index: int) -> str:
        lua = lq.build_alert_unit(unit_index)
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    async def sleep_unit(self, unit_index: int) -> str:
        lua = lq.build_sleep_unit(unit_index)
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    async def delete_unit(self, unit_index: int) -> str:
        lua = lq.build_delete_unit(unit_index)
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    async def improve_tile(
        self,
        unit_index: int,
        improvement_name: str,
        target_x: int | None = None,
        target_y: int | None = None,
    ) -> str:
        lua = lq.build_improve_tile(unit_index, improvement_name, target_x, target_y)
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    async def remove_feature(self, unit_index: int) -> str:
        lua = lq.build_remove_feature(unit_index)
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    async def repair_improvement(self, unit_index: int) -> str:
        lua = lq.build_repair_improvement(unit_index)
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    async def remove_improvement(self, unit_index: int) -> str:
        lua = lq.build_remove_improvement(unit_index)
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    async def project_production(self, unit_index: int) -> str:
        """Royal Society dump: all builder charges into the city's project.

        The readback is pinned to the city and project captured before the
        command, so a project that completes or leaves the queue is still read.
        """
        result = _action_result(
            await self.conn.execute_write(lq.build_project_production(unit_index))
        )
        sent = lq.parse_project_production_sent(result)
        if sent is None:
            return result
        head = f"{sent['city']} {sent['project']}: {sent['progress']}/{sent['cost']}"
        readback = lq.build_project_production_readback(
            unit_index, sent["city_id"], sent["index"], sent["hash"]
        )
        now = None
        error = ""
        for _ in range(6):
            await asyncio.sleep(0.3)
            try:
                now = lq.parse_project_production_now(
                    await self.conn.execute_write(readback)
                )
            except Exception as e:  # noqa: BLE001 - the command already went out
                error = f"{type(e).__name__}: {e}"
                now = None
                continue
            if (
                now is not None
                and now["progress"] >= 0
                and (now["charges"] < 0 or now["charges"] < sent["charges"])
                and (now["progress"] > sent["progress"] or not now["current"])
            ):
                break
        if now is None or now["progress"] < 0:
            why = error or ("no reply" if now is None else "build queue unreadable")
            return (
                f"PROJECT_PRODUCTION_SENT|{head}, {sent['charges']} charges; "
                f"command sent but readback failed ({why}). Check get_cities before retrying."
            )
        ch = now["charges"]
        spent = ch < 0 or ch < sent["charges"]  # -1: unit gone, all charges spent
        left = (
            "all charges spent (unit used up)"
            if ch <= 0
            else f"{ch} charge{'s' if ch != 1 else ''} left"
        )
        gained = now["progress"] - sent["progress"]
        cost = now["cost"] if now["cost"] > 0 else sent["cost"]
        if gained > 0 and spent:
            return f"PROJECT_PRODUCTION|{head} -> {now['progress']}/{cost} (+{gained}), {left}"
        if not now["current"] and spent:
            return (
                f"PROJECT_PRODUCTION|{head} -> {sent['project']} finished (left the queue), "
                f"{left}"
            )
        what = (
            "progress rose but no charges were spent"
            if gained > 0
            else "no progress on that project"
        )
        return (
            f"PROJECT_PRODUCTION_UNCONFIRMED|{head}, {what} after the request "
            f"({left}); check again before retrying"
        )

    async def form_formation(
        self,
        unit_index: int,
        army: bool,
        target_x: int | None = None,
        target_y: int | None = None,
        target_unit_id: int | None = None,
    ) -> str:
        """Form a corps or army; the result is read back from GetMilitaryFormation."""
        lines = await self.conn.execute_write(
            lq.build_form_formation(
                unit_index, army, target_x, target_y, target_unit_id
            )
        )
        kind = "ARMY" if army else "CORPS"
        result = _action_result(lines)
        if not result.startswith("SENT|"):
            return result
        p = result.split("|")
        partner = f"{p[2]} #{p[1]}" if len(p) >= 3 else "partner"
        want = kind.lower()
        noun = "an army" if army else "a corps"
        now = None
        for _ in range(6):
            await asyncio.sleep(0.3)
            try:
                now = lq.parse_formation_readback(
                    await self.conn.execute_write(
                        lq.build_formation_readback(unit_index)
                    )
                )
            except Exception:  # noqa: BLE001 - the command already went out
                now = None
                continue
            if now and now["now"] == now[want]:
                return f"FORMED_{kind}|merged {partner} into this unit, now {noun}"
        return (
            f"FORM_{kind}_UNCONFIRMED|request sent with {partner}, but the unit "
            f"is not {noun} yet; check get_units before retrying"
        )

    async def get_levy_cost(self, player_id: int) -> int:
        """Gold cost to levy this city-state's military (ValueError if unreadable)."""
        cost = lq.parse_levy_cost(
            await self.conn.execute_write(lq.build_levy_cost_query(player_id))
        )
        if cost is None:
            raise ValueError(f"levy cost for player {player_id} unreadable")
        return cost

    async def levy_military(self, player_id: int) -> str:
        """Levy a city-state's military; reports cost and the units granted."""
        result = _action_result(
            await self.conn.execute_write(lq.build_levy_military(player_id))
        )
        if not result.startswith("SENT|"):
            return result
        p = result.split("|")
        name, cost, turns, mil, gold = p[1], p[2], p[3], p[4], p[6]
        before = {int(i) for i in p[5].split(",") if i.strip()}
        rb: dict = {"gold": None, "units": []}
        units: list = []
        for _ in range(6):
            await asyncio.sleep(0.3)
            try:
                rb = lq.parse_levy_readback(
                    await self.conn.execute_write(lq.build_levy_readback(player_id))
                )
            except Exception:  # noqa: BLE001 - the command already went out
                continue
            # Only units that didn't exist before the levy are levied units
            units = [u for u in rb["units"] if u[0] not in before]
            if units:
                break
        if not units:
            return (
                f"LEVY_UNCONFIRMED|{name}: request sent (cost {cost} gold, {mil} military "
                "units), but no levied units showed up yet; check get_units before retrying"
            )
        listed = ", ".join(f"{n} ({x},{y})" for _, n, x, y in units)
        spent = f", gold {gold} -> {rb['gold']}" if rb["gold"] is not None else ""
        return (
            f"LEVIED|{name}: {len(units)} unit(s) for {turns} turns, cost {cost} gold"
            f"{spent}: {listed}"
        )

    async def build_route(self, unit_index: int) -> str:
        lua = lq.build_build_route(unit_index)
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    def _mark_production_touched(self, city_id: int) -> None:
        self._production_touched = {*getattr(self, "_production_touched", ()), city_id}

    async def set_city_production(
        self,
        city_id: int,
        item_type: str,
        item_name: str,
        target_x: int | None = None,
        target_y: int | None = None,
    ) -> str:
        try:
            result = await self._set_city_production(
                city_id, item_type, item_name, target_x, target_y
            )
        except Exception:
            # The write may have landed before the connection failed
            self._mark_production_touched(city_id)
            raise
        # A refused or unconfirmed set leaves the queue as it was
        if result.startswith("PRODUCING|"):
            self._mark_production_touched(city_id)
        return result

    async def _set_city_production(
        self,
        city_id: int,
        item_type: str,
        item_name: str,
        target_x: int | None = None,
        target_y: int | None = None,
    ) -> str:
        itype = item_type.upper()
        lua = lq.build_produce_item(city_id, item_type, item_name, target_x, target_y)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)

        # If CanStartOperation failed but CanProduce passed, verify via readback
        if any("MAYBE:" in l for l in lines):
            game_reasons = next(
                (ml.split("|", 1)[1] for ml in lines if ml.startswith("REASONS|")),
                "",
            )
            game_reasons = _game_reason_text(game_reasons)
            reason_hint = f" Game says: {game_reasons}." if game_reasons else ""
            try:
                verify_lines = await self.conn.execute_read(
                    lq.build_verify_production(city_id, item_name)
                )
                if any("CONFIRMED" in l for l in verify_lines):
                    turns = ""
                    for vl in verify_lines:
                        if vl.startswith("CONFIRMED|"):
                            turns = vl.split("|", 1)[1]
                    return f"PRODUCING|{item_name}|{turns} (bypassed stale CanStartOperation)"
                else:
                    hint = ""
                    if itype == "DISTRICT":
                        hint = f" Tried ({target_x},{target_y})."
                        try:
                            placements = await self.get_district_advisor(
                                city_id, item_name
                            )
                            if isinstance(placements, list):
                                tried = (target_x, target_y)
                                for p in placements:
                                    if p.blocked_reason and (p.x, p.y) == tried:
                                        hint += (
                                            f" Tile ({p.x},{p.y}) is blocked:"
                                            f" {p.blocked_reason}."
                                        )
                                placeable = [
                                    p for p in placements if p.blocked_reason is None
                                ]
                                if placeable:
                                    alts = ", ".join(
                                        f"({p.x},{p.y}) Adj +{p.total_adjacency}"
                                        for p in placeable[:5]
                                    )
                                    hint += f" Valid tiles: {alts}."
                        except Exception:
                            pass
                        hint += " Use get_district_advisor for details."
                    elif itype == "BUILDING":
                        # Check if Lua reported pillaged districts
                        pillaged_dists = ""
                        for ml in lines:
                            if "PILLAGED:" in ml:
                                pillaged_dists = ml.split("PILLAGED:", 1)[1]
                                break
                        if pillaged_dists:
                            hint = (
                                f" Prerequisite district is pillaged:"
                                f" {pillaged_dists}. Repair it first via"
                                " set_city_production(city_id, 'DISTRICT',"
                                " 'DISTRICT_NAME', x, y) — use get_cities"
                                " to find district coordinates."
                            )
                        else:
                            bld_info = item_name.replace("BUILDING_", "")
                            hint = (
                                f" Hint: {bld_info} may require a completed"
                                " district or prerequisite building."
                            )
                    return f"Error: CANNOT_START|{item_name} cannot start.{reason_hint}{hint}"
            except Exception:
                log.debug("Production readback failed", exc_info=True)
                return f"Error: CANNOT_START|{item_name} (readback failed){reason_hint}"

        # OK-path verification. RequestOperation is fire-and-forget; even
        # when CanStartOperation returned true it can silently no-op if the
        # queue is in a degenerate state. Round-trip read to confirm.
        if result.startswith("PRODUCING|"):
            try:
                verify_lines = await self.conn.execute_read(
                    lq.build_verify_production(city_id, item_name)
                )
                if any("CONFIRMED" in vl for vl in verify_lines):
                    return result
                not_set = next(
                    (vl for vl in verify_lines if vl.startswith("NOT_SET|")),
                    "NOT_SET|unknown",
                )
                return (
                    f"Error: SILENT_FAILURE|{item_name} appeared to set but "
                    f"the game engine did not persist it ({not_set}). Retry "
                    f"the same call, or use purchase_item to force-commit "
                    f"with gold/faith."
                )
            except Exception:
                log.debug("OK-path production verify failed", exc_info=True)

        return result

    async def purchase_item(
        self,
        city_id: int,
        item_type: str,
        item_name: str,
        yield_type: str = "YIELD_GOLD",
        target_x: int | None = None,
        target_y: int | None = None,
        confirm: bool = False,
    ) -> str:
        if item_type.upper() == "DISTRICT" and (target_x is None or target_y is None):
            return (
                f"Error: MISSING_COORDS|{item_name} is a district and needs target_x/target_y "
                f"to place it. Use get_district_advisor(city_id, '{item_name}') to find a tile."
            )
        if not confirm and item_type.upper() == "BUILDING":
            flood = parse_floodplain_guard(
                await self.conn.execute_write(
                    build_floodplain_guard(city_id, item_name)
                )
            )
            if flood is not None and flood[0] == "UNPROTECTED":
                _, fx, fy, district = flood
                return (
                    f"Error: FLOODPLAIN_UNPROTECTED|district on unprotected floodplains; "
                    f"a flood can pillage it. {district} at ({fx},{fy}) is on a river "
                    "with no Dam of ours. Build a Dam there first, or pass confirm=True."
                )
            if flood is not None and flood[0] == "UNKNOWN":
                _, fx, fy, district = flood
                return (
                    f"Error: FLOODPLAIN_UNVERIFIED|could not check the Dam on the river "
                    f"under {district} at ({fx},{fy}), so the flood risk is unknown. "
                    "Pass confirm=True to buy anyway."
                )
        # The 25% guard runs in the purchase chunk, on the price and balance it reads
        # just before the request (a separate quote could be stale or missing).
        lua = lq.build_purchase_item(
            city_id, item_type, item_name, yield_type, target_x, target_y, confirm
        )
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)
        if (
            result.startswith("PURCHASED|")
            and item_type.upper() == "DISTRICT"
            and target_x is not None
            and target_y is not None
        ):
            state = await self._district_purchase_state(target_x, target_y, item_name)
            if state not in ("complete", "placed_incomplete"):
                if state == "unreadable":
                    why = "the tile could not be read"
                elif state.startswith("other:"):
                    why = f"a different district ({state[len('other:') :]}) is on the tile"
                else:
                    why = "no district is on the tile after waiting"
                return (
                    f"Error: PURCHASE_NOT_CONFIRMED|{item_name} at ({target_x},{target_y}): "
                    f"the purchase request went out, but {why}. Gold may already be spent; "
                    "check the tile before buying again."
                )
            result += f"|district:{state}"
        return result

    async def _district_purchase_state(
        self, target_x: int, target_y: int, district: str
    ) -> str:
        """The district a purchase placed, read in later calls so the request can apply.

        Returns complete, placed_incomplete, not_found, other:<DISTRICT_TYPE> or
        unreadable. Keeps reading while the tile shows not_found, for a few short steps.
        """
        state = "not_found"
        for _ in range(_DISTRICT_READBACK_TRIES):
            await asyncio.sleep(_DISTRICT_READBACK_STEP_S)
            try:
                read = lq.parse_district_purchase_readback(
                    await self.conn.execute_write(
                        lq.build_district_purchase_readback(
                            target_x, target_y, district
                        )
                    )
                )
            except Exception as e:  # noqa: BLE001 - the purchase already went out
                log.debug("District purchase readback failed: %s", e)
                return "unreadable"
            state = read or "unreadable"
            if state != "not_found":
                break
        return state

    async def list_city_production(self, city_id: int) -> list[lq.ProductionOption]:
        lua = lq.build_city_production_query(city_id)
        # Must use InGame context — bq:CanProduce() throws "Not Implemented" in GameCore
        lines = await self.conn.execute_write(lua)
        return lq.parse_city_production_response(lines)

    async def set_research(self, tech_name: str) -> str:
        lq.lua_ident(tech_name, "tech_or_civic")  # also interpolated below
        lua = lq.build_set_research(tech_name)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)
        if result.startswith("Error"):
            return result
        if "RESEARCHING" in result:
            # Verify InGame actually accepted it by comparing tech INDEX.
            # RequestPlayerOperation is fire-and-forget — it can silently no-op
            # while GetResearchingTech() still returns the OLD tech's index (!= -1).
            verify = await self.conn.execute_read(
                f"local me = Game.GetLocalPlayer(); "
                f"local idx = nil; "
                f"for row in GameInfo.Technologies() do "
                f'if row.TechnologyType == "{tech_name}" then idx = row.Index; break end '
                f"end; "
                f"local cur = Players[me]:GetTechs():GetResearchingTech(); "
                f"print(cur == idx and 'MATCH' or 'MISMATCH:'..tostring(cur)..'~='..tostring(idx)); "
                f'print("{lq.SENTINEL}")'
            )
            matched = verify and verify[0] == "MATCH"
            if not matched:
                # InGame silently failed — fall back to GameCore
                gc_lua = lq.build_set_research_gamecore(tech_name)
                gc_lines = await self.conn.execute_read(gc_lua)
                return _action_result(gc_lines)
        return result

    async def set_civic(self, civic_name: str) -> str:
        lq.lua_ident(civic_name, "tech_or_civic")  # also interpolated below
        lua = lq.build_set_civic(civic_name)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)
        if result.startswith("Error"):
            return result
        if "PROGRESSING" in result:
            # Verify InGame actually accepted it by comparing civic INDEX.
            verify = await self.conn.execute_read(
                f"local me = Game.GetLocalPlayer(); "
                f"local idx = nil; "
                f"for row in GameInfo.Civics() do "
                f'if row.CivicType == "{civic_name}" then idx = row.Index; break end '
                f"end; "
                f"local cur = Players[me]:GetCulture():GetProgressingCivic(); "
                f"print(cur == idx and 'MATCH' or 'MISMATCH:'..tostring(cur)..'~='..tostring(idx)); "
                f'print("{lq.SENTINEL}")'
            )
            matched = verify and verify[0] == "MATCH"
            if not matched:
                # InGame silently failed — fall back to GameCore
                lua_gc = lq.build_set_civic_gamecore(civic_name)
                gc_lines = await self.conn.execute_read(lua_gc)
                return _action_result(gc_lines)
        return result

    # ------------------------------------------------------------------
    # Diplomacy methods
    # ------------------------------------------------------------------

    async def get_diplomacy_sessions(self) -> list[lq.DiplomacySession]:
        lua = lq.build_diplomacy_session_query()
        lines = await self.conn.execute_write(lua)
        return lq.parse_diplomacy_sessions(lines)

    async def diplomacy_respond(
        self, other_player_id: int, response: str, confirm_war: bool = False
    ) -> str:
        note = ""
        if response.upper() == "NEGATIVE" and not confirm_war:
            refusal, note = await self._negative_war_check(other_player_id)
            if refusal:
                return refusal
        result = await self._send_diplomacy_response(other_player_id, response)
        return result + note

    async def _negative_war_check(self, other_player_id: int) -> tuple[str, str]:
        """Check whether a NEGATIVE to ``other_player_id`` would declare a war.

        Returns (refusal, note). The refusal is set when the AI's newest opener
        toward us this turn is WARNING_TOO_MANY_TROOPS_NEAR_ME and we have not
        answered it. The note is set when the log or the turn can't be read;
        the reply then goes out as before.
        """
        try:
            check = lq.parse_diplo_queue_check(
                await self.conn.execute_write(lq.build_diplo_queue_check())
            )
            text = self._diplo_log.tail_text()
        except Exception:
            log.debug("Surprise war check failed", exc_info=True)
            check, text = None, None
        if check is None or check.turn < 1 or text is None:
            return "", _UNCHECKED_NOTE
        opener = latest_unanswered_opener(
            text, check.player, other_player_id, check.turn
        )
        if opener != _TROOPS_WARNING:
            return "", ""
        refusal = (
            f"Error: WOULD_DECLARE_WAR|NEGATIVE to player {other_player_id}'s "
            f"{_TROOPS_WARNING} on turn {check.turn} declares a surprise war "
            "(150 grievances). Either declare a cheaper war first (get_war_options "
            "shows the costs), or answer POSITIVE and move units away from the "
            "border. To send NEGATIVE anyway, call respond_to_diplomacy with "
            "confirm_war=True."
        )
        return refusal, ""

    async def _send_diplomacy_response(
        self, other_player_id: int, response: str
    ) -> str:
        # Capture dialogue text BEFORE response to detect goodbye phase
        pre_sessions = await self.get_diplomacy_sessions()
        pre_text = ""
        for s in pre_sessions:
            if s.other_player_id == other_player_id:
                pre_text = s.dialogue_text
                break

        # Phase 1: Send AddResponse only (no CloseSession — engine handles lifecycle)
        lua = lq.build_diplomacy_respond(other_player_id, response.upper())
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)

        # EXIT and error paths return immediately
        if result.startswith("Error"):
            return result
        if "SESSION_CLOSED" in result:
            await self._close_diplomacy_view_after(other_player_id)
            return result

        # Phase 2: Give engine ~9 frames (0.3s at 30fps) to process the
        # response and transition/close the session, then check state in
        # a separate TCP round-trip (same-frame checks see stale state).
        await asyncio.sleep(0.3)
        check_lines = await self.conn.execute_write(
            lq.build_check_diplomacy_session_state(other_player_id)
        )
        if not any("SESSION_OPEN" in l for l in check_lines):
            await self._close_diplomacy_view_after(other_player_id, delay=0)
            return f"OK:RESPONDED|{response.upper()}|SESSION_CLOSED"

        # Phase 3: Session still open — check if dialogue text changed.
        # If unchanged, we're in the goodbye phase. Auto-close.
        post_sessions = await self.get_diplomacy_sessions()
        post_text = ""
        for s in post_sessions:
            if s.other_player_id == other_player_id:
                post_text = s.dialogue_text
                break

        if not post_sessions:
            # Session disappeared between checks (race condition)
            await self._close_diplomacy_view_after(other_player_id, delay=0)
            return f"OK:RESPONDED|{response.upper()}|SESSION_CLOSED"

        if post_text == pre_text:
            # Dialogue unchanged → goodbye phase. Force close.
            log.info(
                "Goodbye phase detected (text unchanged) for player %d — auto-closing",
                other_player_id,
            )
            close_lua = lq.build_diplomacy_respond(other_player_id, "EXIT")
            await self.conn.execute_write(close_lua)
            await self._close_diplomacy_view_after(other_player_id)
            return f"OK:RESPONDED|{response.upper()}|SESSION_CLOSED (auto-closed goodbye phase)"

        # Include the new dialogue text so the agent can see what the leader said
        post_reason = ""
        for s in post_sessions:
            if s.other_player_id == other_player_id:
                post_reason = s.reason_text
                break
        dialogue_note = f'\nLeader says: "{post_text}"'
        if post_reason:
            dialogue_note += f'\nReason/agenda: "{post_reason}"'
        return f"OK:RESPONDED|{response.upper()}|SESSION_CONTINUES{dialogue_note}"

    async def send_diplomatic_action(self, other_player_id: int, action: str) -> str:
        canonical = action.strip().upper()
        canonical = DIPLO_ACTION_ALIASES.get(canonical, canonical)
        if canonical not in DIPLO_ACTIONS:
            return (
                f"Error: unknown action {action!r}. Valid actions: "
                f"{', '.join(DIPLO_ACTIONS)} (aliases: DELEGATION, EMBASSY)"
            )
        action = canonical
        if action == "OPEN_BORDERS":
            # Session-based OPEN_BORDERS causes AI turn hang.
            # Route through the trade deal API instead (mutual open borders).
            return await self.propose_trade(
                other_player_id,
                offer_items=[{"type": "AGREEMENT", "subtype": "OPEN_BORDERS"}],
                request_items=[{"type": "AGREEMENT", "subtype": "OPEN_BORDERS"}],
            )
        is_war = action.upper().endswith("_WAR") and action.upper().startswith(
            "DECLARE_"
        )
        pact_partners: list[tuple[int, str, bool]] = []
        if is_war:
            # Read before the declaration: the game may end the pacts with it.
            try:
                pact_partners = parse_defensive_pacts(
                    await self.conn.execute_write(
                        build_defensive_pacts_query(other_player_id)
                    )
                )
            except Exception:
                log.debug("Defensive pact check failed", exc_info=True)
        lua = lq.build_send_diplo_action(other_player_id, action.upper())
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)

        if result.startswith("Error"):
            return result
        if action in VERIFIED_DIPLO_ACTIONS:
            result = await self._verify_diplo_action(other_player_id, action, lines)
        if is_war and any(line.startswith("WARN:WAR_UNCERTAIN") for line in lines):
            if await self._war_state_confirmed(other_player_id):
                result = (
                    f"WAR_DECLARED|{action.upper()} on player {other_player_id}; "
                    "now at war (confirmed on re-check)"
                )
        third_party = [name for _, name, ours in pact_partners if not ours]
        if third_party:
            result += (
                f"\nWarning: player {other_player_id} has defensive pacts with "
                f"{', '.join(third_party)}; they may join this war."
            )
        if any(ours for _, _, ours in pact_partners):
            result += (
                f"\nWarning: we have a defensive pact with player {other_player_id}; "
                "it may end with this war."
            )
        if is_war:
            # War session left open for ~8s so the leader animation plays.
            # Background task will close session + dismiss DiplomacyActionView.
            self.cancel_war_cleanup()
            self._war_cleanup_player = other_player_id
            self._war_cleanup_task = asyncio.create_task(
                self._cleanup_war_diplomacy(other_player_id)
            )
        else:
            await self._close_diplomacy_view_after(other_player_id)

        return result

    async def _verify_diplo_action(
        self, other_player_id: int, action: str, send_lines: list[str]
    ) -> str:
        """Read the state back once the engine has committed; the send's own reads are stale."""
        pre = parse_diplo_state(send_lines, "PRE")
        name = pre.name if pre is not None else f"player {other_player_id}"
        if pre is None:
            return diplo_action_verdict(action, name, None, None)
        await asyncio.sleep(_DIPLO_VERIFY_S)
        try:
            post = parse_diplo_state(
                await self.conn.execute_write(build_diplo_state_read(other_player_id)),
                "STATE",
            )
        except Exception:
            log.debug("Diplomacy state re-read failed", exc_info=True)
            post = None
        return diplo_action_verdict(action, name, pre, post)

    async def _war_state_confirmed(self, other_player_id: int) -> bool:
        """Poll IsAtWarWith a few times; the engine can lag a declaration by a moment."""
        for _ in range(_WAR_CONFIRM_TRIES):
            await asyncio.sleep(_WAR_CONFIRM_STEP_S)
            lines = await self.conn.execute_write(
                lq.build_check_war_state(other_player_id)
            )
            if any(line.strip() == "AT_WAR" for line in lines):
                return True
        return False

    async def _cleanup_war_diplomacy(self, other_player_id: int) -> None:
        """Background: dismiss war declaration diplomacy view after animation.

        Two-phase cleanup (must be separate Lua calls — the engine fires
        OnDiplomacySessionClosed asynchronously so the view needs a frame
        to transition from CONVERSATION_MODE to OVERVIEW_MODE):
        1. CloseSession — view transitions to OVERVIEW_MODE
        2. close_diplomacy_view: runs the view's own Close()

        Never runs UI-state Lua once end_turn has been requested; end_turn
        also cancels this task and closes the view itself before requesting.
        """
        await asyncio.sleep(8)
        try:
            if await self._end_turn_in_flight():
                return
            # Phase 1: close session → view goes to OVERVIEW_MODE
            lua1 = lq.build_war_close_session(other_player_id)
            await self.conn.execute_write(lua1)

            # Let engine process OnDiplomacySessionClosed
            await asyncio.sleep(1)

            if await self._end_turn_in_flight():
                return
            # Phase 2: close the OVERVIEW_MODE view
            await self.close_diplomacy_view()
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning("War diplomacy cleanup failed: %s", e)

    def cancel_war_cleanup(self) -> bool:
        """Cancel a pending war-declaration cleanup task; True if one was pending."""
        task = self._war_cleanup_task
        self._war_cleanup_task = None
        if task is not None and not task.done():
            task.cancel()
            return True
        return False

    async def finish_war_cleanup(self) -> None:
        """Run a pending war cleanup's session close now (for end_turn).

        Cancels the delayed task and closes the war session inline, then waits
        for the view to settle. The caller closes the view afterwards.
        """
        player = self._war_cleanup_player
        self._war_cleanup_player = None
        if not self.cancel_war_cleanup() or player is None:
            return
        await self.conn.execute_write(lq.build_war_close_session(player))
        await asyncio.sleep(1)

    # ------------------------------------------------------------------
    # Trade deal methods (InGame context)
    # ------------------------------------------------------------------

    async def get_deal_options(self, other_player_id: int) -> lq.DealOptions:
        lua = lq.build_deal_options_query(other_player_id)
        lines = await self.conn.execute_write(lua)
        return lq.parse_deal_options_response(lines)

    async def get_pending_deals(self) -> list[lq.PendingDeal]:
        lua = lq.build_pending_deals_query()
        lines = await self.conn.execute_write(lua)
        return lq.parse_pending_deals_response(lines)

    async def respond_to_deal(self, other_player_id: int, accept: bool) -> str:
        from civ_mcp import trade_flow

        refusal = await trade_flow.deal_refusal(self, other_player_id)
        if refusal:
            return refusal
        base = (
            await trade_flow.incoming_baseline(self, other_player_id)
            if accept
            else None
        )
        lua = lq.build_respond_to_deal(other_player_id, accept)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)
        if result.startswith("Error"):
            return result
        await self._close_diplomacy_view_after(other_player_id)
        if base is None or not accept:
            return result
        if await trade_flow.accept_confirmed(self, other_player_id, base):
            return result
        name = result.partition("|")[2] or f"player {other_player_id}"
        return (
            f"UNCONFIRMED|Accept sent to {name}, but the deal's enactment was not "
            "confirmed in time. Check gold, resources and diplomacy before relying on it."
        )

    async def propose_trade(
        self,
        other_player_id: int,
        offer_items: list[dict],
        request_items: list[dict],
        allow_last_copy: bool = False,
    ) -> str:
        from civ_mcp import trade_flow

        return await trade_flow.propose_trade(
            self, other_player_id, offer_items, request_items, allow_last_copy
        )

    async def test_trade(
        self,
        other_player_id: int,
        offer_items: list[dict],
        request_items: list[dict],
    ) -> str:
        from civ_mcp import trade_flow

        return await trade_flow.test_trade(
            self, other_player_id, offer_items, request_items
        )

    def arm_diplomacy_watch(self, gen: str) -> None:
        """Start trusting CSV evidence: a trade call is starting in Lua state ``gen``.

        Rows already in the log are ignored; only what the game writes from
        now on can count, and only while the same Lua state is running.
        """
        self._diplo_gen = gen or None
        self._diplo_log.mark()

    def disarm_diplomacy_watch(self) -> None:
        """Forget CSV evidence (a game load, restart or launch happened)."""
        self._diplo_gen = None
        self._diplo_log.mark()

    async def pending_ai_statements(self) -> list[PendingStatement]:
        """AI statements toward us that the log shows queued and never processed.

        Current-turn rows only, and only ones that can belong to this game
        session (see ``_stuck_statements``). [] when the log is unreadable or
        the check is switched off. Never raises.
        """
        if os.environ.get("CIV_MCP_SKIP_DIPLOMACY_QUEUE_CHECK"):
            return []
        try:
            check = lq.parse_diplo_queue_check(
                await self.conn.execute_write(lq.build_diplo_queue_check())
            )
            if check is None:
                return []
            return await self._stuck_statements(check)
        except Exception:
            log.debug("Pending statement check failed", exc_info=True)
            return []

    async def _stuck_statements(self, check: lq.QueueCheck) -> list[PendingStatement]:
        """Pending AI statements for this check, from the rows that may count.

        Armed (same Lua state as the trade call that marked the log): rows
        written since the mark. Never marked in this process, but the Lua
        state already has the trade recorder (a trade call ran in this game
        session, maybe from an earlier process): the current turn's rows
        anywhere in the log, but only when the game itself backs them up for
        that AI (an open session with it, or a pending deal with it; both are
        per-player reads). HasQueuedSession is global and names no player, so it
        never corroborates. The log keeps rows across loads, so an old row alone
        only warns. After a load
        (disarm) nothing earlier counts.
        """
        armed = self._diplo_gen is not None and check.gen == self._diplo_gen
        if armed:
            return self._diplo_log.pending_ai_statements(check.player, check.turn)
        if self._diplo_log.ever_marked or not check.gen:
            return []
        rows = self._diplo_log.pending_ai_statements(
            check.player, check.turn, whole=True
        )
        if not rows:
            return []
        for player in sorted({r.from_player for r in rows}):
            try:
                lines = await self.conn.execute_write(lq.build_trade_diag(player))
            except Exception:
                log.debug("Pending reply corroboration failed", exc_info=True)
                continue
            diag = next((l for l in lines if l.startswith("DIAG|")), "")
            fields = dict(f.split("=", 1) for f in diag[5:].split() if "=" in f)
            sid = fields.get("session", "-1").lstrip("-")
            if fields.get("pending_deal") == "true" or (
                sid.isdigit() and int(fields["session"]) >= 0
            ):
                return rows
        log.warning(
            "DiplomacyManager.csv shows a pending reply this turn (%s) but the game "
            "shows no open session or pending deal with that AI; treating it as "
            "stale and not blocking",
            describe_pending(rows),
        )
        return []

    async def diplomacy_queue_risk(self) -> QueueRisk | None:
        """Evidence that an AI diplomacy request or reply is stuck toward us, or None.

        A queued session only counts while none of our sessions is open (it
        waits behind an open one) and only if it persists for ~2s, since the
        game promotes a normal queue itself. Never raises;
        ``CIV_MCP_SKIP_DIPLOMACY_QUEUE_CHECK`` turns it off.

        ``blocking`` means end_turn should refuse. That needs the engine's
        own HasQueuedSession to say true, or an AI statement the log shows
        queued and never processed (a reply that stays pending hangs the AI
        turn, open session or not). Other CSV evidence is only a warning: the
        log keeps rows across loads and restarts, so it is counted only for
        rows written since a trade call armed the watch, in the same Lua
        state, on the current turn.
        """
        if os.environ.get("CIV_MCP_SKIP_DIPLOMACY_QUEUE_CHECK"):
            return None
        try:
            check = None
            csv_rows: list = []
            stmt_rows: list[PendingStatement] = []
            for i in range(_QUEUE_SETTLE_POLLS):
                check = lq.parse_diplo_queue_check(
                    await self.conn.execute_write(lq.build_diplo_queue_check())
                )
                if check is None:
                    return None
                armed = self._diplo_gen is not None and check.gen == self._diplo_gen
                stmt_rows = await self._stuck_statements(check)
                if check.open_sessions > 0 and not stmt_rows:
                    return None
                csv_rows = (
                    self._diplo_log.unprocessed_requests(check.player, check.turn)
                    if armed and check.open_sessions == 0
                    else []
                )
                if check.queued is not True and not csv_rows and not stmt_rows:
                    return None
                if i < _QUEUE_SETTLE_POLLS - 1:
                    await asyncio.sleep(_QUEUE_SETTLE_S)
            assert check is not None
            evidence = []
            if check.queued is True:
                evidence.append("DiplomacyManager.HasQueuedSession is true")
            for row in csv_rows:
                evidence.append(
                    f"DiplomacyManager.csv shows an unprocessed {row.statement} "
                    f"request from player {row.from_player} on turn {row.turn}"
                )
            for st in stmt_rows:
                evidence.append(
                    f"DiplomacyManager.csv shows player {st.from_player}'s "
                    f"{st.statement} {st.subtype}/{st.response} statement on turn "
                    f"{st.turn} was queued and never processed"
                )
            if stmt_rows and check.queued is not True and not csv_rows:
                text = (
                    "an AI diplomacy reply toward us was queued and never processed "
                    "and will hang the AI turn (" + "; ".join(evidence) + "). "
                    "Its diplomacy session was left open on purpose; closing it "
                    "would orphan the reply. Give the game a moment, answer it in "
                    "the diplomacy screen, or reload the last autosave before "
                    "ending the turn"
                )
            else:
                text = (
                    "an AI diplomacy request is queued toward us and will hang the AI "
                    "turn (" + "; ".join(evidence) + "); reload the last autosave "
                    "before ending the turn"
                )
            blocking = check.queued is True or bool(stmt_rows)
            return QueueRisk(text, blocking, bool(stmt_rows))
        except Exception:
            log.debug("Queued diplomacy check failed", exc_info=True)
            return None

    async def propose_peace(self, other_player_id: int) -> str:
        from civ_mcp import trade_flow

        # The checks send nothing; only a passing check starts the paced flow.
        lines = await self.conn.execute_write(
            lq.build_propose_peace_check(other_player_id)
        )
        if "OK:CHECKED" not in lines:
            return _action_result(lines)
        return await trade_flow.propose_peace(self, other_player_id)

    async def form_alliance(self, other_player_id: int, alliance_type: str) -> str:
        from civ_mcp import trade_flow

        # The checks send nothing; only a passing check starts the paced flow.
        lines = await self.conn.execute_write(
            lq.build_form_alliance(other_player_id, alliance_type.upper())
        )
        if "OK:CHECKED" not in lines:
            return _action_result(lines)
        return await trade_flow.form_alliance(
            self, other_player_id, alliance_type.upper()
        )

    # ------------------------------------------------------------------
    # Policy methods (InGame context)
    # ------------------------------------------------------------------

    async def get_policies(self) -> lq.GovernmentStatus:
        lua = lq.build_policies_query()
        lines = await self.conn.execute_write(lua)
        return lq.parse_policies_response(lines)

    async def set_policies(self, assignments: dict[int, str]) -> str:
        lua = lq.build_set_policies(assignments)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)
        if not result.startswith("Error"):
            # Post-verify: RequestPolicyChanges can silently no-op (e.g. during era transitions)
            status = await self.get_policies()
            slot_map = {s.slot_index: s.current_policy for s in status.slots}
            mismatches = []
            for idx, pol in assignments.items():
                expected = None if pol.upper() == "NONE" else pol
                actual = slot_map.get(idx)
                if actual != expected:
                    wanted = "EMPTY" if expected is None else pol
                    got = actual or "EMPTY"
                    mismatches.append(f"slot {idx} (wanted {wanted}, got {got})")
            if mismatches:
                result += (
                    f"\nWARN:SILENT_FAILURE: engine rejected {', '.join(mismatches)}. "
                )
                # The game ignores policy changes while a leader screen is open.
                try:
                    sessions = await self.get_diplomacy_sessions()
                except Exception:
                    log.debug("Diplomacy session check failed", exc_info=True)
                    sessions = []
                if sessions:
                    who = ", ".join(
                        f"{s.other_leader_name} of {s.other_civ_name} "
                        f"(player {s.other_player_id})"
                        for s in sessions
                    )
                    result += (
                        f"A diplomacy screen is open with {who}, and the game ignores "
                        "policy changes until it is answered. Use "
                        "respond_to_diplomacy, then call set_policies again."
                    )
                else:
                    result += "Try a different policy or retry next turn."
        return result

    # ------------------------------------------------------------------
    # Governor methods (InGame context)
    # ------------------------------------------------------------------

    async def get_governors(self) -> lq.GovernorStatus:
        lua = lq.build_governors_query()
        lines = await self.conn.execute_write(lua)
        return lq.parse_governors_response(lines)

    async def appoint_governor(self, governor_type: str) -> str:
        lua = lq.build_appoint_governor(governor_type)
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    async def _governor_city_id(self, city_id: int | str, player_id: int | None) -> int:
        """Our city id (names as resolve_city_id), or a city-state's city id.

        A city-state's cities are listed first, so a name or a numeric id must
        match one of them (ValueError otherwise).
        """
        if player_id is None:
            return await self.resolve_city_id(city_id)
        lines = await self.conn.execute_write(
            lq.build_city_names_query(owner=player_id)
        )
        return resolve_city_in(
            city_id,
            lq.parse_city_names(lines),
            f"Player {player_id}'s cities",
        )

    async def assign_governor(
        self, governor_type: str, city_id: int | str, player_id: int | None = None
    ) -> str:
        cid = await self._governor_city_id(city_id, player_id)
        lua = lq.build_assign_governor(governor_type, cid, player_id)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)
        if not result.startswith("ASSIGNED|"):
            return result  # error, or NOT_APPOINTED from the Lua check
        detail = result[len("ASSIGNED|") :]
        # The request is queued (UI.RequestPlayerOperation), so read the city back
        state = None
        for _ in range(6):
            await asyncio.sleep(0.3)
            check = await self.conn.execute_write(
                lq.build_assign_governor_check(governor_type, cid, player_id)
            )
            state = lq.parse_assigned_to(check)
            if state is not None and state[0]:
                return result
        if state is None:
            return (
                f"Error: ASSIGN_UNVERIFIED|Could not read back {detail}. "
                "Check get_governors before retrying."
            )
        return (
            f"Error: ASSIGN_FAILED|{detail} did not take effect; the game reports "
            f"the governor's city as {state[1]}. Check get_governors and retry."
        )

    async def promote_governor(self, governor_type: str, promotion_type: str) -> str:
        # Both are also interpolated into the verification Lua below
        lq.lua_ident(governor_type, "governor_type")
        lq.lua_ident(promotion_type, "promotion_type")
        lua = lq.build_promote_governor(governor_type, promotion_type)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)
        if "PROMOTED" in result:
            # Verify promotion actually applied (RequestPlayerOperation is async)
            verify = await self.conn.execute_write(
                f"local me = Game.GetLocalPlayer(); "
                f"local pGovs = Players[me]:GetGovernors(); "
                f'local gov = GameInfo.Governors["{governor_type}"]; '
                f'local promo = GameInfo.GovernorPromotions["{promotion_type}"]; '
                f"if gov and promo then "
                f"  local g = pGovs:GetGovernor(gov.Hash); "
                f"  if g and g:HasPromotion(promo.Index) then "
                f'    print("VERIFIED") '
                f"  else "
                f'    print("ERR:PROMOTION_FAILED|{promotion_type} was not applied") '
                f"  end "
                f"else "
                f'  print("ERR:LOOKUP_FAILED") '
                f"end; "
                f'print("{lq.SENTINEL}")'
            )
            if any("ERR:" in l for l in verify):
                return _action_result(verify)
        return result

    # ------------------------------------------------------------------
    # Promotion methods
    # ------------------------------------------------------------------

    async def get_unit_promotions(self, unit_id: int) -> lq.UnitPromotionStatus:
        unit_index = unit_id % 65536
        lua = lq.build_unit_promotions_query(unit_index)
        lines = await self.conn.execute_write(lua)
        return lq.parse_unit_promotions_response(lines)

    async def promote_unit(self, unit_id: int, promotion_type: str) -> str:
        """Promote through the game's own PROMOTE command and verify it applied.

        The command is queued, so the result is read back in later calls: the
        promotion must be present and the unit level (or next-level XP) must
        have advanced. A promotion without a level-up is what GameCore
        SetPromotion used to leave behind.
        """
        unit_index = unit_id % 65536
        lua = lq.build_promote_unit(unit_index, promotion_type)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)
        if result.startswith("Error"):
            return result
        before = lq.parse_promote_requested(result)
        if before is None:
            return f"Error: PROMOTE_UNKNOWN|Unexpected response: {result}"
        level0, next0, _had, dmg0, name = before

        state = None
        for _ in range(6):
            await asyncio.sleep(0.3)
            state_lines = await self.conn.execute_write(
                lq.build_unit_promotion_state(unit_index, promotion_type)
            )
            state = lq.parse_unit_promotion_state(state_lines)
            if state is None:
                continue
            has, level, next_xp, dmg = state
            if has and (level > level0 or next_xp > next0):
                return (
                    f"PROMOTED|{name}|level:{level0}->{level}"
                    f"|next_xp:{next0}->{next_xp}|damage:{dmg0}->{dmg}"
                )
        if state is None:
            return f"Error: PROMOTION_NOT_VERIFIED|Could not read unit {unit_id} after the request"
        has, level, next_xp, dmg = state
        return (
            f"Error: PROMOTION_NOT_APPLIED|{name} requested but the game did not apply it "
            f"(has:{str(has).lower()} level:{level0}->{level} next_xp:{next0}->{next_xp})"
        )

    # ------------------------------------------------------------------
    # City-state / Envoy methods (InGame context)
    # ------------------------------------------------------------------

    async def get_city_states(self) -> lq.EnvoyStatus:
        lua = lq.build_city_states_query()
        lines = await self.conn.execute_write(lua)
        return lq.parse_city_states_response(lines)

    async def send_envoy(self, city_state_player_id: int) -> str:
        lua = lq.build_send_envoy(city_state_player_id)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)
        if result.startswith("OK:ENVOY_SENT"):
            # Verify token actually decremented (async race condition workaround)
            await asyncio.sleep(0.1)
            try:
                verify_lines = await self.conn.execute_write(
                    f"local me = Game.GetLocalPlayer(); "
                    f"print(Players[me]:GetInfluence():GetTokensToGive()); "
                    f'print("{lq.SENTINEL}")'
                )
                if verify_lines and verify_lines[0].strip().lstrip("-").isdigit():
                    actual = int(verify_lines[0].strip())
                    result += f" (verified remaining: {actual})"
            except Exception:
                log.debug("Envoy verification failed", exc_info=True)
        return result

    # ------------------------------------------------------------------
    # Pantheon methods (InGame context)
    # ------------------------------------------------------------------

    async def get_pantheon_status(self) -> lq.PantheonStatus:
        lua = lq.build_pantheon_status_query()
        lines = await self.conn.execute_write(lua)
        return lq.parse_pantheon_status_response(lines)

    async def choose_pantheon(self, belief_type: str) -> str:
        lua = lq.build_choose_pantheon(belief_type)
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    # ------------------------------------------------------------------
    # Religion founding methods (InGame context)
    # ------------------------------------------------------------------

    async def get_religion_founding_status(self) -> lq.ReligionFoundingStatus:
        lua = lq.build_religion_beliefs_query()
        lines = await self.conn.execute_write(lua)
        return lq.parse_religion_beliefs_response(lines)

    async def found_religion(
        self, religion_type: str, follower_belief: str, founder_belief: str
    ) -> str:
        lua = lq.build_found_religion(religion_type, follower_belief, founder_belief)
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    # ------------------------------------------------------------------
    # Unit upgrade methods (InGame context)
    # ------------------------------------------------------------------

    async def check_unit_upgrade(self, unit_id: int) -> str:
        unit_index = unit_id % 65536
        lua = lq.build_unit_upgrade_query(unit_index)
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    async def upgrade_unit(self, unit_id: int) -> str:
        unit_index = unit_id % 65536
        # Strategic cost of the upgrade target and our stock. The game still decides the order;
        # this line says what it needs, so a refusal for lack of a resource is clear.
        strategic = ""
        try:
            res = lq.parse_upgrade_resource(
                await self.conn.execute_write(
                    lq.build_upgrade_resource_query(unit_index)
                )
            )
            if res is not None and res[2] > 0:
                strategic = f"|strategic:{res[2]} {res[1]} for {res[0]} (game data), stock {res[3]}"
        except Exception:
            log.debug("Upgrade resource read failed", exc_info=True)
        lua = lq.build_upgrade_unit(unit_index)
        lines = await self.conn.execute_write(lua)
        result = _action_result(lines)
        before = lq.parse_upgrade_before(lines)
        if result.startswith("Error:"):
            return result + strategic
        if not result.startswith("UPGRADED|") or before is None:
            return result
        x, y, old_id, up_type, same_type_before = before
        # The upgraded unit comes back with a new id on the same tile
        new = None
        waited = 0.0
        while True:
            try:
                units = lq.parse_upgraded_units(
                    await self.conn.execute_write(
                        lq.build_upgrade_readback(x, y, up_type)
                    )
                )
                fresh = [u for u in units if u[0] not in same_type_before]
                if fresh:
                    new = fresh[0]
                    break
            except Exception as e:
                log.debug("Upgrade readback failed: %s", e)
            if waited >= _ATTACK_POLL_MAX:
                break
            await asyncio.sleep(_ATTACK_POLL_STEP)
            waited += _ATTACK_POLL_STEP
        if new is None:
            return (
                f"{result}{strategic}|new unit not found on ({x},{y}) yet; re-read get_units "
                f"(old id {old_id})"
            )
        return f"{result}{strategic}|new_id:{new[0]}|moves:{new[1]}"

    # ------------------------------------------------------------------
    # Dedications / Commemorations
    # ------------------------------------------------------------------

    async def get_dedications(self) -> lq.DedicationStatus:
        lua = lq.build_dedications_query()
        lines = await self.conn.execute_write(lua)
        return lq.parse_dedications_response(lines)

    async def choose_dedication(self, dedication_index: int) -> str:
        lua = lq.build_choose_dedication(dedication_index)
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    # ------------------------------------------------------------------
    # District / wonder advisor (with per-turn budget)
    # ------------------------------------------------------------------

    # Pathological loops (Gemini Pro's 1,567 calls in one turn) motivate a
    # per-turn budget. Opus averages 2-4 advisor calls/turn so 20 leaves
    # 5x headroom for legitimate exploration.
    ADVISOR_BUDGET_SOFT = 10
    ADVISOR_BUDGET_HARD = 20

    def _advisor_budget_check(self) -> tuple[str | None, str | None]:
        """Check advisor budget. Returns (hard_error, soft_warning).

        - hard_error: short-circuit string if budget exceeded (caller returns it)
        - soft_warning: string to prepend to the result, or None
        """
        # Increment unconditionally — the hard-cap path stays sticky until
        # the end-of-turn reset, and reporting the true call count is more
        # honest for logs and telemetry.
        self._advisor_calls_this_turn += 1
        n = self._advisor_calls_this_turn
        if n > self.ADVISOR_BUDGET_HARD:
            return (
                f"ERR:ADVISOR_BUDGET_EXCEEDED|You have made {n} advisor calls "
                f"this turn (limit {self.ADVISOR_BUDGET_HARD}). The advisors "
                f"rank placements; they are not for brute-forcing every "
                f"wonder or district. Make a decision with the information "
                f"you already have, skip this step, or end your turn. Budget "
                f"resets next turn.",
                None,
            )
        if n >= self.ADVISOR_BUDGET_SOFT:
            return (
                None,
                f"ADVISOR BUDGET WARNING: {n}/{self.ADVISOR_BUDGET_HARD} "
                f"advisor calls this turn. Consolidate your queries — the "
                f"advisors rank placements, not iterate through options.",
            )
        return None, None

    async def get_district_advisor(
        self, city_id: int, district_type: str
    ) -> list[lq.DistrictPlacement] | str:
        """Returns placements list, or an error string if placement is impossible.

        Placeable tiles come first. Tiles the engine refuses for now follow with
        blocked_reason set; callers must not treat those as placeable.
        """
        hard_err, soft_warn = self._advisor_budget_check()
        if hard_err:
            return hard_err
        lua = lq.build_district_advisor_query(city_id, district_type)
        lines = await self.conn.execute_write(lua)
        # Check for error bail lines (parser only looks for DPLOT| and silently
        # discards errors, losing the actual reason for failure)
        for line in lines:
            if line.startswith("ERR:"):
                return line  # propagate the specific error to the agent
        # Warning only attaches to the success path — error-string returns
        # bypass the server wrapper's narration branch and would otherwise
        # leave a stale warning for the next advisor call.
        self._advisor_budget_warning = soft_warn
        return lq.parse_district_advisor_response(lines)

    async def get_wonder_advisor(
        self, city_id: int, wonder_name: str
    ) -> list[lq.WonderPlacement] | str:
        """Returns placements list, or an error string if budget exceeded."""
        hard_err, soft_warn = self._advisor_budget_check()
        if hard_err:
            return hard_err
        lua = lq.build_wonder_advisor_query(city_id, wonder_name)
        lines = await self.conn.execute_write(lua)
        # Warning only attaches to the success path (same reason as above)
        self._advisor_budget_warning = soft_warn
        return lq.parse_wonder_advisor_response(lines)

    # ------------------------------------------------------------------
    # Tile purchase methods (InGame context)
    # ------------------------------------------------------------------

    async def get_purchasable_tiles(self, city_id: int) -> list[lq.PurchasableTile]:
        lua = lq.build_purchasable_tiles_query(city_id)
        lines = await self.conn.execute_write(lua)
        return lq.parse_purchasable_tiles_response(lines)

    async def purchase_tile(self, city_id: int, x: int, y: int) -> str:
        lua = lq.build_purchase_tile(city_id, x, y)
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    async def get_swappable_tiles(self, city_id: int) -> list[lq.SwappableTile]:
        lines = await self.conn.execute_write(lq.build_swap_tile_targets(city_id))
        for line in lines:
            if line.startswith("ERR:"):
                raise ValueError(line[4:])
        return lq.parse_swappable_tiles(lines)

    async def swap_tile(self, city_id: int, x: int, y: int) -> str:
        """Move one of our tiles to this city and verify the owner changed.

        The command is queued, so the owner is read back in later calls.
        """
        lines = await self.conn.execute_write(lq.build_swap_tile(city_id, x, y))
        result = _action_result(lines)
        if result.startswith("Error"):
            return result
        parts = result.split("|")
        if parts[0] != "SWAP_REQUESTED" or len(parts) < 3:
            return f"Error: SWAP_UNKNOWN|Unexpected response: {result}"
        before, target = parts[1], "|".join(parts[2:])
        want = city_id % 65536
        owner = None
        for _ in range(6):
            await asyncio.sleep(0.3)
            owner = lq.parse_tile_owner(
                await self.conn.execute_write(lq.build_tile_owner_query(x, y))
            )
            # -1 means no city owns it; a real id may carry the high bits too
            if owner is not None and owner[0] >= 0 and owner[0] % 65536 == want:
                return f"SWAPPED|({x},{y})|{before}->{owner[1] or target}"
        now = owner[1] if owner is not None else "unknown"
        return (
            f"Error: SWAP_NOT_APPLIED|({x},{y}) is still owned by {now} "
            f"(requested {before}->{target})"
        )

    async def get_tile_swap_audit(self) -> list[lq.TileSwapAuditRow]:
        lines = await self.conn.execute_write(lq.build_tile_swap_audit_query())
        return lq.parse_tile_swap_audit(lines)

    async def get_empire_levers(self) -> lq.EmpireLevers:
        """Policy cards, governments and amenities, with what each is worth."""
        lines = await self.conn.execute_write(
            lq.build_levers_query(), timeout=lq.LEVERS_TIMEOUT
        )
        levers = lq.parse_levers_response(lines)
        if levers is None:
            raise ValueError("empire levers scan did not finish")
        return levers

    # ------------------------------------------------------------------
    # Government change (InGame context)
    # ------------------------------------------------------------------

    async def change_government(self, government_type: str) -> str:
        lua = lq.build_change_government(government_type)
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    # ------------------------------------------------------------------
    # Great People (InGame context)
    # ------------------------------------------------------------------

    async def get_great_people(self) -> list[lq.GreatPersonInfo]:
        lua = lq.build_great_people_query()
        lines = await self.conn.execute_write(lua)
        return lq.parse_great_people_response(lines)

    async def get_owned_great_people(self) -> list["OwnedGreatPerson"]:
        from civ_mcp.lua.great_people import (
            build_owned_great_people_query,
            parse_owned_great_people_response,
        )

        lines = await self.conn.execute_write(build_owned_great_people_query())
        return parse_owned_great_people_response(lines)

    async def get_gp_advisor(self, unit_index: int) -> lq.GPAdvisorResult | None:
        lua = lq.build_gp_advisor_query(unit_index)
        lines = await self.conn.execute_write(lua)
        return lq.parse_gp_advisor_response(lines)

    async def recruit_great_person(self, individual_id: int) -> str:
        lua = lq.build_recruit_great_person(individual_id)
        lines = await self.conn.execute_write(lua)
        return lines[0] if lines else "No response"

    async def patronize_great_person(
        self, individual_id: int, yield_type: str = "YIELD_GOLD"
    ) -> str:
        lua = lq.build_patronize_great_person(individual_id, yield_type)
        lines = await self.conn.execute_write(lua)
        return lines[0] if lines else "No response"

    async def get_religion_status(self) -> lq.ReligionStatus:
        lines = await self.conn.execute_write(lq.build_religion_status_query())
        return lq.parse_religion_status_response(lines)

    async def reject_great_person(self, individual_id: int) -> str:
        lua = lq.build_reject_great_person(individual_id)
        lines = await self.conn.execute_write(lua)
        return lines[0] if lines else "No response"

    # ------------------------------------------------------------------
    # Trade route methods (InGame context)
    # ------------------------------------------------------------------

    async def get_trade_routes(self) -> lq.TradeRouteStatus:
        lua = lq.build_trade_routes_query()
        lines = await self.conn.execute_write(
            lua
        )  # InGame context (GetOutgoingRoutes is InGame-only)
        return lq.parse_trade_routes_response(lines)

    async def route_trader_protection(self) -> tuple[set[int], bool]:
        """Trader ids on a trade route, and whether to protect every Trader.

        A failed or partial read gives (set(), True): no Trader is skipped until the
        read works again.
        """
        try:
            lines = await self.conn.execute_write(lq.build_route_trader_ids())
            return lq.parse_route_trader_ids(lines), False
        except Exception:
            log.warning(
                "Trade route read failed; leaving every Trader alone", exc_info=True
            )
            return set(), True

    async def get_trade_destinations(self, unit_index: int) -> lq.TradeDestinations:
        lua = lq.build_trade_destinations_query(unit_index)
        lines = await self.conn.execute_write(lua)
        return lq.parse_trade_destinations_response(lines)

    async def make_trade_route(
        self, unit_index: int, target_x: int, target_y: int
    ) -> str:
        lua = lq.build_make_trade_route(unit_index, target_x, target_y)
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    # ------------------------------------------------------------------
    # Great Person activation (InGame context)
    # ------------------------------------------------------------------

    async def activate_great_person(self, unit_index: int) -> str:
        lua = lq.build_activate_great_person(unit_index)
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    async def spread_religion(self, unit_index: int, allow_last: bool = False) -> str:
        lua = lq.build_spread_religion(unit_index, allow_last)
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    async def remove_heresy(self, unit_index: int) -> str:
        """Inquisitor removes heresy; reports the city's religion counts before and after."""
        lines = await self.conn.execute_write(lq.build_remove_heresy(unit_index))
        result = _action_result(lines)
        if not result.startswith("HERESY_REMOVAL|"):
            return result
        _, label, city, before, ux, uy = result.split("|")
        msg = f"{label} removed heresy in {city}. Followers before: {before}."
        try:
            await asyncio.sleep(1.0)
            after = [
                l
                for l in await self.conn.execute_write(
                    lq.build_city_religion_counts(int(ux), int(uy))
                )
                if l.startswith("CITYREL|")
            ]
            parts = after[0].split("|") if after else []
            if len(parts) >= 3:
                msg += f" After: {parts[2]} (the game may apply it at turn end)."
        except Exception:
            log.debug("Heresy readback failed", exc_info=True)
        return msg

    async def launch_inquisition(self, unit_index: int) -> str:
        lines = await self.conn.execute_write(lq.build_launch_inquisition(unit_index))
        return _action_result(lines)

    async def pillage_unit(self, unit_index: int) -> str:
        """Pillage the improvement or district on the unit's tile, then read back what changed."""
        lines = await self.conn.execute_write(lq.build_pillage_unit(unit_index))
        result = _action_result(lines)
        sent = (
            lq.parse_pillage_sent(result)
            if result.startswith("PILLAGE_SENT|")
            else None
        )
        if sent is None:
            return result
        after = None
        for _ in range(4):
            await asyncio.sleep(0.25)
            try:
                after = lq.parse_pillage_state(
                    await self.conn.execute_write(
                        lq.build_pillage_readback(unit_index, sent["x"], sent["y"])
                    )
                )
            except Exception:
                log.debug("Pillage readback failed", exc_info=True)
                after = None
            if after and (
                after["imp_pillaged"] != sent["imp_pillaged"]
                or after["district_pillaged"] != sent["district_pillaged"]
                or not after["alive"]
            ):
                break
        head = f"Pillage ordered on {sent['target']} at ({sent['x']},{sent['y']})."
        if after is None:
            return (
                f"{head} The pillage could not be read back; re-read get_units and the tile "
                f"before counting it. Accepted, not verified."
            )
        if not after["alive"]:
            return f"{head} The unit is gone after the order (check get_units)."
        pillaged = []
        if after["imp_pillaged"] and not sent["imp_pillaged"]:
            pillaged.append("improvement")
        if after["district_pillaged"] and not sent["district_pillaged"]:
            pillaged.append("district")
        if pillaged:
            verdict = f"PILLAGED: {' and '.join(pillaged)}."
        else:
            verdict = (
                "ACCEPTED BUT NOT PILLAGED: the game's check passed and the order was sent, "
                "but the tile still reads unpillaged after ~1s (a Holy Site did this in game 2, "
                "T38; check the tile in the game before retrying)."
            )
        parts = [
            head,
            verdict,
            f"HP {sent['hp']:.0f}/{sent['max_hp']:.0f} -> {after['hp']:.0f}/{after['max_hp']:.0f}",
            f"moves {sent['moves']:.0f} -> {after['moves']:.0f}",
            f"gold {after['gold'] - sent['gold']:+.1f}",
            f"faith {after['faith'] - sent['faith']:+.1f}",
            f"science {after['science'] - sent['science']:+.1f} (current research)",
        ]
        return " | ".join(parts)

    async def condemn_heretic(
        self, unit_index: int, target_x: int, target_y: int
    ) -> str:
        """A military unit on (x, y) condemns the rival religious unit there, then checks it is gone."""
        lines = await self.conn.execute_write(
            lq.build_condemn_heretic(unit_index, target_x, target_y)
        )
        result = _action_result(lines)
        if not result.startswith("CONDEMN_SENT|"):
            return result
        parts = result.split("|")
        if len(parts) != 6:
            return result
        _, uname, label, hname, owner, hid = parts
        gone = False
        for _ in range(4):
            await asyncio.sleep(0.25)
            try:
                state = await self.conn.execute_write(
                    lq.build_condemn_readback(int(owner), int(hid), target_x, target_y)
                )
            except Exception:
                log.debug("Condemn readback failed", exc_info=True)
                break
            if any(l == "CONDEMN_STATE|0" for l in state):
                gone = True
                break
        if gone:
            return (
                f"CONDEMNED: {uname} condemned {label} ({hname}, owner {owner}) at "
                f"({target_x},{target_y}); the religious unit is gone."
            )
        return (
            f"CONDEMN ACCEPTED BUT {hname} still on ({target_x},{target_y}) after ~1s "
            f"(owner {owner}). Re-read get_units before counting it as dead."
        )

    # ------------------------------------------------------------------
    # Barbarian Clans camp commands (InGame context)
    # ------------------------------------------------------------------

    async def treat_clan_camp(self, unit_index: int, disperse: bool) -> str:
        """Disperse or raid the barbarian camp under a military unit, then read the result back."""
        lines = await self.conn.execute_write(
            lq.build_clan_camp_command(unit_index, disperse)
        )
        result = _action_result(lines)
        sent = lq.parse_clan_sent(result) if result.startswith("CLAN_SENT|") else None
        if sent is None:
            return result
        after = None
        for _ in range(4):
            await asyncio.sleep(0.25)
            try:
                after = lq.parse_clan_state(
                    await self.conn.execute_write(
                        lq.build_clan_camp_readback(sent["x"], sent["y"])
                    )
                )
            except Exception:
                log.debug("Clan camp readback failed", exc_info=True)
                after = None
                break
            if after is None:
                continue
            changed = (
                (not after["camp"]) if disperse else (after["gold"] != sent["gold"])
            )
            if changed:
                break
        head = f"{sent['unit']} at ({sent['x']},{sent['y']})."
        if after is None:
            return (
                f"{head} The camp could not be read back; re-check the tile before counting it. "
                f"Accepted, not verified."
            )
        gold = (
            f"Gold {sent['gold']:.2f} -> {after['gold']:.2f} "
            f"({after['gold'] - sent['gold']:+.2f})."
        )
        if disperse:
            if after["camp"]:
                verdict = "ACCEPTED BUT THE CAMP IS STILL THERE after ~1s; re-check the tile before counting it."
            else:
                verdict = "CAMP DISPERSED."
        else:
            camp = "camp still there" if after["camp"] else "camp gone"
            if after["gold"] != sent["gold"]:
                verdict = f"RAIDED, {camp}."
            else:
                verdict = f"ACCEPTED BUT NO GOLD CHANGE after ~1s ({camp})."
        return f"{head} {verdict} {gold}"

    # ------------------------------------------------------------------
    # Trader teleport (InGame context)
    # ------------------------------------------------------------------

    async def teleport_to_city(
        self, unit_index: int, target_x: int, target_y: int
    ) -> str:
        lua = lq.build_teleport_to_city(unit_index, target_x, target_y)
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    # ------------------------------------------------------------------
    # World Congress (InGame context)
    # ------------------------------------------------------------------

    async def get_world_congress(self) -> lq.WorldCongressStatus:
        lua = lq.build_world_congress_query()
        lines = await self.conn.execute_write(lua)
        status = lq.parse_world_congress_response(lines)
        # Rival favor only matters for the vote that is coming or open. It is
        # optional sizing, so a failure must not fail the status (the end_turn gate
        # would then skip its check).
        if status.is_in_session or status.turns_until_next == 0:
            try:
                status.rival_favor = lq.parse_wc_rival_favor(
                    await self.conn.execute_write(lq.build_wc_rival_favor_query())
                )
            except Exception:
                log.warning("World Congress rival favor query failed", exc_info=True)
        return status

    async def vote_world_congress(
        self, resolution_hash: int, option: int, target_index: int, num_votes: int
    ) -> str:
        lua = lq.build_congress_vote(resolution_hash, option, target_index, num_votes)
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    async def submit_congress(self) -> str:
        lua = lq.build_congress_submit()
        lines = await self.conn.execute_write(lua)
        return _action_result(lines)

    async def queue_wc_votes(self, votes: list[dict]) -> str:
        """Store agent voting preferences and register WC event handler.

        If the session is already in progress the handler would never fire,
        so the votes are cast right away instead. During a session, a hash that
        names a last-session row (IsNew false) is refused and nothing is
        registered. Before a session that row is accepted with a warning, since
        the gate needs a handler registered before the session opens.
        """
        lines = await self.conn.execute_write(lq.build_register_wc_voter(votes=votes))
        refused, stale, unmatched = lq.parse_wc_vote_check(lines)
        if refused:
            names = "; ".join(f"resolution {h} ({n})" for h, n in refused)
            verb = "is" if len(refused) == 1 else "are"
            return (
                f"Refused: {names} {verb} last session's result (IsNew=false), not on "
                "the coming agenda. Read get_world_congress again once the session's "
                "agenda is out."
            )
        result = _action_result(lines)
        if result.startswith("Error"):
            return result
        # An explicit queue in session may re-vote if our earlier submit never resolved it
        now = await self.cast_wc_votes_now(allow_recast=True)
        if now.startswith("WC_VOTES_CAST"):
            result = (
                f"{now} (the session was already in progress, so the votes were "
                "cast now and the congress resumed)"
            )
        elif now == "WC_NO_MATCH":
            result = (
                f"{result}\nNothing was cast: none of the queued hashes is on this "
                "session's agenda. The session is still open: read get_world_congress "
                "and call queue_wc_votes again with this session's hashes."
            )
        elif now.startswith("WC_BAD_TARGET"):
            parts = now.split("|")[1:]
            pairs = ", ".join(
                f"resolution {h} target {v!r}" for h, v in zip(parts[::2], parts[1::2])
            )
            result = (
                f"{result}\nNothing was cast: unknown target for {pairs}. Use the "
                "[target=N] number get_world_congress shows (player id for player "
                "targets, 0-based index otherwise). The session is still open: call "
                "queue_wc_votes again."
            )
        elif now == "WC_SPECIAL_SESSION":
            result = (
                f"{result}\nNote: a special session (proposals) is in progress; "
                "queued resolution votes don't cover it."
            )
        warnings = [
            f"Warning: resolution {h} ({n}) is last session's row; the vote only counts "
            "if the same resolution is on the new agenda."
            for h, n in stale
        ] + [
            f"Warning: resolution hash {h} is on no current resolution, so its vote is ignored."
            for h in unmatched
        ]
        return "\n".join([result, *warnings])

    async def vote_special_session(
        self, votes: list[dict], confirm_war: bool = False, submit: bool = True
    ) -> str:
        """Vote on special-session (emergency) proposals, then read back.

        votes: [{"sender": id, "target": id, "votes": signed int}]. Hostile
        emergencies refuse an up vote unless confirm_war is set.
        """
        parsed = lq.normalize_special_votes(votes)
        lua = lq.build_special_session_vote(parsed, confirm_war, submit)
        turn_before = await self._read_turn_quiet() if submit else None
        result = _action_result(await self.conn.execute_write(lua))
        if not result.startswith("SPECIAL_VOTES|"):
            return result
        parts = result.split("|")
        props, cost, before = int(parts[1]), int(parts[2]), int(parts[3])
        count = sum(abs(n) for _, _, n in parsed)
        msg = (
            f"Special session: sent {count} vote(s) on {props} proposal(s), "
            f"expected cost {cost} favor (favor before: {before})."
        )
        if not submit:
            return msg + " Not submitted yet; call again with submit=True to finish."
        self._special_resumed = True
        await asyncio.sleep(1.0)
        try:
            state = lq.parse_special_session_state(
                await self.conn.execute_write(lq.build_special_session_state())
            )
        except Exception:
            log.debug("Special session readback failed", exc_info=True)
            state = None
        msg += " Submitted and resumed the congress (ACTION_ENDTURN)."
        if state is None:
            return msg + " Readback failed; check get_world_congress."
        spent = before - state["favor"]
        msg += f" Favor now {state['favor']} (spent {spent})."
        if spent != cost:
            msg += (
                f" Note: expected cost was {cost}; the game may charge when the "
                "session resolves, or not have applied every vote. Re-check favor "
                "after the turn."
            )
        blocker = state["blocker"].replace("ENDTURN_BLOCKING_", "")
        if state["session_blocked"]:
            msg += (
                " WARNING: the World Congress session blocker is still up; the game "
                "may not have taken the votes. Check get_world_congress."
            )
        elif blocker:
            msg += f" First end-turn blocker now: {blocker}."
        else:
            msg += " No end-turn blocker remains."
        if state.get("scan_failed"):
            msg += (
                " Note: the blocker scan failed, so this used the first-blocker "
                "API only; confirm with get_world_congress."
            )
        turn_now = state["turn"]
        ending = not state["session_blocked"] and not blocker
        if turn_before is None:
            turn_before = turn_now
        # The ACTION_ENDTURN finishes the turn once no blocker is left, and the AI
        # turns can take a while; wait for the turn to settle before reporting it.
        if ending and turn_now <= turn_before:
            for _ in range(30):
                await asyncio.sleep(1.5)
                seen = await self._read_turn_quiet()
                if seen is not None and seen > turn_before:
                    turn_now = seen
                    break
        if turn_now > turn_before:
            return (
                f"{msg} Turn advanced to {turn_now}; the special session ended "
                f"turn {turn_before}. Play turn {turn_now} before calling end_turn."
            )
        if ending:
            return (
                f"{msg} Turn {turn_now}. ACTION_ENDTURN was sent with nothing "
                "blocking, so the game may still be ending this turn. Check "
                "get_game_overview for the turn; if it moved on, play the new "
                "turn before calling end_turn."
            )
        return msg + f" Turn {turn_now}. Call end_turn() to continue."

    async def _read_turn_quiet(self) -> int | None:
        """Current game turn via a GameCore read, or None if unreadable."""
        try:
            lines = await self.conn.execute_read(
                'print(Game.GetCurrentGameTurn()); print("---END---")'
            )
            return int(lines[0]) if lines else None
        except Exception:
            return None

    async def _end_turn_in_flight(self) -> bool:
        """True while our ACTION_ENDTURN has not advanced the turn yet.

        Read-only: the flag stays set for end_turn, which reports the transition
        and clears it. An unknown turn number counts as in flight.
        """
        if not self._pending_end_turn:
            return False
        sent_from = self._pending_end_turn_from
        live = await self._read_turn_quiet()
        if sent_from is None or live is None:
            return True
        return live <= sent_from

    async def now_turn_line(self) -> str:
        """Turn line for replies from calls that can advance the turn."""
        turn = await self._read_turn_quiet()
        return f"Now turn {turn}" if turn is not None else "Now turn unknown"

    async def cast_wc_votes_now(self, allow_recast: bool = False) -> str:
        """Cast queued World Congress votes if a session is open right now.

        Returns ``WC_VOTES_CAST|resolutions|favor_spent[|proposals_yes:N]`` or one of
        WC_ALREADY_VOTED, WC_NO_VOTER, WC_NOT_IN_PROGRESS, WC_SPECIAL_SESSION,
        WC_NO_MATCH (queued hashes match no resolution), or
        ``WC_BAD_TARGET|hash|value[|hash|value...]`` (a target is not on its
        resolution). In the last two nothing was cast and the session is still open.
        allow_recast: vote again when we already voted but the session is still open.
        """
        lines = await self.conn.execute_write(lq.build_cast_wc_votes_now(allow_recast))
        bad = [
            line[len("WC_BAD_TARGET|") :]
            for line in lines
            if line.startswith("WC_BAD_TARGET|")
        ]
        if bad:
            return "WC_BAD_TARGET|" + "|".join(bad)
        for line in lines:
            if line.startswith("OK:WC_VOTES_CAST"):
                return line[3:]
            if line in (
                "WC_ALREADY_VOTED",
                "WC_NO_VOTER",
                "WC_NOT_IN_PROGRESS",
                "WC_SPECIAL_SESSION",
                "WC_NO_MATCH",
            ):
                return line
        return _action_result(lines)

    async def wc_session_state(self) -> tuple[bool, bool] | None:
        """(in the regular session stage, we voted this turn), or None if unreadable."""
        try:
            lines = await self.conn.execute_write(lq.build_wc_session_probe())
        except Exception:
            log.debug("WC session state probe failed", exc_info=True)
            return None
        for line in lines:
            if line.startswith("WC_SESSION_STATE|"):
                parts = line.split("|")
                if len(parts) == 3:
                    return parts[1] == "1", parts[2] == "1"
        return None

    async def resume_world_congress(self) -> None:
        """Send ACTION_ENDTURN to move a voted session on (the popup's OnAccept does this)."""
        await self.conn.execute_write(lq.build_wc_resume())

    # ------------------------------------------------------------------
    # City yield focus (InGame context)
    # ------------------------------------------------------------------

    async def set_city_focus(self, city_id: int, focus: str) -> str:
        """Set favored yields (comma list or "default") and verify by readback.

        The commands are queued, so the state is read back in later calls. An
        empty, error or partial readback is never treated as success.
        """
        wanted = set(lq.parse_focus_list(focus))
        lines = await self.conn.execute_write(lq.build_set_yield_focus(city_id, focus))
        result = _action_result(lines)
        if result.startswith("Error"):
            return result
        if not result.startswith(("FOCUS_SET|", "FOCUS_CLEARED|")):
            return f"Error: FOCUS_UNKNOWN|Unexpected response: {result}"
        state = None
        for _ in range(6):
            await asyncio.sleep(0.3)
            state = lq.parse_yield_focus(
                await self.conn.execute_write(lq.build_city_yield_focus_query(city_id))
            )
            if state is not None and state[0] == wanted and (wanted or not state[1]):
                return result
        if state is None:
            return "Error: FOCUS_NOT_VERIFIED|Could not read the city's focus after the request"
        shown = ",".join(sorted(state[0])) or "none"
        return (
            f"Error: FOCUS_NOT_APPLIED|favored is now {shown} "
            f"(wanted {','.join(sorted(wanted)) or 'none'}); try again"
        )

    async def lock_tile(self, city_id: int, x: int, y: int, lock: bool = True) -> str:
        """Lock or unlock a tile (idempotent) and verify the desired state.

        The Lua reads the state first and only sends the MANAGE toggle when a
        change is needed, so a replayed chunk after a reconnect re-checks the
        state instead of toggling blindly.
        """
        lines = await self.conn.execute_write(lq.build_lock_tile(city_id, x, y, lock))
        result = _action_result(lines)
        if result.startswith("Error"):
            return result
        before = lq.parse_lock_requested(result)
        if before is None:
            return f"Error: LOCK_UNKNOWN|Unexpected response: {result}"
        requested, n0, l0, food0 = before
        if not requested:
            return (
                f"NOOP|({x},{y})|already {'locked' if lock else 'unlocked'}"
                f"|food:{food0:+.1f}"
            )
        state = None
        for _ in range(6):
            await asyncio.sleep(0.3)
            state = lq.parse_tile_citizen_state(
                await self.conn.execute_write(
                    lq.build_tile_citizen_state(city_id, x, y)
                )
            )
            if state is None:
                continue
            n1, l1, food1 = state
            if (n1 > 0 and l1 > 0) if lock else l1 == 0:
                return (
                    f"{'LOCKED' if lock else 'UNLOCKED'}|({x},{y})|worked:{str(n1 > 0).lower()} "
                    f"locked:{str(l1 > 0).lower()}|food:{food0:+.1f}->{food1:+.1f}"
                )
        if state is None:
            return (
                f"Error: LOCK_NOT_VERIFIED|({x},{y}) is no longer in the city's "
                "manageable tile list after the request"
            )
        return (
            f"Error: LOCK_NOT_APPLIED|({x},{y}) citizens:{state[0]} locked:{state[1]} "
            f"(wanted {'locked' if lock else 'unlocked'}; before {n0}/{l0})"
        )

    async def get_citizen_audit(
        self, city_id: int | None = None
    ) -> list[lq.CitizenAudit]:
        lines = await self.conn.execute_write(lq.build_citizen_audit_query(city_id))
        return lq.parse_citizen_audit(lines)

    # ------------------------------------------------------------------
    # Notifications
    # ------------------------------------------------------------------

    async def get_notifications(self) -> list[lq.GameNotification]:
        lua = lq.build_notifications_query()
        lines = await self.conn.execute_write(lua)
        return lq.parse_notifications_response(lines)

    # ------------------------------------------------------------------
    # Snapshot-diff for turn event detection
    # ------------------------------------------------------------------

    async def _take_snapshot(
        self, overview: lq.GameOverview | None = None
    ) -> lq.TurnSnapshot:
        """Capture current game state for diffing."""
        if overview is None:
            ov_lines = await self.conn.execute_write(lq.build_overview_query())
            overview = lq.parse_overview_response(ov_lines)

        unit_lines = await self.conn.execute_read(lq.build_units_query())
        units = lq.parse_units_response(unit_lines)

        city_lines = await self.conn.execute_write(lq.build_cities_query())
        cities, _ = lq.parse_cities_response(city_lines)

        try:
            stk_lines = await self.conn.execute_write(lq.build_stockpile_query())
            stockpiles = lq.parse_stockpile_response(stk_lines)
        except Exception:
            log.debug("Stockpile query failed", exc_info=True)
            stockpiles = []

        nukes = None
        try:
            nukes = await self.get_nuke_watch()
        except Exception:
            log.debug("Nuke watch query failed", exc_info=True)
        if nuke_watch_valid(nukes):
            self._nuke_baseline = nukes
        else:
            # A failed scan is never current data nor a baseline.
            nukes = None

        return lq.TurnSnapshot(
            turn=overview.turn,
            units={u.unit_id: u for u in units},
            cities={
                c.city_id: lq.CitySnapshot(
                    city_id=c.city_id,
                    name=c.name,
                    population=c.population,
                    currently_building=c.currently_building,
                    food_surplus=c.food_surplus,
                    turns_to_grow=c.turns_to_grow,
                    loyalty=c.loyalty,
                    loyalty_per_turn=c.loyalty_per_turn,
                    x=c.x,
                    y=c.y,
                    intact=_intact_items(c),
                    pillaged=frozenset(c.pillaged_buildings)
                    | frozenset(c.pillaged_districts),
                )
                for c in cities
            },
            current_research=overview.current_research,
            current_civic=overview.current_civic,
            stockpiles=stockpiles,
            nukes=nukes,
        )

    @staticmethod
    def _diff_snapshots(
        before: lq.TurnSnapshot,
        after: lq.TurnSnapshot,
        threats: list[lq.ThreatInfo] | None = None,
        production_touched: set[int] | frozenset[int] = frozenset(),
    ) -> list[lq.TurnEvent]:
        """Compare two snapshots and generate events."""
        events: list[lq.TurnEvent] = []
        merged_claimed: set[int] = set()

        # --- Unit events ---
        merged_units: list[lq.UnitInfo] = []
        for uid, ub in before.units.items():
            recycled = reused_by(ub, after.units.get(uid))
            if uid not in after.units or recycled:
                if (
                    merged_survivor(ub, before.units, after.units, merged_claimed)
                    is not None
                ):
                    merged_units.append(ub)
                    events.append(
                        lq.TurnEvent(
                            priority=3,
                            category="unit",
                            message=f"Your {ub.name} ({ub.unit_type}) at ({ub.x},{ub.y}) merged into a corps/army.",
                        )
                    )
                    continue
                if recycled:
                    ua = after.units[uid]
                    where = f"({ub.x},{ub.y})"
                    if (ua.x, ua.y) == (ub.x, ub.y):
                        events.append(
                            lq.TurnEvent(
                                priority=3,
                                category="unit",
                                message=f"Your {ub.name} #{uid} at {where} was replaced by {ua.name} on the same tile (upgrade or id reuse).",
                            )
                        )
                    else:
                        events.append(
                            lq.TurnEvent(
                                priority=1,
                                category="unit",
                                message=f"Your {ub.name} #{uid} at {where} was lost (id reused by {ua.name}): likely killed.",
                            )
                        )
                    continue
                if used_last_charge(ub):
                    where = f"({ub.x},{ub.y})"
                    if threats is not None and hostile_near(
                        ub, [(t.x, t.y) for t in threats]
                    ):
                        prio = 1
                        msg = f"Your {ub.name} ({ub.unit_type}) vanished at {where} with a hostile unit within 2 tiles: likely killed or captured."
                    else:
                        prio = 3
                        msg = f"Your {ub.name} ({ub.unit_type}) at {where} is gone with its last charge: used up, or lost to theological combat."
                    events.append(
                        lq.TurnEvent(priority=prio, category="unit", message=msg)
                    )
                    continue
                if ub.unit_type == "UNIT_SETTLER":
                    city = next(
                        (
                            c
                            for c in (*after.cities.values(), *before.cities.values())
                            if (c.x, c.y) == (ub.x, ub.y)
                        ),
                        None,
                    )
                    if city is not None:
                        events.append(
                            lq.TurnEvent(
                                priority=3,
                                category="unit",
                                message=f"Your {ub.name} ({ub.unit_type}) founded {city.name} at ({ub.x},{ub.y}).",
                            )
                        )
                        continue
                if 0 < ub.build_charges <= 1 and ub.unit_type in _CHARGE_BUILDERS:
                    # A spent last charge and a loss look the same in the diff
                    # (the scan only sees currently visible units).
                    where = f"({ub.x},{ub.y})"
                    if threats is None:
                        prio = 2
                        msg = f"Your {ub.name} ({ub.unit_type}) vanished at {where} (likely used its last charge; verify it was not captured or killed)."
                    elif any(_hex_distance(ub.x, ub.y, t.x, t.y) <= 2 for t in threats):
                        prio = 1
                        msg = f"Your {ub.name} ({ub.unit_type}) vanished at {where} with a hostile unit within 2 tiles: likely killed or captured."
                    else:
                        prio = 3
                        msg = f"Your {ub.name} ({ub.unit_type}) vanished at {where} (likely used its last charge; no hostile nearby)."
                    events.append(
                        lq.TurnEvent(priority=prio, category="unit", message=msg)
                    )
                    continue
                events.append(
                    lq.TurnEvent(
                        priority=1,
                        category="unit",
                        message=f"Your {ub.name} ({ub.unit_type}) was killed! Last seen at ({ub.x},{ub.y}).",
                    )
                )
            else:
                ua = after.units[uid]
                dmg = ub.health - ua.health
                if dmg > 0:
                    events.append(
                        lq.TurnEvent(
                            priority=2,
                            category="unit",
                            message=f"Your {ua.name} ({ua.unit_type}) took {dmg} damage! HP: {ua.health}/{ua.max_health} at ({ua.x},{ua.y}).",
                        )
                    )
                elif dmg < 0:
                    events.append(
                        lq.TurnEvent(
                            priority=3,
                            category="unit",
                            message=f"Your {ua.name} ({ua.unit_type}) healed {-dmg} HP. HP: {ua.health}/{ua.max_health}.",
                        )
                    )

        for uid, ua in after.units.items():
            if uid not in before.units:
                events.append(
                    lq.TurnEvent(
                        priority=3,
                        category="unit",
                        message=f"New unit: {ua.name} ({ua.unit_type}) at ({ua.x},{ua.y}).",
                    )
                )

        for ctype, b_n, a_n, lost in unexplained_losses(
            before.units, after.units, merged_units
        ):
            events.append(
                lq.TurnEvent(
                    priority=2,
                    category="unit",
                    message=f"Military count: {ctype} {b_n} -> {a_n}, {lost} lost with no upgrade or merge to explain it.",
                )
            )

        # --- City events ---
        for cid, cb in before.cities.items():
            if cid not in after.cities:
                events.append(
                    lq.TurnEvent(
                        priority=1,
                        category="city",
                        message=f"City {cb.name} was lost!",
                    )
                )
            else:
                ca = after.cities[cid]
                if ca.population > cb.population:
                    events.append(
                        lq.TurnEvent(
                            priority=3,
                            category="city",
                            message=f"{ca.name} grew to population {ca.population}.",
                        )
                    )
                now = ca.currently_building
                if now in ("NONE", "nothing"):
                    now = "nothing"
                elif now == "CORRUPTED_QUEUE":
                    now = "nothing (queue invalidated - set new production)"
                # A queue change alone proves nothing: the player may have swapped
                # the item. A building or district counts only once it is there.
                for item in sorted(ca.intact - cb.intact):
                    if item in cb.pillaged:
                        verb = "repaired"
                    else:
                        verb = "finished building"
                    events.append(
                        lq.TurnEvent(
                            priority=2,
                            category="city",
                            message=f"{ca.name} {verb} {item}. Now: {now}.",
                        )
                    )
                # Projects leave no mark on the city, so only the queue shows them.
                # Skipped when we changed this city's production during the turn.
                if (
                    cb.currently_building.startswith("PROJECT_")
                    and ca.currently_building != cb.currently_building
                    and cid not in production_touched
                ):
                    events.append(
                        lq.TurnEvent(
                            priority=2,
                            category="city",
                            message=f"{ca.name} finished building {cb.currently_building}. Now: {now}.",
                        )
                    )

        for cid, ca in after.cities.items():
            if cid not in before.cities:
                events.append(
                    lq.TurnEvent(
                        priority=2,
                        category="city",
                        message=f"New city founded: {ca.name}!",
                    )
                )

        # --- Research/civic events ---
        if (
            before.current_research != "None"
            and after.current_research != before.current_research
        ):
            events.append(
                lq.TurnEvent(
                    priority=2,
                    category="research",
                    message=f"Research complete: {before.current_research}! Now: {after.current_research}.",
                )
            )

        if (
            before.current_civic != "None"
            and after.current_civic != before.current_civic
        ):
            events.append(
                lq.TurnEvent(
                    priority=2,
                    category="civic",
                    message=f"Civic complete: {before.current_civic}! Now: {after.current_civic}.",
                )
            )

        # --- Stockpile events ---
        before_stk = {s.name: s for s in before.stockpiles}
        after_stk = {s.name: s for s in after.stockpiles}
        for name, sa in after_stk.items():
            sb = before_stk.get(name)
            if sb and sb.amount > 0 and sa.amount == 0:
                net = sa.per_turn - sa.demand + sa.imported
                events.append(
                    lq.TurnEvent(
                        priority=2,
                        category="resources",
                        message=f"DEPLETED: {name} stockpile hit 0 ({net:+d}/t) — units requiring {name} may be disbanded.",
                    )
                )

        events.sort(key=lambda e: e.priority)
        return events

    @staticmethod
    def _build_turn_report(
        turn_before: int,
        turn_after: int,
        events: list[lq.TurnEvent],
        notifications: list[lq.GameNotification],
        stockpiles: list[lq.ResourceStockpile] | None = None,
        score: int | None = None,
    ) -> str:
        """Format turn events and notifications into a scannable report."""
        header = f"Turn {turn_before} -> {turn_after}"
        if score is not None:
            header += f" | Score: {score}"
        lines = [header]

        if stockpiles:
            visible = [
                s for s in stockpiles if s.amount > 0 or s.per_turn > 0 or s.demand > 0
            ]
            if visible:
                parts = []
                for s in visible:
                    if s.cap <= 0:
                        # No stockpile economy before Gathering Storm
                        parts.append(f"{s.name} {s.amount}")
                        continue
                    net = s.per_turn - s.demand + s.imported
                    parts.append(f"{s.name} {s.amount}/{s.cap} ({net:+d}/t)")
                lines.append(f"Resources: {', '.join(parts)}")

        if events:
            lines.append("")
            lines.append("== Events ==")
            icons = {1: "!!!", 2: ">>", 3: "--"}
            for e in events:
                icon = icons.get(e.priority, "--")
                lines.append(f"  {icon} {e.message}")

        # Use the enriched is_action_required field from the parser
        action_required = [n for n in notifications if n.is_action_required]
        # Only show informational notifications from the last 2 turns — older ones
        # are stale (e.g. "Wonder Completed" from 3 turns ago) and clutter the report.
        recent_cutoff = (turn_after or 0) - 2
        info_notifs = [
            n
            for n in notifications
            if not n.is_action_required and n.turn >= recent_cutoff
        ]

        if action_required:
            lines.append("")
            lines.append("== Action Required ==")
            for n in action_required:
                hint = f"  -> Use: {n.resolution_hint}" if n.resolution_hint else ""
                lines.append(f"  * {n.message}{hint}")

        if info_notifs:
            lines.append("")
            lines.append("== Notifications ==")
            for n in info_notifs:
                lines.append(f"  - {n.message}")

        return "\n".join(lines)

    # ------------------------------------------------------------------
    # Turn management
    # ------------------------------------------------------------------

    async def end_turn(self) -> str:
        """End the turn with snapshot-diff event detection."""
        from civ_mcp.end_turn import execute_end_turn

        return await execute_end_turn(self)

    async def close_diplomacy_view(self) -> str:
        """Close (or recover) the diplomacy screen so its engine lock is released."""
        from civ_mcp.game_lifecycle import close_diplomacy_view

        return await close_diplomacy_view(self.conn, self._reply_pending)

    async def _reply_pending(self) -> bool:
        """True while an AI reply is queued unprocessed (nothing may be closed)."""
        return bool(await self.pending_ai_statements())

    async def _await_session_gone(
        self, player: int, own_only: bool = False, session_id: int | None = None
    ) -> str:
        """Poll until our session with ``player`` is gone.

        Returns "closed", "foreign", "pending" or "open". "foreign" means a
        session with a different id than ``session_id`` is open (the AI
        replaced ours); it is never closed here. "pending" means an AI reply
        is queued unprocessed, so no further CloseSession was issued. Only an explicit SESSION_CLOSED counts as
        closed; an empty or unreadable reply is retried and finally "open".
        CloseSession is applied asynchronously, and one issued in the same
        Lua chunk as RequestSession can be lost (seen live after test_trade).
        If the session is still open after ~1.5s, CloseSession is re-issued
        once in a fresh call (never a session we did not start); gives up
        after ~3s.
        """
        reclosed = False
        waited = 0.0
        while True:
            lines = await self.conn.execute_write(
                lq.build_check_diplomacy_session_state(player)
            )
            if any(l == "SESSION_CLOSED" for l in lines):
                return "closed"
            open_line = next((l for l in lines if l.startswith("SESSION_OPEN|")), "")
            parts = open_line.split("|")
            if (
                session_id is not None
                and len(parts) > 1
                and parts[1].lstrip("-").isdigit()
            ):
                if int(parts[1]) != session_id:
                    return "foreign"
            if waited >= _SESSION_WAIT_S:
                return "open"
            if not reclosed and waited >= _SESSION_RECLOSE_S:
                reclosed = True
                # A reply that arrived while the close was settling must not
                # be orphaned by a second CloseSession.
                if await self.pending_ai_statements():
                    return "pending"
                log.info(
                    "Session with player %d still open; re-issuing CloseSession", player
                )
                # Ownership and id are checked in the same chunk as the close.
                await self.conn.execute_write(
                    lq.build_close_own_session(player, session_id)
                )
            await asyncio.sleep(_SESSION_POLL_S)
            waited += _SESSION_POLL_S

    async def _wait_session_closed(
        self, player: int, own_only: bool = False, session_id: int | None = None
    ) -> bool:
        """True once our session with ``player`` is verifiably gone."""
        return await self._await_session_gone(player, own_only, session_id) == "closed"

    async def _finish_trade_session(
        self, player: int, close_view: bool = True, session_id: int | None = None
    ) -> str | None:
        """Guarantee a trade call leaves no session or working deal behind.

        Waits for our session to close (re-issuing CloseSession for it only),
        clears our outgoing working deal (retried a few times, inline), and
        checks the session once more. Returns None when both are verified,
        otherwise a warning that says what is left and whether anything will
        retry. A session of the AI's that replaced ours is left alone, with
        no deal clear and no view close. A queued, unprocessed AI reply is
        re-checked before every close retry, deal clear and view close; when
        one shows up nothing more is touched. Never raises.
        """
        session_gone = False
        try:
            state = "open"
            for _ in range(2):
                state = await self._await_session_gone(player, True, session_id)
                if state != "open":
                    break
            session_gone = state == "closed"
            if state == "pending":
                return await self._pending_reply_warning(player)
            if state == "foreign":
                log.warning("A session from player %d replaced ours; left open", player)
                return _TRADE_FOREIGN_WARNING.format(player)
            if state != "closed":
                log.error(
                    "Trade session with player %d could not be closed; "
                    "end_turn will retry",
                    player,
                )
                return _TRADE_SESSION_WARNING.format(player)
            cleared = False
            for attempt in range(_CLEAR_ATTEMPTS):
                if await self.pending_ai_statements():
                    return await self._pending_reply_warning(player)
                try:
                    lines = await self.conn.execute_write(
                        lq.build_clear_trade_deal(player)
                    )
                except Exception:
                    log.warning("Working deal clear call failed", exc_info=True)
                    lines = []
                if any(l == "TRADE_CLEANED|CLOSED" for l in lines):
                    cleared = True
                    break
                if any(l == "TRADE_CLEANED|OPEN" for l in lines):
                    return _TRADE_FOREIGN_WARNING.format(player)
                await asyncio.sleep(_SESSION_POLL_S)
            if not cleared:
                log.error("Working deal with player %d could not be cleared", player)
                return _TRADE_CLEAR_WARNING.format(player)
            if close_view:
                if await self.pending_ai_statements():
                    return await self._pending_reply_warning(player)
                return await self._close_diplomacy_view_after(
                    player, session_id=session_id
                )
            return None
        except Exception:
            log.warning("Trade session cleanup failed", exc_info=True)
            warn = _TRADE_CLEAR_WARNING if session_gone else _TRADE_SESSION_WARNING
            return warn.format(player)

    async def close_own_sessions(self) -> list[int]:
        """Close diplomacy sessions we opened and verify they are gone.

        AI-initiated sessions are left alone, and nothing is closed while an AI
        statement is still queued unprocessed (closing would orphan it).
        Returns the players whose session we closed; never raises. The scan
        only lists the sessions; each close is its own call, preceded by a
        fresh check for a queued AI reply, and the sweep stops at the first one.
        """
        if await self.pending_ai_statements():
            log.warning("Own session sweep skipped: an AI statement is still pending")
            return []
        try:
            lines = await self.conn.execute_write(lq.build_list_own_sessions())
        except Exception:
            log.warning("Own diplomacy session scan failed", exc_info=True)
            return []
        found = [
            (int(parts[1]), int(parts[2]) if parts[2].lstrip("-").isdigit() else None)
            for parts in (l.split("|") for l in lines if l.startswith("OWN_SESSION|"))
            if len(parts) > 2 and parts[1].isdigit()
        ]
        closed: list[int] = []
        for player, sid in found:
            if await self.pending_ai_statements():
                log.warning("Own session sweep stopped: an AI statement is pending")
                break
            log.warning("Closing leftover diplomacy session with player %d", player)
            try:
                await self.conn.execute_write(lq.build_close_own_session(player, sid))
            except Exception:
                log.warning("Own session close call failed", exc_info=True)
                continue
            closed.append(player)
            result = await self._finish_trade_session(player, close_view=False)
            if result is not None and result.startswith(_PENDING_WARNING_PREFIX):
                break
        return closed

    async def _pending_reply_warning(self, player: int) -> str:
        rows = await self.pending_ai_statements()
        return _TRADE_PENDING_WARNING.format(player, describe_pending(rows))

    async def _close_diplomacy_view_after(
        self, player: int, delay: float = 0.3, session_id: int | None = None
    ) -> str | None:
        """Close the diplomacy screen after a scripted session, never raising.

        Waits for the session with ``player`` to actually end, then gives the
        view a frame or so to react before closing it. Skipped while end_turn
        is in flight: AI turns are processing, and the AI-initiated sessions
        answered then close their own view. A queued AI reply is checked again
        right before the close (it may arrive during the wait or the delay);
        the view is then left up and the pending-reply warning is returned.
        """
        if await self._end_turn_in_flight():
            return None
        try:
            if not await self._wait_session_closed(player, session_id=session_id):
                log.warning(
                    "Diplomacy session with player %d still open after %.1fs; "
                    "diplomacy view left as is",
                    player,
                    _SESSION_WAIT_S,
                )
                return None
            if delay > 0:
                await asyncio.sleep(delay)
            if await self.pending_ai_statements():
                log.warning("Diplomacy view left up: an AI reply is pending")
                return await self._pending_reply_warning(player)
            result = await self.close_diplomacy_view()
            log_diplomacy_view_close(result, "after scripted session")
            if result.startswith("PENDING_REPLY"):
                return await self._pending_reply_warning(player)
        except Exception:
            log.debug("Diplomacy view close failed", exc_info=True)
        return None

    async def dismiss_popup(self, close_diplomacy: bool | None = None) -> str:
        """Dismiss any blocking popup or UI overlay.

        The diplomacy screen is closed too unless end_turn is in flight
        (``close_diplomacy=None``) or the caller says not to.
        """
        from civ_mcp.game_lifecycle import dismiss_popup

        if close_diplomacy is None:
            close_diplomacy = not await self._end_turn_in_flight()
        return await dismiss_popup(
            self.conn, close_diplomacy=close_diplomacy, guard=self._reply_pending
        )

    async def list_saves(self) -> str:
        """List available save files."""
        from civ_mcp.game_lifecycle import list_saves

        return await list_saves(self.conn)

    async def load_save(self, save_index: int) -> str:
        """Load a save file by index."""
        import time
        from civ_mcp.game_lifecycle import load_save

        result = await load_save(self.conn, save_index)
        if not result.startswith(("Error", "ERR", "FAILED")):
            self._record_save_load(f"index:{save_index}")
            self.disarm_diplomacy_watch()
        return result

    async def load_game_save(self, save_name: str) -> str:
        """Load a save file by name (no list_saves prerequisite)."""
        from civ_mcp.game_lifecycle import load_game_save

        result = await load_game_save(self.conn, save_name)
        if not result.startswith(("Error", "ERR", "FAILED")):
            self._record_save_load(save_name)
            self.disarm_diplomacy_watch()
        return result

    def _record_save_load(self, save_name: str) -> None:
        """Record a successful save load for scumming detection."""
        import time

        ts = time.time()
        turn = self._high_water_turn
        self._save_load_history.append((ts, turn, save_name))
        # Keep bounded
        if len(self._save_load_history) > 50:
            self._save_load_history = self._save_load_history[-50:]
        self.forget_turn_state()

    def forget_turn_state(self) -> None:
        """Drop per-turn records (known and pending unit ids, the builder baseline) after a load or restart."""
        self._known_unit_ids = None
        self._pending_unit_ids = None
        self._snapshot_turn_start = None

    async def execute_lua(self, code: str, context: str = "gamecore") -> str:
        """Escape hatch: run arbitrary Lua code."""
        from civ_mcp.game_lifecycle import execute_lua

        return await execute_lua(self.conn, code, context)


_TRADE_SESSION_WARNING = (
    "\nWARNING: the diplomacy session with player {} could not be closed; "
    "end_turn will try again before ending the turn."
)
_TRADE_CLEAR_WARNING = (
    "\nWARNING: the session with player {} is closed but our leftover working deal "
    "could not be cleared. Nothing retries this automatically; it is normally "
    "harmless, and the next trade call clears it before building its own."
)
_PENDING_WARNING_PREFIX = "\nWARNING: an AI reply"
_TRADE_PENDING_WARNING = (
    "\nWARNING: an AI reply is still queued unprocessed in the game ({1}). The "
    "session with player {0} and our working deal were left as they are, because "
    "closing or clearing now would orphan the reply and hang the AI turn. end_turn "
    "will refuse until it clears: wait a moment, answer it in the diplomacy "
    "screen, or reload the last autosave."
)
_TRADE_FOREIGN_WARNING = (
    "\nWARNING: a diplomacy session started by player {} replaced ours during the "
    "trade. It was left open and untouched; answer it with get_pending_diplomacy."
)
_CLEAR_ATTEMPTS = 3
_SESSION_POLL_S = 0.25
_WAR_CONFIRM_TRIES = 4
_WAR_CONFIRM_STEP_S = 0.5
_DIPLO_VERIFY_S = 1.0
_SESSION_RECLOSE_S = 1.5
_SESSION_WAIT_S = 3.0
_QUEUE_SETTLE_POLLS = 6
_QUEUE_SETTLE_S = 0.4
_TROOPS_WARNING = "WARNING_TOO_MANY_TROOPS_NEAR_ME"
_UNCHECKED_NOTE = (
    "\nNote: statement type not checked "
    "(DiplomacyManager.csv or the turn was unreadable)."
)

_DAV_WARN_PREFIXES = (
    "SESSION_CHECK_FAILED",
    "UNKNOWN",
    "NOT_CLOSED",
    "ERROR",
    "PENDING_REPLY",
)


def log_diplomacy_view_close(result: str, where: str) -> None:
    """Log a close_diplomacy_view result; outcomes that may leave the lock held warn."""
    if result.startswith(_DAV_WARN_PREFIXES):
        log.warning(
            "Diplomacy view close (%s) did not release the view: %s", where, result
        )
    elif not result.startswith("IDLE"):
        log.info("Diplomacy view close (%s): %s", where, result)


def _parse_id_list(text: str, what: str) -> list[int]:
    """Parse a comma/space separated list of ints; empty text gives []."""
    out: list[int] = []
    for tok in re.split(r"[,\s]+", text or ""):
        if not tok:
            continue
        try:
            out.append(int(tok))
        except ValueError:
            raise ValueError(f"{what}: {tok!r} is not an integer unit id") from None
    return out


def _game_reason_text(raw: str) -> str:
    """Game reasons ("; "-joined) with no trailing period on each, for the caller to end."""
    parts = (p.strip().rstrip(".").rstrip() for p in raw.split(";"))
    return "; ".join(p for p in parts if p)


def _action_result(lines: list[str]) -> str:
    """Parse OK:/ERR: prefixed action responses.

    Scans all lines for the first OK:/ERR: prefix, since LuaEvent
    callbacks (e.g. ShowIngameUI → BulkHide debug prints) can inject
    spurious output before the actual result line.
    """
    if not lines:
        return "Action completed (no response)."
    for line in lines:
        if line.startswith("OK:"):
            return line[3:]
        if line.startswith(lq.UNSUPPORTED_PREFIX):
            return f"Error: {line[len(lq.UNSUPPORTED_PREFIX) :]}"
        if line.startswith("ERR:"):
            return f"Error: {line[4:]}"
    # No OK/ERR found — return all lines for debugging
    return "\n".join(lines)


_CHARGE_BUILDERS = frozenset({"UNIT_BUILDER", "UNIT_MILITARY_ENGINEER"})


def _hex_distance(x1: int, y1: int, x2: int, y2: int) -> int:
    """Hex distance on the odd-r offset grid."""

    def cube(x: int, y: int) -> tuple[int, int, int]:
        q = x - (y - (y & 1)) // 2
        return q, y, -q - y

    a, b = cube(x1, y1), cube(x2, y2)
    return max(abs(a[0] - b[0]), abs(a[1] - b[1]), abs(a[2] - b[2]))


# Placeholders the engine adds for space projects (Buildings.xml InternalOnly,
# Projects.xml VisualBuildingType). The project's queue change reports them.
_INTERNAL_BUILDINGS = frozenset(
    {"BUILDING_SMALL_ROCKET", "BUILDING_MEDIUM_ROCKET", "BUILDING_LARGE_ROCKET"}
)


def _intact_items(c: lq.CityInfo) -> frozenset[str]:
    """Buildings and districts the city has and is not pillaged, as type names.

    Unfinished districts are left out. The wonder district is left out too: a
    wonder counts once its BUILDING_ entry is there. Internal placeholders are
    left out (see _INTERNAL_BUILDINGS).
    """
    pillaged = set(c.pillaged_buildings) | set(c.pillaged_districts)
    placed = set(c.incomplete_districts)
    names = [f"BUILDING_{b}" for b in c.buildings]
    names = [n for n in names if n not in _INTERNAL_BUILDINGS]
    names += [
        d.split("@")[0]
        for d in c.districts
        if d not in placed and d.split("@")[0] != "DISTRICT_WONDER"
    ]
    return frozenset(n for n in names if n not in pillaged)


_ATTACK_POLL_STEP = 0.25
_ATTACK_POLL_MAX = 1.0
_DISTRICT_READBACK_TRIES = 6
_DISTRICT_READBACK_STEP_S = 0.3


def _extract_attacker_hp(result: str) -> int | None:
    """Attacker HP before the attack, from the attack result line."""
    m = re.search(r"(?:your|bomber) HP:(\d+)", result)
    return int(m.group(1)) if m else None


def _extract_origin(result: str) -> tuple[int, int] | None:
    m = re.search(r"from:(-?\d+),(-?\d+)", result)
    return (int(m.group(1)), int(m.group(2))) if m else None


def _parse_attacker(
    followup: list[str],
) -> tuple[int, int, tuple[int, int]] | str | None:
    """ATTACKER line -> (hp, max_hp, (x, y)), "gone", or None if not read."""
    for line in followup:
        if line.startswith("ATTACKER|"):
            parts = line.split("|")
            if parts[1] == "GONE":
                return "gone"
            try:
                hp, mx = parts[1].split("/")
                x, y = parts[2].split(",")
                return int(hp), int(mx), (int(x), int(y))
            except (IndexError, ValueError):
                return None
    return None


def _attack_resolved(
    followup: list[str],
    attacker_owner: int,
    pre_enemy_hp: int | None,
    pre_my_hp: int | None,
    origin: tuple[int, int] | None,
    *,
    city_target: bool = False,
) -> bool:
    """True once the followup shows the combat's effect."""
    attacker = _parse_attacker(followup)
    if attacker == "gone":
        return True
    if isinstance(attacker, tuple):
        hp, _, pos = attacker
        if (pre_my_hp is not None and hp != pre_my_hp) or (
            origin is not None and pos != origin
        ):
            return True
    if city_target:
        # An empty city has no units, so the garrison HP moving is the result
        garrison = _extract_city_defense(followup)
        return (
            garrison is not None
            and pre_enemy_hp is not None
            and garrison[2] != pre_enemy_hp
        )
    enemy_units = [
        l
        for l in followup
        if l.startswith("UNIT|") and f"owner:{attacker_owner}" not in l
    ]
    if not enemy_units:
        return True
    post_hp = _extract_post_hp(followup, attacker_owner)
    return pre_enemy_hp is not None and post_hp is not None and post_hp != pre_enemy_hp


def _stopped_short_landed(
    followup: list[str],
    target: tuple[int, int],
    attacker_owner: int,
    *,
    pre_my_hp: int | None,
    pre_enemy_hp: int | None,
    owner_before: int | None,
) -> bool:
    """True once a STOPPED_SHORT move-attack shows its effect.

    Unlike _attack_resolved, a unit that is only off its start tile does not
    count: a mid-path read shows it next to the target with moves left.
    """
    if not followup:
        return False
    attacker = _parse_attacker(followup)
    if attacker == "gone":
        return True
    if isinstance(attacker, tuple):
        hp, _, pos = attacker
        if pos == target or (pre_my_hp is not None and hp != pre_my_hp):
            return True
    if owner_before is not None:
        owner = _extract_city_owner(followup)
        if owner is not None and owner != owner_before:
            return True
        garrison = _extract_city_defense(followup)
        return (
            garrison is not None
            and pre_enemy_hp is not None
            and garrison[2] != pre_enemy_hp
        )
    if pre_enemy_hp is None:
        return False
    enemy_units = [
        l
        for l in followup
        if l.startswith("UNIT|") and f"owner:{attacker_owner}" not in l
    ]
    if not enemy_units:
        return True
    post_hp = _extract_post_hp(followup, attacker_owner)
    return post_hp is not None and post_hp != pre_enemy_hp


def _attacker_status(attacker: tuple[int, int, tuple[int, int]] | str) -> str:
    if isinstance(attacker, str):
        return "|your unit is gone (killed)"
    return f"|your HP now:{attacker[0]}/{attacker[1]}"


def _fill_melee_readback(
    result: str,
    resolved: bool,
    eliminated: bool,
    post_hp: int | None,
    attacker: tuple[int, int, tuple[int, int]] | str | None,
    origin: tuple[int, int] | None,
) -> str:
    """Replace the melee line's '?' placeholders with the polled outcome."""

    def enemy_text(m: re.Match[str]) -> str:
        if eliminated:
            return m.group(1) + "KILLED"
        if resolved and post_hp is not None:
            return f"{m.group(1)}{post_hp}/{m.group(2)}"
        return m.group(1) + "unconfirmed"

    if attacker == "gone":
        mine = "DEAD"
    elif isinstance(attacker, tuple):
        mine = str(attacker[0])
        if origin is not None and attacker[2] != origin:
            mine += f" (moved to {attacker[2][0]},{attacker[2][1]})"
    else:
        mine = "unconfirmed"
    result = re.sub(r"(enemy HP:\d+ -> )\?/(\d+)", enemy_text, result)
    return re.sub(r"(your HP:\d+ -> )\?", lambda m: m.group(1) + mine, result)


def _attacker_text(attacker: tuple[int, int, tuple[int, int]] | str | None) -> str:
    """Our unit's outcome after a ground strike on a district."""
    if attacker is None:
        return "your HP not read"
    if isinstance(attacker, str):
        return "your unit is gone (killed)"
    return f"your HP now {attacker[0]}/{attacker[1]}"


def _describe_district_strike(
    pre: lq.DistrictState,
    post: lq.DistrictState,
    changed: bool,
    attacker_text: str | None = None,
) -> str:
    """Garrison, walls and newly pillaged parts after a strike on a district."""
    parts: list[str] = []
    if pre.garrison[1] > 0:
        parts.append(
            f"garrison {post.garrison[0]}/{post.garrison[1]} "
            f"(was {pre.garrison[0]}/{pre.garrison[1]})"
        )
    if pre.outer[1] > 0:
        parts.append(
            f"walls {post.outer[0]}/{post.outer[1]} (was {pre.outer[0]}/{pre.outer[1]})"
        )
    new = sorted(post.pillaged - pre.pillaged)
    parts.append("pillaged: " + (", ".join(new) if new else "nothing new"))
    if attacker_text is not None:
        parts.append(attacker_text)
    text = "; ".join(parts)
    if not changed:
        text += " (no change seen in ~1s: the strike may have been dropped; re-read get_cities)"
    return text


def _format_attack_followup(lines: list[str], attacker_owner: int = 0) -> str:
    """Format the GameCore follow-up read after an attack.

    Filters out units belonging to ``attacker_owner`` so that after a melee
    kill (where the attacker moves onto the target tile) we don't misreport
    our own unit's HP as the defender's.

    Also includes city wall/garrison HP when attacking a walled city.
    """
    parts = []
    for line in lines:
        if line.startswith("UNIT|"):
            fields = line.split("|")
            if len(fields) >= 4:
                # fields: UNIT|TYPE|hp/max|owner:N
                owner_str = fields[3]  # "owner:N"
                try:
                    owner_id = int(owner_str.split(":")[1])
                except (IndexError, ValueError):
                    owner_id = -1
                label = "(yours) " if owner_id == attacker_owner else ""
                parts.append(f"{label}{fields[1]} {fields[2]}")
            elif len(fields) >= 3:
                parts.append(f"{fields[1]} {fields[2]}")
    city_def = _extract_city_defense(lines)
    if city_def:
        wall_hp, wall_max, gar_hp, gar_max = city_def
        if wall_max > 0:
            parts.append(f"Walls {wall_hp}/{wall_max}")
        if gar_max > 0:
            parts.append(f"City garrison {gar_hp}/{gar_max}")
    if not parts:
        return "Target eliminated"
    return ", ".join(parts)


def _extract_pre_hp(result: str) -> int | None:
    """Extract pre-attack enemy HP from attack result line."""
    import re

    # Ranged/city: pre_hp:80/100
    m = re.search(r"pre_hp:(\d+)/", result)
    if m:
        return int(m.group(1))
    # Melee: enemy HP:100 -> 80/100
    m = re.search(r"enemy HP:(\d+) ->", result)
    if m:
        return int(m.group(1))
    return None


def _extract_post_hp(followup_lines: list[str], attacker_owner: int = 0) -> int | None:
    """Extract post-combat *enemy* HP from followup query lines.

    Followup format: UNIT|UNIT_TYPE|hp/max|owner:N
    Skips units belonging to ``attacker_owner`` (after melee kill, attacker
    occupies the target tile and would otherwise be misread as defender).
    Returns HP of first enemy unit found (None if eliminated).
    """
    for line in followup_lines:
        if line.startswith("UNIT|"):
            parts = line.split("|")
            if len(parts) >= 4:
                try:
                    owner_id = int(parts[3].split(":")[1])
                except (IndexError, ValueError):
                    owner_id = -1
                if owner_id == attacker_owner:
                    continue  # our unit, not the target
            if len(parts) >= 3:
                hp_part = parts[2].split("/")[0]
                try:
                    return int(hp_part)
                except ValueError:
                    pass
    return None


def _extract_city_owner(followup_lines: list[str]) -> int | None:
    """Owner of the city on the target tile, from a CITY_OWNER|N followup line."""
    for line in followup_lines:
        if line.startswith("CITY_OWNER|"):
            try:
                return int(line.split("|")[1])
            except (IndexError, ValueError):
                return None
    return None


def _extract_city_owner_before(result: str) -> int | None:
    """Pre-attack city owner from the attack result's city_owner:N tag."""
    m = re.search(r"city_owner:(\d+)", result)
    return int(m.group(1)) if m else None


def _extract_city_defense(
    followup_lines: list[str],
) -> tuple[int, int, int, int] | None:
    """Extract wall and garrison HP from CITY_DEF followup line.

    Returns ``(wall_hp, wall_max, garrison_hp, garrison_max)`` or *None*
    when the target tile has no city defenses.
    """
    for line in followup_lines:
        if line.startswith("CITY_DEF|"):
            # CITY_DEF|wall:74/100|garrison:197/200
            wall_hp = wall_max = gar_hp = gar_max = 0
            for part in line.split("|")[1:]:
                if part.startswith("wall:"):
                    hp, mx = part[5:].split("/")
                    wall_hp, wall_max = int(hp), int(mx)
                elif part.startswith("garrison:"):
                    hp, mx = part[9:].split("/")
                    gar_hp, gar_max = int(hp), int(mx)
            return (wall_hp, wall_max, gar_hp, gar_max)
    return None
