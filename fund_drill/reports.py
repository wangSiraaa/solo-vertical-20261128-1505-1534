"""Signed daily clearing-house accounts and course trace rendering."""
from __future__ import annotations

from typing import Any

from .rational import Q, fmt
from .signing import sign_document
from .world import World


def member_day_row(world: World, member_id: str, date: str) -> dict[str, Any]:
    member = world.members[member_id]
    day_arrivals = [e for e in world.arrival_events
                    if e["member_id"] == member_id and e["arrival_date"] == date]
    day_collected = sum((Q(e["amount"]) for e in day_arrivals), Q(0))
    day_returns = sum((
        Q(e["amount"]) for e in world.return_events
        if e["member_id"] == member_id and e["return_date"] == date
    ), Q(0))
    day_net_collected = day_collected - day_returns

    day_transit = sum((
        Q(r["amount"]) for r in world.receipt_records.values()
        if r["member_id"] == member_id and r.get("report_date") == date
        and r.get("status") == "in_transit"
    ), Q(0))

    calls = world.calls_for_member(member_id)
    call_total = sum((Q(c["amount"]) for c in calls), Q(0))
    confirmed_paid = sum((Q(c["paid_confirmed"]) for c in calls), Q(0))
    in_transit = sum((Q(c["in_transit"]) for c in calls), Q(0))
    issued_unpaid = call_total - confirmed_paid
    cap_remaining = member["cap_total"] - member["cap_used"]

    return {
        "member_id": member_id,
        "display_name": member["display_name"],
        "date": date,
        "day_confirmed_collected": day_collected,
        "day_returns": day_returns,
        "day_net_confirmed_collected": day_net_collected,
        "day_in_transit_reported": day_transit,
        "day_arrival_event_ids": [e["arrival_event_id"] for e in day_arrivals],
        "cycle_call_total_issued": call_total,
        "cycle_confirmed_paid": confirmed_paid,
        "cycle_in_transit": in_transit,
        "issued_but_unpaid": issued_unpaid,
        "cycle_cap_total": member["cap_total"],
        "cycle_cap_used_including_unpaid_orders": member["cap_used"],
        "cycle_cap_remaining": cap_remaining,
        "prepay_balance_now": member["prepay_balance"],
        "call_ids": [c["call_id"] for c in calls],
    }


def fund_snapshot(world: World) -> dict[str, Any]:
    prepay_total = sum((m["prepay_balance"] for m in world.members.values()), Q(0))
    confirmed_cash = sum((Q(c["paid_confirmed"]) for c in world.calls.values()), Q(0))
    in_transit = sum((Q(c["in_transit"]) for c in world.calls.values()), Q(0))
    issued_total = sum((Q(c["amount"]) for c in world.calls.values()), Q(0))
    issued_unpaid = issued_total - confirmed_cash
    cap_shortfall = sum((
        Q(e["assessment"]["unissued_shortfall"]) for e in world.events
    ), Q(0))

    house = world.house_special_balance
    true_liquid = house + prepay_total + confirmed_cash
    return {
        "currency": "CNY",
        "caliber": "actual confirmed balances only; in-transit, unpaid calls and unissued cap shortfall are excluded",
        "clearing_house_special_balance": house,
        "surviving_prepaid_layer_balance": prepay_total,
        "prepaid_balance_by_member": {
            mid: m["prepay_balance"] for mid, m in world.members.items()
        },
        "confirmed_assessment_cash_received": confirmed_cash,
        "fund_true_liquid_available": true_liquid,
        "assessment_in_transit_not_yet_arrived": in_transit,
        "assessment_issued_total": issued_total,
        "issued_but_unpaid_total": issued_unpaid,
        "cap_shortfall_unissued_total": cap_shortfall,
        "not_counted_as_usable": {
            "in_transit": in_transit,
            "issued_but_unpaid": issued_unpaid,
            "cap_insufficient_unissued": cap_shortfall,
        },
    }


