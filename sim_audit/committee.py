"""Appointment committee: terms + evaluation voucher -> signed decision.

The committee only ever sees a sealed evaluation voucher (full season cert or
single-pair cert) and its own sealed terms.  It independently verifies the
voucher and re-solves the guarantee, then applies the threshold.  Suspension
reasons (cycle / missing mandatory fixtures) take precedence over a numeric
decision, matching the audit charter.
"""
from __future__ import annotations

from typing import Any

from .graph import build_graph, min_guaranteed_lead, verify_witness
from .signing import verify_envelope
from .vouchers import replay_certificate

VERDICT_APPROVE = "APPROVE_HANDOVER"
VERDICT_RETAIN = "RETAIN_INCUMBENT"
VERDICT_SUSPEND_CYCLE = "SUSPEND_CYCLE"
VERDICT_SUSPEND_MISSING = "SUSPEND_MISSING_DOCUMENTS"
VERDICT_INVALID = "INVALID_VOUCHER"
VERDICT_NO_PAIR_VOUCHER = "WAITING_PAIR_VOUCHER"


class CommitteeError(ValueError):
    pass


def _roster_ids(cert_payload: dict[str, Any]) -> list[str]:
    return [t["team_id"] if isinstance(t, dict) else t for t in cert_payload["roster"]]


