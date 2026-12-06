"""Construction payment cabinet.

A payment voucher is only issued when ALL of the following hold against the
actually approved package authorization:

* a package authorization exists for the proposal (the votes really passed);
* the cited site record has measured workload, unit price and a合格验收 that
  happened inside the published acceptance deadline;
* the work item is an explicit approved line of that authorization and the
  amount fits the line quota after prior consumption;
* the payee on the record matches the payee the voucher is made out to.

Every voucher registers exactly one budget-line consumption; unapproved
items or leftover round cap can never be drawn.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from .crypto import hmac_hex, sha256_obj
from .engine import now_iso


def _parse_ts(value: str) -> datetime:
    return datetime.fromisoformat(value)


def acceptance_ok(work_record: dict[str, Any]) -> tuple[bool, list[str]]:
    acc = work_record.get("acceptance") or {}
    reasons: list[str] = []
    if acc.get("status") != "accepted":
        reasons.append(
            f"acceptance status is {acc.get('status')!r} (need 'accepted'); "
            f"acceptance_id={acc.get('acceptance_id')}"
        )
        return False, reasons
    try:
        accepted_at = _parse_ts(acc["accepted_at"])
        deadline = _parse_ts(acc["acceptance_deadline"])
    except (KeyError, TypeError, ValueError) as exc:
        reasons.append(f"acceptance timestamps missing/unparseable: {exc}")
        return False, reasons
    if accepted_at > deadline:
        reasons.append(
            f"accepted at {acc['accepted_at']} is after deadline {acc['acceptance_deadline']}"
        )
        return False, reasons
    reasons.append(f"accepted {acc['accepted_at']} within deadline {acc['acceptance_deadline']}")
    return True, reasons


def workload_amount(work_record: dict[str, Any]) -> tuple[int, list[str]]:
    qty = work_record.get("received_qty")
    price = work_record.get("unit_price")
    problems: list[str] = []
    if not isinstance(qty, (int, float)) or qty <= 0:
        problems.append(f"invalid received_qty={qty!r}")
    if not isinstance(price, (int, float)) or price <= 0:
        problems.append(f"invalid unit_price={price!r}")
    amount = work_record.get("amount")
    computed = None
    if not problems:
        computed = round(qty * price, 6)
        if amount is not None and round(amount, 6) != computed:
            problems.append(
                f"recorded amount {amount} != received qty {qty} x price {price} = {computed}"
            )
    if problems:
        return amount or 0, problems
    return int(computed) if float(computed).is_integer() else computed, []


def line_quota(auth: dict[str, Any], item_code: str) -> dict[str, Any] | None:
    for line in auth.get("approved_lines", []):
        if line["item_code"] == item_code:
            return line
    return None


def consumed_by_line(consumptions: list[dict[str, Any]], authorization_id: str, item_code: str) -> int:
    return sum(
        c["amount"]
        for c in consumptions
        if c["authorization_id"] == authorization_id and c["item_code"] == item_code
    )


def evaluate_request(
    request: dict[str, Any],
    *,
    authorization: dict[str, Any] | None,
    work_record: dict[str, Any],
    payee: dict[str, Any],
    consumptions: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Pure eligibility decision for one payment application."""
    consumptions = consumptions or []
    checks: dict[str, Any] = {}
    reasons: list[str] = []

    if authorization is None:
        return {
            "request_id": request["request_id"],
            "decision": "REJECTED",
            "reason_codes": ["NO_AUTHORIZATION"],
            "reasons": [
                f"no majority-passed package authorization for proposal "
                f"{request.get('proposal_id')!r}: 查回无授权"
            ],
            "checks": {"authorization": None},
            "payable_amount": 0,
        }
    checks["authorization_id"] = authorization["authorization_id"]
    checks["proposal"] = f"{authorization['proposal_id']}@{authorization['revision']}"

    if request.get("proposal_id") != authorization["proposal_id"]:
        reasons.append(
            f"request proposal {request.get('proposal_id')} does not match "
            f"authorization proposal {authorization['proposal_id']}"
        )

    if work_record.get("payee_no") != payee["payee_no"]:
        reasons.append(
            f"work record payee {work_record.get('payee_no')} != voucher payee "
            f"{payee['payee_no']}"
        )
    checks["payee_match"] = work_record.get("payee_no") == payee["payee_no"]

    acc_ok, acc_reasons = acceptance_ok(work_record)
    checks["acceptance"] = {"ok": acc_ok, "detail": acc_reasons}
    if not acc_ok:
        reasons.extend(acc_reasons)

    amount, wl_problems = workload_amount(work_record)
    checks["workload"] = {
        "received_qty": work_record.get("received_qty"),
        "unit": work_record.get("unit"),
        "unit_price": work_record.get("unit_price"),
        "amount": amount,
        "problems": wl_problems,
    }
    reasons.extend(wl_problems)

    line = line_quota(authorization, work_record["item_code"])
    if line is None:
        reasons.append(
            f"item {work_record['item_code']} is not an explicit approved line of "
            f"{authorization['authorization_id']}; it cannot draw from the package"
        )
        checks["budget_line"] = None
    else:
        consumed = consumed_by_line(consumptions, authorization["authorization_id"], line["item_code"])
        remaining = line["approved_quota"] - consumed
        checks["budget_line"] = {
            "item_code": line["item_code"],
            "detail_id": line.get("detail_id"),
            "approved_quota": line["approved_quota"],
            "consumed_before": consumed,
            "remaining": remaining,
        }
        if amount > remaining:
            reasons.append(
                f"payment amount {amount} exceeds remaining line quota {remaining} "
                f"for {line['item_code']} (approved {line['approved_quota']}, consumed {consumed})"
            )

    decision = "PAYABLE" if not reasons else "REJECTED"
    codes: list[str] = []
    if decision == "REJECTED":
        if not acc_ok:
            codes.append("ACCEPTANCE_NOT_QUALIFIED")
        if line is None:
            codes.append("ITEM_NOT_AUTHORIZED")
        elif any("exceeds remaining" in r for r in reasons):
            codes.append("QUOTA_EXCEEDED")
        if wl_problems:
            codes.append("WORKLOAD_INVALID")
        if any("payee" in r for r in reasons):
            codes.append("PAYEE_MISMATCH")
        if not codes:
            codes.append("REQUEST_INVALID")
    return {
        "request_id": request["request_id"],
        "decision": decision,
        "reason_codes": codes,
        "reasons": reasons,
        "checks": checks,
        "payable_amount": amount if decision == "PAYABLE" else 0,
    }


