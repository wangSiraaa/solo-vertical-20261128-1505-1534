"""End-to-end course-host scenario and canonical worked examples."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .allocation import allocate_calls, waterfall
from .manifests import import_manifest
from .rational import Q, dump_json, fmt
from .reports import (
    build_daily_statement,
    member_recomputation,
    render_trace_markdown,
)
from .treasury import CabinetOfflineError, TreasuryCabinet
from .world import World

CLEARING_KEY = b"course-clearing-house-hmac-key"
TREASURY_A_KEY = b"course-treasury-a-hmac-key"
TREASURY_B_KEY = b"course-treasury-b-hmac-key"

CYCLE_ID = "COURSE-2026-W49"
CUTOFF_1201 = "2026-12-01T17:00:00+08:00"
CUTOFF_1202 = "2026-12-02T17:00:00+08:00"
CUTOFF_1203 = "2026-12-03T17:00:00+08:00"


def canonical_case(title: str, residual_after_first_two: Any,
                   prepay: dict[str, Any], caps_remaining: dict[str, Any],
                   payment: dict[str, Any] | None = None) -> dict[str, Any]:
    accounts = [
        {"member_id": "A", "balance": prepay["A"]},
        {"member_id": "B", "balance": prepay["B"]},
    ]
    wf = waterfall(residual_after_first_two, 0, 0, accounts)
    assessment = allocate_calls(wf["assessment_gap"], [
        {"member_id": "A", "weight": 1, "cap_remaining": caps_remaining["A"]},
        {"member_id": "B", "weight": 1, "cap_remaining": caps_remaining["B"]},
    ])
    return {
        "title": title,
        "loss": Q(residual_after_first_two),
        "prepay": {"A": Q(prepay["A"]), "B": Q(prepay["B"])},
        "residual_loss_after_first_two_layers": Q(residual_after_first_two),
        "prepay_input": {k: Q(v) for k, v in prepay.items()},
        "cap_remaining_input": {k: Q(v) for k, v in caps_remaining.items()},
        "allocation": {**wf, "assessment": assessment},
        **({"payment": payment} if payment else {}),
    }


def _write(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(obj, str):
        path.write_text(obj, encoding="utf-8")
    else:
        dump_json(str(path), obj)


def run_demo(output_dir: str | Path = "output") -> dict[str, Any]:
    out = Path(output_dir)
    for sub in ("events", "manifests", "statements", "treasury", "audit", "member-recompute"):
        (out / sub).mkdir(parents=True, exist_ok=True)

    worked = {
        "base_full_payment": canonical_case(
            "题设标准算例：损失14、预付4/2、剩余上限3/9",
            14, {"A": 4, "B": 2}, {"A": 3, "B": 9},
        ),
        "loss_two_less": canonical_case(
            "确认损失少2：残余12，追加改为甲3乙3",
            12, {"A": 4, "B": 2}, {"A": 3, "B": 9},
        ),
        "b_lock_partial_then_makeup": canonical_case(
            "乙柜5元被别案先锁2：当日实收3、次日补交2",
            14, {"A": 4, "B": 2}, {"A": 3, "B": 9},
            payment={
                "cabinet_cash": 5,
                "other_case_prior_lock": 2,
                "day_one_confirmed_paid": 3,
                "day_one_unpaid": 2,
                "next_day_makeup_paid": 2,
            },
        ),
        "all_caps_boundary": canonical_case(
            "边界演练：两户剩余上限均为2，签发4后仍缺6，记上限不足未开",
            12, {"A": 1, "B": 1}, {"A": 2, "B": 2},
        ),
    }
    _write(out / "worked-examples.json", worked)

    base_orders = [
        (o["member_id"], o["allocated_amount"])
        for o in worked["base_full_payment"]["allocation"]["assessment"]["orders"]
    ]
    reduced_orders = [
        (o["member_id"], o["allocated_amount"])
        for o in worked["loss_two_less"]["allocation"]["assessment"]["orders"]
    ]
    assert base_orders == [("A", Q(3)), ("B", Q(5))], base_orders
    assert reduced_orders == [("A", Q(3)), ("B", Q(3))], reduced_orders
    boundary = worked["all_caps_boundary"]["allocation"]["assessment"]
    boundary_orders = [(o["member_id"], o["allocated_amount"]) for o in boundary["orders"]]
    assert boundary_orders == [("A", Q(2)), ("B", Q(2))]
    assert boundary["unissued_shortfall"] == Q(6)

    world = World(CYCLE_ID, CLEARING_KEY)
    world.house_special_balance = Q(20)
    world.add_member("A", "甲", 1, 8, 8)
    world.add_member("B", "乙", 1, 14, 4)

    event1 = world.register_event({
        "event_id": "EVT-001",
        "name": "第一次连续违约：丁柜违约",
        "occurred_at": "2026-12-01T09:30:00+08:00",
        "due_at": "2026-12-01T17:00:00+08:00",
        "defaulter_id": "DING-01",
        "confirmed_loss": 32,
        "defaulter_margin_amount": 4,
        "house_fund_amount": 6,
        "survivor_ids": ["A", "B"],
        "notes": "首次连续违约；耗尽初始预付层并开出本季第一批追缴单。",
    })
    _write(out / "events" / "EVT-001.signed.json", event1)

    cabinet_a = TreasuryCabinet("TREASURY-A", "A", "甲独立金库", TREASURY_A_KEY, 10)
    cabinet_b = TreasuryCabinet("TREASURY-B", "B", "乙独立金库", TREASURY_B_KEY, 10)

    apr_a1 = cabinet_a.pay_due_calls(
        list(world.calls.values()), "2026-12-01", "2026-12-01T14:05:00+08:00"
    )
    apr_b1 = cabinet_b.pay_due_calls(
        list(world.calls.values()), "2026-12-01", "2026-12-01T14:10:00+08:00"
    )
    assert len(apr_a1) == 1 and apr_a1[0]["amount"] == 5
    assert len(apr_b1) == 1 and apr_b1[0]["amount"] == 5

    mf_a1 = cabinet_a.build_manifest(CYCLE_ID, "2026-12-01", CUTOFF_1201,
                                      "MF-TREASURY-A-20261201")
    mf_b1 = cabinet_b.build_manifest(CYCLE_ID, "2026-12-01", CUTOFF_1201,
                                      "MF-TREASURY-B-20261201")
    _write(out / "manifests" / "MF-TREASURY-A-20261201.json", mf_a1)
    _write(out / "manifests" / "MF-TREASURY-B-20261201.json", mf_b1)
    batch_a1 = import_manifest(world, mf_a1, TREASURY_A_KEY)
    batch_b1 = import_manifest(world, mf_b1, TREASURY_B_KEY)

    stmt1 = build_daily_statement(
        world, "2026-12-01", CUTOFF_1201, "2026-12-01T17:30:00+08:00", CLEARING_KEY
    )
    world.statements.append(stmt1)
    _write(out / "statements" / "DAY-STMT-20261201.signed.json", stmt1)

    topup_a = world.add_prepay_topup("A", 4, "2026-12-01",
                                     "第一次违约后成员补足预付层（课程演练凭证）",
                                     "TOPUP-20261201-A")
    topup_b = world.add_prepay_topup("B", 2, "2026-12-01",
                                     "第一次违约后成员补足预付层（课程演练凭证）",
                                     "TOPUP-20261201-B")
    _write(out / "audit" / "prepay-topups.json", [topup_a, topup_b])

    event2 = world.register_event({
        "event_id": "EVT-002",
        "name": "第二次连续违约：戊柜违约（题设第三张追缴情景）",
        "occurred_at": "2026-12-02T09:00:00+08:00",
        "due_at": "2026-12-02T17:00:00+08:00",
        "defaulter_id": "WU-02",
        "confirmed_loss": 26,
        "defaulter_margin_amount": 5,
        "house_fund_amount": 7,
        "survivor_ids": ["A", "B"],
        "notes": "保证金5与本级专款7恰好覆盖12，残余损失14；预付层4/2耗尽后缺口8。",
    })
    _write(out / "events" / "EVT-002.signed.json", event2)

    lock_other = cabinet_b.add_other_case_lock(
        2, "OTHER-CASE-ALPHA", "2026-12-02T08:20:00+08:00",
        lock_id="LOCK-OTHER-ALPHA-01",
    )
    _write(out / "audit" / "other-case-lock-B.json", lock_other)

    apr_a2 = cabinet_a.pay_due_calls(
        list(world.calls.values()), "2026-12-02", "2026-12-02T10:15:00+08:00"
    )
    apr_b2 = cabinet_b.pay_due_calls(
        list(world.calls.values()), "2026-12-02", "2026-12-02T10:20:00+08:00"
    )
    assert [a["call_id"] for a in apr_a2] == ["CALL-002-A"]
    assert apr_a2[0]["amount"] == 3
    assert [a["call_id"] for a in apr_b2] == ["CALL-002-B"]
    assert apr_b2[0]["amount"] == 3
    assert cabinet_b.available_cash() == Q(0)  # cash 2 remains against the 2 lock

    mf_a2 = cabinet_a.build_manifest(CYCLE_ID, "2026-12-02", CUTOFF_1202,
                                      "MF-TREASURY-A-20261202")
    mf_b2 = cabinet_b.build_manifest(CYCLE_ID, "2026-12-02", CUTOFF_1202,
                                      "MF-TREASURY-B-20261202")
    _write(out / "manifests" / "MF-TREASURY-A-20261202.json", mf_a2)
    _write(out / "manifests" / "MF-TREASURY-B-20261202.json", mf_b2)

    batch_a2 = import_manifest(world, mf_a2, TREASURY_A_KEY)
    batch_b2 = import_manifest(world, mf_b2, TREASURY_B_KEY)
    # Re-delivery of the same signed daily link must be idempotent.
    dup_a2 = import_manifest(world, mf_a2, TREASURY_A_KEY)
    dup_b2 = import_manifest(world, mf_b2, TREASURY_B_KEY)
    assert dup_a2["duplicate_receipts"] == 1
    assert dup_b2["duplicate_receipts"] == 1
    assert world.calls["CALL-002-B"]["paid_confirmed"] == 3
    assert world.calls["CALL-002-B"]["status"] == "partial"

    # The A cabinet has already handed over its day link and then loses contact.
    # The manifest is still sufficient for same-day reconciliation; the live
    # receipt-request route would have to wait for A to answer.
    cabinet_a.online = False
    live_request_blocked: dict[str, Any] | None = None
    try:
        cabinet_a.live_receipt_response(CYCLE_ID, "2026-12-02", CUTOFF_1202)
    except CabinetOfflineError as exc:
        live_request_blocked = {
            "cabinet_id": cabinet_a.cabinet_id,
            "member_id": "A",
            "date": "2026-12-02",
            "request_route": "clearing_house_daily_receipt_request",
            "error": str(exc),
            "delivered_manifest_before_disconnect": "MF-TREASURY-A-20261202",
            "same_day_reconciliation": "use_imported_signed_manifest",
            "rule": "live request waits for cabinet response; delivered manifest remains valid",
        }
        _write(out / "audit" / "live-receipt-request-blocked.json", live_request_blocked)

    stmt2 = build_daily_statement(
        world, "2026-12-02", CUTOFF_1202, "2026-12-02T17:30:00+08:00", CLEARING_KEY
    )
    world.statements.append(stmt2)
    _write(out / "statements" / "DAY-STMT-20261202.signed.json", stmt2)

    settled_lock = cabinet_b.settle_lock(
        "LOCK-OTHER-ALPHA-01", "2026-12-03T09:05:00+08:00"
    )
    cash_in_b = cabinet_b.add_cash(
        2, "2026-12-03", "乙会员为跨日补交自有资金补入独立金库",
        document_id="CASH-IN-B-20261203-MAKEUP",
    )
    _write(out / "audit" / "B-other-lock-settled.json", settled_lock)
    _write(out / "audit" / "B-cash-topup-makeup.json", cash_in_b)

    apr_b3 = cabinet_b.pay_due_calls(
        list(world.calls.values()), "2026-12-03", "2026-12-03T10:05:00+08:00"
    )
    assert len(apr_b3) == 1
    assert apr_b3[0]["call_id"] == "CALL-002-B"
    assert apr_b3[0]["amount"] == 2

    mf_b3 = cabinet_b.build_manifest(CYCLE_ID, "2026-12-03", CUTOFF_1203,
                                      "MF-TREASURY-B-20261203")
    _write(out / "manifests" / "MF-TREASURY-B-20261203.json", mf_b3)
    batch_b3 = import_manifest(world, mf_b3, TREASURY_B_KEY)

    stmt3 = build_daily_statement(
        world, "2026-12-03", CUTOFF_1203, "2026-12-03T17:30:00+08:00", CLEARING_KEY
    )
    world.statements.append(stmt3)
    _write(out / "statements" / "DAY-STMT-20261203.signed.json", stmt3)

    assert world.calls["CALL-002-B"]["paid_confirmed"] == 5
    assert world.calls["CALL-002-B"]["status"] == "paid"
    b_dec2_row = next(r for r in stmt2["members"] if r["member_id"] == "B")
    b_dec3_row = next(r for r in stmt3["members"] if r["member_id"] == "B")
    assert b_dec2_row["issued_but_unpaid"] == 2
    assert b_dec2_row["day_confirmed_collected"] == 3
    assert b_dec3_row["issued_but_unpaid"] == 0
    assert b_dec3_row["day_confirmed_collected"] == 2

    for mid in ("A", "B"):
        recompute = member_recomputation(world, mid, CLEARING_KEY)
        assert recompute["prepay_recomputation"]["matches_ledger"] is True
        assert recompute["call_summary"]["cap_used_equals_issued_total"] is True
        _write(out / "member-recompute" / f"{mid}.recompute.signed.json", recompute)

    def cabinet_record(cab: TreasuryCabinet) -> dict[str, Any]:
        return {
            "cabinet_id": cab.cabinet_id,
            "member_id": cab.member_id,
            "display_name": cab.display_name,
            "cash_on_hand": cab.cash_on_hand,
            "active_lock_total": cab.active_lock_total(),
            "available_cash": cab.available_cash(),
            "online": getattr(cab, "online", True),
            "locks": cab.locks,
            "appropriations": cab.appropriations,
            "receipts": cab.receipts,
        }

    _write(out / "treasury" / "TREASURY-A.local-record.json", cabinet_record(cabinet_a))
    _write(out / "treasury" / "TREASURY-B.local-record.json", cabinet_record(cabinet_b))

    cabinet_notes = [
        {
            "cabinet_id": cabinet_a.cabinet_id,
            "member_id": "A",
            "trace": [
                "2026-12-01 现金10；按到期顺序支付 `CALL-001-A=5`，拨款 `APR-20261201-A-001` 同日到账。",
                "2026-12-02 支付 `CALL-002-A=3`，拨款 `APR-20261202-A-001` 同日到账；A 本季上限 8 至此用满。",
                "交付 `MF-TREASURY-A-20261202` 后柜机断联；清算所凭已签章日结联完成当日对账，未依赖实时索回单。",
                "重复导入同一日结联时按 `receipt_id`/拨款编号去重，收款不重复入账。",
            ],
        },
        {
            "cabinet_id": cabinet_b.cabinet_id,
            "member_id": "B",
            "trace": [
                "2026-12-01 初始现金10；支付 `CALL-001-B=5`，`APR-20261201-B-001` 到账，柜余现金5。",
                "2026-12-02 08:20 别案 `OTHER-CASE-ALPHA` 先锁 `LOCK-OTHER-ALPHA-01=2`；可用于本案仅3。",
                "2026-12-02 10:20 对 `CALL-002-B=5` 准部分交 `APR-20261202-B-001=3` 并确认到账；当日尚欠2。",
                "2026-12-03 09:05 别案锁款2结算，轨迹保留；09:30 自有资金补入2；10:05 `APR-20261203-B-001=2` 到账，跨日补交结案。",
                "日结联 `MF-TREASURY-B-20261202` 与 `MF-TREASURY-B-20261203` 分别按到账日入账。",
            ],
        },
    ]
    ledger = render_trace_markdown(world, worked, cabinet_notes)
    _write(out / "course-ledger.md", ledger)

    summary = {
        "cycle_id": CYCLE_ID,
        "output_dir": str(out.resolve()),
        "expected_canonical_orders": {"base": [["A", "3"], ["B", "5"]],
                                      "loss_two_less": [["A", "3"], ["B", "3"]]},
        "events": [
            {"event_id": e["event_id"], "name": e["name"],
             "issued_call_ids": e["issued_call_ids"],
             "unissued_shortfall": e["assessment"]["unissued_shortfall"]}
            for e in world.events
        ],
        "final_call_status": {
            cid: {
                "member_id": c["member_id"],
                "amount": c["amount"],
                "paid_confirmed": c["paid_confirmed"],
                "in_transit": c["in_transit"],
                "status": c["status"],
            }
            for cid, c in world.calls.items()
        },
        "final_fund": {
            "house_special_balance": world.house_special_balance,
            "prepay_balances": {m: world.members[m]["prepay_balance"] for m in world.members},
            "cap_used": {m: world.members[m]["cap_used"] for m in world.members},
            "cap_total": {m: world.members[m]["cap_total"] for m in world.members},
        },
        "import_batches": world.import_batches,
        "live_request_blocked": live_request_blocked,
        "statements": [
            {"statement_id": s["statement_id"], "date": s["date"],
             "signature_present": "signature" in s}
            for s in world.statements
        ],
        "assertions_passed": [
            "canonical base allocates A=3 B=5",
            "loss-minus-two allocates A=3 B=3",
            "E2 B day-one confirmed paid=3 and unpaid=2",
            "duplicate manifest import does not double-post",
            "Dec3 makeup APR=2 closes CALL-002-B",
            "all-cap boundary records 6 unissued shortfall without next-cycle cap",
            "all three daily statements are HMAC-signed",
        ],
    }
    _write(out / "summary.json", summary)

    answer = f"""# 第三张追缴单由谁补足

