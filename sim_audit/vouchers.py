"""Voucher payload builders and independent replay verification.

Two independent voucher families exist:

* 评比证 (evaluation certificate) — issued by the tournament desk seal.  The full
  certificate carries the whole season roster, every registered fixture, the
  raw match specs, the recomputed settlements, all ordering constraints and
  their sources, receipts and cycle evidence.  The pair certificate carries
  only the pair-sufficient constraints plus their match proofs.
* 任命条款 (appointment terms) — issued by the appointment committee seal,
  holding incumbent, designated challenger and required lead.

A decision binds one terms voucher to one evaluation voucher and is itself
sealed by the committee.
"""
from __future__ import annotations

from typing import Any

from .canon import content_hash
from .graph import build_graph, cycle_reports
from .settlement import settle_match
from .signing import verify_envelope


# ---------------------------------------------------------------- receipts

def tie_slip_receipt(settlement: dict[str, Any]) -> dict[str, Any]:
    return {
        "receipt_id": f"RCP-TIE-{settlement['match_id']}",
        "receipt_kind": "tie_slip",
        "title": "同分单回执（胜段数相等，不产生先后约束）",
        "season_id": settlement["season_id"],
        "match_id": settlement["match_id"],
        "fixture_id": settlement["fixture_id"],
        "pair": settlement["pair"],
        "segment_tally": settlement["segment_tally"],
        "segment_returns": [
            {
                "segment": r["segment"],
                "team_a": r["team_a"],
                "team_b": r["team_b"],
                "team_a_net_return": r["team_a_net_return"],
                "team_b_net_return": r["team_b_net_return"],
                "segment_winner": r["segment_winner"],
            }
            for r in settlement["segment_comparison"]
        ],
        "basis": "双方在全部指定共同片段上均已结算；胜段数相同（平段不计），故仅回执、不立约束。",
        "evidence_hash": settlement["settlement_hash"],
    }


def missing_document_receipt(settlement: dict[str, Any]) -> dict[str, Any]:
    return {
        "receipt_id": f"RCP-MISS-{settlement['match_id']}",
        "receipt_kind": "missing_document_slip",
        "title": "缺卷单回执（指定片段缺失，对赛暂不能产生结论）",
        "season_id": settlement["season_id"],
        "match_id": settlement["match_id"],
        "fixture_id": settlement["fixture_id"],
        "pair": settlement["pair"],
        "missing_segments": settlement["missing_segments"],
        "data_errors": settlement["data_errors"],
        "segment_tally": settlement["segment_tally"],
        "basis": "缺少本期事先指定的行情片段或末价，无法完成双方同片段结算；该对赛不产生约束，列入必办对赛未齐。",
        "evidence_hash": settlement["settlement_hash"],
    }


def unplayed_team_notice(season_id: str, team_ids: list[str]) -> dict[str, Any]:
    return {
        "receipt_id": f"RCP-UNPLAYED-{season_id}",
        "receipt_kind": "unplayed_team_notice",
        "title": "未上场队受理回执（在册但本期无已登记对赛）",
        "season_id": season_id,
        "team_ids": team_ids,
        "basis": "队伍在赛季名册内但没有任何已登记且结算的对赛；不凭空产生先后约束，排名求解时作为可自由插入的完整名次成员处理。",
    }


def cycle_conflict_report(season_id: str, cycles: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "receipt_id": f"RCP-CYCLE-{season_id}",
        "receipt_kind": "cycle_conflict_report",
        "title": "约束成环冲突据（指出导致冲突的对赛）",
        "season_id": season_id,
        "cycle_count": len(cycles),
        "cycles": cycles,
        "basis": "有效约束构成有向环，不存在满足全部约束的完整名次表；相关对赛必须更正或补齐后才能任命。",
    }


def pair_request_queue_receipt(
    request_id: str, season_id: str, challenger: str, incumbent: str, reason: str
) -> dict[str, Any]:
    return {
        "receipt_id": f"RCP-PAIRQ-{request_id}",
        "receipt_kind": "pair_voucher_queued",
        "title": "单发评比证请求待签回执（新的一对须等赛事台签证）",
        "season_id": season_id,
        "request_id": request_id,
        "challenger": challenger,
        "incumbent": incumbent,
        "reason": reason,
        "basis": "赛事台暂停计算或服务不可用期间，单发评比证不能签发；请求留档，恢复并齐件后按同一求解器出证。",
    }


# ---------------------------------------------------------------- terms

