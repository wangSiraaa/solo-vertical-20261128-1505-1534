"""规范叙事回归测试：逐条锁定题面小例与压力例的预期行为。

运行：python3 -m unittest discover -s tests -t . -v
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from forced_exit.engine import load_workspace, run_scenario, run_compare
from forced_exit.custody import CustodyDesk
from forced_exit.model import CommitMode, PaymentStatus, OrderStatus, ShortfallStatus
from forced_exit.pricing import effective_obligations

WS = load_workspace(ROOT / "data")


def report(sid: str):
    return run_scenario(sid, ws=WS)


def checkpoint_desk(spec_id: str, through_cell: int, unit_ids=None, mode=None, batch_id=None):
    """用某场景的估值/单元配置直接构建一个只推进到指定格的托管柜（用于第1格快照断言）。"""
    spec = WS.get_scenario(spec_id)
    from forced_exit.engine import prepare_request

    req, ctx, units, obligations, views = prepare_request(
        WS,
        spec["customer_id"],
        spec["custodian_id"],
        spec.get("correction_ids", []),
        None,
        spec.get("combo_overlay"),
        request_id=f"TEST-{spec_id}",
    )
    leg_ids = {p.leg_id for p in WS.customer_positions[spec["customer_id"]]}
    from forced_exit.custody import scope_profile

    profile = scope_profile(ctx["profile"], leg_ids)
    chosen_ids = unit_ids if unit_ids is not None else [u.unit_id for u in units]
    desk = CustodyDesk(
        customer_id=spec["customer_id"],
        profile=profile,
        positions=WS.positions,
        units=units,
        obligations=obligations,
        mode=CommitMode(mode or spec.get("mode", "ITEM")),
        route_id="TEST-ROUTE",
        unit_ids=chosen_ids,
        batch_id=batch_id or spec.get("batch_id"),
        horizon_cell=through_cell,
    )
    desk.run_through(through_cell)
    return desk


class TestSmallExampleC1(unittest.TestCase):
    """题面小例：当班凑 6，X/Y 各一。"""

    def test_01_baseline_exit_x_only_keep_y(self):
        r = report("c1_baseline")
        self.assertEqual(r.chosen_route["unit_ids"], ["C1-X"])
        ex = r.execution
        self.assertTrue(ex["all_paid"])
        self.assertEqual(ex["total_paid"], 6)
        self.assertEqual(ex["open_shortfall_amount"], 0)
        pay = ex["payments"]["O-C1-1"]
        self.assertEqual(pay["status"], "PAID")
        self.assertEqual(pay["allocations"][0]["amount"], 6)
        # X 已退出可查；Y 作为少动仓位的保留尾部
        self.assertEqual(ex["orders"]["C1-X"]["status"], "WRITTEN_OFF")
        self.assertEqual(ex["orders"]["C1-X"]["receipt_refs"]["C1-X"], "OLD-RX-C1-X-0001")
        tail = {x["leg_id"]: x for x in r.residuals}
        self.assertIn("C1-Y", tail)
        self.assertEqual(tail["C1-Y"]["reason_code"], "NOT_SELECTED_MIN_MOVES")
        self.assertEqual(tail["C1-Y"]["stressed_exposure"], 4)
        self.assertNotIn("C1-X", tail)
        # 择优表中 X 单腿排名第一且动腿数最少
        self.assertEqual(r.route_evaluations[0]["route"]["unit_ids"], ["C1-X"])

    def test_02_price_correction_x5_forces_both(self):
        r = report("c1_price_x5")
        self.assertEqual(sorted(r.chosen_route["unit_ids"]), ["C1-X", "C1-Y"])
        # 更正后快照 X=5，来源留痕
        xq = next(q for q in r.snapshot if q["instrument"] == "SYN-X")
        self.assertEqual(xq["net_unit"], 5)
        self.assertEqual(xq["source"], "SOURCE_CORRECTION")
        self.assertEqual(xq["source_id"], "CORR-PRICE-X-5")
        # 估值口径 5+4=9 才能覆盖 6；纯估值最小路线正是两者
        self.assertEqual(sorted(r.request.valuation_plan["unit_ids"]), ["C1-X", "C1-Y"])
        self.assertEqual(r.request.valuation_plan["valuation_cover"], 9)
        # 执行仍付清 6
        self.assertTrue(r.execution["all_paid"])
        self.assertEqual(r.execution["total_paid"], 6)
        # 批准正本未被改写
        self.assertEqual(WS.price_rows["SYN-X"]["net_unit"], 6)

    def test_03_liability_correction_6_to_7_forces_both(self):
        r = report("c1_liability_7")
        self.assertEqual(sorted(r.chosen_route["unit_ids"]), ["C1-X", "C1-Y"])
        ob = next(o for o in r.obligations if o["obligation_id"] == "O-C1-1")
        self.assertEqual(ob["amount"], 7)
        self.assertEqual(ob["corrected_from"], 6)
        self.assertEqual(ob["correction_id"], "CORR-LIAB-C1-7")
        self.assertEqual(r.execution["payments"]["O-C1-1"]["amount_due"], 7)
        self.assertEqual(r.execution["total_paid"], 7)
        self.assertTrue(r.execution["all_paid"])

    def test_04_custodian_pledge_x_blocked_leaves_2_arrears(self):
        r = report("c1_pledge_new_custodian")
        # 压力表恢复 X=6，但新柜质押使 X 不可释放 -> 实际只退 Y=4
        xq = next(q for q in r.snapshot if q["instrument"] == "SYN-X")
        self.assertEqual(xq["net_unit"], 6)
        self.assertEqual(r.chosen_route["unit_ids"], ["C1-Y"])
        ex = r.execution
        self.assertFalse(ex["all_paid"])
        self.assertEqual(ex["total_paid"], 4)
        self.assertEqual(ex["open_shortfall_amount"], 2)
        sf = ex["shortfalls"][0]
        self.assertEqual(sf["kind"], "ARREARS")
        self.assertEqual(sf["amount"], 2)
        self.assertEqual(sf["status"], "OPEN")
        # 质押档案经活柜与完整报告 JSON 均可回查
        self.assertIn("PL-C1-X-001", [p.pledge_id for p in r.desk.profile.pledges])
        self.assertIn("PL-C1-X-001", json.dumps(r.to_dict(), ensure_ascii=False))
        # X 是质押阻断尾部，Y 已退出
        tail = {x["leg_id"]: x for x in r.residuals}
        self.assertEqual(tail["C1-X"]["reason_code"], "PLEDGED_BLOCKED")
        self.assertEqual(tail["C1-X"]["linked"]["pledge_id"], "PL-C1-X-001")
        self.assertEqual(ex["orders"]["C1-Y"]["status"], "WRITTEN_OFF")
        # 托管视图：X 当窗可实现为 0 且 blocked
        xv = r.request.custody_views["C1-X"]
        self.assertTrue(xv["blocked"])
        self.assertEqual(xv["window_realizable"], 0)
        self.assertIsNotNone(xv["legs"]["C1-X"]["blocking_pledge_id"])

    def test_05_switch_compare_explains_list_change(self):
        c = run_compare("switch_c1_compare", ws=WS)
        old, new = c.runs["CUST-OLD"], c.runs["CUST-NEW"]
        self.assertEqual(old.chosen_route["unit_ids"], ["C1-X"])
        self.assertTrue(old.execution["all_paid"])
        self.assertEqual(new.chosen_route["unit_ids"], ["C1-Y"])
        self.assertEqual(new.execution["open_shortfall_amount"], 2)
        # 两次估值快照一致（同一份压力模型）
        self.assertEqual(
            [q["net_unit"] for q in old.snapshot if q["instrument"] in ("SYN-X", "SYN-Y")],
            [6, 4],
        )
        self.assertEqual(
            [q["net_unit"] for q in new.snapshot if q["instrument"] in ("SYN-X", "SYN-Y")],
            [6, 4],
        )
        d = c.diff["list_change"]
        self.assertEqual(d["removed_from_executable_list"], ["C1-X"])
        self.assertEqual(d["added_to_executable_list"], ["C1-Y"])
        self.assertEqual(d["new_tail_legs"], ["C1-X"])
        self.assertIn("质押", c.answer)
        # 对比报告可 JSON 序列化
        json.dumps(c.to_dict(), ensure_ascii=False)


class TestPairedReturnComboC2(unittest.TestCase):
    """新客户：成对归还两腿，缺一边回执不得记全额已办。"""

    def test_06_missing_one_receipt_not_full_done(self):
        r = report("c2_pair_missing_receipt")
        self.assertEqual(r.chosen_route["unit_ids"], ["PAIR-C2"])  # 组合整体，不可拆
        ex = r.execution
        order = ex["orders"]["PAIR-C2"]
        self.assertEqual(order["status"], "WAITING_RECEIPT")
        self.assertNotEqual(order["status"], "WRITTEN_OFF")
        # 3 元回执虽到账，但组合闸门不释放；义务 6 分文未付、记待确认
        pay = ex["payments"]["O-C2-1"]
        self.assertEqual(pay["amount_paid"], 0)
        self.assertEqual(pay["status"], "PENDING")
        self.assertEqual(ex["open_shortfall_amount"], 6)
        sf = ex["shortfalls"][0]
        self.assertEqual(sf["kind"], "PENDING")
        self.assertEqual(sf["status"], "OPEN")
        gap_legs = {g["leg_id"] for g in ex["gaps"]}
        self.assertIn("C2-Q", gap_legs)
        # 账页上 P 的 3 元已到但冻结
        posts = [e for e in ex["ledger"] if e["kind"] == "POST" and e["ref"] == "RCPT-C2-P"]
        self.assertTrue(posts)
        self.assertEqual(posts[-1]["held_balance"], 3)
        # 尾部原因区分：P 等另一腿、Q 缺回执
        tail = {x["leg_id"]: x for x in r.residuals}
        self.assertEqual(tail["C2-Q"]["reason_code"], "RECEIPT_MISSING")
        self.assertEqual(tail["C2-P"]["reason_code"], "COMBO_WAITING_OTHER_LEG")
        # 清单分桶把组合归入不可拆组合
        self.assertIn("PAIR-C2", r.request.buckets["LOCKED_COMBO"])

    def test_07_post_arrival_api_recovers_pair(self):
        r = report("c2_pair_missing_receipt")
        desk = r.desk  # 已推进到第 0 格检查点的活柜
        self.assertEqual(desk.payments["O-C2-1"].status.value, "PENDING")
        # 复核/托管柜补录 Q 的第1格回执（功能二：托管实到账）
        desk.post_arrival("C2-Q", cell=1, amount=5, receipt_no="OLD-RX-C2-Q-0102-LATE")
        desk.run_through(1)
        self.assertTrue(desk.all_paid())
        pay = desk.payments["O-C2-1"]
        self.assertEqual(pay.amount_paid, 6)
        self.assertEqual(pay.status, PaymentStatus.PAID)
        self.assertEqual(pay.paid_cell, 1)
        order = desk.orders["PAIR-C2"]
        self.assertEqual(order.status, OrderStatus.WRITTEN_OFF)
        self.assertEqual(order.written_off_cell, 1)
        self.assertEqual(set(order.receipt_refs), {"C2-P", "C2-Q"})
        sf = desk.shortfalls[0]
        self.assertEqual(sf.status, ShortfallStatus.RESOLVED)

    def test_08_canonical_recovery_scenario_report(self):
        r = report("c2_pair_recovery")
        self.assertTrue(r.execution["all_paid"])
        self.assertEqual(r.execution["total_paid"], 6)
        self.assertEqual(r.execution["orders"]["PAIR-C2"]["status"], "WRITTEN_OFF")
        self.assertEqual(r.recovery["posted"][0]["leg_id"], "C2-Q")


class TestTimingAndCommitModesC3(unittest.TestCase):
    """双格时序：A=4@1格，B=4@2格；2元@1格，4元@2格。"""

    def test_09_item_mode_pays_2_at_cell1_from_real_4(self):
        d1 = checkpoint_desk("c3_item_independent", 1, unit_ids=["C3-A", "C3-B"], mode="ITEM")
        # 第1格截止：A 的真实 4 到账，先付 O-C3-1 的 2；O-C3-2 未到期不得动
        p1 = d1.payments["O-C3-1"]
        self.assertEqual(p1.status.value, "PAID")
        self.assertEqual(p1.amount_paid, 2)
        self.assertEqual([a.cell for a in p1.allocations], [1])
        p2 = d1.payments["O-C3-2"]
        self.assertEqual(p2.amount_paid, 0)
        self.assertEqual(d1.free_cash, 2)  # 4-2 留账
        # A 已退出可查，B 第2格才到账：第1格尚未核销、无回执号
        self.assertEqual(d1.orders["C3-A"].status.value, "WRITTEN_OFF")
        self.assertNotEqual(d1.orders["C3-B"].status, OrderStatus.WRITTEN_OFF)
        self.assertEqual(d1.orders["C3-B"].receipt_refs, {})

        r = report("c3_item_independent")
        ex = r.execution
        self.assertTrue(ex["all_paid"])
        p2final = ex["payments"]["O-C3-2"]
        self.assertEqual(p2final["amount_paid"], 4)
        self.assertEqual([a["cell"] for a in p2final["allocations"]], [2])
        self.assertEqual(ex["orders"]["C3-A"]["written_off_cell"], 1)
        self.assertEqual(ex["orders"]["C3-B"]["written_off_cell"], 2)

    def test_10_batch_mode_cell1_arrears_cell2_cure(self):
        d1 = checkpoint_desk(
            "c3_batch_independent", 1, unit_ids=["C3-A", "C3-B"],
            mode="BATCH", batch_id="BATCH-C3-PREAUTH-001",
        )
        # 第1格：A 的 4 到账但批次未齐 -> 冻结不释放；O-C3-1 记实欠 2
        p1 = d1.payments["O-C3-1"]
        self.assertEqual(p1.amount_paid, 0)
        self.assertEqual(p1.status.value, "ARREARS")
        self.assertEqual(d1.free_cash, 0)
        self.assertEqual(d1.held_cash, 4)
        sf = d1.shortfalls[0]
        self.assertEqual(sf.kind.value, "ARREARS")
        self.assertEqual(sf.amount, 2)
        self.assertEqual(sf.status.value, "OPEN")
        self.assertEqual(d1.orders["C3-A"].status.value, "DELIVERED")  # 腿已交割但批次未核销
        self.assertFalse(d1.batch_written_off)

        r = report("c3_batch_independent")
        ex = r.execution
        self.assertTrue(ex["all_paid"])
        sf_final = ex["shortfalls"][0]
        self.assertEqual(sf_final["kind"], "ARREARS")
        self.assertEqual(sf_final["status"], "CURED")
        self.assertEqual(sf_final["cured_cell"], 2)
        self.assertEqual(ex["payments"]["O-C3-1"]["paid_cell"], 2)
        self.assertTrue(ex["payments"]["O-C3-1"]["late"])
        self.assertEqual(ex["orders"]["C3-A"]["written_off_cell"], 2)  # 整批第2格一起核销
        self.assertEqual(ex["orders"]["C3-B"]["written_off_cell"], 2)
        # 批次释放 8 后按到期顺序补 2、付 4，余 2
        self.assertEqual(ex["ending_free_cash"], 2)

    def test_11_locked_pair_forces_wait_even_under_item(self):
        spec = WS.get_scenario("c3_pair_locked_item")
        overlay = spec["combo_overlay"]
        d1 = checkpoint_desk("c3_pair_locked_item", 1, unit_ids=["PAIR-C3-LOCKED"], mode="ITEM")
        # 逐项方式 + 不可拆合同：第1格 A 回执虽到，组合闸门 hold，O-C3-1 仍记欠
        p1 = d1.payments["O-C3-1"]
        self.assertEqual(p1.amount_paid, 0)
        self.assertEqual(p1.status.value, "ARREARS")
        self.assertEqual(d1.held_cash, 4)
        order = d1.orders["PAIR-C3-LOCKED"]
        self.assertEqual(order.status.value, "WAITING_RECEIPT")
        self.assertEqual(sorted(order.receipt_refs), ["C3-A"])

        r = report("c3_pair_locked_item")
        self.assertEqual(r.chosen_route["unit_ids"], ["PAIR-C3-LOCKED"])
        # 候选单元中根本不存在把 A/B 拆开的路线单元
        unit_ids = [u["unit_id"] for u in r.request.units]
        self.assertEqual(unit_ids, ["PAIR-C3-LOCKED"])
        route_units = {uid for row in r.route_evaluations for uid in row["route"]["unit_ids"]}
        self.assertNotIn("C3-A", route_units)
        self.assertNotIn("C3-B", route_units)
        ex = r.execution
        self.assertTrue(ex["all_paid"])
        self.assertEqual(ex["shortfalls"][0]["status"], "CURED")
        self.assertEqual(ex["orders"]["PAIR-C3-LOCKED"]["status"], "WRITTEN_OFF")
        self.assertEqual(ex["orders"]["PAIR-C3-LOCKED"]["written_off_cell"], 2)

    def test_12_locked_pair_under_batch_same_timing(self):
        r = report("c3_pair_locked_batch")
        ex = r.execution
        self.assertTrue(ex["all_paid"])
        self.assertEqual(ex["shortfalls"][0]["opened_cell"], 1)
        self.assertEqual(ex["shortfalls"][0]["status"], "CURED")
        self.assertEqual(ex["payments"]["O-C3-1"]["paid_cell"], 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
