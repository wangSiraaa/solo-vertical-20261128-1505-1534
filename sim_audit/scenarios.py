"""Deterministic scenario fixtures for the audit rehearsal.

All trades are explicit paper fills with exact Decimal prices; the settlement
engine derives fees and segment net returns, so every printed number is
replayed rather than hard-coded.
"""
from __future__ import annotations

from typing import Any

FEE_RATE = "0.0005"  # 5 bps per notional, charged on every paper fill


def fill(seq: int, segment: str, team: str, side: str, qty: int, price: float | str) -> dict[str, Any]:
    return {"seq": seq, "segment": segment, "team": team, "side": side,
            "qty": str(qty), "price": str(price)}


def reg(fixture_id: str, match_id: str, pair: list[str], required: list[str], registered_at: str) -> dict[str, Any]:
    return {"fixture_id": fixture_id, "match_id": match_id, "pair": pair,
            "required_segments": required, "registered_at": registered_at}


# ===================================================================== S3
# Three teams 甲(jia) 乙(yi) 丙(bing): 甲赢乙、乙赢丙 -> chain forces lead 2.
# The BC settlement is then corrected to a tie, restored, and the threshold
# is raised to 3.

ROSTER_S3 = [
    {"team_id": "jia", "name": "甲"},
    {"team_id": "yi", "name": "乙"},
    {"team_id": "bing", "name": "丙"},
]

T_S3_REG = "2026-11-20T09:00:00Z"
T_S3_SETTLE1 = "2026-11-25T18:00:00Z"
T_S3_CERT1 = "2026-11-25T19:00:00Z"
T_S3_CORRECT_TIE = "2026-11-26T10:30:00Z"
T_S3_CERT2 = "2026-11-26T11:00:00Z"
T_S3_RESTORE = "2026-11-27T09:15:00Z"
T_S3_CERT3 = "2026-11-27T09:30:00Z"
T_S3_TERMS1 = "2026-11-25T20:00:00Z"
T_S3_TERMS3 = "2026-11-27T10:00:00Z"


def s3_registrations() -> list[dict[str, Any]]:
    return [
        reg("F_AB", "M_AB", ["jia", "yi"], ["s1", "s2", "s3"], T_S3_REG),
        reg("F_BC", "M_BC", ["yi", "bing"], ["s1", "s2", "s3"], T_S3_REG),
    ]


def s3_match_ab() -> dict[str, Any]:
    """甲 vs 乙: 甲 wins segments s1/s2, 乙 wins s3 -> 甲≻乙 (2:1)."""
    return {
        "match_id": "M_AB", "fixture_id": "F_AB", "season_id": "S3-CHAIN",
        "pair": ["jia", "yi"], "fee_rate": FEE_RATE, "fixed_fee": "0",
        "end_price": "105", "required_segments": ["s1", "s2", "s3"],
        "registered_at": T_S3_REG, "settled_at": T_S3_SETTLE1,
        "segments": {"s1": {"end_price": "102"}, "s2": {"end_price": "99"}, "s3": {"end_price": "105"}},
        "fills": [
            fill(1, "s1", "jia", "BUY", 1000, 100),
            fill(2, "s1", "yi", "BUY", 1000, 101),
            fill(3, "s2", "jia", "SELL", 1000, 100),
            fill(4, "s2", "yi", "BUY", 1000, 100),
            fill(5, "s3", "jia", "BUY", 1000, 104),
            fill(6, "s3", "yi", "BUY", 1000, 100),
        ],
    }


def s3_match_bc_win() -> dict[str, Any]:
    """乙 vs 丙 original/restored settlement: 乙 wins s1/s3, 丙 wins s2 -> 乙≻丙 (2:1)."""
    return {
        "match_id": "M_BC", "fixture_id": "F_BC", "season_id": "S3-CHAIN",
        "pair": ["yi", "bing"], "fee_rate": FEE_RATE, "fixed_fee": "0",
        "end_price": "102", "required_segments": ["s1", "s2", "s3"],
        "registered_at": T_S3_REG, "settled_at": T_S3_SETTLE1,
        "segments": {"s1": {"end_price": "100"}, "s2": {"end_price": "98"}, "s3": {"end_price": "102"}},
        "fills": [
            fill(1, "s1", "yi", "BUY", 1000, 99),
            fill(2, "s1", "bing", "BUY", 1000, 100),
            fill(3, "s2", "bing", "SELL", 1000, 100),
            fill(4, "s2", "yi", "BUY", 1000, 100),
            fill(5, "s3", "yi", "BUY", 1000, 100),
            fill(6, "s3", "bing", "BUY", 1000, 101),
        ],
    }


