"""Empire levers: yield left on the table in policy cards, governments and amenities.

One read-only InGame query. A section that raises in Lua is reported as
unavailable (None), never as empty.

Cards and governments are priced by Better Report Screen's calculator
(ExposedMembers.RMA). Cards fall back to GameInfo modifiers only when the mod is
absent or its call errors; governments are priced by the mod alone.
An estimate of None means unpriced, never worth nothing. Tourism effects are
also turned into tourists per turn, with the game's tourism rules.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any

from civ_mcp.lua._helpers import _LUA_COMPAT, SENTINEL
from civ_mcp.lua.governance import _LUA_POLICY_FLAGS, policy_change_free

# The mod refreshes its city data inside the first call of a turn.
LEVERS_TIMEOUT = 20.0

# Modifier types whose yield gain follows from the arguments alone (Policies.xml).
MOD_PCT_PER_SUZERAIN = "MODIFIER_PLAYER_ADJUST_YIELD_MODIFIER_PER_TRIBUTARY"
MOD_FLAT_PER_SUZERAIN = "MODIFIER_PLAYER_ADJUST_YIELD_CHANGE_PER_TRIBUTARY"
MOD_FLAT_PER_CITY = "MODIFIER_PLAYER_CITIES_ADJUST_CITY_YIELD_CHANGE"
# Percent of a city's total yield (all the *_ADJUST_CITY_YIELD_MODIFIER types).
MOD_PCT_CITY_SUFFIX = "ADJUST_CITY_YIELD_MODIFIER"
# Online Communities: percent more tourism to civs we have a trade route with.
MOD_ROUTE_TOURISM = "MODIFIER_PLAYER_ADJUST_TRADE_ROUTE_TOURISM_MODIFIER"

# A card gain this large, as a share of that yield, is worth a tripwire.
UPGRADE_MIN_SHARE = 0.05
# A swap is suggested only when the new card is worth this many times the old one.
SWAP_FACTOR = 3.0

# Display order; the keys are the ones RealModifierAnalysis returns.
YIELD_LABELS = {
    "SCIENCE": "sci",
    "CULTURE": "cul",
    "PRODUCTION": "prod",
    "GOLD": "gold",
    "FAITH": "faith",
    "FOOD": "food",
    "AMENITY": "amenities",
    "HOUSING": "housing",
    "TOURISM": "tourism",
    "LOYALTY": "loyalty",
}

_WILDCARD_SLOTS = ("SLOT_WILDCARD", "SLOT_GREAT_PERSON")


@dataclass
class Modifier:
    modifier_type: str
    conditional: bool  # has an owner or subject requirement set
    args: dict[str, str] = field(default_factory=dict)


@dataclass
class LeverCard:
    policy_type: str
    name: str
    slot_type: str
    description: str
    slot_index: int | None  # None when not slotted
    obsolete_by: str
    accepted_slots: list[int] | None  # per CanSlotPolicy; None for slotted cards
    modifiers: list[Modifier] = field(default_factory=list)
    # Yield per turn by yield name; for a slotted card, what removing it loses.
    estimate: dict[str, float] | None = None
    source: str | None = None  # "mod" or "data"
    partial: bool = False  # some effect of the card is not in the estimate
    upper_bound: bool = False  # a percent of a total that has other bonuses
    tourists: float | None = None  # visiting tourists per turn from its tourism


@dataclass
class LeverSlot:
    index: int
    slot_type: str
    policy_type: str | None


@dataclass
class LeverGovernment:
    government_type: str
    name: str
    tier: int  # 0 for Chiefdom (no tier)
    slots: dict[str, int]
    inherent_bonus: str
    accumulated_bonus: str
    current: bool
    intolerance: int = 0  # OtherGovernmentIntolerance, the tourism penalty
    modifiers: list[Modifier] = field(default_factory=list)
    estimate: dict[str, float] | None = None  # inherent bonus, mod only
    source: str | None = None
    partial: bool = False
    upper_bound: bool = False
    tourists: float | None = None  # tourists per turn gained by switching to it


@dataclass
class HappinessTier:
    tier_type: str
    name: str
    min_score: int | None
    max_score: int | None
    yield_modifier: int


@dataclass
class CityLever:
    city_id: int
    name: str
    amenities: int
    needed: int
    surplus: int
    tier_type: str
    tier_name: str
    yield_modifier: int
    science: float
    production: float
    culture: float
    gold: float
    food: float
    to_next: int | None = None  # amenities missing to the next tier
    next_name: str = ""
    to_top: int | None = None
    top_name: str = ""
    top_gain: dict[str, float] = field(default_factory=dict)


@dataclass
class TourismRival:
    player_id: int
    name: str
    met: bool
    domestic: int
    visiting_us: int
    culture_yield: float
    government_type: str
    intolerance: int
    open_borders: bool
    trade_route: bool
    current: float = 0.0  # our tourism per turn to them
    lifetime: float = 0.0
    multiplier: float | None = None  # percent bonuses on our base tourism


@dataclass
class Tourism:
    base: float
    divisor: float  # lifetime tourism per visiting tourist
    conflict_multiplier: float
    open_borders_bonus: float
    trade_route_bonus: float
    culture_per_citizen: float
    government_type: str
    intolerance: int
    visiting: int
    domestic: int
    turns_until_victory: int  # the game's countdown, -1 when it shows none
    rivals: list[TourismRival] = field(default_factory=list)


@dataclass
class EmpireLevers:
    cards: list[LeverCard] | None = None
    slots: list[LeverSlot] | None = None
    governments: list[LeverGovernment] | None = None
    tiers: list[HappinessTier] | None = None
    cities: list[CityLever] | None = None
    tourism: Tourism | None = None
    yields: dict[str, float] = field(default_factory=dict)  # empire totals
    suzerains: int | None = None
    change_cost: int | None = None  # gold to unlock policies; 0 is free
    errors: list[str] = field(default_factory=list)  # failed sections
    mod_errors: list[str] = field(default_factory=list)  # items the mod failed on


_LEVERS_LUA = (
    """
