"""Post-seal substitution handling (the late alternative detail).

Chosen strategy for this exercise: **conditional-boundary tickets**
(策略 B).  The original 20 ballots contain conditional scope votes whose
written boundaries state exactly which after-seal, before-construction
detail substitutions may be consumed.  A late alternative is accepted only
through the same generic matcher as every other candidate -- role set,
exclusive plan rule, per-line/package caps and published condition tags --
never by comparing hard-coded plan ids.

The module also provides the genuinely importable new vote and new
acceptance paths used to close the loop end to end.
"""
from __future__ import annotations

import copy
import shutil
from pathlib import Path
from typing import Any

from .cabinet import build_voucher, evaluate_request
from .crypto import verify_signature
from .engine import (
    build_authorization,
    consent_matches_package,
    evaluate_round,
    majority_threshold,
    now_iso,
    tally_candidate,
    validate_package_prerequisites,
)
from .repository import DataBundle, dump_json, load_json
from .store import Store


def evaluate_substitution(
    late_package: dict[str, Any],
    ballots: list[dict[str, Any]],
    round_cfg: dict[str, Any],
) -> dict[str, Any]:
    """Audit the late alternative against the current ballot set."""
    checks = validate_package_prerequisites(late_package, round_cfg)
    prereq_ok = all(c["ok"] == "true" for c in checks)
    tally = tally_candidate(ballots, late_package)

    match_trace = tally["trace"]
    matched_ids = tally["ballot_ids"]

    # Which original signed opinions remain consumable for the revision?
    original_direct_for_rev1 = [
        b["ballot_id"]
        for b in ballots
        if b.get("kind") == "direct_package"
        and b["consent"].get("proposal_id") == late_package["proposal_id"]
        and b["consent"].get("revision") != late_package["revision"]
    ]
    consumable_conditional = [
        b["ballot_id"]
        for b in ballots
        if b.get("kind") == "conditional_scope" and b["ballot_id"] in matched_ids
    ]
    direct_not_transferable = [
        tid for tid in original_direct_for_rev1 if tid not in matched_ids
    ]

    n = len(ballots)
    threshold = majority_threshold(n)
    strict_passes = prereq_ok and tally["count"] >= threshold

    admissible = prereq_ok and late_package.get("total_quota", 0) <= round_cfg["budget_cap"]

    return {
        "evaluated_at": now_iso(),
        "policy": round_cfg.get("amendment_policy", "conditional_boundary"),
        "candidate": {
            "proposal_id": late_package["proposal_id"],
            "revision": late_package["revision"],
            "amends": late_package.get("amends"),
            "total_quota": late_package.get("total_quota"),
            "lines": late_package["lines"],
        },
        "prerequisite_checks": checks,
        "admissible_within_published_conditions": admissible,
        "generic_tally": {
            "valid_ballots": n,
            "majority_threshold": threshold,
            "matched_count": tally["count"],
            "matched_ballot_ids": matched_ids,
            "strict_fresh_majority_passes": strict_passes,
            "trace": match_trace,
        },
        "opinion_consumption": {
            "still_consumable_conditional_ballot_ids": consumable_conditional,
            "direct_pinned_to_original_revision_not_transferable": direct_not_transferable,
            "note": (
                "Conditional votes whose written boundary the alternative meets "
                "remain consumable; direct signatures pinned to the published "
                "rev-1 whole package do not extend to the changed detail."
            ),
        },
        "resign_assessment": _resign_assessment(
            strict_passes=strict_passes,
            matched_count=tally["count"],
            threshold=threshold,
            boundary_ids=sorted(
                {
                    b["consent"].get("boundary_id")
                    for b in ballots
                    if b["ballot_id"] in consumable_conditional
                }
            ),
        ),
    }


def _resign_assessment(
    *, strict_passes: bool, matched_count: int, threshold: int, boundary_ids: list[str]
) -> dict[str, Any]:
    if strict_passes:
        return {
            "supplementary_signature_required": False,
            "basis": "amended composition already holds strict majority",
            "support": matched_count,
            "threshold": threshold,
        }
    return {
        "supplementary_signature_required": True,
        "basis": (
            "Treating the amended detail as a fresh package composition, strict "
            f"majority needs {threshold} consents but generic matching currently "
            f"gives {matched_count}. Under the published conditional-boundary "
            f"policy the conforming substitution is carried by standing boundary "
            f"consents {boundary_ids}; one imported supplementary confirmation "
            "is still recorded to bind the post-seal detail explicitly."
        ),
        "strict_support": matched_count,
        "strict_threshold": threshold,
        "boundary_carried_boundary_ids": boundary_ids,
    }