def evaluate_terms_against_cert(
    terms_envelope: dict[str, Any],
    cert_envelope: dict[str, Any],
    desk_seal,
    committee_seal=None,
    *,
    verify_signature: bool = True,
    replay: bool = True,
) -> dict[str, Any]:
    """Return the unsigned evaluation body embedded in an appointment decision."""
    terms = terms_envelope.get("payload", {})
    cert = cert_envelope.get("payload", {})
    result: dict[str, Any] = {
        "handover_authorized": False,
        "verdict": VERDICT_INVALID,
        "guaranteed_lead": None,
        "required_lead": terms.get("min_lead") if isinstance(terms, dict) else None,
        "witness_order": None,
        "witness_check": None,
        "blockers": [],
        "reasons": [],
        "replay": None,
    }

    if committee_seal is not None:
        tok, twhy = verify_envelope(terms_envelope, committee_seal)
        if not tok:
            result["reasons"].append(f"任命条款签封校验失败: {twhy}")
            return result
    if not isinstance(terms, dict) or terms.get("kind") != "appointment_terms":
        result["reasons"].append("任命条款凭单格式无效")
        return result
    if cert.get("kind") not in ("evaluation_certificate_full", "evaluation_certificate_pair"):
        result["reasons"].append("评比证格式无效")
        return result
    if terms.get("season_id") != cert.get("season_id"):
        result["reasons"].append(
            f"赛季不一致: terms={terms.get('season_id')} cert={cert.get('season_id')}")
        return result

    if verify_signature:
        vok, vwhy = verify_envelope(cert_envelope, desk_seal)
        if not vok:
            result["reasons"].append(f"评比证签封校验失败: {vwhy}")
            return result
    if replay:
        rep = replay_certificate(cert_envelope, desk_seal)
        result["replay"] = {k: v for k, v in rep.items() if k != "cycles"}
        if not rep["replay_ok"]:
            result["reasons"].append("评比证独立重演失败：" + "; ".join(
                f"{x}" for x in rep["settlement_failures"] + rep["constraint_mismatches"] + rep["graph_errors"]))
            return result

    challenger = terms["challenger"]
    incumbent = terms["incumbent"]
    k = int(terms["min_lead"])
    teams = _roster_ids(cert)
    if challenger not in teams or incumbent not in teams:
        result["reasons"].append("指定对赛队伍不在评比证名册内（新的一对须先由赛事台签证）")
        return result

    # --- suspension blockers carried by the voucher -----------------------
    if cert["kind"] == "evaluation_certificate_full":
        cycles = cert.get("cycle_conflicts", []) or []
        missing = [
            {"fixture_id": fid, "status": st}
            for fid, st in cert.get("mandatory_fixture_status", {}).items()
            if st in ("MISSING_DOCUMENT", "PENDING")
        ]
        if cycles:
            result["verdict"] = VERDICT_SUSPEND_CYCLE
            result["blockers"].append("cycle")
            result["cycle_conflicts"] = cycles
            result["reasons"].append(
                f"有效约束成环 {len(cycles)} 个，不存在满足全部约束的完整名次表；暂缓任命，冲突对赛见 cycle_conflicts。")
        if missing:
            result["blockers"].append("missing_fixtures")
            result["missing_fixtures"] = missing
            result["reasons"].append(
                f"本期必办对赛未收齐 {len(missing)} 场（缺卷/未结算）；暂缓任命：{missing}")
        if result["blockers"]:
            return result

    else:  # pair certificate: its signed sufficiency + desk result are the scope
        if cert.get("sufficiency", {}).get("full_cycle_count"):
            result["verdict"] = VERDICT_SUSPEND_CYCLE
            result["blockers"].append("cycle")
            result["cycle_conflicts"] = cert.get("relevant_cycle_conflicts", [])
            result["reasons"].append("单发评比证所涉约束成环；暂缓任命并退回赛事台")
            return result
        if cert.get("period_blockers"):
            pb = cert["period_blockers"]
            if pb.get("missing_fixtures"):
                result["verdict"] = VERDICT_SUSPEND_MISSING
                result["blockers"].append("missing_fixtures")
                result["missing_fixtures"] = pb["missing_fixtures"]
                result["reasons"].append("赛事台标注本期必办对赛未齐；暂缓任命")
                return result

    # --- exact guarantee on the voucher's own constraints -----------------
    graph = build_graph(teams, cert.get("constraints", []))
    try:
        solved = min_guaranteed_lead(graph, challenger, incumbent)
    except Exception as exc:
        cycles = getattr(exc, "cycles", None) or []
        result["verdict"] = VERDICT_SUSPEND_CYCLE
        result["blockers"].append("cycle")
        result["cycle_conflicts"] = cycles
        result["reasons"].append(f"求解时发现约束成环: {exc}")
        return result

    witness_check = verify_witness(graph, solved["witness_order"], challenger, incumbent)
    result["guaranteed_lead"] = solved["guaranteed_lead"]
    result["witness_order"] = solved["witness_order"]
    result["witness_positions"] = solved["witness_positions"]
    result["witness_check"] = witness_check

    # Pair vouchers additionally carry the desk's signed result; the seat must
    # independently reproduce it (same guarantee and a legal witness).
    if cert["kind"] == "evaluation_certificate_pair":
        desk_result = cert.get("desk_result", {})
        if desk_result.get("guaranteed_lead") != solved["guaranteed_lead"]:
            result["reasons"].append(
                f"单发证内嵌保障名次 {desk_result.get('guaranteed_lead')} 与本席复算 "
                f"{solved['guaranteed_lead']} 不一致")
            result["verdict"] = VERDICT_INVALID
            return result
        embedded_witness = desk_result.get("witness_order")
        if embedded_witness:
            eg = build_graph(teams, cert.get("constraints", []))
            check_emb = verify_witness(eg, embedded_witness, challenger, incumbent)
            if not check_emb["legal"] or check_emb["lead"] != solved["guaranteed_lead"]:
                result["reasons"].append("单发证内嵌见证顺序不合法或未达到最小保证领先")
                result["verdict"] = VERDICT_INVALID
                return result
            # Report the desk-signed canonical witness; the seat independently
            # verified it is a legal optimal order under the included proofs.
            result["witness_order"] = embedded_witness
            result["witness_check"] = check_emb
            result["witness_from"] = "desk_signed_and_independently_verified"
        result["sufficiency_check"] = cert.get("sufficiency", {})

    if not witness_check["legal"]:
        result["reasons"].append(f"见证顺序校验失败: {witness_check['problems']}")
        result["verdict"] = VERDICT_INVALID
        return result

    if solved["guaranteed_lead"] >= k:
        result["verdict"] = VERDICT_APPROVE
        result["handover_authorized"] = True
        result["reasons"].append(
            f"全部 {len(teams)} 队完整名次满足约束时，{challenger} 对 {incumbent} 的最小保证领先为 "
            f"{solved['guaranteed_lead']} 名 >= 约定 {k} 名；核准把席位实交挑战者。")
    else:
        result["verdict"] = VERDICT_RETAIN
        result["handover_authorized"] = False
        result["reasons"].append(
            f"最小保证领先仅 {solved['guaranteed_lead']} 名 < 约定 {k} 名；存在合法完整名次使挑战者领先不足"
            f"（见证顺序 {solved['witness_order']} 中位置 {solved['witness_positions']}）；保留在岗模型，不核准交任。")
    return result


