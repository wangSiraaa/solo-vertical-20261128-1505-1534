"""End-to-end executable specification / scenario runner.

Running ``python3 -m renovote.cli demo`` executes every scenario from the
task and writes machine-readable evidence under ``out/``.  Each asserted
check is recorded with PASS/FAIL; the process exits non-zero if any fails.
"""
from __future__ import annotations

import copy
import shutil
from pathlib import Path
from typing import Any

from .cabinet import build_voucher, evaluate_request, verify_voucher
from .engine import authorization_for_proposal, evaluate_round
from .late import run_late_branch
from .repository import DEFAULT_DATA_DIR, DEFAULT_OUT_DIR, DataBundle, dump_json
from .store import Store


class CheckBoard:
    def __init__(self) -> None:
        self.checks: list[dict[str, Any]] = []

    def check(self, name: str, ok: bool, detail: Any = "") -> bool:
        self.checks.append({"name": name, "ok": bool(ok), "detail": detail})
        flag = "PASS" if ok else "FAIL"
        print(f"[{flag}] {name}" + (f" -- {detail}" if detail and not ok else ""))
        return bool(ok)

    @property
    def all_ok(self) -> bool:
        return all(c["ok"] for c in self.checks)


def _issue(bundle: DataBundle, store: Store, request_id: str, voucher_no: str,
           auth: dict[str, Any], record: dict[str, Any], board: CheckBoard,
           check_name: str) -> dict[str, Any] | None:
    request = bundle.request(request_id) if request_id in {r["request_id"] for r in bundle.requests} else None
    if request is None:
        raise KeyError(request_id)
    payee = bundle.payee(record["payee_no"])
    decision = evaluate_request(
        request, authorization=auth, work_record=record, payee=payee,
        consumptions=store.consumptions,
    )
    store.record_audit({"scenario": "main", "request_id": request_id,
                       "decision": decision["decision"], "reason_codes": decision["reason_codes"]})
    board.check(check_name + ":decision_payable", decision["decision"] == "PAYABLE",
                decision["reasons"])
    if decision["decision"] != "PAYABLE":
        dump_json(store.root / f"decision_{request_id}.json", decision)
        return None
    voucher = build_voucher(
        voucher_no=voucher_no, request=request, authorization=auth,
        work_record=record, payee=payee, decision=decision, cabinet_key=bundle.cabinet_key,
    )
    seal_ok, seal_problems = verify_voucher(voucher, bundle.cabinet_key)
    board.check(check_name + ":seal_verifies", seal_ok, seal_problems)
    store.add_voucher(voucher, voucher["budget_consumption"])
    return voucher