def member_recomputation(world: World, member_id: str,
                         key: bytes | str) -> dict[str, Any]:
    """Give one member an independently traceable prepay and call recomputation."""
    member = world.members[member_id]
    deductions = []
    for event in world.events:
        for share in event["allocation"]["prepay_layer"]["shares"]:
            if share["member_id"] != member_id or Q(share["consumed"]) == 0:
                continue
            deductions.append({
                "event_id": event["event_id"],
                "event_document": f"events/{event['event_id']}.signed.json",
                "balance_before": share["balance_before"],
                "consumed": share["consumed"],
                "balance_after": share["balance_after"],
                "allocation_rule": "consumed_total * member_balance / sum_survivor_balances",
            })

    topups = [
        {
            "document_id": t["document_id"],
            "date": t["date"],
            "amount": t["amount"],
            "source": t["source"],
            "balance_after": t["prepay_balance_after"],
        }
        for t in world.prepay_topups if t["member_id"] == member_id
    ]

    calls = []
    for call in world.calls_for_member(member_id):
        aprs = [world.appropriations[aid] for aid in call["appropriation_ids"]
                if aid in world.appropriations]
        calls.append({
            "call_id": call["call_id"],
            "event_id": call["event_id"],
            "issued_at": call["issued_at"],
            "due_at": call["due_at"],
            "call_amount": call["amount"],
            "allocation_trace": call["allocation_order"],
            "paid_confirmed": call["paid_confirmed"],
            "in_transit": call["in_transit"],
            "issued_but_unpaid": call["amount"] - call["paid_confirmed"],
            "status": call["status"],
            "appropriations": [
                {
                    "appropriation_id": a["appropriation_id"],
                    "amount": a["amount"],
                    "status": a["status"],
                    "created_at": a.get("created_at"),
                    "arrived_at": a.get("arrived_at"),
                    "manifest_id": a.get("source_manifest_id"),
                }
                for a in aprs
            ],
        })

    deducted_total = sum((Q(d["consumed"]) for d in deductions), Q(0))
    topped_total = sum((Q(t["amount"]) for t in topups), Q(0))
    recomputed_balance = member["prepay_initial"] + topped_total - deducted_total
    call_total = sum((Q(c["call_amount"]) for c in calls), Q(0))
    paid_total = sum((Q(c["paid_confirmed"]) for c in calls), Q(0))

    doc = {
        "document_type": "member_self_recomputation",
        "cycle_id": world.cycle_id,
        "member_id": member_id,
        "display_name": member["display_name"],
        "registered_weight": member["weight"],
        "cycle_cap_total": member["cap_total"],
        "cycle_cap_used_by_issued_calls": member["cap_used"],
        "cycle_cap_remaining": member["cap_total"] - member["cap_used"],
        "cap_note": "Every issued call counts against the cap immediately, even if unpaid.",
        "prepay_recomputation": {
            "initial_balance": member["prepay_initial"],
            "topups": topups,
            "event_deductions": deductions,
            "deducted_total": deducted_total,
            "topped_total": topped_total,
            "recomputed_balance": recomputed_balance,
            "current_ledger_balance": member["prepay_balance"],
            "matches_ledger": recomputed_balance == member["prepay_balance"],
        },
        "calls": calls,
        "call_summary": {
            "issued_total": call_total,
            "confirmed_paid_total": paid_total,
            "issued_but_unpaid_total": call_total - paid_total,
            "cap_used_equals_issued_total": member["cap_used"] == call_total,
        },
        "recompute_instruction": (
            "Member can verify each prepay deduction from the signed event allocation "
            "and each call from its capped weight round; payments are proved only by "
            "imported signed treasury receipts with matching appropriation ids."
        ),
    }
    return sign_document(doc, key, "CLEARING-HOUSE-LOCAL-MEMBER-RECOMPUTE",
                          key_id="clearing-drill-hmac")


