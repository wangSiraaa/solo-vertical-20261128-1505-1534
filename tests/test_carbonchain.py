"""题面规则的可执行验收：重叠去重、维修排除、更正、追溯、授权门控、回查。"""

from __future__ import annotations

import json
import os
import tempfile
import unittest

from carbonchain import BlockStore, BlockTampered, Certifier, CollectionStation
from carbonchain.authority import (
    AWAITING_COMMON_COORDINATES,
    COMMON_COORDINATES_UNAPPROVED,
    CONTRACT_NOT_RETROACTIVE,
    DETAIL_GRANT_MISSING,
    DEFERRED,
    PERIOD_NOT_REGISTERED,
    TRUSTEE_SEAT_ABSENT,
    GrantKind,
    Registry,
)
from carbonchain.bootstrap import (
    AIRPORT,
    AUDITOR,
    CARRIER_A,
    CARRIER_B,
    CSET,
    D_AFTER_AUTH,
    D_AFTER_REVOKE,
    D_CORRECTED,
    D_FIRST,
    D_RESTORED,
    D_TRUSTEE_REPORT,
    FLIGHT,
    GRANT_DETAIL_UNTIL,
    TRUSTEE,
    WITNESS_EFFECTIVE,
    build_calculation_demo,
    build_disclosure_demo,
)
from carbonchain.station import TRUSTEE_MODE, WITNESS_MODE, IntervalWitness


