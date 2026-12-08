"""估值净额化、复核另录、公共功能面、CLI/HTTP 冒烟与全场景可序列化测试。"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from forced_exit.engine import (
    load_workspace,
    run_scenario,
    valuation_liquidation_request,
    trace_residual,
)
from forced_exit.review import ReviewDesk
from forced_exit.reports import render_markdown

WS = load_workspace(ROOT / "data")


class TestSameScenarioNetting(unittest.TestCase):
    def test_z_long_short_net_to_zero_not_sum_of_best(self):
        req = valuation_liquidation_request("C4", "CUST-OLD", ws=WS)
        unit = next(u for u in req.units if u["unit_id"] == "SPREAD-C4")
        self.assertEqual(unit["kind"], "COMBO")
        self.assertTrue(unit["valuation"]["offsetting"])
        # 同一场景快照（Z=6）：+1*6 与 -1*6 净额 = 0
        self.assertEqual(unit["valuation"]["net_valued"], 0)
        # 错误口径（各腿绝对值/最好净回款相加）= 12，仅作对照披露
        self.assertEqual(unit["valuation"]["gross_abs_sum"], 12)
        self.assertIn("错误口径", unit["valuation"]["netting_note"])
        # 组合估值腿级带符号现金流
        signed = {l["leg_id"]: l["signed_cash"] for l in unit["valuation"]["legs"]}
        self.assertEqual(signed["C4-ZL"], 6)
        self.assertEqual(signed["C4-ZS"], -6)

    def test_reviewer_new_price_revalues_both_legs_together(self):
        desk = ReviewDesk()  # 内存台账
        desk.record_price("SYN-Z", 7, reviewer="复核甲", note="压力情景新价")
        req = valuation_liquidation_request("C4", "CUST-OLD", review=desk, ws=WS)
        zq = next(q for q in req.snapshot if q["instrument"] == "SYN-Z")
        self.assertEqual(zq["net_unit"], 7)
        self.assertEqual(zq["source"], "REVIEWER")
        unit = next(u for u in req.units if u["unit_id"] == "SPREAD-C4")
        self.assertEqual(unit["valuation"]["net_valued"], 0)  # 多空同价仍互抵
        self.assertEqual(unit["valuation"]["gross_abs_sum"], 14)

    def test_naive_cross_scenario_sum_is_rejected_by_design(self):
        # 直接演示反模式：若给两腿分别挑“最好”价格（多头取高、空头平仓取低），
        # 会得到虚假净回款；引擎只接受单一快照，API 不提供分腿定价入口。
        from forced_exit.pricing import build_snapshot, value_unit

        snap = build_snapshot(WS, [], None)
        uv = value_unit("SPREAD-C4", "COMBO", "Z", ["C4-ZL", "C4-ZS"], WS.positions, snap)
        self.assertEqual(uv.net_valued, 0)


class TestReviewPledgeAndPersistence(unittest.TestCase):
    def test_reviewer_pledge_on_x_rewrites_executable_list(self):
        desk = ReviewDesk()
        desk.record_pledge("C1-X", "复核发现的质押权人", reviewer="复核乙", since="2026-11-01",
                           note="复核另录：X 已质押不可释放")
        r = run_scenario("c1_baseline", ws=WS, review=desk)
        self.assertEqual(r.chosen_route["unit_ids"], ["C1-Y"])
        self.assertEqual(r.execution["total_paid"], 4)
        self.assertEqual(r.execution["open_shortfall_amount"], 2)
        tail = {x["leg_id"]: x for x in r.residuals}
        self.assertEqual(tail["C1-X"]["reason_code"], "PLEDGED_BLOCKED")
        self.assertEqual(tail["C1-X"]["linked"]["pledge_id"].startswith("PL-REV-"), True)
        # 批准托管档案与压力表正本不变
        self.assertEqual(WS.custodians["CUST-OLD"].pledges, [])
        self.assertEqual(WS.price_rows["SYN-X"]["net_unit"], 6)

    def test_review_desk_persists_and_reloads(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "review.json"
            d1 = ReviewDesk(path)
            d1.record_price("SYN-Y", 4.5, reviewer="复核丙")
            d1.record_pledge("C1-Y", "权人", reviewer="复核丙")
            self.assertTrue(path.exists())
            d2 = ReviewDesk(path)
            self.assertEqual(len(d2.price_overrides), 1)
            self.assertEqual(d2.price_overrides[0].net_unit, 4.5)
            self.assertEqual(len(d2.pledge_records), 1)
            self.assertEqual(d2.pledge_records[0].source, "REVIEWER")


class TestPublicTraceAndSerialization(unittest.TestCase):
    def test_trace_residual_returns_orders_payments_and_index(self):
        r = run_scenario("c1_baseline", ws=WS)
        trace = trace_residual(r)
        self.assertIn("residuals", trace)
        self.assertIn("exit_orders", trace)
        self.assertIn("original_order_trace", trace)
        idx = trace["original_order_trace"]
        self.assertIn("OLD-RX-C1-X-0001", idx["receipt_numbers"])
        self.assertEqual(idx["route_id"], r.chosen_route["route_id"])
        # 报告 Markdown 可渲染且包含关键中文结论
        md = render_markdown(r)
        self.assertIn("强制退仓编排报告", md)
        self.assertIn("保留", md)

    def test_all_scenarios_json_serializable_and_sane(self):
        for sid in WS.scenario_ids():
            obj = run_scenario(sid, ws=WS)
            payload = obj.to_dict()
            text = json.dumps(payload, ensure_ascii=False, default=str)
            self.assertIn(sid.split("::")[0], text)
            md = render_markdown(obj)
            self.assertTrue(len(md) > 200)


class TestCliAndHttpSmoke(unittest.TestCase):
    def test_cli_run_json(self):
        import subprocess

        proc = subprocess.run(
            [sys.executable, "-m", "forced_exit", "run", "c1_baseline", "--json"],
            cwd=str(ROOT), capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["scenario_id"], "c1_baseline")
        self.assertEqual(data["chosen_route"]["unit_ids"], ["C1-X"])

    def test_cli_valuation_and_scenarios(self):
        import subprocess

        proc = subprocess.run(
            [sys.executable, "-m", "forced_exit", "scenarios"],
            cwd=str(ROOT), capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("switch_c1_compare", proc.stdout)

    def test_http_api_valuation_and_run(self):
        from forced_exit.api import make_handler

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(WS))
        port = httpd.server_address[1]
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=10) as resp:
                self.assertEqual(json.loads(resp.read())["ok"], True)
            body = json.dumps({"customer_id": "C1", "custodian_id": "CUST-NEW"}).encode()
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/valuation", data=body,
                headers={"Content-Type": "application/json"}, method="POST",
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                v = json.loads(resp.read())
            self.assertTrue(v["custody_views"]["C1-X"]["blocked"])
            body2 = json.dumps({"scenario_id": "c3_item_independent"}).encode()
            req2 = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/run", data=body2,
                headers={"Content-Type": "application/json"}, method="POST",
            )
            with urllib.request.urlopen(req2, timeout=30) as resp:
                run = json.loads(resp.read())
            self.assertTrue(run["execution"]["all_paid"])
        finally:
            httpd.shutdown()
            httpd.server_close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
