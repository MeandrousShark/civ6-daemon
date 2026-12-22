"""Empire levers: parser, pricing, advice and amenity math.

Card numbers and tourism rows are from a live game at Turn 223 (13 suzerainties).
"""

from __future__ import annotations

import asyncio
from dataclasses import asdict

import pytest

from civ_mcp.game_state import GameState
from civ_mcp.lua import levers as lv
from civ_mcp.scripting import orders
from civ_mcp.scripting import snapshot as sn
from lua_stub import CAPTURE_PRINT, needs_lua, run_generated

SCIENCE, CULTURE = 2997.7, 1766.6

# ---------------------------------------------------------------------------
# Line builders
# ---------------------------------------------------------------------------

TIERS = [
    # Gathering Storm values after the Expansion2 updates.
    ("REVOLT", "", -7, -40),
    ("UNREST", -6, -5, -30),
    ("UNHAPPY", -4, -3, -20),
    ("DISPLEASED", -2, -1, -10),
    ("CONTENT", 0, 2, 0),
    ("HAPPY", 3, 4, 10),
    ("ECSTATIC", 5, "", 20),
]
TIER_LINES = [
    f"LV|TIER|HAPPINESS_{n}|{n.title()}|{lo}|{hi}|{mod}" for n, lo, hi, mod in TIERS
]


ALL_SLOTS = "0,1,2,3,4,5,6,7,8,9"


def card(name, slot_type="DIPLOMATIC", slot=None, obsolete="", accepted=ALL_SLOTS):
    if slot is not None:
        accepted = ""
    at = "" if slot is None else slot
    return f"LV|CARD|POLICY_{name}|{name}|SLOT_{slot_type}|{at}|{obsolete}|{accepted}|text of {name}"


def slot(index, slot_type, held=None):
    return f"LV|SLOT|{index}|SLOT_{slot_type}|{'POLICY_' + held if held else 'NONE'}"


def mod(name, mtype, args, cond=0, kind="Policy"):
    prefix = "POLICY_" if kind == "Policy" else "GOVERNMENT_"
    body = "".join(f"{k}={v};" for k, v in args.items())
    return f"LV|MOD|{kind}|{prefix}{name}|{mtype}|{cond}|{body}"


def per_suzerain(name, yield_name, amount=5):
    return mod(
        name,
        lv.MOD_PCT_PER_SUZERAIN,
        {"YieldType": f"YIELD_{yield_name}", "Amount": amount},
    )


def rma(name, yields, unknown=0, kind="Policy"):
    prefix = "POLICY_" if kind == "Policy" else "GOVERNMENT_"
    body = ";".join(f"{k}={v}" for k, v in yields.items())
    return f"LV|RMA|{kind}|{prefix}{name}|{unknown}|{body}"


def city(cid, name, have, need, tier, mod_, sci=100, prod=50, cul=40, gold=30, food=20):
    return (
        f"LV|CITY|{cid}|{name}|{have}|{need}|HAPPINESS_{tier}|{mod_}|"
        f"{sci}|{prod}|{cul}|{gold}|{food}"
    )


def scan(*lines, suzerains=13, ok=None, unlock=0, science=SCIENCE, culture=CULTURE):
    sections = [
        "policy",
        "government",
        "modifiers",
        "mod",
        "amenity",
        "suzerain",
        "tourism",
    ]
    out = list(lines)
    out += [
        f"LV|YIELD|SCIENCE|{science}",
        f"LV|YIELD|CULTURE|{culture}",
        "LV|YIELD|GOLD|2000",
        "LV|YIELD|FAITH|300",
        f"LV|SUZ|{suzerains}",
        f"LV|UNLOCK|{unlock}",
    ]
    out += [f"LV|OK|{s}" for s in (sections if ok is None else ok)]
    out += ["LV|END|1", "---END---"]
    return out


def parse(*lines, **kw):
    got = lv.parse_levers_response(scan(*lines, **kw))
    assert got is not None
    return got


def by_name(got):
    return {c.name: c for c in got.cards}


# ---------------------------------------------------------------------------
# Pricing
# ---------------------------------------------------------------------------


def test_per_suzerain_estimate_from_game_data():
    got = parse(
        card("ISA"),
        card("RATIONALISM", "ECONOMIC"),
        card("MYSTERY"),
        per_suzerain("ISA", "SCIENCE"),
        mod(
            "RATIONALISM",
            "MODIFIER_PLAYER_CITIES_ADJUST_BUILDING_YIELD_MODIFIER",
            {
                "BuildingType": "BUILDING_LIBRARY",
                "YieldType": "YIELD_SCIENCE",
                "Amount": 100,
            },
        ),
        science=1650,
    )
    cards = by_name(got)
    assert cards["ISA"].estimate == {"SCIENCE": pytest.approx(1072.5)}
    assert cards["ISA"].source == "data" and cards["ISA"].upper_bound
    assert cards["RATIONALISM"].estimate is None and cards["MYSTERY"].estimate is None


def test_data_estimate_needs_every_modifier_and_no_condition():
    flat = {"YieldType": "YIELD_PRODUCTION", "Amount": 1}
    got = parse(
        card("URBAN", "ECONOMIC"),
        card("CONDITIONAL", "ECONOMIC"),
        card("MIXED", "ECONOMIC"),
        card("RAJ"),
        mod("URBAN", lv.MOD_FLAT_PER_CITY, flat),
        mod("CONDITIONAL", lv.MOD_FLAT_PER_CITY, flat, cond=1),
        mod("MIXED", lv.MOD_FLAT_PER_CITY, flat),
        mod("MIXED", "MODIFIER_PLAYER_ADJUST_SOMETHING_ELSE", {"Amount": 2}),
        mod("RAJ", lv.MOD_FLAT_PER_SUZERAIN, {"YieldType": "YIELD_GOLD", "Amount": 2}),
        mod("RAJ", lv.MOD_FLAT_PER_SUZERAIN, {"YieldType": "YIELD_FAITH", "Amount": 2}),
        TIER_LINES[4],
        city(1, "A", 2, 0, "CONTENT", 0),
        city(2, "B", 2, 0, "CONTENT", 0),
    )
    cards = by_name(got)
    assert (
        cards["URBAN"].estimate == {"PRODUCTION": 2} and not cards["URBAN"].upper_bound
    )
    assert cards["CONDITIONAL"].estimate is None and cards["MIXED"].estimate is None
    assert cards["RAJ"].estimate == {"GOLD": 26, "FAITH": 26}