local me = Game.GetLocalPlayer()
local function clean(s)
    return (tostring(s or ""):gsub("|", "/"):gsub("%[NEWLINE%]", " "):gsub("[\\r\\n]+", " "))
end
local function text(tag)
    if tag == nil then return "" end
    return clean(Locale.Lookup(tag))
end
local function section(name, fn)
    local buf = {}
    local ok, err = pcall(fn, function(s) buf[#buf + 1] = s end)
    if ok then
        for _, line in ipairs(buf) do print(line) end
        print("LV|OK|" .. name)
    else
        print("LV|ERR|" .. name .. "|" .. clean(err))
    end
end
local cardTypes, govTypes = {}, {}
section("policy", function(out)
    local pCulture = Players[me]:GetCulture()
"""
    + "{FLAGS}"
    + """
    local fallback = {[0]="SLOT_ECONOMIC", [1]="SLOT_MILITARY", [2]="SLOT_DIPLOMATIC", [3]="SLOT_WILDCARD", [4]="SLOT_WILDCARD"}
    local numSlots = pCulture:GetNumPolicySlots()
    local slotted = {}
    for s = 0, numSlots - 1 do
        local t = pCulture:GetSlotType(s)
        local row = civmcpHas(GameInfo, "GovernmentSlots") and GameInfo.GovernmentSlots[t] or nil
        local slotType = (row and row.GovernmentSlotType) or fallback[t] or ("SLOT_" .. t)
        local idx = pCulture:GetSlotPolicy(s)
        local pe = nil
        if idx >= 0 then pe = GameInfo.Policies[idx] end
        if pe then slotted[idx] = s end
        out("LV|SLOT|" .. s .. "|" .. slotType .. "|" .. (pe and pe.PolicyType or (idx >= 0 and "UNKNOWN" or "NONE")))
    end
    for policy in GameInfo.Policies() do
        local at = slotted[policy.Index]
        if at ~= nil or pCulture:IsPolicyUnlocked(policy.Index) then
            local accepted = {}
            if at == nil then
                for s = 0, numSlots - 1 do
                    if pCulture:CanSlotPolicy(policy.Index, s) then accepted[#accepted + 1] = s end
                end
            end
            cardTypes[#cardTypes + 1] = policy.PolicyType
            out("LV|CARD|" .. policy.PolicyType .. "|" .. text(policy.Name) .. "|"
                .. (policy.GovernmentSlotType or "SLOT_WILDCARD") .. "|" .. (at or "") .. "|"
                .. civmcpObsoleteBy(policy) .. "|" .. table.concat(accepted, ",") .. "|" .. text(policy.Description))
        end
    end
end)
section("government", function(out)
    local pCulture = Players[me]:GetCulture()
    local current = pCulture:GetCurrentGovernment()
    local kind = {SLOT_MILITARY=1, SLOT_ECONOMIC=2, SLOT_DIPLOMATIC=3, SLOT_WILDCARD=4, SLOT_GREAT_PERSON=4}
    local counts = {}
    for row in GameInfo.Government_SlotCounts() do
        local c = counts[row.GovernmentType] or {0, 0, 0, 0}
        local k = kind[row.GovernmentSlotType]
        if k then c[k] = c[k] + row.NumSlots end
        counts[row.GovernmentType] = c
    end
    for row in GameInfo.Governments() do
        local isCurrent = row.Index == current
        if isCurrent or pCulture:IsGovernmentUnlocked(row.Index) then
            local c = counts[row.GovernmentType] or {0, 0, 0, 0}
            govTypes[#govTypes + 1] = row.GovernmentType
            out("LV|GOV|" .. row.GovernmentType .. "|" .. text(row.Name) .. "|" .. (row.Tier or "") .. "|"
                .. c[1] .. "|" .. c[2] .. "|" .. c[3] .. "|" .. c[4] .. "|" .. (isCurrent and "1" or "0") .. "|"
                .. (row.OtherGovernmentIntolerance or 0) .. "|"
                .. text(row.InherentBonusDesc) .. "|" .. text(row.AccumulatedBonusShortDesc))
        end
    end
end)
section("modifiers", function(out)
    local owners, ids = {}, {}
    local function collect(kind, tableName, column, wanted)
        local want = {}
        for _, t in ipairs(wanted) do want[t] = true end
        for row in GameInfo[tableName]() do
            if want[row[column]] then
                owners[#owners + 1] = {kind, row[column], row.ModifierId}
                ids[row.ModifierId] = true
            end
        end
    end
    collect("Policy", "PolicyModifiers", "PolicyType", cardTypes)
    collect("Government", "GovernmentModifiers", "GovernmentType", govTypes)
    local args = {}
    for a in GameInfo.ModifierArguments() do
        if ids[a.ModifierId] then
            local v = clean(a.Value):gsub(";", ",")
            args[a.ModifierId] = (args[a.ModifierId] or "") .. clean(a.Name) .. "=" .. v .. ";"
        end
    end
    for _, o in ipairs(owners) do
        local m = GameInfo.Modifiers[o[3]]
        local mtype = m and m.ModifierType or "UNKNOWN"
        local cond = (m == nil or m.OwnerRequirementSetId ~= nil or m.SubjectRequirementSetId ~= nil)
        out("LV|MOD|" .. o[1] .. "|" .. o[2] .. "|" .. mtype .. "|" .. (cond and "1" or "0") .. "|" .. (args[o[3]] or ""))
    end
end)
section("mod", function(out)
    local rma = ExposedMembers and ExposedMembers.RMA
    if rma == nil or rma.CalculateModifierEffect == nil then return end
    local function price(kind, types)
        for _, t in ipairs(types) do
            -- The mod reports its own failures as "(error)" with no yields.
            local ok, impact, yields, _, unknown = pcall(rma.CalculateModifierEffect, kind, t, me, nil)
            if not ok or impact == "(error)" or type(yields) ~= "table" then
                out("LV|RMAERR|" .. kind .. "|" .. t)
            else
                local parts = {}
                for name, v in pairs(yields) do
                    if type(v) == "number" and v ~= 0 then
                        parts[#parts + 1] = tostring(name) .. "=" .. string.format("%.2f", v)
                    end
                end
                table.sort(parts)
                out("LV|RMA|" .. kind .. "|" .. t .. "|" .. (unknown and "1" or "0") .. "|" .. table.concat(parts, ";"))
            end
        end
    end
    price("Policy", cardTypes)
    price("Government", govTypes)
end)
section("amenity", function(out)
    for h in GameInfo.Happinesses() do
        out("LV|TIER|" .. h.HappinessType .. "|" .. text(h.Name) .. "|" .. (h.MinimumAmenityScore or "")
            .. "|" .. (h.MaximumAmenityScore or "") .. "|" .. (h.NonFoodYieldModifier or 0))
    end
    for _, c in Players[me]:GetCities():Members() do
        local g = c:GetGrowth()
        local row = GameInfo.Happinesses[g:GetHappiness()]
        local function y(t) return string.format("%.1f", c:GetYield(t)) end
        out("LV|CITY|" .. c:GetID() .. "|" .. text(c:GetName()) .. "|" .. g:GetAmenities() .. "|"
            .. g:GetAmenitiesNeeded() .. "|" .. (row and row.HappinessType or "") .. "|"
            .. civmcpCall("", g, "GetHappinessNonFoodYieldModifier") .. "|"
            .. y(YieldTypes.SCIENCE) .. "|" .. y(YieldTypes.PRODUCTION) .. "|"
            .. y(YieldTypes.CULTURE) .. "|" .. y(YieldTypes.GOLD) .. "|" .. y(YieldTypes.FOOD))
    end
end)
section("suzerain", function(out)
    local n = 0
    for _, p in ipairs(PlayerManager.GetAliveMinors()) do
        local inf = p:GetInfluence()
        if inf:CanReceiveInfluence() and inf:GetSuzerain() == me then n = n + 1 end
    end
    out("LV|SUZ|" .. n)
end)
-- Rules as in Sukritact's Tourism Overview (Suk_TourismOverview.lua).
section("tourism", function(out)
    local pCulture = Players[me]:GetCulture()
    local pDiplo = Players[me]:GetDiplomacy()
    local function param(name) return tonumber(GameInfo.GlobalParameters[name].Value) end
    local function government(index)
        local row = GameInfo.Governments[index]
        if row == nil then return "|0" end
        return row.GovernmentType .. "|" .. (row.OtherGovernmentIntolerance or 0)
    end
    local function routeFrom(from, to)
        for _, c in Players[to]:GetCities():Members() do
            if c:GetTrade():HasTradeRouteFrom(from) then return true end
        end
        return false
    end
    local divisor = param("TOURISM_TOURISM_TO_MOVE_CITIZEN") * PlayerManager.GetWasEverAliveMajorsCount()
    out("LV|TOUR|" .. Players[me]:GetStats():GetTourism() .. "|" .. divisor
        .. "|" .. param("TOURISM_CONFLICTING_GOVERNMENT_MULTIPLIER")
        .. "|" .. param("TOURISM_OPEN_BORDERS_BONUS") .. "|" .. param("TOURISM_TRADE_ROUTE_BONUS")
        .. "|" .. param("TOURISM_CULTURE_PER_CITIZEN")
        .. "|" .. government(pCulture:GetCurrentGovernment())
        .. "|" .. pCulture:GetTouristsTo() .. "|" .. pCulture:GetStaycationers()
        .. "|" .. civmcpCall(-1, pCulture, "GetTurnsUntilVictory"))
    for _, p in ipairs(PlayerManager.GetAliveMajors()) do
        local i = p:GetID()
        if i ~= me then
            local pc = p:GetCulture()
            local head = "LV|RIVAL|" .. i .. "|"
            if pDiplo:HasMet(i) then
                out(head .. text(PlayerConfigurations[i]:GetCivilizationShortDescription()) .. "|1|"
                    .. pc:GetStaycationers() .. "|" .. pCulture:GetTouristsFrom(i) .. "|"
                    .. string.format("%.1f", pc:GetCultureYield()) .. "|" .. government(pc:GetCurrentGovernment())
                    .. "|" .. (pDiplo:HasOpenBordersFrom(i) and 1 or 0)
                    .. "|" .. ((routeFrom(me, i) or routeFrom(i, me)) and 1 or 0)
                    .. "|" .. clean(pCulture:GetTouristsFromTooltip(i)))
            else
                -- Only the domestic count, which the rankings screen shows anyway.
                out(head .. "an unmet civ|0|" .. pc:GetStaycationers() .. "|0|0||0|0|0|")
            end
        end
    end
end)
local function total(name, fn)
    local ok, v = pcall(fn)
    if ok and v ~= nil then
        print("LV|YIELD|" .. name .. "|" .. string.format("%.1f", v))
    else
        print("LV|ERR|yield " .. name .. "|" .. clean(v))
    end
end
total("SCIENCE", function() return Players[me]:GetTechs():GetScienceYield() end)
total("CULTURE", function() return Players[me]:GetCulture():GetCultureYield() end)
total("GOLD", function() return Players[me]:GetTreasury():GetGoldYield() end)
total("FAITH", function() return Players[me]:GetReligion():GetFaithYield() end)
local ok, cost = pcall(function() return Players[me]:GetCulture():GetCostToUnlockPolicies() end)
if ok and cost ~= nil then print("LV|UNLOCK|" .. cost) end
print("LV|END|1")
print("{SENTINEL}")
"""
)


def build_levers_query() -> str:
    """InGame: policy cards, governments, their yields, and city amenities.

    Lines, all ``LV|kind|...``: SLOT, CARD, GOV, MOD, RMA, RMAERR, TIER, CITY,
    SUZ, YIELD, UNLOCK, TOUR, RIVAL. Each section ends with ``OK|name`` or is replaced by
    ``ERR|name|message``. ``END|1`` ends a complete scan.
    """
    body = _LEVERS_LUA.replace("{FLAGS}", _LUA_POLICY_FLAGS)
    return _LUA_COMPAT + body.replace("{SENTINEL}", SENTINEL)


# ---------------------------------------------------------------------------
# Pricing
# ---------------------------------------------------------------------------


def _yield_args(m: Modifier) -> list[tuple[str, float]]:
    """(yield name, amount) pairs; Gathering Storm lists several with commas."""
    names = m.args.get("YieldType", "").replace(" ", "").split(",")
    amounts = m.args.get("Amount", "").replace(" ", "").split(",")
    if len(names) != len(amounts):
        return []
    try:
        return [
            (n.removeprefix("YIELD_"), float(a)) for n, a in zip(names, amounts) if n
        ]
    except ValueError:
        return []


def _is_percent(m: Modifier) -> bool:
    """A percent of a total, per suzerain or of city yields."""
    return m.modifier_type == MOD_PCT_PER_SUZERAIN or m.modifier_type.endswith(
        MOD_PCT_CITY_SUFFIX
    )


def percent_of_total(
    modifiers: list[Modifier], suzerains: int | None
) -> dict[str, float] | None:
    """Fraction each yield's total is raised by; None when it can't be told."""
    out: dict[str, float] = {}
    for m in modifiers:
        if not _is_percent(m):
            continue
        scale = 1 / 100
        if m.modifier_type == MOD_PCT_PER_SUZERAIN:
            if suzerains is None:
                return None
            scale = suzerains / 100
        for name, amount in _yield_args(m):
            out[name] = out.get(name, 0.0) + amount * scale
    return out


def data_estimate(
    modifiers: list[Modifier],
    suzerains: int | None,
    yields: dict[str, float],
    num_cities: int | None,
) -> dict[str, float] | None:
    """Gain from GameInfo alone, or None unless every modifier is understood."""
    out: dict[str, float] = {}
    for m in modifiers:
        pairs = _yield_args(m)
        if m.conditional or set(m.args) != {"YieldType", "Amount"} or not pairs:
            return None
        for name, amount in pairs:
            if m.modifier_type == MOD_PCT_PER_SUZERAIN:
                if suzerains is None or name not in yields:
                    return None
                gain = yields[name] * amount * suzerains / 100
            elif m.modifier_type == MOD_FLAT_PER_SUZERAIN:
                if suzerains is None:
                    return None
                gain = amount * suzerains
            elif m.modifier_type == MOD_FLAT_PER_CITY:
                if num_cities is None:
                    return None
                gain = amount * num_cities
            else:
                return None
            out[name] = out.get(name, 0.0) + gain
    return out or None


def _without_own_bonus(
    estimate: dict[str, float],
    modifiers: list[Modifier],
    pct: dict[str, float],
    totals: dict[str, float],
) -> dict[str, float] | None:
    """What removing a slotted item loses, when the totals already hold its bonus.

    A percent part of total * p loses total * p / (1 + p); a flat part is lost
    as it is. None when the two can't be told apart.
    """
    flat = {
        name.removeprefix("YIELD_")
        for m in modifiers
        if not _is_percent(m)
        for name in m.args.get("YieldType", "").replace(" ", "").split(",")
    }
    out: dict[str, float] = {}
    for k, v in estimate.items():
        p = pct.get(k, 0)
        if not p or 1 + p <= 0:
            out[k] = v
            continue
        percent_part = v
        if k in flat:
            if k not in totals:
                return None
            percent_part = totals[k] * p
            if percent_part > v:
                return None  # the percent doesn't apply to the whole empire
        out[k] = v - percent_part + percent_part / (1 + p)
    return out


def _price(
    item: LeverCard | LeverGovernment,
    calculated: tuple[dict[str, float], bool] | None,
    fallback: dict[str, float] | None,
    pct: dict[str, float] | None,
    active: bool,
    totals: dict[str, float],
) -> None:
    """Fill item's estimate from the mod's result, else the GameInfo fallback.

    calculated is None only when the mod is absent or its call errored; an empty
    result from the mod leaves the item unpriced.
    """
    estimate, source, partial = fallback, "data", False
    if calculated is not None:
        estimate, source, partial = calculated[0], "mod", calculated[1]
    if not estimate or not any(estimate.values()):
        return  # unpriced
    if active:
        if pct is None:
            return  # can't take the item's own bonus out of the total
        estimate = _without_own_bonus(estimate, item.modifiers, pct, totals)
        if estimate is None:
            return
    item.estimate = {k: v for k, v in estimate.items() if v}
    item.source = source
    item.partial = partial
    item.upper_bound = pct is None or any(pct.get(k) for k in item.estimate)


# ---------------------------------------------------------------------------
# Tourism
# ---------------------------------------------------------------------------

_GROUPED = "\\d{1,3}(?:[,.\u00a0\u202f]\\d{3})+(?!\\d)"
_DIGITS = "\\d(?:[\\d.,\u00a0\u202f]*\\d)?"
# A signed number, or one next to a percent sign, is a bonus and not a tourism value.
_PERCENT_VALUE = rf"[+\-%]\s?{_DIGITS}|{_DIGITS}\s*%"
_OVERALL_LINE = (
    r"Overall\s+Tourism\s+(Boosted|Reduced|Increased by)\s+([+-]?\d+(?:\.\d+)?)"
)


def _untagged(text: str) -> str:
    return re.sub(r"\[[^\]]*\]", " ", text)


def parse_tourism_tooltip(text: str) -> tuple[float, float] | None:
    """(current, lifetime) tourism from GetTouristsFromTooltip, else None.

    The text opens with "Tourism: N (current)" and "Tourism: N (lifetime)";
    a comma, period or non-breaking space before three digits separates thousands.
    """
    plain = re.sub(_PERCENT_VALUE, " ", _untagged(text))
    values = []
    for raw in re.findall(_GROUPED + r"|\d+(?:[.,]\d+)?", plain)[:2]:
        if re.fullmatch(_GROUPED, raw):
            values.append(float(re.sub(r"\D", "", raw)))
        else:
            values.append(float(raw.replace(",", ".")))
    if len(values) < 2:
        return None
    return values[0], values[1]


def tooltip_percent(text: str) -> float | None:
    """Summed "Overall Tourism" percent lines, None if the tooltip has none.

    Religious tourism lines are left out, and only English text matches.
    """
    found = re.findall(_OVERALL_LINE, _untagged(text))
    if not found:
        return None
    return sum(-abs(float(v)) if verb == "Reduced" else float(v) for verb, v in found)


def _open_rivals(tourism: Any) -> list[Any]:
    """Met rivals that can still lose tourists to us (some are left at home)."""
    return [
        r for r in _get(tourism, "rivals") if _get(r, "met") and _get(r, "domestic") > 0
    ]


def tourists_per_turn(tourism: Any) -> float:
    """Visiting tourists we gain per turn at current tourism."""
    return sum(_get(r, "current") for r in _open_rivals(tourism)) / _get(
        tourism, "divisor"
    )


def base_tourism_gain(tourism: Any, delta: float) -> float:
    """Tourists per turn from delta more base tourism, under each rival's bonuses."""
    total = sum(delta * (_get(r, "multiplier") or 0) for r in _open_rivals(tourism))
    return total / _get(tourism, "divisor")


def route_tourism_gain(tourism: Any, percent: float) -> float:
    """Tourists per turn from a bonus toward rivals we trade with."""
    routes = sum(1 for r in _open_rivals(tourism) if _get(r, "trade_route"))
    return _get(tourism, "base") * percent / 100 * routes / _get(tourism, "divisor")


def government_penalty(
    tourism: Any, rival: Any, government_type: str, intolerance: int
) -> float:
    """Percent tourism change toward a rival for running government_type."""
    if _get(rival, "government_type") == government_type:
        return 0.0
    return (intolerance + _get(rival, "intolerance")) * _get(
        tourism, "conflict_multiplier"
    )


def government_tourism_gain(
    tourism: Any, government_type: str, intolerance: int, base_delta: float = 0.0
) -> float:
    """Tourists per turn gained (or lost) by switching government.

    (new base x new multiplier) - (old base x old multiplier) for each rival;
    base_delta is what the governments' own tourism changes in our base.
    """
    base = _get(tourism, "base")
    new_base = max(base + base_delta, 0)
    total = 0.0
    for r in _open_rivals(tourism):
        new = government_penalty(tourism, r, government_type, intolerance)
        old = government_penalty(
            tourism, r, _get(tourism, "government_type"), _get(tourism, "intolerance")
        )
        multiplier = _get(r, "multiplier") or 0
        total += new_base * max(multiplier + (new - old) / 100, 0) - base * multiplier
    return total / _get(tourism, "divisor")


def missing_tourism_bonuses(tourism: Any) -> dict[str, list[tuple[str, float]]]:
    """Rivals lacking open borders or a route, with tourists per turn each would add."""
    out: dict[str, list[tuple[str, float]]] = {}
    for kind, have, bonus in (
        ("open borders", "open_borders", "open_borders_bonus"),
        ("trade route", "trade_route", "trade_route_bonus"),
    ):
        gain = (
            _get(tourism, "base")
            * _get(tourism, bonus)
            / 100
            / _get(tourism, "divisor")
        )
        out[kind] = [
            (_get(r, "name"), gain) for r in _open_rivals(tourism) if not _get(r, have)
        ]
    return out


def culture_projection(tourism: Any) -> dict | None:
    """Our own estimate of when we pass every living rival's domestic tourists.

    ``leader`` has the most domestic tourists. ``turns`` is the latest finish over
    the rivals, set by ``slowest``; None when we are not closing on one of them.
    ``unknown`` names a rival ahead of us whose growth we can't read (unmet);
    ``unread`` names one we lead now, who could still outgrow the estimate.
    Rivals also lose domestic tourists to us, which this ignores.
    """
    rivals = _get(tourism, "rivals")
    if not rivals:
        return None
    visiting = _get(tourism, "visiting")
    per_citizen = _get(tourism, "culture_per_citizen")
    ours = tourists_per_turn(tourism)
    leader = max(rivals, key=lambda r: _get(r, "domestic"))

    def gap(r: Any) -> int:
        return _get(r, "domestic") + 1 - visiting

    def growth(r: Any) -> float | None:
        return _get(r, "culture_yield") / per_citizen if _get(r, "met") else None

    out = {
        "leader": _get(leader, "name"),
        "leader_domestic": _get(leader, "domestic"),
        "leader_growth": growth(leader),
        "gap": max(gap(leader), 0),
        "per_turn": ours,
        "leading": gap(leader) <= 0,
        "unknown": None,
        "unread": None,
        "turns": None,
        "slowest": None,
    }
    if out["leading"]:
        return out
    behind = [r for r in rivals if gap(r) > 0]
    hidden = [r for r in behind if growth(r) is None]
    if hidden:
        out["unknown"] = _get(max(hidden, key=gap), "name")
        return out
    finishes = []
    for r in behind:
        if ours <= growth(r):
            out["slowest"] = _get(r, "name")
            return out
        finishes.append((math.ceil(gap(r) / (ours - growth(r))), _get(r, "name")))
    turns, slowest = max(finishes)
    # A rival we lead now can still grow past us before then.
    for r in rivals:
        theirs = growth(r)
        if gap(r) <= 0 and theirs is not None and gap(r) + (theirs - ours) * turns > 0:
            out["slowest"] = _get(r, "name")
            return out
    unread = [r for r in rivals if gap(r) <= 0 and growth(r) is None]
    if unread:
        out["unread"] = _get(max(unread, key=gap), "name")
    out["turns"], out["slowest"] = turns, slowest
    return out


def card_tourists(card: LeverCard, tourism: Tourism) -> float | None:
    """Tourists per turn a card is worth through tourism, None if it has none."""
    gain = None
    delta = (card.estimate or {}).get("TOURISM")
    if delta:
        gain = base_tourism_gain(tourism, delta)
    for m in card.modifiers:
        if m.modifier_type != MOD_ROUTE_TOURISM or m.conditional:
            continue
        try:
            percent = float(m.args["Amount"])
        except (KeyError, ValueError):
            continue
        gain = (gain or 0.0) + route_tourism_gain(tourism, percent)
    return gain


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------


def _plain(text: str) -> str:
    """Game text without icon and color tags."""
    return " ".join(re.sub(r"\[[A-Z_]+[^\]]*\]", " ", text).split())


def _num(text: str) -> int:
    return int(float(text))


def _opt_num(text: str) -> int | None:
    return _num(text) if text.strip() else None


def _pairs(text: str) -> dict[str, str]:
    return {k: v for k, _, v in (a.partition("=") for a in text.split(";") if a)}


def _card(p: list[str]) -> LeverCard:
    return LeverCard(
        policy_type=p[2],
        name=_plain(p[3]),
        slot_type=p[4],
        slot_index=_opt_num(p[5]),
        obsolete_by=p[6],
        accepted_slots=None
        if p[5].strip()
        else [_num(x) for x in p[7].split(",") if x],
        description=_plain("|".join(p[8:])),
    )


def _government(p: list[str]) -> LeverGovernment:
    tier = re.search(r"\d+", p[4])
    return LeverGovernment(
        government_type=p[2],
        name=_plain(p[3]),
        tier=int(tier.group()) if tier else 0,
        slots={
            "military": _num(p[5]),
            "economic": _num(p[6]),
            "diplomatic": _num(p[7]),
            "wildcard": _num(p[8]),
        },
        current=p[9] == "1",
        intolerance=_num(p[10]),
        inherent_bonus=_plain(p[11]),
        accumulated_bonus=_plain(p[12]),
    )


def _modifier(p: list[str]) -> tuple[tuple[str, str], Modifier]:
    mod = Modifier(modifier_type=p[4], conditional=p[5] != "0", args=_pairs(p[6]))
    return (p[2], p[3]), mod


def _calculated(p: list[str]) -> tuple[tuple[str, str], tuple[dict[str, float], bool]]:
    yields = {k: float(v) for k, v in _pairs(p[5]).items()}
    return (p[2], p[3]), (yields, p[4] == "1")


def _rival(p: list[str], tourism: Tourism) -> TourismRival:
    rival = TourismRival(
        player_id=_num(p[2]),
        name=p[3],
        met=p[4] == "1",
        domestic=_num(p[5]),
        visiting_us=_num(p[6]),
        culture_yield=float(p[7]),
        government_type=p[8],
        intolerance=_num(p[9]),
        open_borders=p[10] == "1",
        trade_route=p[11] == "1",
    )
    if rival.met:
        tooltip = "|".join(p[12:])
        parsed = parse_tourism_tooltip(tooltip)
        if parsed is None:
            raise ValueError(f"unreadable tourism tooltip for {rival.name}")
        rival.current, rival.lifetime = parsed
        if tourism.base > 0:
            rival.multiplier = rival.current / tourism.base
        else:
            rival.multiplier = _multiplier_without_base(tooltip, rival, tourism)
    return rival


def _multiplier_without_base(
    tooltip: str, rival: TourismRival, tourism: Tourism
) -> float:
    """From the tooltip's percent lines, else from the rules we know."""
    percent = tooltip_percent(tooltip)
    if percent is None:
        percent = government_penalty(
            tourism, rival, tourism.government_type, tourism.intolerance
        )
        percent += tourism.open_borders_bonus * rival.open_borders
        percent += tourism.trade_route_bonus * rival.trade_route
    return max(1 + percent / 100, 0)


def _tourism(p: list[str]) -> Tourism:
    return Tourism(
        base=float(p[2]),
        divisor=float(p[3]),
        conflict_multiplier=float(p[4]),
        open_borders_bonus=float(p[5]),
        trade_route_bonus=float(p[6]),
        culture_per_citizen=float(p[7]),
        government_type=p[8],
        intolerance=_num(p[9]),
        visiting=_num(p[10]),
        domestic=_num(p[11]),
        turns_until_victory=_num(p[12]),
    )


def _tier(p: list[str]) -> HappinessTier:
    return HappinessTier(
        tier_type=p[2],
        name=_plain(p[3]),
        min_score=_opt_num(p[4]),
        max_score=_opt_num(p[5]),
        yield_modifier=_num(p[6]),
    )


def _city(p: list[str], tiers: list[HappinessTier]) -> CityLever:
    amenities, needed = _num(p[4]), _num(p[5])
    surplus = amenities - needed
    tier = next((t for t in tiers if t.tier_type == p[6]), None)
    mod = _opt_num(p[7])
    if mod is None:
        mod = tier.yield_modifier if tier else 0
    city = CityLever(
        city_id=_num(p[2]),
        name=p[3],
        amenities=amenities,
        needed=needed,
        surplus=surplus,
        tier_type=p[6],
        tier_name=tier.name if tier else p[6],
        yield_modifier=mod,
        science=float(p[8]),
        production=float(p[9]),
        culture=float(p[10]),
        gold=float(p[11]),
        food=float(p[12]),
    )
    ranked = sorted(
        (t for t in tiers if t.min_score is not None), key=lambda t: t.min_score
    )
    above = [t for t in ranked if t.min_score > surplus]
    if not above:
        return city
    city.to_next, city.next_name = above[0].min_score - surplus, above[0].name
    top = ranked[-1]
    city.to_top, city.top_name = top.min_score - surplus, top.name
    if 100 + mod > 0:
        # The city yields already include the current tier's modifier.
        factor = (top.yield_modifier - mod) / (100 + mod)
        city.top_gain = {
            "SCIENCE": city.science * factor,
            "PRODUCTION": city.production * factor,
            "CULTURE": city.culture * factor,
            "GOLD": city.gold * factor,
        }
    return city


def parse_levers_response(lines: list[str]) -> EmpireLevers | None:
    """Parse build_levers_query; None when the scan did not finish."""
    rows: dict[str, list[list[str]]] = {}
    ok: set[str] = set()
    out = EmpireLevers()
    done = False
    for line in lines:
        p = line.strip().split("|")
        if len(p) < 3 or p[0] != "LV":
            continue
        if p[1] == "END":
            done = True
        elif p[1] == "OK":
            ok.add(p[2])
        elif p[1] == "ERR":
            out.errors.append(p[2])
        else:
            rows.setdefault(p[1], []).append(p)
    if not done:
        return None

    def read(section: str, kind: str, parse: Any) -> list[Any] | None:
        if section not in ok:
            return None
        try:
            return [parse(p) for p in rows.get(kind, [])]
        except (ValueError, IndexError):
            if section not in out.errors:
                out.errors.append(section)
            return None

    out.slots = read(
        "policy",
        "SLOT",
        lambda p: LeverSlot(int(p[2]), p[3], None if p[4] == "NONE" else p[4]),
    )
    out.cards = read("policy", "CARD", _card)
    out.governments = read("government", "GOV", _government)
    out.tiers = read("amenity", "TIER", _tier)
    if out.tiers is not None:
        out.cities = read("amenity", "CITY", lambda p: _city(p, out.tiers))
    suz = read("suzerain", "SUZ", lambda p: _num(p[2]))
    out.suzerains = suz[0] if suz else None
    for p in rows.get("YIELD", []):
        try:
            out.yields[p[2]] = float(p[3])
        except (ValueError, IndexError):
            continue
    if out.cities is not None:
        out.yields["PRODUCTION"] = sum(c.production for c in out.cities)
        out.yields["FOOD"] = sum(c.food for c in out.cities)
    for p in rows.get("UNLOCK", []):
        try:
            out.change_cost = _num(p[2])
        except ValueError:
            continue

    head = read("tourism", "TOUR", _tourism)
    if head and (head[0].divisor <= 0 or head[0].culture_per_citizen <= 0):
        out.errors.append("tourism (zero divisor)")
    elif head:
        rivals = read("tourism", "RIVAL", lambda p: _rival(p, head[0]))
        if rivals is not None:
            out.tourism = head[0]
            out.tourism.rivals = rivals

    mod_rows = read("modifiers", "MOD", _modifier)
    calculated = dict(read("mod", "RMA", _calculated) or [])
    out.mod_errors = read("mod", "RMAERR", lambda p: p[3]) or []
    modifiers: dict[tuple[str, str], list[Modifier]] = {}
    for key, mod in mod_rows or []:
        modifiers.setdefault(key, []).append(mod)
    num_cities = None if out.cities is None else len(out.cities)

    for card in out.cards or []:
        key = ("Policy", card.policy_type)
        card.modifiers = modifiers.get(key, [])
        _price(
            card,
            calculated.get(key),
            data_estimate(card.modifiers, out.suzerains, out.yields, num_cities),
            None
            if mod_rows is None
            else percent_of_total(card.modifiers, out.suzerains),
            card.slot_index is not None,
            out.yields,
        )
        if out.tourism is not None:
            card.tourists = card_tourists(card, out.tourism)
    for gov in out.governments or []:
        key = ("Government", gov.government_type)
        gov.modifiers = modifiers.get(key, [])
        _price(
            gov,
            calculated.get(key),
            None,
            None
            if mod_rows is None
            else percent_of_total(gov.modifiers, out.suzerains),
            gov.current,
            out.yields,
        )
    if out.tourism is not None:
        govs = out.governments or []
        now = next((g.estimate for g in govs if g.current), None) or {}
        for gov in govs:
            if not gov.current:
                gov.tourists = government_tourism_gain(
                    out.tourism,
                    gov.government_type,
                    gov.intolerance,
                    (gov.estimate or {}).get("TOURISM", 0) - now.get("TOURISM", 0),
                )
    return out


# ---------------------------------------------------------------------------
# Analysis. These take an EmpireLevers or its JSON form (the daemon's reply).
# ---------------------------------------------------------------------------


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def changes_free(levers: Any) -> bool | None:
    """True when re-slotting cards costs nothing this turn, None if unknown."""
    return policy_change_free({"cost": _get(levers, "change_cost")})


def card_fits(card_slot_type: str, slot_type: str) -> bool:
    """A wildcard slot takes any card; other slots take only their own type."""
    if slot_type in _WILDCARD_SLOTS:
        return True
    return card_slot_type == slot_type


def _total(yields: Any, name: str) -> float:
    return _get(yields, name) or 0


def _share(estimate: Any, yields: Any) -> float:
    """Summed fraction of each empire total; yields without a total add nothing."""
    return sum(
        v / _total(yields, k)
        for k, v in (estimate or {}).items()
        if _total(yields, k) > 0
    )


def net_loss(estimate: Any, yields: Any) -> bool:
    """True when the card costs more than it gives, as far as can be told."""
    values = dict(estimate or {})
    if not any(v > 0 for v in values.values()):
        return True
    # A negative yield with no empire total can't be weighed against the gains.
    if any(v < 0 and _total(yields, k) <= 0 for k, v in values.items()):
        return True
    return _share(values, yields) < 0


def clearly_better(new: Any, old: Any, yields: Any) -> bool:
    """True when swapping old for new is a gain without judging unlike yields."""
    new, old = dict(new or {}), dict(old or {})
    # Amenities, tourism and the like have no total: the new card must cover them.
    if any(
        v > 0 and _total(yields, k) <= 0 and new.get(k, 0) < v for k, v in old.items()
    ):
        return False
    share = _share(new, yields)
    return share > 0 and share >= SWAP_FACTOR * _share(old, yields)


def policy_advice(levers: Any) -> dict | None:
    """Unslotted cards worth a look; None when cards or slots are unavailable.

    ``ranked`` holds cards with a gain in an empire yield, largest share first,
    each with ``target`` (an empty slot, or the card it clearly beats; each slot
    is offered once) and ``fits`` (every compatible slot). ``other`` holds cards
    priced only in yields with no empire total, ``losses`` cards that cost more
    than they give, ``unpriced`` the name and tourists of cards with no estimate.
    """
    cards, slots = _get(levers, "cards"), _get(levers, "slots")
    if cards is None or slots is None:
        return None
    yields = _get(levers, "yields") or {}
    by_type = {_get(c, "policy_type"): c for c in cards}
    out: dict[str, list] = {"ranked": [], "other": [], "losses": [], "unpriced": []}
    for c in cards:
        accepted = _get(c, "accepted_slots")
        if _get(c, "slot_index") is not None or _get(c, "obsolete_by") or not accepted:
            continue
        fits = []
        for s in slots:
            if _get(s, "index") not in accepted or not card_fits(
                _get(c, "slot_type"), _get(s, "slot_type")
            ):
                continue
            held = by_type.get(_get(s, "policy_type"))
            fits.append(
                {
                    "index": _get(s, "index"),
                    "slot_type": _get(s, "slot_type"),
                    "empty": _get(s, "policy_type") is None,
                    "holds": _get(held, "name")
                    if held is not None
                    else _get(s, "policy_type"),
                    "holds_estimate": _get(held, "estimate"),
                    "holds_partial": bool(_get(held, "partial")),
                    "holds_upper": bool(_get(held, "upper_bound")),
                    "holds_tourists": _get(held, "tourists"),
                }
            )
        if not fits:
            continue
        estimate = _get(c, "estimate")
        if not estimate:
            out["unpriced"].append(
                {"name": _get(c, "name"), "tourists": _get(c, "tourists")}
            )
            continue
        row = {
            "policy_type": _get(c, "policy_type"),
            "name": _get(c, "name"),
            "slot_type": _get(c, "slot_type"),
            "estimate": dict(estimate),
            "source": _get(c, "source"),
            "partial": bool(_get(c, "partial")),
            "upper_bound": bool(_get(c, "upper_bound")),
            "tourists": _get(c, "tourists"),
            "share": _share(estimate, yields),
            "big": any(
                _total(yields, k) > 0 and v >= UPGRADE_MIN_SHARE * _total(yields, k)
                for k, v in estimate.items()
            ),
            "fits": fits,
            "target": None,
        }
        if net_loss(estimate, yields):
            out["losses"].append(row)
        elif row["share"] > 0:
            out["ranked"].append(row)
        else:
            out["other"].append(row)
    out["ranked"].sort(key=lambda r: -r["share"])
    claimed: set[int] = set()
    for row in out["ranked"] + out["other"]:
        free = [f for f in row["fits"] if f["index"] not in claimed]
        # An empty slot of the card's own type first, keeping wildcards open.
        empty = sorted(
            (f for f in free if f["empty"]),
            key=lambda f: f["slot_type"] != row["slot_type"],
        )
        # A partial estimate may hide a cost, or most of the held card's value.
        weaker = sorted(
            (
                f
                for f in free
                if f["holds_estimate"]
                and not row["partial"]
                and not f["holds_partial"]
                and (f["holds_tourists"] or 0) <= (row["tourists"] or 0)
                and clearly_better(row["estimate"], f["holds_estimate"], yields)
            ),
            key=lambda f: _share(f["holds_estimate"], yields),
        )
        pick = (empty or weaker or [None])[0]
        if pick is not None:
            row["target"] = pick
            claimed.add(pick["index"])
    return out


def higher_governments(governments: Any) -> tuple[Any, list[Any]]:
    """(current government or None, unlocked ones of a higher tier, best first)."""
    govs = list(governments or [])
    current = next((g for g in govs if _get(g, "current")), None)
    tier = _get(current, "tier", 0) if current is not None else 0
    higher = [g for g in govs if not _get(g, "current") and _get(g, "tier", 0) > tier]
    return current, sorted(higher, key=lambda g: -_get(g, "tier", 0))


def format_gain(estimate: Any, upper_bound: bool = False, partial: bool = False) -> str:
    """'up to +1181 sci (partial)' in a fixed yield order."""
    values = dict(estimate or {})
    order = [k for k in YIELD_LABELS if k in values]
    order += sorted(k for k in values if k not in YIELD_LABELS)
    text = ", ".join(
        f"{values[k]:+.0f} {YIELD_LABELS.get(k, k.lower())}" for k in order
    )
    if not text:
        return "unpriced"
    return ("up to " if upper_bound else "") + text + (" (partial)" if partial else "")


def format_item(item: Any) -> str:
    """format_gain for a card or government row."""
    text = format_gain(
        _get(item, "estimate"),
        bool(_get(item, "upper_bound")),
        bool(_get(item, "partial")),
    )
    return text + format_tourists(_get(item, "tourists"))


def format_tourists(tourists: float | None) -> str:
    """' (+2.0 tourists/turn)', or nothing when there is no change to show."""
    if tourists is None or abs(tourists) < 0.05:
        return ""
    return f" ({tourists:+.1f} tourists/turn)"


def format_slots(slots: Any) -> str:
    """'1 military, 3 diplomatic' for a government's slot counts."""
    return ", ".join(f"{n} {kind}" for kind, n in slots.items() if n) or "no slots"


def format_target(slot: Any) -> str:
    return f"{str(slot['slot_type']).removeprefix('SLOT_').title()} #{slot['index']}"


def levers_summary(levers: EmpireLevers) -> dict:
    """The part of the read the snapshot keeps for its tripwires."""
    advice = policy_advice(levers)
    governments = None
    if levers.governments is not None:
        governments = [
            {
                "government_type": g.government_type,
                "name": g.name,
                "tier": g.tier,
                "current": g.current,
                "slots": dict(g.slots),
                "estimate": g.estimate,
                "upper_bound": g.upper_bound,
                "partial": g.partial,
                "tourists": g.tourists,
            }
            for g in levers.governments
        ]
    return {
        "free": changes_free(levers),
        "upgrades": None
        if advice is None
        else [r for r in advice["ranked"] if r["big"] and r["target"] is not None],
        "governments": governments,
    }
