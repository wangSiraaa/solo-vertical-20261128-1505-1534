import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from meal_vouchers.scenarios import (
    DATA_DIR,
    DEFAULT_ACCEPTANCE_CONFIG,
    load_acceptance_config,
    run_acceptance_shift,
    run_demo,
    run_narrative_variants,
    run_route_whole_demo,
)


class TestNarrativeScenarios(unittest.TestCase):
    def test_all_narrative_checks_pass(self):
        with tempfile.TemporaryDirectory() as d:
            out = run_narrative_variants(d)
            failed = [c for c in out["checks"] if not c["ok"]]
            self.assertEqual(failed, [], msg=json.dumps(failed, ensure_ascii=False, default=str))

    def test_three_canonical_dispositions(self):
        with tempfile.TemporaryDirectory() as d:
            out = run_narrative_variants(d)
            names = " | ".join(c["name"] for c in out["checks"])
            self.assertIn("情形一", names)
            self.assertIn("情形二", names)
            self.assertIn("情形三", names)
            # 三个情景章节都在
            titles = [s["title"] for s in out["sections"]]
            self.assertTrue(any("情形一" in t for t in titles))
            self.assertTrue(any("情形二" in t for t in titles))
            self.assertTrue(any("情形三" in t for t in titles))

    def test_route_whole_demo_checks_pass(self):
        with tempfile.TemporaryDirectory() as d:
            out = run_route_whole_demo(d)
            failed = [c for c in out["checks"] if not c["ok"]]
            self.assertEqual(failed, [], msg=json.dumps(failed, ensure_ascii=False, default=str))


class TestAcceptanceShift(unittest.TestCase):
    def test_acceptance_with_default_config(self):
        with tempfile.TemporaryDirectory() as d:
            rep = run_acceptance_shift(DEFAULT_ACCEPTANCE_CONFIG, out_dir=d)
            failed = [c for c in rep["checks"] if not c["ok"]]
            self.assertEqual(failed, [], msg=json.dumps(failed, ensure_ascii=False, default=str))
            # 4 份真实交餐：ACC-1 两份老人 + ACC-2 老人/儿童各一
            self.assertEqual(len(rep["claims"]), 4)
            by_banquet = {}
            for c in rep["claims"]:
                by_banquet[c["banquet_code"]] = by_banquet.get(c["banquet_code"], 0) + 1
            self.assertEqual(by_banquet, {"ELDER": 3, "CHILDREN": 1})
            # ACC-3 两桌待补
            self.assertEqual(len(rep["pending"]), 2)
            self.assertTrue(all(p["reason"] == "DEVICE_CAPACITY_EXHAUSTED"
                                for p in rep["pending"]))
            # 只发生一次换发，设备额度 1/1
            self.assertEqual(len(rep["reissues"]), 1)
            self.assertEqual(rep["ledger_report"]["设备"][0]["jobs_used"], 1)
            self.assertEqual(rep["ledger_report"]["设备"][0]["remaining_jobs"], 0)
            # 餐位账：ELDER 6-3=3，CHILDREN 4-1=3
            seats = {b["code"]: b["剩余餐位"] for b in rep["ledger_report"]["宴席与餐位"]}
            self.assertEqual(seats, {"ELDER": 3, "CHILDREN": 3})
            # 产物文件
            self.assertTrue(os.path.exists(os.path.join(d, "acceptance_report.json")))
            self.assertTrue(os.path.exists(os.path.join(d, "shop_acceptance_ledger.json")))
            self.assertTrue(os.path.exists(os.path.join(d, "conversion_acceptance.json")))

    def test_acceptance_config_loaded_from_data_file(self):
        cfg = load_acceptance_config(os.path.join(DATA_DIR, "acceptance_shift.json"))
        self.assertEqual(cfg["devices"][0]["device_id"], "SPLIT-01")
        with tempfile.TemporaryDirectory() as d:
            rep = run_acceptance_shift(cfg, out_dir=d)
            self.assertTrue(all(c["ok"] for c in rep["checks"]))

    def test_extra_device_capacity_second_mixed_voucher_can_reissue(self):
        """把唯一设备额度调成 2：ACC-3 也能换发并交餐，不再有待补。"""
        cfg = json.loads(json.dumps(DEFAULT_ACCEPTANCE_CONFIG))
        cfg["devices"][0]["reissue_capacity"] = 2
        with tempfile.TemporaryDirectory() as d:
            rep = run_acceptance_shift(cfg, out_dir=d)
            self.assertEqual(len(rep["reissues"]), 2)
            self.assertEqual(len(rep["pending"]), 0)
            # 6 份交餐：ACC-1 2 + ACC-2 2 + ACC-3 2
            self.assertEqual(len(rep["claims"]), 6)


class TestFullDemo(unittest.TestCase):
    def test_run_demo_end_to_end_writes_transcript_and_all_checks_pass(self):
        with tempfile.TemporaryDirectory() as d:
            report = run_demo(d)
            self.assertEqual(report["checks_passed"], report["checks_total"])
            self.assertGreaterEqual(report["checks_total"], 16)
            self.assertTrue(os.path.exists(os.path.join(d, "demo_report.json")))
            self.assertTrue(os.path.exists(os.path.join(d, "demo_transcript.md")))
            self.assertTrue(os.path.exists(os.path.join(d, "batch_report.json")))
            with open(os.path.join(d, "demo_transcript.md"), encoding="utf-8") as f:
                md = f.read()
            for keyword in ("真实交餐", "换发", "待补", "来源旧号", "儿童餐", "一百张"):
                self.assertIn(keyword, md)


if __name__ == "__main__":
    unittest.main()