def test_mod_is_preferred_and_slotted_percent_cards_are_not_counted_twice():
    got = parse(
        slot(0, "DIPLOMATIC", "ISA"),
        card("ISA", slot=0),
        card("ACTIVISM"),
        card("ECOMMERCE", "ECONOMIC"),
        per_suzerain("ISA", "SCIENCE"),
        per_suzerain("ACTIVISM", "CULTURE"),
        rma("ISA", {"SCIENCE": "1948.53"}),
        rma("ACTIVISM", {"CULTURE": "1148.30"}),
        rma("ECOMMERCE", {"PRODUCTION": "56.00", "GOLD": "140.00"}, unknown=1),
    )
    cards = by_name(got)
    isa = cards["ISA"]
    # 1948.5 is 65% of a total that already holds the card: removing it loses /1.65.
    assert isa.estimate == {"SCIENCE": pytest.approx(SCIENCE * 0.65 / 1.65, abs=0.1)}
    assert isa.source == "mod" and isa.upper_bound
    assert cards["ACTIVISM"].estimate == {"CULTURE": 1148.30}
    assert cards["ACTIVISM"].upper_bound
    assert cards["ECOMMERCE"].estimate == {"PRODUCTION": 56, "GOLD": 140}
    assert cards["ECOMMERCE"].partial and not cards["ECOMMERCE"].upper_bound
    assert lv.format_item(isa) == "up to +1181 sci"
    assert lv.format_item(cards["ECOMMERCE"]) == "+56 prod, +140 gold (partial)"


def test_empty_mod_result_is_unpriced_not_worthless():
    got = parse(
        card("ONLINE", "WILDCARD"), rma("ONLINE", {}), rma("GONE", {"GOLD": "1"})
    )
    c = got.cards[0]
    assert c.estimate is None and c.source is None
    assert lv.format_item(c) == "unpriced"


def test_slotted_estimate_is_dropped_when_the_bonus_cannot_be_removed():
    got = parse(
        slot(0, "DIPLOMATIC", "ISA"),
        card("ISA", slot=0),
        rma("ISA", {"SCIENCE": "1948.5"}),
        ok=["policy", "mod", "suzerain"],
    )
    assert got.cards[0].estimate is None


# ---------------------------------------------------------------------------
# Failures
# ---------------------------------------------------------------------------


def test_failed_section_is_unavailable_not_empty():
    got = parse(
        card("X"), "LV|ERR|amenity|boom", ok=["policy", "government", "suzerain"]
    )
    assert got.cities is None and got.tiers is None and got.tourism is None
    assert got.errors == ["amenity"]
    assert got.governments == [] and got.cards is not None
    assert lv.parse_levers_response(["LV|OK|policy", "---END---"]) is None
    assert lv.policy_advice(parse(ok=["government"])) is None


def test_missing_suzerain_count_gives_no_tributary_estimate():
    got = parse(card("ISA"), per_suzerain("ISA", "SCIENCE"), ok=["policy", "modifiers"])
    assert got.suzerains is None and got.cards[0].estimate is None


# ---------------------------------------------------------------------------
# Advice
# ---------------------------------------------------------------------------


def test_slot_compatibility():
    assert lv.card_fits("SLOT_DIPLOMATIC", "SLOT_DIPLOMATIC")
    assert lv.card_fits("SLOT_DIPLOMATIC", "SLOT_WILDCARD")
    assert lv.card_fits("SLOT_WILDCARD", "SLOT_GREAT_PERSON")
    assert not lv.card_fits("SLOT_WILDCARD", "SLOT_ECONOMIC")
    assert not lv.card_fits("SLOT_MILITARY", "SLOT_ECONOMIC")


def turn_223():
    """Slotted and unslotted cards as the mod priced them on screen."""
    slotted = [
        ("ECOMMERCE", "ECONOMIC", {"PRODUCTION": 56, "GOLD": 140}),
        ("MARKET_ECONOMY", "ECONOMIC", {"GOLD": 23, "SCIENCE": 44}),
        ("LIBERALISM", "ECONOMIC", {"AMENITY": 24}),
        ("SPORTS_MEDIA", "WILDCARD", {"CULTURE": 11, "AMENITY": 1}),
        ("ONLINE", "WILDCARD", {}),
    ]
    unslotted = [
        ("RATIONALISM", "ECONOMIC", {"SCIENCE": 31.5}),
        ("COLONIAL_TAXES", "ECONOMIC", {"PRODUCTION": 58, "GOLD": 330.4}),
        ("MERCHANT_CONFEDERATION", "DIPLOMATIC", {"GOLD": 109}),
        ("MUSIC_CENSORSHIP", "ECONOMIC", {"AMENITY": -14}),
        ("COLONIAL_OFFICES", "ECONOMIC", {"FOOD": 21.2, "LOYALTY": 45}),
        ("PUBLIC_WORKS", "ECONOMIC", {}),
    ]
    lines = []
    for i, (name, kind, yields) in enumerate(slotted):
        lines += [slot(i, kind, name), card(name, kind, slot=i), rma(name, yields)]
    for name, kind, yields in unslotted:
        lines += [card(name, kind), rma(name, yields)]
    return lines


def test_swaps_only_when_clearly_larger():
    advice = lv.policy_advice(parse(*turn_223()))
    ranked = {r["name"]: r for r in advice["ranked"]}
    assert list(ranked)[0] == "COLONIAL_TAXES"  # largest share first
    assert ranked["COLONIAL_TAXES"]["target"]["holds"] == "MARKET_ECONOMY"
    # Small gains never displace anything, and no slot is offered twice.
    assert ranked["RATIONALISM"]["target"] is None
    assert ranked["MERCHANT_CONFEDERATION"]["target"] is None
    assert [r["name"] for r in advice["losses"]] == ["MUSIC_CENSORSHIP"]
    assert [c["name"] for c in advice["unpriced"]] == ["PUBLIC_WORKS"]
    held = {r["target"]["holds"] for r in advice["ranked"] if r["target"]}
    assert not held & {"ONLINE", "LIBERALISM", "SPORTS_MEDIA"}


def test_unpriced_partial_and_unweighable_cards_are_never_replaced():
    lines = [
        slot(0, "ECONOMIC", "UNPRICED"),
        slot(1, "ECONOMIC", "PARTIAL"),
        slot(2, "ECONOMIC", "HOUSES"),
        card("UNPRICED", "ECONOMIC", slot=0),
        card("PARTIAL", "ECONOMIC", slot=1),
        card("HOUSES", "ECONOMIC", slot=2),
        card("BIG", "ECONOMIC"),
        rma("PARTIAL", {"GOLD": "1"}, unknown=1),
        rma("HOUSES", {"HOUSING": "1"}),
        rma("BIG", {"GOLD": "900"}),
    ]
    row = lv.policy_advice(parse(*lines))["ranked"][0]
    assert row["big"] and row["target"] is None