def build_daily_statement(world: World, date: str, cutoff: str,
                          generated_at: str, key: bytes | str) -> dict[str, Any]:
    rows = [member_day_row(world, mid, date) for mid in sorted(world.members)]
    shortfalls = []
    for event in world.events:
        short = Q(event["assessment"]["unissued_shortfall"])
        if short > 0:
            event_date = str(event["occurred_at"])[:10]
            shortfalls.append({
                "event_id": event["event_id"],
                "event_date": event_date,
                "unissued_cap_shortfall": short,
                "reason": "all eligible members reached cumulative cycle caps",
            })

    manifests_today = [
        {
            "manifest_id": b["manifest_id"],
            "cabinet_id": b["cabinet_id"],
            "report_date": b["report_date"],
            "verified_signature": b["verified_signature"],
            "duplicate_receipts": b["duplicate_receipts"],
            "arrivals_posted": b["arrivals_posted"],
        }
        for b in world.import_batches if b["report_date"] == date
    ]

    statement = {
        "document_type": "clearing_house_signed_daily_member_account",
        "statement_id": f"DAY-STMT-{date.replace('-', '')}",
        "cycle_id": world.cycle_id,
        "date": date,
        "receipt_cutoff": cutoff,
        "generated_at": generated_at,
        "signer_software": "CLEARING-HOUSE-LOCAL-DAY-CLOSER",
        "reconciliation_rule": (
            "Daily scope is bounded by receipt cutoff; later actual arrivals are "
            "posted to their own arrival-date account. Cap-shortfall unissued and "
            "issued-but-unpaid are kept as separate categories."
        ),
        "members": rows,
        "totals": {
            "day_confirmed_collected": sum((r["day_confirmed_collected"] for r in rows), Q(0)),
            "day_returns": sum((r["day_returns"] for r in rows), Q(0)),
            "day_net_confirmed_collected": sum((r["day_net_confirmed_collected"] for r in rows), Q(0)),
            "day_in_transit_reported": sum((r["day_in_transit_reported"] for r in rows), Q(0)),
            "cycle_issued_but_unpaid": sum((r["issued_but_unpaid"] for r in rows), Q(0)),
            "cycle_cap_shortfall_unissued": sum((Q(s["unissued_cap_shortfall"]) for s in shortfalls), Q(0)),
        },
        "cap_shortfall_unissued": shortfalls,
        "fund": fund_snapshot(world),
        "imported_manifests": manifests_today,
    }
    return sign_document(statement, key, statement["signer_software"],
                          key_id="clearing-daily-hmac")