def build_terms_payload(
    *,
    terms_id: str,
    season_id: str,
    committee: str,
    incumbent: str,
    challenger: str,
    min_lead: int,
    version: int = 1,
    supersedes: str | None = None,
    issued_at: str,
    note: str = "",
) -> dict[str, Any]:
    if min_lead < 1:
        raise ValueError("min_lead must be >= 1")
    return {
        "kind": "appointment_terms",
        "terms_id": terms_id,
        "version": version,
        "supersedes": supersedes,
        "season_id": season_id,
        "issuer": committee,
        "incumbent": incumbent,
        "challenger": challenger,
        "min_lead": int(min_lead),
        "lead_definition": "完整名次表中 pos(incumbent) - pos(challenger) 的最小可能值（最小保证领先数）须 >= min_lead",
        "decision_rule": "每个满足全部有效约束的完整名次表都使挑战者领先在岗者至少 min_lead 名，才核准交任；否则保留现任或暂缓。",
        "issued_at": issued_at,
        "note": note,
    }


# ---------------------------------------------------------------- evaluation certs

def constraints_from_settlements(settlements: list[dict[str, Any]]) -> list[dict[str, Any]]:
    constraints: list[dict[str, Any]] = []
    for s in settlements:
        if s["verdict"] in ("WIN_A", "WIN_B"):
            constraints.append({
                "edge_id": f"EDGE-{s['match_id']}",
                "match_id": s["match_id"],
                "fixture_id": s["fixture_id"],
                "season_id": s["season_id"],
                "winner": s["winner"],
                "loser": s["loser"],
                "source_tally": s["segment_tally"],
                "source_verdict": s["verdict"],
                "evidence_hash": s["settlement_hash"],
                "source": "segment_by_segment_net_return",
            })
    return constraints


def fixture_status_map(
    registrations: list[dict[str, Any]], settlements_by_fixture: dict[str, dict[str, Any]]
) -> dict[str, str]:
    status: dict[str, str] = {}
    for reg in registrations:
        fid = reg["fixture_id"]
        s = settlements_by_fixture.get(fid)
        if s is None:
            status[fid] = "PENDING"
        elif s["verdict"] == "MISSING_DOCUMENT":
            status[fid] = "MISSING_DOCUMENT"
        elif s["verdict"] == "TIE":
            status[fid] = "SETTLED_TIE"
        else:
            status[fid] = "SETTLED_WIN"
    return status


def build_full_cert_payload(
    *,
    cert_id: str,
    season_id: str,
    period: str,
    desk_name: str,
    roster: list[dict[str, str]],
    registrations: list[dict[str, Any]],
    match_entries: list[dict[str, Any]],
    receipts: list[dict[str, Any]],
    cycles: list[dict[str, Any]],
    period_complete: bool,
    fixture_status: dict[str, str],
    issued_at: str,
    version: int = 1,
    prev_cert_id: str | None = None,
    correction_note: str = "",
    ranking_analysis: dict[str, Any] | None = None,
) -> dict[str, Any]:
    settlements = [e["settlement"] for e in match_entries]
    constraints = constraints_from_settlements(settlements)
    return {
        "kind": "evaluation_certificate_full",
        "cert_id": cert_id,
        "version": version,
        "prev_cert_id": prev_cert_id,
        "correction_note": correction_note,
        "season_id": season_id,
        "period": period,
        "issuer": desk_name,
        "issued_at": issued_at,
        "delivery": "single self-contained signed JSON file (canonical payload + HMAC seal; replay from embedded specs)",
        "roster": roster,
        "registered_fixtures": registrations,
        "match_entries": match_entries,
        "settlements": settlements,
        "constraints": constraints,
        "receipts": receipts,
        "cycle_conflicts": cycles,
        "period_complete": period_complete,
        "mandatory_fixture_status": fixture_status,
        "ranking_analysis": ranking_analysis or {},
        "replay_instructions": (
            "对每个 match_entry 用 sim_audit.settlement.settle_match(spec) 重算，"
            "比对 settlement_hash 与 segment_tally/verdict；再由全部 WIN 结算重建 constraints 比对；"
            "最后用 graph 模块求环与最小保证领先。"
        ),
    }


def build_pair_cert_payload(
    *,
    cert_id: str,
    season_id: str,
    desk_name: str,
    roster: list[dict[str, str]],
    request: dict[str, str],
    necessary_constraints: list[dict[str, Any]],
    necessary_entries: list[dict[str, Any]],
    included_receipts: list[dict[str, Any]],
    sufficiency: dict[str, Any],
    desk_result: dict[str, Any],
    source_full_cert_id: str,
    issued_at: str,
    version: int = 1,
) -> dict[str, Any]:
    return {
        "kind": "evaluation_certificate_pair",
        "cert_id": cert_id,
        "version": version,
        "season_id": season_id,
        "issuer": desk_name,
        "issued_at": issued_at,
        "delivery": "single-pair signed JSON voucher carrying only necessary matches and proofs",
        "request": request,
        "roster": roster,
        "constraints": necessary_constraints,
        "match_entries": necessary_entries,
        "receipts": included_receipts,
        "sufficiency": sufficiency,
        "desk_result": desk_result,
        "source_full_cert_id": source_full_cert_id,
        "replay_instructions": (
            "重算内嵌对局结算并核验约束来源；在本凭单约束上独立求 min pos(incumbent)-pos(challenger)，"
            "须等于 desk_result.guaranteed_lead，并核验 desk_result.witness_order 为合法完整名次。"
        ),
    }