def test_empty_slot_first_and_obsolete_or_unslottable_skipped():
    lines = [
        slot(0, "WILDCARD"),
        slot(1, "DIPLOMATIC"),
        card("ISA"),
        card("OLD", obsolete="POLICY_NEW"),
        card("OTHER_GOV", accepted=""),
        card("ARMY", "MILITARY"),
    ] + [per_suzerain(n, "SCIENCE") for n in ("ISA", "OLD", "OTHER_GOV", "ARMY")]
    advice = lv.policy_advice(parse(*lines))
    assert [r["name"] for r in advice["ranked"]] == ["ISA", "ARMY"]
    # ISA takes its own slot type, leaving the wildcard for the military card.
    assert [r["target"]["index"] for r in advice["ranked"]] == [1, 0]


def test_wildcard_card_does_not_fit_a_typed_slot():
    lines = [
        slot(0, "ECONOMIC"),
        card("GREAT", "WILDCARD"),
        rma("GREAT", {"GOLD": "9"}),
    ]
    advice = lv.policy_advice(parse(*lines))
    assert advice["ranked"] == [] and advice["unpriced"] == []


def test_net_loss():
    totals = {"SCIENCE": 1000.0, "GOLD": 1000.0}
    assert lv.net_loss({"AMENITY": -14}, totals)
    assert lv.net_loss({"SCIENCE": -100, "GOLD": 10}, totals)
    assert lv.net_loss({"SCIENCE": 500, "AMENITY": -1}, totals)
    assert not lv.net_loss({"SCIENCE": 100, "GOLD": -10}, totals)


def test_summary_and_changes_free():
    got = parse(slot(0, "DIPLOMATIC"), card("ISA"), per_suzerain("ISA", "SCIENCE"))
    summary = lv.levers_summary(got)
    assert summary["free"] is True
    assert [r["name"] for r in summary["upgrades"]] == ["ISA"]
    assert lv.changes_free(parse(unlock=250)) is False
    assert lv.changes_free(lv.EmpireLevers()) is None


# ---------------------------------------------------------------------------
# Governments and amenities
# ---------------------------------------------------------------------------


def gov(name, tier, current=0, intolerance=-20, slots=(1, 1, 3, 5)):
    t = f"Tier{tier}" if tier else ""
    return (
        f"LV|GOV|GOVERNMENT_{name}|{name}|{t}|"
        + "|".join(map(str, slots))
        + f"|{current}|{intolerance}|+2 [ICON_Amenities] amenities|bonus"
    )


def test_governments_tiers_bonus_and_current_percent_correction():
    got = parse(
        gov("COMMUNISM", 3, current=1, slots=(3, 3, 1, 1)),
        gov("DIGITAL_DEMOCRACY", 4),
        gov("CHIEFDOM", 0, intolerance=0),
        mod(
            "COMMUNISM",
            "MODIFIER_PLAYER_CITIES_ADJUST_CITY_YIELD_MODIFIER",
            {"YieldType": "YIELD_SCIENCE", "Amount": 10},
            kind="Government",
        ),
        rma("COMMUNISM", {"SCIENCE": "110", "PRODUCTION": "62.4"}, kind="Government"),
        rma(
            "DIGITAL_DEMOCRACY", {"AMENITY": "56", "CULTURE": "182"}, kind="Government"
        ),
    )
    current, higher = lv.higher_governments(got.governments)
    assert current.name == "COMMUNISM" and current.estimate["SCIENCE"] == pytest.approx(
        100
    )
    assert [g.name for g in higher] == ["DIGITAL_DEMOCRACY"]
    dd = higher[0]
    assert dd.tier == 4 and dd.estimate == {"AMENITY": 56, "CULTURE": 182}
    assert (
        lv.format_slots(dd.slots) == "1 military, 1 economic, 3 diplomatic, 5 wildcard"
    )
    assert dd.inherent_bonus == "+2 amenities"


def test_amenity_tiers_and_gains():
    got = parse(
        *TIER_LINES,
        city(1, "Capital", 12, 10, "CONTENT", 0, sci=200, prod=100, cul=50, gold=40),
        city(2, "Happy", 14, 10, "HAPPY", 10, sci=110, prod=55, cul=22, gold=11),
        city(3, "Top", 20, 10, "ECSTATIC", 20),
        city(4, "Low", 3, 6, "UNHAPPY", -20),
    )
    capital, happy, top, low = got.cities
    assert (capital.surplus, capital.to_next, capital.next_name) == (2, 1, "Happy")
    assert (capital.to_top, capital.top_name) == (3, "Ecstatic")
    assert capital.top_gain["SCIENCE"] == pytest.approx(40)
    assert capital.top_gain["PRODUCTION"] == pytest.approx(20)
    # Happy to Ecstatic: the current +10% comes out of the city yield first.
    assert happy.to_top == 1 and happy.top_gain["SCIENCE"] == pytest.approx(10)
    assert top.to_next is None and top.to_top is None and top.top_gain == {}
    assert (low.surplus, low.to_next, low.next_name, low.to_top) == (
        -3,
        1,
        "Displeased",
        8,
    )
    assert got.yields["PRODUCTION"] == pytest.approx(100 + 55 + 50 + 50)


# ---------------------------------------------------------------------------
# Tourism
# ---------------------------------------------------------------------------

# name, tourism, lifetime, domestic (only Spain's 0 was recorded), government, intolerance
RIVALS = [
    ("France", "4,042", "80,166", 210, "FASCISM", -20),
    ("Russia", "3,988", "78,592", 180, "CLASSICAL_REPUBLIC", 0),
    ("Spain", "4,022", "77,506", 0, "AUTOCRACY", 0),
    ("Phoenicia", "4,042", "76,047", 150, "FASCISM", -20),
    ("Byzantium", "4,259", "81,258", 120, "OLIGARCHY", 0),
    ("Scythia", "4,259", "77,855", 90, "OLIGARCHY", 0),
]


def tooltip(current, lifetime):
    return (
        f"[ICON_Tourism] Tourism: {current} (current) [ICON_Tourism] Tourism: {lifetime} "
        "(lifetime)  Overall [ICON_Tourism] Tourism Boosted +25% for Trade Route"
    )


def tour_lines(countdown=-1, visiting=282, borders=("France",), routes=None):
    lines = [
        "LV|TOUR|1090|1600|1|25|25|100|GOVERNMENT_DIGITAL_DEMOCRACY|-20|"
        f"{visiting}|160|{countdown}"
    ]
    for i, (name, current, lifetime, domestic, government, intolerance) in enumerate(
        RIVALS, 1
    ):
        route = int(routes is None or name in routes)
        lines.append(
            f"LV|RIVAL|{i}|{name}|1|{domestic}|40|500.0|GOVERNMENT_{government}|{intolerance}|"
            f"{int(name in borders)}|{route}|{tooltip(current, lifetime)}"
        )
    return lines