def reconcile_routes(decision_a: dict[str, Any], decision_b: dict[str, Any]) -> dict[str, Any]:
    """Compare the full-cert offline route and the pair-cert route for one request."""
    ea = decision_a["payload"]["evaluation"]
    eb = decision_b["payload"]["evaluation"]
    checks = {
        "same_terms": decision_a["payload"]["terms_ref"]["terms_hash"]
        == decision_b["payload"]["terms_ref"]["terms_hash"],
        "same_guaranteed_lead": ea.get("guaranteed_lead") == eb.get("guaranteed_lead"),
        "same_witness_order": ea.get("witness_order") == eb.get("witness_order"),
        "same_verdict": ea.get("verdict") == eb.get("verdict"),
        "both_witnesses_legal": bool(ea.get("witness_check", {}).get("legal")
                                     and eb.get("witness_check", {}).get("legal")),
    }
    checks["reconciled"] = all(checks.values())
    return {
        "request_id": decision_a["payload"]["request_id"],
        "full_route_decision": decision_a["payload"]["decision_id"],
        "pair_route_decision": decision_b["payload"]["decision_id"],
        "checks": checks,
        "full": {"verdict": ea.get("verdict"), "guaranteed_lead": ea.get("guaranteed_lead"),
                 "witness_order": ea.get("witness_order")},
        "pair": {"verdict": eb.get("verdict"), "guaranteed_lead": eb.get("guaranteed_lead"),
                 "witness_order": eb.get("witness_order")},
    }


def correction_impact(old_cert: dict[str, Any], new_cert: dict[str, Any],
                      terms_envelope: dict[str, Any], committee_seal, desk_seal) -> dict[str, Any]:
    """How a match correction changes constraints and the archived conclusion."""
    old_payload, new_payload = old_cert["payload"], new_cert["payload"]
    old_edges = {c["match_id"]: c for c in old_payload["constraints"]}
    new_edges = {c["match_id"]: c for c in new_payload["constraints"]}
    changed_matches = sorted(set(old_edges) | set(new_edges)
                             | {s["match_id"] for s in old_payload["settlements"]
                                if s["match_id"] in {x["match_id"] for x in new_payload["settlements"]}})
    match_changes = []
    for mid in changed_matches:
        so = next((s for s in old_payload["settlements"] if s["match_id"] == mid), None)
        sn = next((s for s in new_payload["settlements"] if s["match_id"] == mid), None)
        if so is None or sn is None:
            continue
        if so["settlement_hash"] == sn["settlement_hash"]:
            continue
        eo = old_edges.get(mid)
        en = new_edges.get(mid)
        match_changes.append({
            "match_id": mid,
            "pair": sn["pair"],
            "old_verdict": so["verdict"],
            "new_verdict": sn["verdict"],
            "old_tally": so["segment_tally"],
            "new_tally": sn["segment_tally"],
            "old_constraint": None if eo is None else f"{eo['winner']}>{eo['loser']}",
            "new_constraint": None if en is None else f"{en['winner']}>{en['loser']}",
        })
    old_eval = evaluate_terms_against_cert(terms_envelope, old_cert, desk_seal, committee_seal)
    new_eval = evaluate_terms_against_cert(terms_envelope, new_cert, desk_seal, committee_seal)
    conclusion_changed = old_eval["verdict"] != new_eval["verdict"] or \
        old_eval.get("guaranteed_lead") != new_eval.get("guaranteed_lead")
    return {
        "impact_id": f"IMPACT-{old_payload['cert_id']}-TO-{new_payload['cert_id']}",
        "old_cert_id": old_payload["cert_id"],
        "new_cert_id": new_payload["cert_id"],
        "terms_id": terms_envelope["payload"]["terms_id"],
        "changed_matches": match_changes,
        "old_conclusion": {"verdict": old_eval["verdict"],
                           "guaranteed_lead": old_eval.get("guaranteed_lead"),
                           "handover_authorized": old_eval["handover_authorized"],
                           "witness_order": old_eval.get("witness_order")},
        "new_conclusion": {"verdict": new_eval["verdict"],
                           "guaranteed_lead": new_eval.get("guaranteed_lead"),
                           "handover_authorized": new_eval["handover_authorized"],
                           "witness_order": new_eval.get("witness_order")},
        "conclusion_changed": conclusion_changed,
        "narrative": _impact_narrative(match_changes, old_eval, new_eval),
    }


def _impact_narrative(changes, old_eval, new_eval) -> str:
    if not changes:
        return "更正未改变任何结算或约束，结论不变。"
    parts = []
    for ch in changes:
        parts.append(
            f"对赛 {ch['match_id']}（{ch['pair'][0]}vs{ch['pair'][1]}）由 {ch['old_verdict']} "
            f"（约束 {ch['old_constraint']}）更正为 {ch['new_verdict']}（约束 {ch['new_constraint']}）")
    parts.append(
        f"同一任命条款下，留档结论 {old_eval['verdict']}（保障领先 "
        f"{old_eval.get('guaranteed_lead')}）变为 {new_eval['verdict']}（保障领先 "
        f"{new_eval.get('guaranteed_lead')}）。")
    return "；".join(parts)