# ---------------------------------------------------------------- decisions

def build_decision_payload(
    *,
    decision_id: str,
    request_id: str,
    season_id: str,
    route: str,
    terms_envelope: dict[str, Any],
    cert_envelope: dict[str, Any],
    evaluation: dict[str, Any],
    decided_at: str,
) -> dict[str, Any]:
    tp = terms_envelope["payload"]
    cp = cert_envelope["payload"]
    return {
        "kind": "appointment_decision",
        "decision_id": decision_id,
        "request_id": request_id,
        "season_id": season_id,
        "route": route,
        "decided_at": decided_at,
        "terms_ref": {
            "terms_id": tp["terms_id"],
            "version": tp["version"],
            "incumbent": tp["incumbent"],
            "challenger": tp["challenger"],
            "min_lead": tp["min_lead"],
            "terms_hash": content_hash(tp),
            "terms_signature": terms_envelope.get("signature"),
            "terms_seal_id": terms_envelope.get("seal_id"),
        },
        "evaluation_ref": {
            "cert_kind": cp["kind"],
            "cert_id": cp["cert_id"],
            "cert_hash": content_hash(cp),
            "cert_canonical_sha256": cert_envelope.get("canonical_sha256"),
            "cert_signature": cert_envelope.get("signature"),
            "cert_seal_id": cert_envelope.get("seal_id"),
        },
        "evaluation": evaluation,
    }


# ---------------------------------------------------------------- replay

def replay_certificate(envelope: dict[str, Any], desk_seal) -> dict[str, Any]:
    """Independently verify signature and replay every embedded settlement."""
    ok, reason = verify_envelope(envelope, desk_seal)
    report: dict[str, Any] = {"signature_ok": ok, "signature_reason": reason,
                             "settlements_replayed": 0, "settlement_failures": [],
                             "constraint_mismatches": [], "graph_errors": []}
    if not ok:
        report["replay_ok"] = False
        return report
    payload = envelope["payload"]
    entries = payload.get("match_entries", [])
    rebuilt_constraints: list[dict[str, Any]] = []
    for entry in entries:
        spec = entry["spec"]
        embedded = entry["settlement"]
        try:
            recomputed = settle_match(spec)
        except Exception as exc:  # replay must surface, not crash
            report["settlement_failures"].append({"match_id": spec.get("match_id"), "error": str(exc)})
            continue
        report["settlements_replayed"] += 1
        if recomputed["settlement_hash"] != embedded.get("settlement_hash"):
            report["settlement_failures"].append({
                "match_id": spec.get("match_id"),
                "error": "settlement hash mismatch on replay",
                "recomputed_hash": recomputed["settlement_hash"],
                "embedded_hash": embedded.get("settlement_hash"),
            })
        if recomputed["verdict"] != embedded.get("verdict"):
            report["settlement_failures"].append({
                "match_id": spec.get("match_id"),
                "error": f"verdict mismatch {recomputed['verdict']} != {embedded.get('verdict')}",
            })
        rebuilt_constraints.extend(constraints_from_settlements([recomputed]))

    # Compare constraint facts (match -> winner/loser) with the signed payload.
    def fact(c: dict[str, Any]) -> tuple[str, str, str]:
        return (c["match_id"], c["winner"], c["loser"])

    signed_facts = sorted(fact(c) for c in payload.get("constraints", []))
    rebuilt_facts = sorted(fact(c) for c in rebuilt_constraints)
    if signed_facts != rebuilt_facts:
        report["constraint_mismatches"].append({
            "signed": signed_facts,
            "replayed": rebuilt_facts,
        })

    # Graph health from the signed constraints.
    try:
        team_ids = [t["team_id"] if isinstance(t, dict) else t for t in payload["roster"]]
        g = build_graph(team_ids, payload.get("constraints", []))
        report["cycles"] = cycle_reports(g)
    except Exception as exc:
        report["graph_errors"].append(str(exc))

    report["replay_ok"] = (
        not report["settlement_failures"]
        and not report["constraint_mismatches"]
        and not report["graph_errors"]
    )
    return report