@pytest.mark.parametrize(
    "text, expected",
    [
        (tooltip("4,042", "80,166"), (4042, 80166)),
        (tooltip("1090", "77506"), (1090, 77506)),
        (tooltip("4.042", "1.080.166"), (4042, 1080166)),
        (tooltip("4\u202f042", "80\u00a0166"), (4042, 80166)),
        (tooltip("12.5", "80,166"), (12.5, 80166)),
        ("[ICON_Tourism] no numbers here", None),
        # The first turn of tourism: nothing banked yet.
        (tooltip("100", "0"), (100, 0)),
        # A bonus percentage is never taken for a tourism value.
        ("Tourism: 100 (current) Overall Tourism Boosted +25% for Trade Route", None),
        (
            "Overall Tourism Boosted +264% Reduced -40 % Increased by +15 from Alliances",
            None,
        ),
    ],
)
def test_parse_tourism_tooltip(text, expected):
    assert lv.parse_tourism_tooltip(text) == expected


def test_tourism_multipliers_and_rate():
    t = parse(*tour_lines()).tourism
    spain = next(r for r in t.rivals if r.name == "Spain")
    assert spain.multiplier == pytest.approx(3.69, abs=0.001)
    # Spain has no domestic tourists left, so it adds nothing.
    assert lv.tourists_per_turn(t) == pytest.approx(
        (4042 + 3988 + 4042 + 4259 + 4259) / 1600
    )


def test_unreadable_tooltip_makes_tourism_unavailable():
    lines = tour_lines()
    lines[1] = lines[1].split("|[ICON_Tourism]")[0] + "|nothing"
    got = parse(*lines)
    assert got.tourism is None and "tourism" in got.errors


def test_card_tourists_from_base_tourism_and_route_bonus():
    lines = tour_lines() + [
        card("ONLINE", "WILDCARD"),
        card("HERITAGE", "WILDCARD"),
        mod("ONLINE", lv.MOD_ROUTE_TOURISM, {"Amount": 50}),
        rma("HERITAGE", {"TOURISM": "51"}),
        slot(0, "WILDCARD"),
    ]
    got = parse(*lines)
    cards = by_name(got)
    # Routes to all six; Spain is saturated: 1090 x 0.5 x 5 / 1600.
    assert cards["ONLINE"].tourists == pytest.approx(1.70, abs=0.01)
    open_mults = sum(float(r[1].replace(",", "")) / 1090 for r in RIVALS if r[3])
    assert cards["HERITAGE"].tourists == pytest.approx(51 * open_mults / 1600)
    unpriced = lv.policy_advice(got)["unpriced"]
    assert unpriced[0]["name"] == "ONLINE" and unpriced[0]["tourists"] > 1.6
    assert lv.format_tourists(unpriced[0]["tourists"]) == " (+1.7 tourists/turn)"


def test_government_tourism_penalty():
    t = parse(*tour_lines()).tourism
    france, russia = t.rivals[0], t.rivals[1]
    assert lv.government_penalty(t, france, "GOVERNMENT_DIGITAL_DEMOCRACY", -20) == -40
    assert lv.government_penalty(t, russia, "GOVERNMENT_DIGITAL_DEMOCRACY", -20) == -20
    assert lv.government_penalty(t, france, "GOVERNMENT_FASCISM", -20) == 0
    # Communism carries the same penalty as Digital Democracy against these rivals.
    assert lv.government_tourism_gain(t, "GOVERNMENT_COMMUNISM", -20) == 0
    # Fascism drops the penalty against France and Phoenicia: +40% of base to each.
    assert lv.government_tourism_gain(t, "GOVERNMENT_FASCISM", -20) == pytest.approx(
        2 * 1090 * 0.4 / 1600
    )


def test_government_tourists_include_its_own_base_tourism():
    got = parse(
        *tour_lines(),
        gov("COMMUNISM", 3),
        rma("COMMUNISM", {"TOURISM": "160"}, kind="Government"),
    )
    assert got.governments[0].tourists == pytest.approx(
        lv.base_tourism_gain(got.tourism, 160)
    )


def test_missing_bonuses_and_projection():
    t = parse(*tour_lines(routes={"France"})).tourism
    missing = lv.missing_tourism_bonuses(t)
    assert [n for n, _ in missing["open borders"]] == [
        "Russia",
        "Phoenicia",
        "Byzantium",
        "Scythia",
    ]
    assert missing["trade route"][0] == ("Russia", pytest.approx(1090 * 0.25 / 1600))
    race = lv.culture_projection(t)
    assert (race["leader"], race["leader_domestic"]) == ("France", 210)
    assert race["gap"] == 0 and race["leading"]  # 282 visiting already beats 210
    behind = parse(*tour_lines(visiting=100)).tourism
    race = lv.culture_projection(behind)
    assert race["gap"] == 111
    assert race["turns"] == 15  # 111 / (12.87 - 5.0), rounded up


# ---------------------------------------------------------------------------
# Snapshot tripwires
# ---------------------------------------------------------------------------


def wires(got, prev=None):
    """Both levers tripwires for a scan, going through the stored summary."""
    cur = {"levers": lv.levers_summary(got) if got is not None else None}
    before = {"levers": lv.levers_summary(prev)} if prev is not None else None
    found = sn._policy_upgrade_wire(cur) + sn._government_wires(cur, before)
    return {w["kind"]: w["msg"] for w in found}


def upgrade_scan(unlock=0, science=SCIENCE, suzerains=13):
    return parse(
        slot(0, "DIPLOMATIC"),
        card("ISA"),
        per_suzerain("ISA", "SCIENCE"),
        unlock=unlock,
        science=science,
        suzerains=suzerains,
    )


def test_policy_upgrade_fires_only_when_free_and_big():
    msg = wires(upgrade_scan())["POLICY_UPGRADE"]
    assert "ISA up to +1949 sci into empty Diplomatic #0" in msg
    assert "free this turn" in msg
    assert wires(upgrade_scan(unlock=250)) == {}
    # One suzerain at 0.4% of science is under the 5% bar.
    small = parse(
        slot(0, "DIPLOMATIC"),
        card("ISA"),
        per_suzerain("ISA", "SCIENCE", 1),
        suzerains=4,
    )
    assert wires(small) == {}
    assert wires(None) == {}


def test_policy_upgrade_names_the_card_it_beats():
    msg = wires(parse(*turn_223()))["POLICY_UPGRADE"]
    assert "COLONIAL_TAXES" in msg and "over MARKET_ECONOMY (" in msg