def s3_match_bc_tie_correction() -> dict[str, Any]:
    """Corrected BC: s3 becomes identical trading for both sides -> tie segment.

    Tally becomes 乙 1, 丙 1, tie 1 => match verdict TIE, no constraint.
    """
    spec = s3_match_bc_win()
    spec["settled_at"] = T_S3_CORRECT_TIE
    spec["fills"] = [
        fill(1, "s1", "yi", "BUY", 1000, 99),
        fill(2, "s1", "bing", "BUY", 1000, 100),
        fill(3, "s2", "bing", "SELL", 1000, 100),
        fill(4, "s2", "yi", "BUY", 1000, 100),
        fill(5, "s3", "yi", "BUY", 1000, 100),
        fill(6, "s3", "bing", "BUY", 1000, 100),  # identical to 乙's s3 trade
    ]
    return spec


# ===================================================================== S20
# Twenty teams; two unrelated registered fixtures cover only four teams:
# F20-1 甲(jia) vs 丙(bing, incumbent); F20-2 乙(yi) vs 戊(wu).
# 丁(ding) is on the roster but never plays; the challenger is switched to
# 丁 during the desk pause.  Roster order doubles as canonical tie-break.

def s20_roster() -> list[dict[str, str]]:
    names = {"jia": "甲", "yi": "乙", "bing": "丙", "ding": "丁", "wu": "戊"}
    roster = [{"team_id": tid, "name": names[tid]} for tid in ["jia", "yi", "bing", "ding", "wu"]]
    for i in range(6, 21):
        tid = f"t{i:02d}"
        roster.append({"team_id": tid, "name": f"队{i:02d}"})
    return roster


T_S20_REG = "2026-11-28T09:00:00Z"
T_S20_SETTLE = "2026-11-30T18:00:00Z"
T_S20_CERT = "2026-11-30T20:00:00Z"
T_S20_T1 = "2026-12-01T09:00:00Z"
T_S20_R1_FULL = "2026-12-01T09:10:00Z"
T_S20_R1_PAIR = "2026-12-01T09:15:00Z"
T_S20_PAUSE = "2026-12-01T10:00:00Z"
T_S20_T2 = "2026-12-01T10:05:00Z"
T_S20_R2_OFFLINE = "2026-12-01T10:15:00Z"
T_S20_RESUME = "2026-12-02T08:00:00Z"
T_S20_R2_PAIR = "2026-12-02T08:10:00Z"
T_S20_RECONCILE = "2026-12-02T08:20:00Z"


def s20_registrations() -> list[dict[str, Any]]:
    return [
        reg("F20-1", "M20_1", ["jia", "bing"], ["g1", "g2", "g3"], T_S20_REG),
        reg("F20-2", "M20_2", ["yi", "wu"], ["h1", "h2"], T_S20_REG),
    ]


def s20_match_jia_bing() -> dict[str, Any]:
    """甲 beats 丙 on segments 2:1 -> single direct edge 甲≻丙 (guaranteed lead 1)."""
    return {
        "match_id": "M20_1", "fixture_id": "F20-1", "season_id": "S20-SEASON",
        "pair": ["jia", "bing"], "fee_rate": FEE_RATE, "fixed_fee": "0",
        "end_price": "105", "required_segments": ["g1", "g2", "g3"],
        "registered_at": T_S20_REG, "settled_at": T_S20_SETTLE,
        "segments": {"g1": {"end_price": "102"}, "g2": {"end_price": "99"}, "g3": {"end_price": "105"}},
        "fills": [
            fill(1, "g1", "jia", "BUY", 1000, 100),
            fill(2, "g1", "bing", "BUY", 1000, 101),
            fill(3, "g2", "jia", "SELL", 1000, 100),
            fill(4, "g2", "bing", "BUY", 1000, 100),
            fill(5, "g3", "jia", "BUY", 1000, 104),
            fill(6, "g3", "bing", "BUY", 1000, 100),
        ],
    }


def s20_match_yi_wu() -> dict[str, Any]:
    """Unrelated fixture: 乙 beats 戊 2:0 -> edge 乙≻戊."""
    return {
        "match_id": "M20_2", "fixture_id": "F20-2", "season_id": "S20-SEASON",
        "pair": ["yi", "wu"], "fee_rate": FEE_RATE, "fixed_fee": "0",
        "end_price": "102", "required_segments": ["h1", "h2"],
        "registered_at": T_S20_REG, "settled_at": T_S20_SETTLE,
        "segments": {"h1": {"end_price": "100"}, "h2": {"end_price": "102"}},
        "fills": [
            fill(1, "h1", "yi", "BUY", 1000, 99),
            fill(2, "h1", "wu", "BUY", 1000, 100),
            fill(3, "h2", "yi", "BUY", 1000, 100),
            fill(4, "h2", "wu", "BUY", 1000, 101),
        ],
    }