def build_voucher(
    *,
    voucher_no: str,
    request: dict[str, Any],
    authorization: dict[str, Any],
    work_record: dict[str, Any],
    payee: dict[str, Any],
    decision: dict[str, Any],
    cabinet_key: str,
    issued_at: str | None = None,
) -> dict[str, Any]:
    """Construct the payee-verifiable payment voucher with seals."""
    if decision["decision"] != "PAYABLE":
        raise ValueError("cannot issue voucher for a rejected decision")
    line = line_quota(authorization, work_record["item_code"])
    bl = decision["checks"]["budget_line"]
    amount = decision["payable_amount"]
    voucher = {
        "voucher_no": voucher_no,
        "receipt_no": voucher_no,  # 收款号：收款方凭此号查询核验
        "request_id": request["request_id"],
        "proposal_id": authorization["proposal_id"],
        "proposal_no": authorization["proposal_no"],
        "authorization_id": authorization["authorization_id"],
        "payee_no": payee["payee_no"],
        "payee_name": payee["name"],
        "payee_account_hint": payee.get("account_hint"),
        "work_record_id": work_record["work_record_id"],
        "item_code": work_record["item_code"],
        "detail_id": work_record.get("detail_id"),
        "workload": {
            "received_qty": work_record["received_qty"],
            "unit": work_record.get("unit"),
            "unit_price": work_record["unit_price"],
            "amount": amount,
        },
        "acceptance": {
            "acceptance_id": work_record["acceptance"]["acceptance_id"],
            "status": work_record["acceptance"]["status"],
            "accepted_at": work_record["acceptance"]["accepted_at"],
            "acceptance_deadline": work_record["acceptance"]["acceptance_deadline"],
        },
        "amount": amount,
        "unit": authorization.get("round_id", ""),
        "currency": "CU",
        "currency_label": "虚构记账单位",
        "budget_consumption": {
            "authorization_id": authorization["authorization_id"],
            "proposal_id": authorization["proposal_id"],
            "item_code": line["item_code"],
            "detail_id": line.get("detail_id"),
            "approved_quota": line["approved_quota"],
            "consumed_before": bl["consumed_before"],
            "consumed": amount,
            "remaining_after": bl["remaining"] - amount,
        },
        "issued_at": issued_at or now_iso(),
        "cabinet_no": "PAY-CAB-2184",
    }
    content = {k: v for k, v in voucher.items()}
    voucher["voucher_hash"] = sha256_obj(content)
    voucher["verify_code"] = hmac_hex(
        cabinet_key, f"{voucher_no}|{voucher['voucher_hash']}|{amount}|{payee['payee_no']}"
    )[:20]
    return voucher


def verify_voucher(voucher: dict[str, Any], cabinet_key: str) -> tuple[bool, list[str]]:
    problems: list[str] = []
    stored_hash = voucher.get("voucher_hash")
    stored_code = voucher.get("verify_code")
    content = {k: v for k, v in voucher.items() if k not in ("voucher_hash", "verify_code")}
    if sha256_obj(content) != stored_hash:
        problems.append("voucher content hash mismatch (tampered)")
    expect_code = hmac_hex(
        cabinet_key,
        f"{voucher.get('voucher_no')}|{stored_hash}|{voucher.get('amount')}|{voucher.get('payee_no')}",
    )[:20]
    import hmac as _hmac_mod

    if not _hmac_mod.compare_digest(expect_code, stored_code or ""):
        problems.append("verify_code mismatch (cabinet seal invalid)")
    return (not problems), problems