def test_government_available():
    communism = gov("COMMUNISM", 3, current=1)
    democracy = gov("DIGITAL_DEMOCRACY", 4)
    oligarchy = gov("OLIGARCHY", 1, intolerance=0)
    republic = gov("MERCHANT_REPUBLIC", 2, intolerance=0)
    base = parse(communism, oligarchy)
    assert wires(base) == {} and wires(base, base) == {}
    msg = wires(parse(communism, oligarchy, democracy), base)["GOVERNMENT_AVAILABLE"]
    assert "DIGITAL_DEMOCRACY (tier 4" in msg and "current COMMUNISM (tier 3)" in msg
    # A lower tier government fires once, on the snapshot it first appears.
    newer = parse(communism, oligarchy, republic)
    assert "MERCHANT_REPUBLIC" in wires(newer, base)["GOVERNMENT_AVAILABLE"]
    assert wires(newer, newer) == {} and wires(newer) == {}
    assert wires(parse(ok=["policy"])) == {}


class LeverConn:
    def __init__(self, lines):
        self.lines = lines
        self.timeouts: list[float] = []

    async def execute_write(self, code, timeout=5.0):
        self.timeouts.append(timeout)
        return self.lines


def test_game_state_read():
    conn = LeverConn(scan(card("ISA")))
    got = asyncio.run(GameState(conn).get_empire_levers())
    assert [c.name for c in got.cards] == ["ISA"]
    assert conn.timeouts == [lv.LEVERS_TIMEOUT]
    with pytest.raises(ValueError):
        asyncio.run(GameState(LeverConn(["---END---"])).get_empire_levers())


def capture_with(read):
    from test_scripting_snapshot import FakeGS, _city, _unit

    gs = FakeGS([_unit(65536, 5, 5)], [_city(1, "Rome", 4, 4)], [], [], [])

    async def execute_write(code, timeout=5.0):
        return await read() if "LV|END" in code else []

    gs.conn.execute_write = execute_write
    return asyncio.run(sn.capture(gs))


def test_capture_stores_the_summary_and_reports_wires():
    async def read():
        return scan(slot(0, "DIPLOMATIC"), card("ISA"), per_suzerain("ISA", "SCIENCE"))

    snap = capture_with(read)
    assert snap["levers"]["free"] is True
    report = sn.build_report(snap, None, None)
    assert "POLICY_UPGRADE" in {w["kind"] for w in report["tripwires"]}


def test_capture_survives_a_failed_read():
    async def read():
        raise RuntimeError("lua down")

    snap = capture_with(read)
    assert snap["levers"] is None and "levers: lua down" in snap["errors"]
    kinds = {w["kind"] for w in sn.build_report(snap, snap, None)["tripwires"]}
    assert not kinds & {"POLICY_UPGRADE", "GOVERNMENT_AVAILABLE"}


# ---------------------------------------------------------------------------
# Review digest
# ---------------------------------------------------------------------------


class Civ:
    def __init__(self, result):
        self.result = result

    def q(self, method):
        assert method == "get_empire_levers"
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def digest(got, tmp_path, shortlist=()):
    plan = orders.Plan.empty("rome_-5", tmp_path / "plan.json")
    plan.strategy["victory_shortlist"] = [{"type": t} for t in shortlist]
    result = asdict(got) if isinstance(got, lv.EmpireLevers) else got
    return "\n".join(orders._levers_block(Civ(result), plan))


def test_digest_sections(tmp_path):
    got = parse(
        *turn_223(),
        gov("COMMUNISM", 3, current=1),
        gov("DIGITAL_DEMOCRACY", 4),
        *TIER_LINES,
        city(
            1,
            "Capital",
            12,
            10,
            "CONTENT",
            0,
            sci=200,
            prod=100,
            cul=50,
            gold=40,
            food=1500,
        ),
    )
    out = digest(got, tmp_path)
    assert "Policy cards unslotted (changes free this turn):" in out
    assert (
        "COLONIAL_TAXES: +58 prod, +330 gold -> replace Economic #1 MARKET_ECONOMY"
        in out
    )
    assert "Net loss, skip: MUSIC_CENSORSHIP (-14 amenities)" in out
    assert "Unpriced (read the card): PUBLIC_WORKS" in out
    assert "(+2 more slots)" in out
    assert "higher tier unlocked: DIGITAL_DEMOCRACY (tier 4)" in out
    assert "Capital: +2 (Content), +1 to Happy, +3 to Ecstatic: +40 sci" in out
    assert "Culture:" not in out


def test_digest_culture_line(tmp_path):
    lines = tour_lines(visiting=100, routes={"France"})
    out = digest(parse(*lines), tmp_path, shortlist=["culture"])
    assert (
        "Culture: 100 visiting, 12.9 tourists/turn; France has 210 domestic (+5.0/turn)"
        in out
    )
    assert "our estimate about 15 turns, game countdown none" in out
    assert "no open borders: Russia +0.2/turn" in out
    assert "no trade route: Russia +0.2/turn" in out
    assert "Culture:" not in digest(parse(*lines), tmp_path)
    counting = parse(*tour_lines(countdown=40))
    assert "game countdown 40" in digest(counting, tmp_path)


def test_digest_reports_unavailable(tmp_path):
    out = digest(parse(ok=[]), tmp_path, shortlist=["culture"])
    assert "Policy cards: unavailable" in out and "Governments: unavailable" in out
    assert "Amenities: unavailable" in out and "tourism estimates unavailable" in out
    assert "Empire levers: unavailable (boom)" in digest(RuntimeError("boom"), tmp_path)
    assert "Empire levers: unavailable (no data)" in digest([], tmp_path)


# ---------------------------------------------------------------------------
# Review regressions
# ---------------------------------------------------------------------------


def test_only_slots_the_engine_accepts_are_advised():
    lines = [
        slot(0, "WILDCARD"),
        slot(1, "WILDCARD"),
        card("PICKY", accepted="1"),
        card("NOWHERE", accepted=""),
        rma("PICKY", {"SCIENCE": "900"}),
        rma("NOWHERE", {"SCIENCE": "900"}),
    ]
    rows = lv.policy_advice(parse(*lines))["ranked"]
    assert [r["name"] for r in rows] == ["PICKY"]
    assert [f["index"] for f in rows[0]["fits"]] == [1] and rows[0]["target"][
        "index"
    ] == 1


@pytest.mark.parametrize("answer", [{}, {"SCIENCE": "0"}])
def test_no_data_fallback_when_the_mod_answered(answer):
    lines = [card("ISA"), per_suzerain("ISA", "SCIENCE")]
    assert parse(*lines, rma("ISA", answer)).cards[0].estimate is None
    # No answer at all (mod absent, or the call errored) still falls back.
    assert parse(*lines).cards[0].source == "data"
    errored = parse(*lines, "LV|RMAERR|Policy|POLICY_ISA")
    assert errored.cards[0].source == "data" and errored.mod_errors == ["POLICY_ISA"]