# ===================================================================== S4
# Exception intake season: a well-founded tie slip, a missing-document slip,
# a reciprocal three-team cycle, and two never-played teams.

def s4_roster() -> list[dict[str, str]]:
    return [
        {"team_id": "ta", "name": "同分甲"},
        {"team_id": "tb", "name": "同分乙"},
        {"team_id": "ma", "name": "缺卷丙"},
        {"team_id": "mb", "name": "缺卷丁"},
        {"team_id": "ca", "name": "环戊"},
        {"team_id": "cb", "name": "环己"},
        {"team_id": "cc", "name": "环庚"},
        {"team_id": "u1", "name": "未上场辛"},
        {"team_id": "u2", "name": "未上场壬"},
    ]


T_S4_REG = "2026-12-01T08:00:00Z"
T_S4_SETTLE = "2026-12-01T15:00:00Z"
T_S4_CERT = "2026-12-01T16:00:00Z"
T_S4_DECISION = "2026-12-01T16:20:00Z"


def s4_registrations() -> list[dict[str, Any]]:
    return [
        reg("F_TIE", "M_TIE", ["ta", "tb"], ["q1", "q2", "q3"], T_S4_REG),
        reg("F_MISS", "M_MISS", ["ma", "mb"], ["r1", "r2"], T_S4_REG),
        reg("F_C1", "M_C1", ["ca", "cb"], ["k1", "k2"], T_S4_REG),
        reg("F_C2", "M_C2", ["cb", "cc"], ["l1", "l2"], T_S4_REG),
        reg("F_C3", "M_C3", ["cc", "ca"], ["m1", "m2"], T_S4_REG),
    ]


def s4_match_tie() -> dict[str, Any]:
    return {
        "match_id": "M_TIE", "fixture_id": "F_TIE", "season_id": "S4-EXCEPT",
        "pair": ["ta", "tb"], "fee_rate": FEE_RATE, "end_price": "102",
        "required_segments": ["q1", "q2", "q3"],
        "registered_at": T_S4_REG, "settled_at": T_S4_SETTLE,
        "segments": {"q1": {"end_price": "102"}, "q2": {"end_price": "98"}, "q3": {"end_price": "102"}},
        "fills": [
            fill(1, "q1", "ta", "BUY", 1000, 100),
            fill(2, "q1", "tb", "BUY", 1000, 101),
            fill(3, "q2", "tb", "SELL", 1000, 100),
            fill(4, "q2", "ta", "BUY", 1000, 100),
            fill(5, "q3", "ta", "BUY", 1000, 100),
            fill(6, "q3", "tb", "BUY", 1000, 100),
        ],
    }


def s4_match_missing() -> dict[str, Any]:
    """Designated segment r2 is absent from the market fragment bundle."""
    return {
        "match_id": "M_MISS", "fixture_id": "F_MISS", "season_id": "S4-EXCEPT",
        "pair": ["ma", "mb"], "fee_rate": FEE_RATE, "end_price": "100",
        "required_segments": ["r1", "r2"],
        "registered_at": T_S4_REG, "settled_at": T_S4_SETTLE,
        "segments": {"r1": {"end_price": "100"}},  # r2 缺卷
        "fills": [
            fill(1, "r1", "ma", "BUY", 1000, 99),
            fill(2, "r1", "mb", "BUY", 1000, 100),
        ],
    }


def _cycle_match(match_id: str, fixture_id: str, winner: str, loser: str,
                 s1: str, s2: str) -> dict[str, Any]:
    return {
        "match_id": match_id, "fixture_id": fixture_id, "season_id": "S4-EXCEPT",
        "pair": [winner, loser], "fee_rate": FEE_RATE, "end_price": "103",
        "required_segments": [s1, s2],
        "registered_at": T_S4_REG, "settled_at": T_S4_SETTLE,
        "segments": {s1: {"end_price": "101"}, s2: {"end_price": "103"}},
        "fills": [
            fill(1, s1, winner, "BUY", 1000, 100),
            fill(2, s1, loser, "BUY", 1000, 101),   # filled at the fragment end -> fee drag, loses s1
            fill(3, s2, winner, "BUY", 1000, 100),   # +2950 net
            fill(4, s2, loser, "BUY", 1000, 103),    # zero gross at end 103, fee drag
        ],
    }


def s4_cycle_matches() -> list[dict[str, Any]]:
    return [
        _cycle_match("M_C1", "F_C1", "ca", "cb", "k1", "k2"),  # 环戊 > 环己
        _cycle_match("M_C2", "F_C2", "cb", "cc", "l1", "l2"),  # 环己 > 环庚
        _cycle_match("M_C3", "F_C3", "cc", "ca", "m1", "m2"),  # 环庚 > 环戊 -> 环
    ]