def render_trace_markdown(world: World, worked: dict[str, Any],
                          cabinet_notes: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    lines.append("# 违约基金演练台 · 课程主持人账与单据追踪\n")
    lines.append(f"结算周期：`{world.cycle_id}`\n")
    lines.append("## 1. 规定算例复核\n")
    for name, case in worked.items():
        a = case["allocation"]
        lines.append(f"### {case['title']}")
        lines.append(
            f"- 确认损失：{fmt(case['loss'])}；预付层：甲 {fmt(case['prepay']['A'])}、"
            f"乙 {fmt(case['prepay']['B'])}；第一/二层后残余损失：{fmt(a['assessment']['gap'] + a['prepay_layer']['consumed_total'])}"
        )
        lines.append(
            f"- 预付层消耗：甲 {fmt(a['prepay_layer']['shares'][0]['consumed'])}，"
            f"乙 {fmt(a['prepay_layer']['shares'][1]['consumed'])}；"
            f"进入追缴缺口：{fmt(a['assessment']['gap'])}"
        )
        orders = "、".join(
            f"{o['member_id']} {fmt(o['allocated_amount'])}" for o in a["assessment"]["orders"]
        )
        lines.append(f"- 签发追缴：{orders}；上限不足未开：{fmt(a['assessment']['unissued_shortfall'])}")
        if "payment" in case:
            p = case["payment"]
            lines.append(
                f"- 金库付款：乙柜现金 {fmt(p['cabinet_cash'])}，别案先锁 {fmt(p['other_case_prior_lock'])}，"
                f"本案当日实收 {fmt(p['day_one_confirmed_paid'])}，余欠 {fmt(p['day_one_unpaid'])}；"
                f"次日跨日补交 {fmt(p['next_day_makeup_paid'])}\n"
            )
        else:
            lines.append("")

    lines.append("## 2. 本季两次连续违约事件\n")
    for e in world.events:
        alloc = e["allocation"]
        ass = e["assessment"]
        lines.append(f"### {e['event_id']} · {e['name']}（{e['occurred_at']}）")
        lines.append(f"- 登记确认损失：{fmt(e['registration']['confirmed_loss'])}；违约人：`{e['defaulter_id']}`；违约人保证金：{fmt(e['registration']['defaulter_margin_registered'])}；清算所本级专款登记：{fmt(e['registration']['clearing_house_special_registered'])}")
        lines.append(f"- 保证金支用 {fmt(alloc['defaulter_margin']['applied'])}，本级专款支用 {fmt(alloc['clearing_house_special_fund']['applied'])}")
        prep = "；".join(
            f"{s['member_id']} 余额 {fmt(s['balance_before'])}→消耗 {fmt(s['consumed'])}→余 {fmt(s['balance_after'])}"
            for s in alloc["prepay_layer"]["shares"]
        )
        lines.append(f"- 预付层：{prep}")
        lines.append(f"- 追缴缺口：{fmt(ass['gap'])}；上限剩余快照：" +
                     "、".join(f"{m} {fmt(v)}" for m, v in ass["cap_remaining_before"].items()))
        for rnd in ass["rounds"]:
            raw = "、".join(f"{m}={fmt(v)}" for m, v in rnd["provisional_shares"].items())
            cap = "、".join(f"{m}={fmt(v)}" for m, v in rnd["cap_remaining_before_round"].items())
            assigned = "、".join(f"{m}={fmt(v)}" for m, v in rnd["assigned_now"].items()) or "无"
            lines.append(f"  - 第{rnd['round']}轮（{rnd['outcome']}）：临时份额 [{raw}]；轮初上限 [{cap}]；本轮签发 [{assigned}]；剩余缺口 {fmt(rnd['remaining_gap_after'])}")
        lines.append("- 最终单据：" + "、".join(
            f"`{cid}` → {o['member_id']} {fmt(o['allocated_amount'])}"
            + ("（触顶）" if o["cap_binding"] else "")
            for cid, o in zip(e["issued_call_ids"], ass["orders"])
        ))
        lines.append(f"- 上限不足未开部分：{fmt(ass['unissued_shortfall'])}")
        lines.append("")

    lines.append("## 3. 金库、回单与跨日补交追踪\n")
    for note in cabinet_notes:
        lines.append(f"### {note['cabinet_id']}（{note['member_id']}）")
        for item in note["trace"]:
            lines.append(f"- {item}")
        lines.append("")

    lines.append("## 4. 按日签出账\n")
    for stmt in getattr(world, "statements", []):
        lines.append(f"### {stmt['date']} `{stmt['statement_id']}`")
        for r in stmt["members"]:
            lines.append(
                f"- {r['member_id']} {r['display_name']}：当日确认收款 {fmt(r['day_confirmed_collected'])}，"
                f"当日在途回单 {fmt(r['day_in_transit_reported'])}，累计已确认 {fmt(r['cycle_confirmed_paid'])}，"
                f"已开未付 {fmt(r['issued_but_unpaid'])}，季上限已占 {fmt(r['cycle_cap_used_including_unpaid_orders'])}"
                f"/{fmt(r['cycle_cap_total'])}，剩余可开 {fmt(r['cycle_cap_remaining'])}，预付余额 {fmt(r['prepay_balance_now'])}"
            )
        f = stmt["fund"]
        lines.append(
            f"- 基金真正能动用：{fmt(f['fund_true_liquid_available'])} "
            f"（本级专款余 {fmt(f['clearing_house_special_balance'])} + 预付层余 {fmt(f['surviving_prepaid_layer_balance'])} "
            f"+ 已确认追缴现金 {fmt(f['confirmed_assessment_cash_received'])}）"
        )
        lines.append(
            f"- 分类保留：在途 {fmt(f['assessment_in_transit_not_yet_arrived'])}；"
            f"单已开未付 {fmt(f['issued_but_unpaid_total'])}；"
            f"上限不足没开 {fmt(f['cap_shortfall_unissued_total'])}"
        )
        lines.append("")

    lines.append("## 5. 单据追到受限层\n")
    lines.extend([
        "1. `EVT-002` 的 14 损失先由违约人保证金 5 与清算所本级专款 7 恰好覆盖 12，剩余 14。",
        "2. 甲/乙事件时预付余额 4/2，按余额比例把预付层 6 全部耗尽：甲扣 4、乙扣 2；缺口降为 8。",
        "3. 甲乙事前权重均为 1。按无约束比例各应分 4；但甲本季上限仅剩 3（`CALL-001-A` 已开 5 占上限），"
        "甲在第一轮触顶，只能签 `CALL-002-A=3`。",
        "4. 甲触顶留下的 1 份额在仍未达限的乙中按同权重续分，乙最终签 `CALL-002-B=5`；"
        "乙轮初上限 9，未触顶。因此第三张/第二轮追缴单的关键补足者是**乙**，且原因是**甲的季节累计上限受限**。",
        "5. 付款端，乙柜当日现金 5，但 `LOCK-OTHER-ALPHA-01` 已先锁给别案 2，可用于本案仅 3；"
        "`APR-20261202-B-001` 实付/到账 3，`CALL-002-B` 保留已开未付 2。",
        "6. 2026-12-03 别案锁款结算后，乙柜自有资金补入 2，`APR-20261203-B-001` 到账 2，跨日补交结案；"
        "清算所按同一拨款编号/回单导入去重，实际到账才冲减尚欠。",
        "7. 若确认损失比原单少 2，则第一/二层后为 12，预付层仍耗 6，缺口 6，甲乙各 3；"
        "甲的剩余上限恰为 3，故追加单为甲 3、乙 3。",
    ])
    return "\n".join(lines) + "\n"