def test_partial_card_fills_a_slot_but_replaces_nothing():
    held = [
        slot(0, "ECONOMIC", "SMALL"),
        card("SMALL", "ECONOMIC", slot=0),
        rma("SMALL", {"GOLD": "1"}),
        card("BIG", "ECONOMIC"),
        rma("BIG", {"GOLD": "900"}, unknown=1),
    ]
    row = lv.policy_advice(parse(*held))["ranked"][0]
    assert row["partial"] and row["target"] is None
    assert lv.levers_summary(parse(*held))["upgrades"] == []
    assert "BIG: +900 gold (partial) -> no clear swap" in orders._card_line(row)
    filled = lv.policy_advice(parse(slot(1, "ECONOMIC"), *held))["ranked"][0]
    assert filled["target"]["index"] == 1


def test_only_the_percent_part_of_a_slotted_card_is_divided():
    got = parse(
        slot(0, "ECONOMIC", "MIXED"),
        card("MIXED", "ECONOMIC", slot=0),
        mod(
            "MIXED",
            "MODIFIER_PLAYER_CITIES_ADJUST_CITY_YIELD_MODIFIER",
            {"YieldType": "YIELD_SCIENCE", "Amount": 20},
        ),
        mod("MIXED", lv.MOD_FLAT_PER_CITY, {"YieldType": "YIELD_SCIENCE", "Amount": 5}),
        rma("MIXED", {"SCIENCE": "25"}),
        science=100,
    )
    assert got.cards[0].estimate == {"SCIENCE": pytest.approx(20 / 1.2 + 5)}


def test_a_mixed_card_whose_percent_covers_some_cities_is_unpriced():
    got = parse(
        slot(0, "ECONOMIC", "MIXED"),
        card("MIXED", "ECONOMIC", slot=0),
        mod(
            "MIXED",
            "MODIFIER_PLAYER_CITIES_ADJUST_CITY_YIELD_MODIFIER",
            {"YieldType": "YIELD_SCIENCE", "Amount": 20},
        ),
        mod("MIXED", lv.MOD_FLAT_PER_CITY, {"YieldType": "YIELD_SCIENCE", "Amount": 5}),
        rma("MIXED", {"SCIENCE": "7"}),
        science=100,
    )
    assert got.cards[0].estimate is None


def test_failures_show_in_the_review(tmp_path):
    got = parse(
        card("ISA"),
        "LV|ERR|yield GOLD|boom",
        "LV|ERR|amenity|boom",
        "LV|RMAERR|Policy|POLICY_ISA",
        "LV|RMAERR|Government|GOVERNMENT_FASCISM",
        ok=["policy", "government", "mod", "modifiers", "suzerain"],
    )
    out = digest(got, tmp_path)
    assert "Empire levers: failed to read yield GOLD, amenity" in out
    assert "calculator errored on POLICY_ISA, GOVERNMENT_FASCISM" in out


@pytest.mark.parametrize("field_index", [3, 7], ids=["tourist", "culture"])
def test_zero_divisor_is_recorded(field_index, tmp_path):
    lines = tour_lines()
    head = lines[0].split("|")
    head[field_index] = "0"
    lines[0] = "|".join(head)
    got = parse(*lines)
    assert got.tourism is None and got.errors == ["tourism (zero divisor)"]
    assert "failed to read tourism (zero divisor)" in digest(got, tmp_path, ["culture"])


def test_formatting_error_does_not_abort_the_block(tmp_path):
    result = asdict(parse(card("ISA"), *TIER_LINES, city(1, "A", 2, 0, "CONTENT", 0)))
    result["cities"][0]["surplus"] = None
    result["governments"] = 5
    out = digest(result, tmp_path)
    assert "Amenities: unavailable (TypeError" in out
    assert "Governments: unavailable (TypeError" in out
    assert "Policy cards unslotted" in out


def no_base(lines):
    """tour_lines with our base tourism at 0, so there is nothing to divide by."""
    head = lines[0].split("|")
    head[2] = "0"
    return ["|".join(head)] + lines[1:]


def test_multipliers_without_base_tourism():
    text = (
        "Tourism: 0 (current) Tourism: 0 (lifetime) "
        "Overall [ICON_Tourism] Tourism Boosted +25% for Trade Route "
        "Overall [ICON_Tourism] Tourism Boosted +264% from Luxury Resource Monopolies "
        "Overall [ICON_Tourism] Tourism Reduced -40% for Different Governments "
        "Religious [ICON_Tourism] Tourism Reduced -50% for Enlightenment"
    )
    lines = no_base(tour_lines())
    lines[1] = lines[1].split("|[ICON_Tourism]")[0] + "|" + text
    lines[2] = lines[2].split("|[ICON_Tourism]")[0] + "|Tourism: 0 Tourism: 0"
    france, russia = parse(*lines).tourism.rivals[:2]
    assert france.multiplier == pytest.approx(1 + (25 + 264 - 40) / 100)
    # No percent lines: route +25 and Digital Democracy's -20, no open borders.
    assert russia.multiplier == pytest.approx(1.05)
    got = parse(
        *lines,
        card("HERITAGE", "WILDCARD"),
        rma("HERITAGE", {"TOURISM": "51"}),
        slot(0, "WILDCARD"),
    )
    assert got.cards[0].tourists > 0


def test_government_switch_is_new_base_and_multiplier_minus_old():
    got = parse(
        *tour_lines(),
        gov("DIGITAL_DEMOCRACY", 4, current=1),
        gov("FASCISM", 3),
        rma("DIGITAL_DEMOCRACY", {"TOURISM": "90"}, kind="Government"),
        rma("FASCISM", {"TOURISM": "190"}, kind="Government"),
    )
    rivals = [r for r in got.tourism.rivals if r.domestic]
    shift = {"France": 0.4, "Phoenicia": 0.4}
    expected = (
        sum(
            1190 * (r.multiplier + shift.get(r.name, 0)) - 1090 * r.multiplier
            for r in rivals
        )
        / 1600
    )
    assert got.governments[1].tourists == pytest.approx(expected)


def rival_growth(lines, name, culture_yield, domestic=None, met=True):
    out = []
    for line in lines:
        p = line.split("|")
        if p[1] == "RIVAL" and p[3] == name:
            p[7] = str(culture_yield)
            p[4] = "1" if met else "0"
            p[5] = str(domestic) if domestic is not None else p[5]
            if not met:
                p = p[:12] + [""]
        out.append("|".join(p))
    return out


def projection(lines):
    return lv.culture_projection(parse(*lines).tourism)