def run_all(data_dir: str | Path = DEFAULT_DATA_DIR, out_dir: str | Path = DEFAULT_OUT_DIR) -> dict[str, Any]:
    data_dir = Path(data_dir)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    bundle = DataBundle(data_dir)
    board = CheckBoard()
    print("=" * 78)
    print("街坊联合会第四期修缮预算 · 成套授权与付款柜复核演练（虚构记账单位 CU）")
    print("=" * 78)

    # Reset only the stores this runner owns; report JSONs are overwritten.
    for rel in ("store_main", "scenarios/minus_v11/store", "scenarios/acceptance_withdrawn/store", "store_late"):
        shutil.rmtree(out_dir / rel, ignore_errors=True)

    # ------------------------------------------------------------------ #
    # 0. Input envelope: exactly six work items, twenty signed ballots.
    # ------------------------------------------------------------------ #
    board.check("input_six_work_items", len(bundle.items) == 6,
                [it["item_code"] for it in bundle.items])
    board.check("input_twenty_ballots", len(bundle.ballots) == 20, len(bundle.ballots))
    sig_eval = evaluate_round(bundle.ballots, bundle.proposals, bundle.round,
                              ballot_key=bundle.ballot_key, verify_sigs=True)
    board.check("all_ballot_signatures_valid", not sig_eval["withdrawn_or_invalid"],
                sig_eval["withdrawn_or_invalid"])
    board.check("majority_threshold_is_11", sig_eval["majority_threshold"] == 11,
                sig_eval["majority_threshold"])

    # ------------------------------------------------------------------ #
    # 1. Baseline package authorization — the only genuine whole-package pass.
    # ------------------------------------------------------------------ #
    dump_json(out_dir / "authorization_baseline.json", sig_eval)
    board.check("exactly_one_authorized_package",
                len(sig_eval["authorizations"]) == 1,
                sig_eval["authorized_proposal_keys"])
    auth = sig_eval["authorizations"][0]
    board.check("winner_is_P-LNW_rev1",
                auth["proposal_id"] == "P-LNW" and auth["revision"] == "rev-1",
                auth["authorization_id"])
    counts = {t["proposal_id"]: t["count"] for t in sig_eval["tallies"]}
    board.check("tally_P-LNW_exactly_11", counts.get("P-LNW") == 11, counts)
    board.check("tally_P-R_5", counts.get("P-R") == 5, counts)
    board.check("tally_P-PAV_2", counts.get("P-PAV") == 2, counts)
    board.check("tally_P-CAM_1", counts.get("P-CAM") == 1, counts)
    board.check("tally_P-GRN_1", counts.get("P-GRN") == 1, counts)
    support = auth["consent_basis"]["support_ballot_ids"]
    board.check("P-LNW_support_is_V01_to_V11", support == [f"V{i:02d}" for i in range(1, 12)], support)
    board.check("V11_is_pivotal", "V11" in auth["consent_basis"]["pivotal_ballot_ids"],
                auth["consent_basis"]["pivotal_ballot_ids"])

    quota_map = {l["item_code"]: l["approved_quota"] for l in auth["approved_lines"]}
    board.check("approved_quotas_per_item",
                quota_map == {"DRN": 4200, "NLT": 1500, "WAL": 1800}, quota_map)
    board.check("approved_total_7500_within_cap_10000",
                auth["approved_total"] == 7500 and auth["round_budget_cap"] == 10000,
                f"total={auth['approved_total']} cap={auth['round_budget_cap']}")
    board.check("cap_headroom_2500_not_assigned",
                auth["cap_headroom_not_assigned"] == 2500, auth["cap_headroom_not_assigned"])
    prereq_ok = all(c["ok"] == "true" for c in auth["prerequisite_checks"])
    board.check("prerequisites_PRE1_PRE2_cap_all_pass", prereq_ok, auth["prerequisite_checks"])

    # Anti-stitching proof: item-wise naive counts would tempt a forbidden combo.
    # No authorized package may ever contain the R drainage detail together with
    # night lights, and the R and L+N coalitions are disjoint ballot cohorts.
    def _has(package_auth: dict[str, Any], detail: str) -> bool:
        return any(l.get("detail_id") == detail for l in package_auth["approved_lines"])

    stitched_found = [
        a["authorization_id"] for a in sig_eval["authorizations"]
        if _has(a, "DRN-R") and any(l["item_code"] == "NLT" for l in a["approved_lines"])
    ]
    board.check("no_stitched_DRN-R+NLT_combo_authorized", stitched_found == [], stitched_found)
    r_ids = {b for t in sig_eval["tallies"] if t["proposal_id"] == "P-R" for b in t["ballot_ids"]}
    board.check("R_cohort_disjoint_from_LN_cohort", r_ids.isdisjoint(set(support)),
                f"R={sorted(r_ids)} LN={support}")

    # ------------------------------------------------------------------ #
    # 2. Main payment cabinet: normal accepted drainage order + independent WAL.
    # ------------------------------------------------------------------ #
    store = Store(out_dir / "store_main").attach_keys(bundle.cabinet_key)
    store.seed_from_bundle(bundle)
    store.save_authorization(auth)

    drn_record = bundle.work_record("WR-DRN-L-01")
    board.check("DRN_record_accepted_within_deadline",
                drn_record["acceptance"]["status"] == "accepted", drn_record["acceptance"])
    v1 = _issue(bundle, store, "PR-001", "RCPT-2026-0001", auth, drn_record, board, "DRN_normal_payment")
    if v1:
        board.check("DRN_voucher_amount_4200", v1["amount"] == 4200, v1["amount"])
        board.check("DRN_consumption_hits_DRN_line",
                     v1["budget_consumption"]["item_code"] == "DRN"
                     and v1["budget_consumption"]["remaining_after"] == 0,
                     v1["budget_consumption"])
        dump_json(out_dir / "voucher_DRN.json", v1)

    wal_record = bundle.work_record("WR-WAL-01")
    v2 = _issue(bundle, store, "PR-002", "RCPT-2026-0002", auth, wal_record, board, "WAL_independent_payment")
    if v2:
        board.check("WAL_voucher_amount_1800", v2["amount"] == 1800, v2["amount"])
        board.check("WAL_consumption_hits_WAL_line",
                     v2["budget_consumption"]["item_code"] == "WAL"
                     and v2["budget_consumption"]["remaining_after"] == 0,
                     v2["budget_consumption"])
        dump_json(out_dir / "voucher_WAL.json", v2)

    # Accepted but non-authorized PAV work must not be payable.
    pav_request = bundle.request("PR-003")
    pav_record = bundle.work_record("WR-PAV-01")
    pav_auth = store.get_authorization("P-PAV")
    d_pav = evaluate_request(pav_request, authorization=pav_auth, work_record=pav_record,
                             payee=bundle.payee(pav_record["payee_no"]), consumptions=store.consumptions)
    store.record_audit({"scenario": "main", "request_id": "PR-003",
                        "decision": d_pav["decision"], "reason_codes": d_pav["reason_codes"]})
    board.check("PAV_accepted_but_no_authorization_blocked",
                d_pav["decision"] == "REJECTED" and "NO_AUTHORIZATION" in d_pav["reason_codes"],
                d_pav["reasons"])

    # NLT line exists in auth but its acceptance is still pending -> cannot pay.
    nlt_record = bundle.work_record("WR-NLT-01")
    d_nlt = evaluate_request(bundle.request("PR-004"), authorization=auth, work_record=nlt_record,
                             payee=bundle.payee(nlt_record["payee_no"]), consumptions=store.consumptions)
    board.check("NLT_pending_acceptance_blocked",
                d_nlt["decision"] == "REJECTED" and "ACCEPTANCE_NOT_QUALIFIED" in d_nlt["reason_codes"],
                d_nlt["reason_codes"])

    # Quota discipline: a PAV record cannot draw the P-LNW authorization; an
    # over-quota workload cannot draw the DRN line.
    d_cross = evaluate_request(
        {"request_id": "PR-X-CROSS", "proposal_id": "P-LNW"}, authorization=auth,
        work_record=pav_record, payee=bundle.payee(pav_record["payee_no"]), consumptions=[])
    board.check("cross_item_draw_blocked",
                d_cross["decision"] == "REJECTED" and "ITEM_NOT_AUTHORIZED" in d_cross["reason_codes"],
                d_cross["reason_codes"])
    over = copy.deepcopy(drn_record)
    over["received_qty"] = 200  # 200 * 30 = 6000 > DRN quota 4200
    over["amount"] = 6000       # keep workload arithmetic consistent
    over["work_record_id"] = "WR-DRN-OVER"
    d_over = evaluate_request(
        {"request_id": "PR-X-OVER", "proposal_id": "P-LNW"}, authorization=auth,
        work_record=over, payee=bundle.payee(over["payee_no"]), consumptions=[])
    board.check("over_quota_draw_blocked",
                d_over["decision"] == "REJECTED" and "QUOTA_EXCEEDED" in d_over["reason_codes"],
                d_over["reason_codes"])

    chain_ok, chain_msg = store.verify_chain()
    board.check("main_hash_chain_intact", chain_ok, chain_msg)

    # ------------------------------------------------------------------ #
    # 3. Mutation A: withdraw the single pivotal vote V11 -> 无授权.
    #    Same application PR-001 / same work record is re-evaluated.
    # ------------------------------------------------------------------ #
    minus_ballots = [b for b in bundle.ballots if b["ballot_id"] != "V11"]
    eval_minus = evaluate_round(
        minus_ballots, bundle.proposals, bundle.round,
        ballot_key=bundle.ballot_key, verify_sigs=True,
        threshold_override=sig_eval["majority_threshold"],
        threshold_basis="same_sealed_round_threshold_fixed_at_11_of_20",
    )
    minus_dir = out_dir / "scenarios" / "minus_v11"
    dump_json(minus_dir / "evaluation_minus_V11.json", eval_minus)
    ms = Store(minus_dir / "store").attach_keys(bundle.cabinet_key)
    ms.ballots = minus_ballots
    ms.append_event("vote_withdrawn", {"ballot_id": "V11", "group_id": "G11",
                                       "reason": "撤掉刚好使 P-LNW 过半的第 11 张票"})
    ln_tally_minus = next(t for t in eval_minus["tallies"] if t["proposal_id"] == "P-LNW")
    board.check("minus_V11_P-LNW_count_10", ln_tally_minus["count"] == 10, ln_tally_minus["count"])
    board.check("minus_V11_no_authorization", eval_minus["authorizations"] == [],
                eval_minus["authorized_proposal_keys"])
    auth_minus = authorization_for_proposal(eval_minus, "P-LNW")
    d_minus = evaluate_request(bundle.request("PR-001"), authorization=auth_minus,
                               work_record=drn_record, payee=bundle.payee("PAYEE-001"),
                               consumptions=[])
    ms.record_audit({"scenario": "minus_V11", "request_id": "PR-001",
                    "decision": d_minus["decision"], "reason_codes": d_minus["reason_codes"],
                    "same_application": True})
    dump_json(minus_dir / "payment_decision_minus_V11.json", d_minus)
    board.check("same_application_after_vote_withdrawal_returns_no_auth",
                d_minus["decision"] == "REJECTED" and d_minus["reason_codes"] == ["NO_AUTHORIZATION"],
                d_minus["reasons"])

    # Pivotal sweep: every one of V01..V11 is a single-vote flip at count 11.
    sweep = []
    for bid in support:
        variant = [b for b in bundle.ballots if b["ballot_id"] != bid]
        ev = evaluate_round(variant, bundle.proposals, bundle.round,
                             ballot_key=bundle.ballot_key, verify_sigs=False,
                             threshold_override=11,
                             threshold_basis="same_sealed_round_threshold_fixed_at_11_of_20")
        t = next(t for t in ev["tallies"] if t["proposal_id"] == "P-LNW")
        sweep.append({"withdrawn": bid, "count": t["count"], "authorized": len(ev["authorizations"]) == 1})
    dump_json(minus_dir / "pivotal_sweep.json", sweep)
    board.check("each_of_11_coalition_votes_is_pivotal",
                all(s["count"] == 10 and not s["authorized"] for s in sweep), sweep)

    # ------------------------------------------------------------------ #
    # 4. Mutation B: restore votes, withdraw DRN acceptance -> DRN blocked;
    #    the other verified qualified line (WAL) still pays independently.
    # ------------------------------------------------------------------ #
    eval_restored = evaluate_round(bundle.ballots, bundle.proposals, bundle.round,
                                    ballot_key=bundle.ballot_key, verify_sigs=True)
    auth_restored = eval_restored["authorizations"][0]
    no_acc_records = copy.deepcopy(bundle.work_records)
    drn_no_acc = next(w for w in no_acc_records if w["work_record_id"] == "WR-DRN-L-01")
    drn_no_acc["acceptance"]["status"] = "withdrawn"
    drn_no_acc["acceptance"]["note"] = "演练：撤回排水现场验收"
    wa_dir = out_dir / "scenarios" / "acceptance_withdrawn"
    wa_store = Store(wa_dir / "store").attach_keys(bundle.cabinet_key)
    wa_store.ballots = [dict(b) for b in bundle.ballots]
    wa_store.work_records = no_acc_records
    wa_store.save_authorization(auth_restored)
    wa_store.append_event("acceptance_withdrawn", {"work_record_id": "WR-DRN-L-01"})

    drn_no_acc_record = next(w for w in no_acc_records if w["work_record_id"] == "WR-DRN-L-01")
    d_noacc = evaluate_request(bundle.request("PR-001"), authorization=auth_restored,
                                work_record=drn_no_acc_record, payee=bundle.payee("PAYEE-001"),
                                consumptions=wa_store.consumptions)
    wa_store.record_audit({"scenario": "acceptance_withdrawn", "request_id": "PR-001",
                           "decision": d_noacc["decision"], "reason_codes": d_noacc["reason_codes"]})
    dump_json(wa_dir / "payment_decision_drn_no_acceptance.json", d_noacc)
    board.check("drn_payment_blocked_when_acceptance_withdrawn",
                d_noacc["decision"] == "REJECTED"
                and "ACCEPTANCE_NOT_QUALIFIED" in d_noacc["reason_codes"]
                and "NO_AUTHORIZATION" not in d_noacc["reason_codes"],
                d_noacc["reasons"])

    d_wal = evaluate_request(bundle.request("PR-002"), authorization=auth_restored,
                              work_record=wal_record, payee=bundle.payee("PAYEE-002"),
                              consumptions=wa_store.consumptions)
    board.check("WAL_still_payable_independently", d_wal["decision"] == "PAYABLE", d_wal["reasons"])
    v_wal_s2 = build_voucher(voucher_no="RCPT-WAL-S2-0001", request=bundle.request("PR-002"),
                             authorization=auth_restored, work_record=wal_record,
                             payee=bundle.payee("PAYEE-002"), decision=d_wal,
                             cabinet_key=bundle.cabinet_key)
    seal_ok2, _ = verify_voucher(v_wal_s2, bundle.cabinet_key)
    wa_store.add_voucher(v_wal_s2, v_wal_s2["budget_consumption"])
    board.check("WAL_independent_voucher_issued_and_sealed",
                seal_ok2 and v_wal_s2["amount"] == 1800
                and v_wal_s2["budget_consumption"]["item_code"] == "WAL")
    chain_ok2, chain_msg2 = wa_store.verify_chain()
    board.check("acceptance_scenario_chain_intact", chain_ok2, chain_msg2)

    # ------------------------------------------------------------------ #
    # 5. Reopen: a fresh process-like Store reads disk and queries.
    # ------------------------------------------------------------------ #
    reopened = Store(out_dir / "store_main").attach_keys(bundle.cabinet_key)
    q_prop = reopened.query_by_proposal("P-LNW")
    q_rcpt = reopened.query_by_receipt("RCPT-2026-0001")
    q_payee = reopened.query_by_payee("PAYEE-002")
    q_missing = reopened.query_by_receipt("RCPT-NOPE-9999")
    query_results = {"by_proposal_P-LNW": q_prop, "by_receipt_RCPT-2026-0001": q_rcpt,
                     "by_payee_PAYEE-002": q_payee, "missing_receipt": q_missing}
    dump_json(out_dir / "query_results.json", query_results)
    board.check("reopen_query_by_proposal_finds_2_vouchers_total_6000",
                len(q_prop["vouchers"]) == 2 and q_prop["total_paid"] == 6000,
                f"vouchers={len(q_prop['vouchers'])} total={q_prop['total_paid']}")
    board.check("reopen_query_by_receipt_verifies",
                q_rcpt["found"] and q_rcpt["seal_verification"]["ok"] is True,
                q_rcpt.get("seal_verification"))
    board.check("reopen_query_by_payee_PAYEE-002",
                len(q_payee["vouchers"]) == 1 and q_payee["total_paid"] == 1800)
    board.check("query_unknown_receipt_returns_not_found", q_missing["found"] is False)

    # ------------------------------------------------------------------ #
    # 6. Late substitution branch with importable new vote + acceptance.
    # ------------------------------------------------------------------ #
    late_report = run_late_branch(data_dir, out_dir)
    before = late_report["before_import"]
    after = late_report["after_import"]
    board.check("late_alt_admissible_caps_and_conditions",
                before["admissible_within_published_conditions"]
                and all(c["ok"] == "true" for c in before["prerequisite_checks"]),
                before["prerequisite_checks"])
    board.check("late_alt_consumes_exactly_V08_V11_conditional_opinions",
                before["generic_tally"]["matched_ballot_ids"] == ["V08", "V09", "V10", "V11"],
                before["generic_tally"]["matched_ballot_ids"])
    board.check("late_direct_V01_V07_not_transferable",
                before["opinion_consumption"]["direct_pinned_to_original_revision_not_transferable"]
                == [f"V{i:02d}" for i in range(1, 8)],
                before["opinion_consumption"])
    board.check("late_new_vote_imported_and_matches",
                late_report["imported_new_vote"]["ballot_id"] == "V21"
                and after["generic_tally"]["matched_ballot_ids"] == ["V08", "V09", "V10", "V11", "V21"],
                after["generic_tally"]["matched_ballot_ids"])
    board.check("late_new_acceptance_imported",
                late_report["imported_new_acceptance"]["work_record_id"] == "WR-DRN-ALT-01"
                and late_report["imported_new_acceptance"]["amount"] == 4050)
    board.check("late_amendment_paid_4050_and_sealed",
                late_report["final_voucher"]["amount"] == 4050
                and late_report["final_voucher"]["seal_ok"] is True,
                late_report["final_voucher"])
    board.check("late_chain_intact", late_report["chain"]["ok"], late_report["chain"])
    board.check("late_receipt_query_found",
                late_report["query_by_receipt"]["found"] is True
                and late_report["query_by_receipt"]["seal"]["ok"] is True)

    report = {
        "exercise": "standalone vertical software exercise 2184",
        "round_id": bundle.round["round_id"],
        "all_checks_passed": board.all_ok,
        "checks": board.checks,
        "artifacts": {
            "authorization_baseline": str(out_dir / "authorization_baseline.json"),
            "voucher_DRN": str(out_dir / "voucher_DRN.json"),
            "voucher_WAL": str(out_dir / "voucher_WAL.json"),
            "query_results": str(out_dir / "query_results.json"),
            "minus_v11": str(out_dir / "scenarios" / "minus_v11" / "payment_decision_minus_V11.json"),
            "acceptance_withdrawn": str(out_dir / "scenarios" / "acceptance_withdrawn" / "payment_decision_drn_no_acceptance.json"),
            "late_report": str(out_dir / "late_branch_report.json"),
        },
        "money_trail_main_store": {
            "RCPT-2026-0001": {"item": "DRN", "amount": 4200, "payee": "PAYEE-001"},
            "RCPT-2026-0002": {"item": "WAL", "amount": 1800, "payee": "PAYEE-002"},
        },
        "money_trail_late_store": {
            "RCPT-LATE-2026-0001": {"item": "DRN", "detail": "DRN-ALT", "amount": 4050, "payee": "PAYEE-001"},
        },
    }
    dump_json(out_dir / "demo_report.json", report)
    print("=" * 78)
    print(f"演练完成：{sum(c['ok'] for c in board.checks)}/{len(board.checks)} 项检查通过；"
          f"总判定 {'ALL PASS' if board.all_ok else 'HAS FAILURES'}")
    print(f"报告：{out_dir / 'demo_report.json'}")
    print("=" * 78)
    return report