class CalculationScenarios(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = os.path.join(self.tmp.name, "calc")
        self.ids = build_calculation_demo(self.dir)
        self.store = BlockStore.load(self.dir)
        self.station = CollectionStation()

    def tearDown(self):
        self.tmp.cleanup()

    def test_chain_verifies_and_small_blocks_are_fixed(self):
        self.store.verify()
        self.assertGreaterEqual(self.store.block_count, 2)
        for block in self.store:
            self.assertLessEqual(len(block.pieces), 2)

    def test_chain_detects_tampering(self):
        target = os.path.join(self.dir, "blocks", "block_000000.json")
        with open(target, encoding="utf-8") as fh:
            raw = json.load(fh)
        raw["records"][0]["end_km"] = 99  # 试图把 0-80 改成 0-99
        with open(target, "w", encoding="utf-8") as fh:
            json.dump(raw, fh)
        with self.assertRaises(BlockTampered):
            BlockStore.load(self.dir)

    def _net(self, as_of: str) -> int:
        active = self.store.active_pieces(FLIGHT, as_of)
        return self.station.compute(FLIGHT, as_of, active).net_km

    def test_overlap_counted_once_100km(self):
        # 甲 0-80 + 乙 60-100，并集只算一次 -> 100
        result = self.station.compute(
            FLIGHT, D_FIRST, self.store.active_pieces(FLIGHT, D_FIRST))
        self.assertEqual(result.net_km, 100)
        self.assertEqual(result.covered_range, (0, 100))
        self.assertEqual(len(result.segments), 1)
        self.assertTrue(result.segments[0].overlap_counted_once)
        # 上游争议留痕：60-80 共 20km 重合，去重后只计一次
        self.assertEqual([d.overlap_km for d in result.disputes], [20])

    def test_maintenance_piece_always_excluded(self):
        result = self.station.compute(
            FLIGHT, D_FIRST, self.store.active_pieces(FLIGHT, D_FIRST))
        self.assertEqual(len(result.excluded), 1)
        self.assertEqual(result.excluded[0].reason,
                         "maintenance-ferry-independent-contract")
        # 维修片 90-95 绝不进净里程，净里程仍是 100
        self.assertEqual(result.net_km, 100)

    def test_correction_shrinks_net_to_80(self):
        # 乙修正为 60-80，全部在甲的 0-80 内 -> 合计 80
        self.assertEqual(self._net(D_CORRECTED), 80)
        active = {p.piece_id for p in
                  self.store.active_pieces(FLIGHT, D_CORRECTED)}
        self.assertNotIn(self.ids["p_b"], active)
        self.assertIn(self.ids["p_b_fix"], active)

    def test_restore_brings_100_back(self):
        self.assertEqual(self._net(D_RESTORED), 100)
        active = {p.piece_id for p in
                  self.store.active_pieces(FLIGHT, D_RESTORED)}
        self.assertIn(self.ids["p_b_restore"], active)
        self.assertNotIn(self.ids["p_b_fix"], active)
        # 恢复片的坐标与原片相同——坐标只决定重算，不猜订单区间
        self.assertEqual(self._net(D_CORRECTED), 80)

    def test_order_number_never_drives_interval(self):
        # 更正片沿用原订单号 OB-200，但生效区间完全由 effective_from 决定
        pieces = [p for p in self.store.all_pieces(FLIGHT)
                  if p.order_no == "OB-200"]
        self.assertEqual([p.effective_from for p in pieces],
                         ["2026-01-06", "2026-02-01", "2026-03-01"])

    def test_retroactive_contract_blocks_issuance(self):
        cert = Certifier(self.dir)
        # 把并表授权起点移到该票（3/10 申请）之后
        cert.registry.contracts[0].auth_from = D_AFTER_AUTH
        cert.registry.save(os.path.join(self.dir, "registry.json"))
        outcome = cert.submit_merge(
            flight=FLIGHT, airport_id=AIRPORT, request_date=D_RESTORED,
            mode=TRUSTEE_MODE)
        self.assertEqual(outcome.reason, CONTRACT_NOT_RETROACTIVE)
        # 回查延办：按请求编号可读出结论
        again = cert.query(outcome.request_id, requester=AIRPORT)
        self.assertEqual(again["outcome"], DEFERRED)
        self.assertEqual(again["reason"], CONTRACT_NOT_RETROACTIVE)

    def test_version_family_keeps_old_report_readable(self):
        cert = Certifier(self.dir)
        r80 = cert.submit_merge(flight=FLIGHT, airport_id=AIRPORT,
                                request_date=D_CORRECTED, mode=TRUSTEE_MODE)
        self.assertEqual(r80.net_km, 80)
        r100 = cert.submit_merge(flight=FLIGHT, airport_id=AIRPORT,
                                 request_date=D_RESTORED, mode=TRUSTEE_MODE)
        self.assertEqual(r100.net_km, 100)
        self.assertEqual(r100.family, r80.family)
        self.assertEqual(r100.supersedes_report, r80.report_id)
        # 把已公开的八十换成新一百后，往昔报告仍按原编号可读
        old = cert.query(r80.report_id, requester=AIRPORT)
        self.assertEqual(old["public"]["net_km"], 80)
        new = cert.query(r100.report_id, requester=AIRPORT)
        self.assertEqual(new["public"]["net_km"], 100)


class DisclosureScenarios(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = os.path.join(self.tmp.name, "disclosure")
        build_disclosure_demo(self.dir)

    def tearDown(self):
        self.tmp.cleanup()

    def test_trustee_report_issued_while_detail_grants_live(self):
        cert = Certifier(self.dir)
        report = cert.submit_merge(
            flight=FLIGHT, airport_id=AIRPORT,
            request_date=D_TRUSTEE_REPORT, mode=TRUSTEE_MODE)
        self.assertEqual(report.net_km, 100)
        # 受托报告带片级分段依据（含块坐标与上游争议）
        self.assertTrue(report.station_detail["segments"][0]["sources"])
        self.assertEqual(report.station_detail["disputes"][0]["overlap_km"], 20)

    def test_airport_only_gets_station_level_view(self):
        cert = Certifier(self.dir)
        report = cert.submit_merge(
            flight=FLIGHT, airport_id=AIRPORT,
            request_date=D_TRUSTEE_REPORT, mode=TRUSTEE_MODE)
        view = cert.query(report.report_id, requester=AIRPORT, detail=True)
        self.assertEqual(view["view"], "station-level-public")
        self.assertNotIn("station_detail", view)
        self.assertEqual(view["public"]["net_km"], 100)

    def test_auditor_with_access_sees_carrier_detail(self):
        cert = Certifier(self.dir)
        report = cert.submit_merge(
            flight=FLIGHT, airport_id=AIRPORT,
            request_date=D_TRUSTEE_REPORT, mode=TRUSTEE_MODE)
        view = cert.query(report.report_id, requester=AUDITOR, detail=True,
                          on_day=D_TRUSTEE_REPORT)
        self.assertEqual(view["view"], "full-provenance")

    def test_detail_access_expired_then_trustee_mode_must_defer(self):
        cert = Certifier(self.dir)
        report = cert.submit_merge(
            flight=FLIGHT, airport_id=AIRPORT,
            request_date=D_TRUSTEE_REPORT, mode=TRUSTEE_MODE)
        self.assertEqual(report.net_km, 100)
        # 撤回明细授权后再递受托模式请求：不得继续使用过期明细访问权
        outcome = cert.submit_merge(
            flight=FLIGHT, airport_id=AIRPORT,
            request_date=D_AFTER_REVOKE, mode=TRUSTEE_MODE)
        self.assertEqual(outcome.reason, DETAIL_GRANT_MISSING)
        # 旧报告仍可按原编号以站级视图回查
        old = cert.query(report.report_id, requester=AIRPORT,
                         on_day=D_AFTER_REVOKE)
        self.assertEqual(old["view"], "station-level-public")
        # 受托席在授权失效后也拿不到旧报告的明细
        denied = cert.query(report.report_id, requester=TRUSTEE,
                            detail=True, on_day=D_AFTER_REVOKE)
        self.assertEqual(denied["view"], "denied")

    def test_witness_mode_issues_after_grants_switch(self):
        cert = Certifier(self.dir)
        # 撤回明细授权、共认坐标核准后，见证模式照常出 100
        outcome = cert.submit_merge(
            flight=FLIGHT, airport_id=AIRPORT,
            request_date=D_AFTER_REVOKE, mode=WITNESS_MODE)
        self.assertEqual(outcome.mode, WITNESS_MODE)
        self.assertEqual(outcome.net_km, 100)
        # 见证报告不含任何块/片坐标
        for seg in outcome.station_detail["segments"]:
            self.assertEqual(seg["source_kind"], "witness")
            self.assertTrue(all(s.startswith("WIT-") for s in seg["sources"]))
        # 受托席对见证报告也没有片级明细可给
        denied = cert.query(outcome.report_id, requester=TRUSTEE,
                            detail=True, on_day=D_AFTER_REVOKE)
        self.assertEqual(denied["view"], "denied")

    def test_witness_before_coordinates_ready_defers(self):
        cert = Certifier(self.dir)
        # 共同坐标核准/见证生效之前没有可消费的见证：
        # 跨主体轨迹难以安全对齐，暂候承运商补齐共同坐标
        outcome = cert.submit_merge(
            flight=FLIGHT, airport_id=AIRPORT,
            request_date="2026-05-01", mode=WITNESS_MODE)
        self.assertEqual(outcome.reason, AWAITING_COMMON_COORDINATES)

    def test_unapproved_coordinate_unit_defers(self):
        # 另一项门控：一段共同单位尚未核准（但受托席仍可见经签原始数据）
        cert = Certifier(self.dir)
        pending_witness = [
            IntervalWitness(
                witness_id="WIT-PENDING-A", flight=FLIGHT,
                reporter=CARRIER_A, segment="SEG-MAIN-1", start_km=0,
                end_km=80, coordinate_set_id="CSET-PENDING",
                signature="x", effective_from=WITNESS_EFFECTIVE),
            IntervalWitness(
                witness_id="WIT-PENDING-B", flight=FLIGHT,
                reporter=CARRIER_B, segment="SEG-MAIN-1", start_km=60,
                end_km=100, coordinate_set_id="CSET-PENDING",
                signature="y", effective_from=WITNESS_EFFECTIVE),
        ]
        # 同一日受托模式仍可出（原始数据可见且授权在效）
        trustee = cert.submit_merge(
            flight=FLIGHT, airport_id=AIRPORT,
            request_date=D_TRUSTEE_REPORT, mode=TRUSTEE_MODE)
        self.assertEqual(trustee.net_km, 100)
        cert.registry.save(os.path.join(self.dir, "registry.json"))
        # 见证模式引用未核准坐标集 -> 延办
        cset, reason = cert._witness_gate(
            cert.registry.contracts[0], D_AFTER_REVOKE, pending_witness)
        self.assertEqual(reason, COMMON_COORDINATES_UNAPPROVED)
        self.assertIsNone(cset.approved_at)

    def test_trustee_seat_absent_blocks_detail(self):
        cert = Certifier(self.dir)
        cert.registry.trustee.absent_from = D_TRUSTEE_REPORT
        cert.registry.save(os.path.join(self.dir, "registry.json"))
        outcome = cert.submit_merge(
            flight=FLIGHT, airport_id=AIRPORT,
            request_date=D_TRUSTEE_REPORT, mode=TRUSTEE_MODE)
        self.assertEqual(outcome.reason, TRUSTEE_SEAT_ABSENT)

    def test_missing_witness_party_awaits_coordinates(self):
        cert = Certifier(self.dir)
        only_a = [
            IntervalWitness(
                witness_id="WIT-A-1", flight=FLIGHT, reporter=CARRIER_A,
                segment="SEG-MAIN-1", start_km=0, end_km=80,
                coordinate_set_id=CSET, signature="wit-A",
                effective_from=WITNESS_EFFECTIVE)
        ]
        _, reason = cert._witness_gate(
            cert.registry.contracts[0], D_AFTER_REVOKE, only_a)
        self.assertEqual(reason, AWAITING_COMMON_COORDINATES)

    def test_carrier_provenance_requires_live_grant(self):
        cert = Certifier(self.dir)
        report = cert.submit_merge(
            flight=FLIGHT, airport_id=AIRPORT,
            request_date=D_TRUSTEE_REPORT, mode=TRUSTEE_MODE)
        ok = cert.provenance_for_carrier(
            report.report_id, carrier=CARRIER_A, on_day=D_TRUSTEE_REPORT)
        self.assertEqual(ok["view"], "carrier-provenance")
        self.assertTrue(ok["segments"])
        gone = cert.provenance_for_carrier(
            report.report_id, carrier=CARRIER_A, on_day=D_AFTER_REVOKE)
        self.assertEqual(gone["view"], "denied")

    def test_period_gate_uses_airport_periods(self):
        cert = Certifier(self.dir)
        outcome = cert.submit_merge(
            flight=FLIGHT, airport_id=AIRPORT,
            request_date="2026-07-15", mode=TRUSTEE_MODE)
        self.assertEqual(outcome.reason, PERIOD_NOT_REGISTERED)

    def test_grant_kinds_are_distinct(self):
        reg = Registry.load(os.path.join(self.dir, "registry.json"))
        kinds = {g.kind for g in reg.grants}
        self.assertEqual(kinds, {GrantKind.DETAIL, GrantKind.WITNESS})
        # 撤回明细授权不影响见证授权
        self.assertTrue(reg.active_grants(
            CARRIER_A, GrantKind.WITNESS, D_AFTER_REVOKE))
        self.assertFalse(reg.active_grants(
            CARRIER_A, GrantKind.DETAIL, D_AFTER_REVOKE))
        # 授权失效边界：失效日当天已不可用
        self.assertFalse(reg.active_grants(
            CARRIER_A, GrantKind.DETAIL, GRANT_DETAIL_UNTIL))


if __name__ == "__main__":
    unittest.main(verbosity=2)