def test_projection_uses_the_latest_finish_over_all_rivals():
    # France has most domestic (210), but Russia (180) grows fast enough to finish last.
    race = projection(rival_growth(tour_lines(visiting=100), "Russia", 900))
    assert race["leader"] == "France" and race["slowest"] == "Russia"
    assert race["turns"] == 21  # 81 / (12.87 - 9.0), rounded up; France needs 15


def test_projection_leading_unknown_and_not_closing(tmp_path):
    assert projection(tour_lines())["leading"]
    fast = rival_growth(tour_lines(visiting=100), "Russia", 2000)
    race = projection(fast)
    assert race["turns"] is None and race["slowest"] == "Russia" and not race["unknown"]
    unmet = rival_growth(tour_lines(visiting=100), "Russia", 0, met=False)
    race = projection(unmet)
    assert race["turns"] is None and race["unknown"] == "Russia"
    # An unmet rival we already lead doesn't block the estimate.
    led = rival_growth(tour_lines(visiting=100), "Spain", 0, met=False)
    assert projection(led)["turns"] and projection(led)["unread"] == "Spain"
    # A rival we lead now that outgrows us before the finish does.
    overtaken = rival_growth(tour_lines(visiting=100), "Scythia", 2000)
    assert projection(overtaken)["slowest"] == "Scythia"
    assert projection(overtaken)["turns"] is None

    def line(lines):
        return digest(parse(*lines), tmp_path, ["culture"])

    assert "; leading everyone, game countdown none" in line(tour_lines())
    assert "about 0 turns" not in line(tour_lines())
    assert "our estimate unknown (Russia growth unread)" in line(unmet)
    assert "our estimate not closing on Russia" in line(fast)
    assert "if Spain doesn't outgrow us (growth unread)" in line(led)
    slow = rival_growth(tour_lines(visiting=100), "Russia", 900)
    assert "our estimate about 21 turns (Russia last)" in line(slow)


def test_review_counts_extra_cities_and_names_unpriced_governments(tmp_path):
    got = parse(
        *TIER_LINES,
        *[city(i, f"C{i}", 2, 0, "CONTENT", 0, sci=100 - i) for i in range(8)],
        gov("COMMUNISM", 3, current=1),
        gov("FASCISM", 3),
        gov("DEMOCRACY", 3),
        gov("MONARCHY", 2),
        rma("DEMOCRACY", {"GOLD": "40"}, kind="Government"),
    )
    out = digest(got, tmp_path)
    assert "  +3 more" in out
    assert "  same tier, unpriced: FASCISM\n" in out
    assert "others: DEMOCRACY +40 gold" in out


def test_the_government_we_run_never_alerts():
    before = parse(gov("COMMUNISM", 3, current=1))
    adopted = parse(gov("COMMUNISM", 3), gov("DIGITAL_DEMOCRACY", 4, current=1))
    assert wires(adopted, before) == {}


# ---------------------------------------------------------------------------
# Generated Lua against a stub engine
# ---------------------------------------------------------------------------

_ENGINE = r"""
local function info(rows, key)
    local t = {}
    for i, r in ipairs(rows) do
        t[r.Index or (i - 1)] = r
        if key then t[r[key]] = r end
    end
    return setmetatable(t, {__call = function()
        local i = 0
        return function() i = i + 1 return rows[i] end
    end})
end
local function list(items)
    return {Members = function() return ipairs(items) end}
end
Locale = {Lookup = function(s) return s end}
YieldTypes = {FOOD = 0, PRODUCTION = 1, GOLD = 2, SCIENCE = 3, CULTURE = 4, FAITH = 5}
Game = {GetLocalPlayer = function() return 0 end}
local slots = {[0] = {2, 0}, [1] = {3, -1}}
local culture = {
    GetNumPolicySlots = function() return 2 end,
    GetSlotType = function(_, s) return slots[s][1] end,
    GetSlotPolicy = function(_, s) return slots[s][2] end,
    IsPolicyUnlocked = function() return true end,
    IsPolicyObsolete = function() return false end,
    CanSlotPolicy = function(_, i) return i ~= 0 end,
    GetCurrentGovernment = function() return 1 end,
    IsGovernmentUnlocked = function() return true end,
    GetCultureYield = function() return 100 end,
    GetCostToUnlockPolicies = function() return 0 end,
    GetTouristsTo = function() return 20 end,
    GetStaycationers = function() return 30 end,
    GetTouristsFrom = function() return 7 end,
    GetTouristsFromTooltip = function()
        return "[ICON_Tourism] Tourism: 2,000 (current)[NEWLINE]Tourism: 9,600 (lifetime)"
    end,
}
local amenities = {
    GetAmenities = function() return 5 end,
    GetAmenitiesNeeded = function() return 3 end,
    GetHappiness = function() return 0 end,
    GetHappinessNonFoodYieldModifier = function() return 0 end,
}
local city = {
    GetID = function() return 65536 end,
    GetName = function() return "Rome" end,
    GetGrowth = function() return amenities end,
    GetYield = function(_, t) return 10 + t end,
    GetTrade = function() return {HasTradeRouteFrom = function() return true end} end,
}
local player = {
    GetCulture = function() return culture end,
    GetCities = function() return list({city}) end,
    GetTechs = function() return {GetScienceYield = function() return 1650 end} end,
    GetTreasury = function() return {GetGoldYield = function() return 500 end} end,
    GetReligion = function() return {GetFaithYield = function() return 40 end} end,
    GetStats = function() return {GetTourism = function() return 1000 end} end,
    GetDiplomacy = function()
        return {HasMet = function() return true end, HasOpenBordersFrom = function() return false end}
    end,
}
Players = {[0] = player, [1] = {
    GetCulture = function() return culture end,
    GetCities = function() return list({city}) end,
}}
local function minor(suzerain)
    local influence = {
        CanReceiveInfluence = function() return true end,
        GetSuzerain = function() return suzerain end,
    }
    return {GetInfluence = function() return influence end}
end
PlayerManager = {
    GetAliveMinors = function() return {minor(0), minor(0), minor(3)} end,
    GetAliveMajors = function()
        return {{GetID = function() return 0 end}, {
            GetID = function() return 1 end,
            GetCulture = function() return culture end,
        }}
    end,
    GetWasEverAliveMajorsCount = function() return 8 end,
}
PlayerConfigurations = {[1] = {GetCivilizationShortDescription = function() return "Gaul" end}}
GameInfo = {
    Policies = info({
        {Index = 0, PolicyType = "POLICY_ISA", Name = "ISA", Description = "d|[NEWLINE]e",
         GovernmentSlotType = "SLOT_DIPLOMATIC", Hash = 1},
        {Index = 1, PolicyType = "POLICY_URBAN", Name = "Urban", Description = "",
         GovernmentSlotType = "SLOT_ECONOMIC", Hash = 2},
    }),
    ObsoletePolicies = info({}),
    PolicyModifiers = info({{PolicyType = "POLICY_ISA", ModifierId = "M_ISA"}}),
    GovernmentModifiers = info({}),
    Modifiers = {M_ISA = {ModifierType = "MODIFIER_PLAYER_ADJUST_YIELD_MODIFIER_PER_TRIBUTARY"}},
    ModifierArguments = info({
        {ModifierId = "M_ISA", Name = "YieldType", Value = "YIELD_SCIENCE"},
        {ModifierId = "M_ISA", Name = "Amount", Value = "5"},
    }),
    GovernmentSlots = info({
        {Index = 2, GovernmentSlotType = "SLOT_DIPLOMATIC"},
        {Index = 3, GovernmentSlotType = "SLOT_WILDCARD"},
    }),
    Governments = info({
        {Index = 0, GovernmentType = "GOVERNMENT_CHIEFDOM", Name = "Chiefdom"},
        {Index = 1, GovernmentType = "GOVERNMENT_FASCISM", Name = "Fascism", Tier = "Tier3",
         OtherGovernmentIntolerance = -20},
    }),
    Government_SlotCounts = info({
        {GovernmentType = "GOVERNMENT_FASCISM", GovernmentSlotType = "SLOT_MILITARY", NumSlots = 4},
    }),
    Happinesses = info({
        {HappinessType = "HAPPINESS_CONTENT", Name = "Content", MinimumAmenityScore = 0,
         MaximumAmenityScore = 2, NonFoodYieldModifier = 0},
        {HappinessType = "HAPPINESS_HAPPY", Name = "Happy", MinimumAmenityScore = 3,
         NonFoodYieldModifier = 10},
    }),
    GlobalParameters = {
        TOURISM_TOURISM_TO_MOVE_CITIZEN = {Value = "200"},
        TOURISM_CONFLICTING_GOVERNMENT_MULTIPLIER = {Value = "1"},
        TOURISM_OPEN_BORDERS_BONUS = {Value = "25"},
        TOURISM_TRADE_ROUTE_BONUS = {Value = "25"},
        TOURISM_CULTURE_PER_CITIZEN = {Value = "100"},
    },
}
"""