def load_imported_ballot(path: str | Path, ballot_key: str) -> dict[str, Any]:
    envelope = load_json(path)
    if envelope.get("import_kind") != "ballot":
        raise ValueError(f"{path}: expected import_kind=ballot")
    ballot = envelope["ballot"]
    payload = {k: v for k, v in ballot.items() if k != "signature"}
    if not verify_signature(ballot_key, payload, ballot.get("signature", "")):
        raise ValueError(f"imported ballot {ballot.get('ballot_id')} signature invalid")
    return ballot


def load_imported_work_record(path: str | Path) -> dict[str, Any]:
    envelope = load_json(path)
    if envelope.get("import_kind") != "work_record":
        raise ValueError(f"{path}: expected import_kind=work_record")
    record = envelope["work_record"]
    required = ["work_record_id", "item_code", "received_qty", "unit_price", "acceptance"]
    missing = [k for k in required if k not in record]
    if missing:
        raise ValueError(f"imported acceptance/work record missing fields: {missing}")
    return record


def run_late_branch(
    data_dir: str | Path,
    out_dir: str | Path,
    *,
    new_vote_file: str | Path | None = None,
    new_acceptance_file: str | Path | None = None,
) -> dict[str, Any]:
    """Full late-substitution branch: audit -> import vote/acceptance ->
    amendment authorization -> pay the alternative work -> query-ready store."""
    bundle = DataBundle(data_dir)
    out_dir = Path(out_dir)
    branch_dir = out_dir / "store_late"
    # The branch is a self-contained replay; reset so the CLI can be re-run.
    shutil.rmtree(branch_dir, ignore_errors=True)
    store = Store(branch_dir).attach_keys(bundle.cabinet_key)
    store.seed_from_bundle(bundle)

    new_vote_file = Path(new_vote_file or (Path(bundle.dir) / "import" / "new_vote.json"))
    new_acceptance_file = Path(
        new_acceptance_file or (Path(bundle.dir) / "import" / "new_acceptance.json")
    )

    late_pkg = copy.deepcopy(bundle.late_alternative["package"])

    # 1) Audit against the original sealed 20 ballots (before importing).
    report_before = evaluate_substitution(late_pkg, bundle.ballots, bundle.round)
    dump_json(out_dir / "late_substitution_before_import.json", report_before)

    # 2) Import the one genuinely new vote (signature checked, generic scope).
    new_ballot = load_imported_ballot(new_vote_file, bundle.ballot_key)
    if any(b["ballot_id"] == new_ballot["ballot_id"] for b in store.ballots):
        raise ValueError(f"ballot {new_ballot['ballot_id']} already present")
    ballots_after = store.ballots + [new_ballot]
    store.ballots = ballots_after
    store.append_event(
        "ballot_imported",
        {"ballot_id": new_ballot["ballot_id"], "group_id": new_ballot.get("group_id"),
         "import_file": str(new_vote_file.name), "consent_mode": new_ballot["consent"].get("mode")},
    )

    # 3) Import the new site acceptance for the alternative detail.
    new_record = load_imported_work_record(new_acceptance_file)
    records = [w for w in store.work_records if w["work_record_id"] != new_record["work_record_id"]]
    records.append(new_record)
    store.work_records = records
    store.append_event(
        "acceptance_imported",
        {"work_record_id": new_record["work_record_id"], "item_code": new_record["item_code"],
         "detail_id": new_record.get("detail_id"), "amount": new_record.get("amount"),
         "import_file": str(new_acceptance_file.name)},
    )

    # 4) Re-audit with the imported vote, then issue the amendment authorization
    #    under the published conditional-boundary policy.
    report_after = evaluate_substitution(late_pkg, ballots_after, bundle.round)
    dump_json(out_dir / "late_substitution_after_import.json", report_after)

    tally_after = tally_candidate(ballots_after, late_pkg)
    threshold_after = majority_threshold(len(ballots_after))
    amendment_auth = build_authorization(
        bundle.round,
        late_pkg,
        tally_after,
        threshold_after,
        pivotal_ballot_ids=[],
        valid_ballot_count=len(ballots_after),
        authorization_id=f"AUTH-{bundle.round['round_id']}-P-LNW@rev-2-AMEND",
        extra_basis={
            "mechanism": "conditional_boundary_continuation",
            "original_authorization_id": f"AUTH-{bundle.round['round_id']}-P-LNW@rev-1",
            "carried_boundary_ballot_ids": report_before["opinion_consumption"][
                "still_consumable_conditional_ballot_ids"
            ],
            "imported_supplementary_ballot_id": new_ballot["ballot_id"],
            "strict_revision_tally": {
                "support": tally_after["count"],
                "threshold": threshold_after,
            },
            "rule": (
                "The alternative meets the published conditions and stays within "
                "the original envelope; the pre-collected conditional boundaries "
                "carry the authorization forward to revision rev-2, and the "
                "imported vote is the recorded supplementary confirmation."
            ),
        },
    )
    store.save_authorization(amendment_auth)

    # 5) Same application shape: pay the imported accepted alternative work.
    alt_request = {
        "request_id": "PR-ALT-01",
        "proposal_id": "P-LNW",
        "work_record_id": new_record["work_record_id"],
        "note": "迟来替代明细的付款申请（新验收导入后办理）",
    }
    payee = bundle.payee(new_record["payee_no"])
    decision = evaluate_request(
        alt_request,
        authorization=amendment_auth,
        work_record=new_record,
        payee=payee,
        consumptions=store.consumptions,
    )
    dump_json(out_dir / "late_payment_decision.json", decision)
    store.record_audit(
        {"scenario": "late_substitution", "request_id": alt_request["request_id"],
         "decision": decision["decision"], "reason_codes": decision["reason_codes"]}
    )
    if decision["decision"] != "PAYABLE":
        raise RuntimeError(f"late alternative payment not payable: {decision['reasons']}")

    voucher_no = "RCPT-LATE-2026-0001"
    voucher = build_voucher(
        voucher_no=voucher_no,
        request=alt_request,
        authorization=amendment_auth,
        work_record=new_record,
        payee=payee,
        decision=decision,
        cabinet_key=bundle.cabinet_key,
    )
    consumption = voucher["budget_consumption"]
    store.add_voucher(voucher, consumption)

    seal_ok, seal_problems = verify_voucher_local(voucher, bundle.cabinet_key)
    chain_ok, chain_msg = store.verify_chain()
    by_proposal = store.query_by_proposal("P-LNW")
    by_receipt = Store(branch_dir).attach_keys(bundle.cabinet_key).query_by_receipt(voucher_no)

    report = {
        "branch": "late_substitution_conditional_boundary",
        "before_import": report_before,
        "after_import": report_after,
        "imported_new_vote": {"ballot_id": new_ballot["ballot_id"], "signature_valid": True,
                              "consent_mode": new_ballot["consent"].get("mode")},
        "imported_new_acceptance": {
            "work_record_id": new_record["work_record_id"],
            "item_code": new_record["item_code"],
            "detail_id": new_record.get("detail_id"),
            "amount": new_record.get("amount"),
            "accepted_at": new_record["acceptance"]["accepted_at"],
        },
        "amendment_authorization_id": amendment_auth["authorization_id"],
        "payment_decision": decision["decision"],
        "final_voucher": {
            "voucher_no": voucher["voucher_no"],
            "receipt_no": voucher["receipt_no"],
            "payee_name": voucher["payee_name"],
            "amount": voucher["amount"],
            "item_code": voucher["item_code"],
            "detail_id": voucher["detail_id"],
            "budget_consumption": consumption,
            "seal_ok": seal_ok,
            "seal_problems": seal_problems,
        },
        "chain": {"ok": chain_ok, "message": chain_msg, "events": len(store.chain_events())},
        "query_by_proposal_hint": {
            "proposal_id": "P-LNW",
            "voucher_count": len(by_proposal["vouchers"]),
            "total_paid": by_proposal["total_paid"],
        },
        "query_by_receipt": {"receipt_no": voucher_no, "found": by_receipt.get("found"),
                             "seal": by_receipt.get("seal_verification")},
        "what_was_actually_paid": (
            f"{voucher['amount']} CU to {voucher['payee_name']} for "
            f"{voucher['detail_id']} ({voucher['workload']['received_qty']}"
            f"{voucher['workload']['unit']} x {voucher['workload']['unit_price']}), "
            f"consumed from budget line {voucher['item_code']} of "
            f"{amendment_auth['authorization_id']}"
        ),
    }
    dump_json(out_dir / "late_branch_report.json", report)
    return report


def verify_voucher_local(voucher: dict[str, Any], cabinet_key: str) -> tuple[bool, list[str]]:
    from .cabinet import verify_voucher

    return verify_voucher(voucher, cabinet_key)