在题设数字下，答案是：**甲签 3，乙签 5；甲因本季剩余上限只有 3 而先触顶，甲按等权本应承担的第 4 个单位被强制续分给未达限的乙。**

单据链：`EVT-002` → 第一层违约人保证金 5、第二层清算所本级专款 7 耗尽后残余损失 14 → 甲/乙预付层 4/2 按余额比例全部耗尽（甲扣 4、乙扣 2）→ 追缴缺口 8 → 等权临时份额各 4 → `CALL-002-A=3`（占满甲剩余季上限）→ 续分 `CALL-002-B=5`。

付款约束另一条链：乙柜 5 元现金中 2 元已先锁给别案 `OTHER-CASE-ALPHA`，所以 2026-12-02 仅 `APR-20261202-B-001=3` 实际到账，`CALL-002-B` 已开未付 2；2026-12-03 乙补入自有资金后以 `APR-20261203-B-001=2` 跨日补交，按实际到账结案。若损失少 2，则缺口 6、各签 3。

完整课程账见 `course-ledger.md`，机器单据见 `events/`、`manifests/`、`statements/`、`treasury/`。
"""
    _write(out / "ANSWER.md", answer)
    return summary


def main() -> None:
    summary = run_demo("output")
    print(f"Demo complete: {summary['output_dir']}")
    print("Calls:")
    for cid, c in summary["final_call_status"].items():
        print(f"  {cid} {c['member_id']}: amount={fmt(c['amount'])} "
              f"paid={fmt(c['paid_confirmed'])} status={c['status']}")


if __name__ == "__main__":
    main()