_MOD = r"""
ExposedMembers = {RMA = {CalculateModifierEffect = function(kind, name)
    if kind == "Government" then return "", {AMENITY = 5, GOLD = 0}, "", false end
    if name == "POLICY_URBAN" then error("mod broke") end
    return "", {SCIENCE = 60.5, CULTURE = 0}, "", true
end}}
"""


def _run(extra=""):
    lines = run_generated(CAPTURE_PRINT + _ENGINE + extra, lv.build_levers_query())
    assert lines[-1] == "---END---"
    got = lv.parse_levers_response(lines)
    assert got is not None
    return got


@needs_lua
def test_lua_scan_without_the_mod():
    got = _run()
    assert got.errors == []
    isa, urban = got.cards
    assert (isa.slot_index, isa.accepted_slots) == (0, None)
    assert (urban.slot_index, urban.accepted_slots) == (None, [0, 1])
    assert isa.description == "d/ e"
    assert got.suzerains == 2 and got.change_cost == 0
    assert got.yields["SCIENCE"] == 1650 and got.yields["PRODUCTION"] == 11
    assert isa.source == "data"
    assert isa.estimate == {"SCIENCE": pytest.approx(1650 * 0.1 / 1.1)}
    assert [(s.slot_type, s.policy_type) for s in got.slots] == [
        ("SLOT_DIPLOMATIC", "POLICY_ISA"),
        ("SLOT_WILDCARD", None),
    ]
    chiefdom, fascism = got.governments
    assert (chiefdom.tier, fascism.tier, fascism.current) == (0, 3, True)
    assert fascism.slots["military"] == 4 and fascism.estimate is None
    assert got.cities[0].surplus == 2 and got.cities[0].to_next == 1
    t = got.tourism
    assert (t.divisor, t.visiting, t.domestic, t.turns_until_victory) == (
        1600,
        20,
        30,
        -1,
    )
    rival = t.rivals[0]
    assert (rival.name, rival.current, rival.multiplier) == ("Gaul", 2000, 2)
    assert rival.trade_route and not rival.open_borders


@needs_lua
def test_lua_scan_with_the_mod_and_a_call_that_raises():
    got = _run(_MOD)
    assert got.errors == []
    isa, urban = got.cards
    assert isa.source == "mod" and isa.partial
    assert isa.estimate == {"SCIENCE": pytest.approx(55)}
    assert urban.estimate is None
    assert got.governments[0].estimate == {"AMENITY": 5}


@needs_lua
def test_lua_section_failure_keeps_the_rest():
    got = _run(
        "GameInfo.Happinesses = nil\nPlayerManager.GetWasEverAliveMajorsCount = nil\n"
    )
    assert sorted(got.errors) == ["amenity", "tourism"]
    assert got.cities is None and got.tourism is None
    assert len(got.cards) == 2 and got.suzerains == 2


@needs_lua
def test_lua_records_accepted_slots():
    got = _run(
        "local c = Players[0]:GetCulture()\n"
        "c.CanSlotPolicy = function(_, i, s) return i == 1 and s == 1 end\n"
    )
    assert [c.accepted_slots for c in got.cards] == [None, [1]]


@needs_lua
@pytest.mark.parametrize(
    "answer, source, errored",
    [
        ('return "", {}, "", false', None, False),
        ('return "", {SCIENCE = 0}, "", true', None, False),
        ('return "(error)", nil, "no table"', "data", True),
        ('error("broke")', "data", True),
    ],
)
def test_lua_mod_answers_and_errors(answer, source, errored):
    rma_stub = (
        "ExposedMembers = {RMA = {CalculateModifierEffect = function() "
        + answer
        + " end}}\n"
    )
    got = _run(
        rma_stub + "GameInfo.PolicyModifiers = setmetatable({}, {__call = function()\n"
        "  local done = false\n"
        "  return function()\n"
        "    if done then return nil end\n"
        "    done = true\n"
        '    return {PolicyType = "POLICY_URBAN", ModifierId = "M_ISA"}\n'
        "  end\n"
        "end})\n"
    )
    urban = got.cards[1]
    assert urban.source == source
    assert ("POLICY_URBAN" in got.mod_errors) is errored


@needs_lua
def test_lua_failed_total_is_reported():
    got = _run("Players[0].GetTreasury = nil\n")
    assert got.errors == ["yield GOLD"] and "GOLD" not in got.yields
