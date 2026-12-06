import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from meal_vouchers.scenarios import DATA_DIR, run_batch_100


class TestBatch100(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.envelope_path = os.path.join(DATA_DIR, "old_vouchers_100.json")
        with open(cls.envelope_path, encoding="utf-8") as f:
            cls.envelope = json.load(f)

    def test_fixture_shape_is_exactly_100_old_50_confirmations(self):
        self.assertEqual(len(self.envelope["old_vouchers"]), 100)
        self.assertEqual(len(self.envelope["exchange_confirmations"]), 50)
        old_nos = [v["old_no"] for v in self.envelope["old_vouchers"]]
        self.assertEqual(len(set(old_nos)), 100)
        # 每条确认恰好两个旧号，且旧号都存在
        known = set(old_nos)
        for c in self.envelope["exchange_confirmations"]:
            self.assertEqual(len(c["old_nos"]), 2)
            self.assertTrue(set(c["old_nos"]) <= known)

    def test_batch_report_counts_and_locked_outcome(self):
        with tempfile.TemporaryDirectory() as d:
            rep = run_batch_100(self.envelope_path, out_dir=d)
            self.assertEqual(rep["旧券总数"], 100)
            self.assertEqual(rep["转换后新券数"], 50)
            self.assertEqual(rep["已用旧号数"], 100)
            self.assertEqual(rep["未用旧券数"], 0)
            s = rep["split_route_summary"]
            w = rep["whole_route_summary"]
            # 锁定当前确定性夹具的办理结果（改动夹具时同步更新）
            self.assertEqual(s["可收下并交餐"], 35)
            self.assertEqual(s["已交份数"], 70)
            self.assertEqual(s["待补/拒收"], 15)
            self.assertEqual(w["可收下并交餐"], 33)
            self.assertEqual(w["已交份数"], 66)
            self.assertEqual(w["待补/拒收"], 17)
            # 防重检查全部通过
            self.assertTrue(all(c["ok"] for c in rep["anti_reuse_checks"]))
            # 分份路线每个受理券都有两条来源去向
            served = [i for i in rep["split_items"] if i["disposition"] == "真实交餐"]
            self.assertTrue(all(len(i["assignments"]) == 2 for i in served))
            # 已领取簿中每条交餐对应唯一来源旧号（旧号/分份不可重复使用）
            shop_path = os.path.join(d, "shop_batch_split.json")
            self.assertTrue(os.path.exists(shop_path))
            with open(shop_path, encoding="utf-8") as f:
                shop_json = json.load(f)
            claimed_sources = [c["source_old_no"] for c in shop_json["claims"]]
            self.assertEqual(len(claimed_sources), len(set(claimed_sources)))
            self.assertEqual(len(claimed_sources), 70)

    def test_batch_is_deterministic_across_runs(self):
        with tempfile.TemporaryDirectory() as d1, tempfile.TemporaryDirectory() as d2:
            r1 = run_batch_100(self.envelope_path, out_dir=d1)
            r2 = run_batch_100(self.envelope_path, out_dir=d2)
            seq1 = [(i["new_no"], i["disposition"], i["reason"]) for i in r1["split_items"]]
            seq2 = [(i["new_no"], i["disposition"], i["reason"]) for i in r2["split_items"]]
            self.assertEqual(seq1, seq2)

    def test_batch_report_file_written(self):
        with tempfile.TemporaryDirectory() as d:
            run_batch_100(self.envelope_path, out_dir=d)
            self.assertTrue(os.path.exists(os.path.join(d, "batch_report.json")))
            self.assertTrue(os.path.exists(os.path.join(d, "conversion_batch_100.json")))


if __name__ == "__main__":
    unittest.main()
