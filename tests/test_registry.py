"""登记器与包装厂的教学测试。

覆盖题面情形：
1. 甲项目2024三枚 + 乙项目2025一枚、同厂同用途退役，两盒各两枚 → 两盒都贴成；
2. 2025 那枚受益者实为邻厂 → 只签得成一盒；
3. 四枚都在但两单都限定 2024 → 同样只能签一盒；
4. 用整数区间起始的另一笔拆单重开两次 → 核不出同一序号贴两只盒的回执；
以及发行防重号、退役锁定、交易号幂等、历史高度快照等内核规则。
"""

import unittest

from credential_registry import (
    PackagingFactory,
    ProductionOrder,
    Registry,
    RegistryError,
    UnitKey,
)


FACTORY = "本厂"
NEIGHBOR = "邻厂"
PURPOSE = "包装用途"


def build_registry(neighbor_owns_2025: bool = False) -> tuple[Registry, dict]:
    """甲2024三枚(序号1-3) + 乙2025一枚(序号1)，全部退役。

    ``neighbor_owns_2025=True`` 时乙2025那枚的退役受益方写成邻厂。
    """

    registry = Registry()
    r1 = registry.issue("T-ISSUE-A", "甲", 2024, 1, 3, "链主")
    r2 = registry.issue("T-ISSUE-B", "乙", 2025, 1, 1, "链主")
    batch_a = r1.batch_ids[0]
    batch_b = r2.batch_ids[0]
    registry.retire("T-RET-A", batch_a, FACTORY, PURPOSE)
    registry.retire(
        "T-RET-B",
        batch_b,
        NEIGHBOR if neighbor_owns_2025 else FACTORY,
        PURPOSE,
    )
    return registry, {"batch_a": batch_a, "batch_b": batch_b}


def build_packager(registry: Registry) -> PackagingFactory:
    packager = PackagingFactory(FACTORY, PURPOSE, registry)
    packager.add_order(
        ProductionOrder.create(
            "甲单", 1, 2, {("甲", 2024)}
        )
    )
    packager.add_order(
        ProductionOrder.create(
            "乙单", 1, 2, {("甲", 2024), ("乙", 2025)}
        )
    )
    return packager


class ScenarioTests(unittest.TestCase):
    def test_both_cartons_can_be_signed(self):
        """情形一：四枚本厂本用途退役，甲单只收2024、乙单两年都收 → 两盒。"""

        registry, ids = build_registry()
        packager = build_packager(registry)

        result = packager.label_pending("L-1")
        self.assertEqual(result.carton_count, 2)
        self.assertEqual(result.remaining, {"甲单": 0, "乙单": 0})
        # 四枚全部用完，无剩余可贴序号。
        self.assertEqual(result.leftover, ())

        receipts = {(r.order_id, r.carton_no): r for r in result.receipts}
        self.assertEqual(set(receipts), {("甲单", 1), ("乙单", 1)})

        jia = receipts[("甲单", 1)]
        self.assertEqual(len(jia.assignments), 2)
        self.assertTrue(
            all(a.key.project == "甲" and a.key.year == 2024 for a in jia.assignments)
        )
        yi = receipts[("乙单", 1)]
        self.assertEqual(len(yi.assignments), 2)
        years = sorted((a.key.project, a.key.year) for a in yi.assignments)
        self.assertEqual(years, [("乙", 2025), ("甲", 2024)])

        # 回执可核到实际退役批与唯一码，且跨盒无重复序号。
        packager.verify_receipts(result)
        all_codes = [code for r in result.receipts for code in r.unit_codes]
        self.assertEqual(len(all_codes), len(set(all_codes)))
        for receipt in result.receipts:
            for assignment in receipt.assignments:
                self.assertTrue(
                    assignment.unit_code.startswith(assignment.retirement_id)
                )

    def test_neighbor_factory_retirement_only_one_carton(self):
        """情形二：2025那枚受益者是邻厂 → 只有甲单贴得成，共一盒。"""

        registry, _ = build_registry(neighbor_owns_2025=True)
        packager = build_packager(registry)

        result = packager.label_pending("L-1")
        self.assertEqual(result.carton_count, 1)
        signed = [(r.order_id, r.carton_no) for r in result.receipts]
        # 并列时订单号小者优先：甲单满足，乙单挂起。
        self.assertEqual(signed, [("甲单", 1)])
        self.assertEqual(result.remaining, {"甲单": 0, "乙单": 1})
        # 甲单只用两枚2024，余下一枚2024（2025那枚根本不入本厂可用池）。
        self.assertEqual(
            result.leftover, (UnitKey("甲", 2024, 3),)
        )
        packager.verify_receipts(result)

    def test_both_orders_limited_to_2024_only_one_carton(self):
        """情形三：仍有四枚，但两单都限定2024 → 三枚只够一盒。"""

        registry, _ = build_registry()
        packager = PackagingFactory(FACTORY, PURPOSE, registry)
        packager.add_order(
            ProductionOrder.create("甲单", 1, 2, {("甲", 2024)})
        )
        packager.add_order(
            ProductionOrder.create("乙单", 1, 2, {("甲", 2024)})
        )

        result = packager.label_pending("L-1")
        self.assertEqual(result.carton_count, 1)
        self.assertEqual([r.order_id for r in result.receipts], ["甲单"])
        # 2025那枚虽本厂可用，但不在允许名单内，随余量退回。
        leftovers = set(result.leftover)
        self.assertEqual(
            leftovers, {UnitKey("甲", 2024, 3), UnitKey("乙", 2025, 1)}
        )
        packager.verify_receipts(result)

    def test_split_replay_cannot_double_spend_one_serial(self):
        """情形四：区间拆单重开两次，同一序号不可能贴出两只盒。"""

        registry, ids = build_registry()
        # 再发一笔可拆的在册批：甲2024序号4-5（两枚）。
        issued = registry.issue("T-ISSUE-C", "甲", 2024, 4, 5, "链主")
        split_first = registry.split("T-SPLIT", issued.batch_ids[0], 1)
        left_id, right_id = split_first.batch_ids
        self.assertEqual(
            (registry.get_batch(left_id).start, registry.get_batch(left_id).end),
            (4, 4),
        )
        self.assertEqual(
            (registry.get_batch(right_id).start, registry.get_batch(right_id).end),
            (5, 5),
        )
        # 同号重发：幂等，账本不变，回执相同，高度不增。
        height_before = registry.height
        split_again = registry.split("T-SPLIT", issued.batch_ids[0], 1)
        self.assertTrue(split_again.replayed)
        self.assertEqual(split_again.batch_ids, split_first.batch_ids)
        self.assertEqual(registry.height, height_before)

        # 退役拆出的两小段后再贴盒：序号4与5各只能出现一次。
        registry.retire("T-RET-CL", left_id, FACTORY, PURPOSE)
        registry.retire("T-RET-CR", right_id, FACTORY, PURPOSE)

        packager = PackagingFactory(FACTORY, PURPOSE, registry)
        packager.add_order(
            ProductionOrder.create(
                "丙单", 3, 2, {("甲", 2024), ("乙", 2025)}
            )
        )
        result = packager.label_pending("L-1")
        packager.verify_receipts(result)
        seen: set[UnitKey] = set()
        for receipt in result.receipts:
            for assignment in receipt.assignments:
                self.assertNotIn(assignment.key, seen, "同一序号贴了两只盒")
                seen.add(assignment.key)
        # 共六枚可用（甲1-5 + 乙2025#1），三盒各两枚，恰好用完。
        self.assertEqual(result.carton_count, 3)
        self.assertEqual(len(seen), 6)

        # 贴盒指令同号重发同样幂等：不会再签出新盒、不重复占号。
        replayed = packager.label_pending("L-1")
        self.assertTrue(replayed.replayed)
        self.assertEqual(
            [r.receipt_id for r in replayed.receipts],
            [r.receipt_id for r in result.receipts],
        )
        self.assertEqual(packager.remaining_cartons("丙单"), 0)


class RegistryRuleTests(unittest.TestCase):
    def test_duplicate_issuance_rejected_even_across_years(self):
        registry = Registry()
        registry.issue("T1", "甲", 2024, 1, 3, "链主")
        # 同年份同项目重叠编号拒绝；不能用总额冲抵。
        with self.assertRaises(RegistryError):
            registry.issue("T2", "甲", 2024, 3, 5, "链主")
        # 不同年份同号是不同的枚，可以发行，且互不相认。
        registry.issue("T3", "甲", 2025, 1, 1, "链主")
        self.assertEqual(
            registry.locate_unit(UnitKey("甲", 2024, 1))["status"], "active"
        )
        self.assertEqual(
            registry.locate_unit(UnitKey("甲", 2025, 1))["status"], "active"
        )

    def test_retired_batch_is_locked_forever(self):
        registry = Registry()
        issued = registry.issue("T1", "甲", 2024, 1, 4, "链主")
        batch_id = issued.batch_ids[0]
        registry.retire("T2", batch_id, FACTORY, PURPOSE)
        with self.assertRaises(RegistryError):
            registry.split("T3", batch_id, 2)
        with self.assertRaises(RegistryError):
            registry.transfer("T4", batch_id, "别人")
        with self.assertRaises(RegistryError):
            registry.retire("T5", batch_id, FACTORY, PURPOSE)
        # 退役单确切锁住序号区间。
        retirement = registry.get_retirement("R0001")
        self.assertEqual((retirement.start, retirement.end), (1, 4))
        self.assertEqual(retirement.beneficiary_factory, FACTORY)
        located = registry.locate_unit(UnitKey("甲", 2024, 2))
        self.assertEqual(located["status"], "retired")
        self.assertEqual(located["retirement_id"], "R0001")

    def test_holder_report_distinguishes_transferable_and_locked(self):
        registry = Registry()
        issued = registry.issue("T1", "甲", 2024, 1, 4, "链主")
        batch_id = issued.batch_ids[0]
        split = registry.split("T2", batch_id, 2)
        registry.retire("T3", split.batch_ids[0], FACTORY, PURPOSE)

        report = registry.holder_report("链主")
        self.assertEqual(
            report["transferable"],
            [UnitKey("甲", 2024, 3), UnitKey("甲", 2024, 4)],
        )
        self.assertEqual(
            [key for key, _ in report["locked"]],
            [UnitKey("甲", 2024, 1), UnitKey("甲", 2024, 2)],
        )
        self.assertEqual(report["locked"][0][1], "R0001")

    def test_merge_and_transfer_rules(self):
        registry = Registry()
        a = registry.issue("T1", "甲", 2024, 1, 2, "链主").batch_ids[0]
        b = registry.issue("T2", "甲", 2024, 3, 4, "链主").batch_ids[0]
        merged = registry.merge("T3", a, b)
        merged_batch = registry.get_batch(merged.batch_ids[0])
        self.assertEqual((merged_batch.start, merged_batch.end), (1, 4))

        registry.transfer("T4", merged.batch_ids[0], "接手方")
        self.assertEqual(registry.get_batch(merged.batch_ids[0]).owner, "接手方")

        # 不同所有者不能并；不相邻不能并。
        c = registry.issue("T5", "乙", 2025, 1, 1, "链主").batch_ids[0]
        d = registry.issue("T6", "乙", 2025, 3, 3, "链主").batch_ids[0]
        with self.assertRaises(RegistryError):
            registry.merge("T7", c, merged.batch_ids[0])
        with self.assertRaises(RegistryError):
            registry.merge("T8", c, d)

    def test_instruction_idempotency_and_history_snapshot(self):
        registry = Registry()
        first = registry.issue("TX", "甲", 2024, 1, 2, "链主")
        second = registry.issue("TX", "甲", 2024, 1, 2, "链主")
        self.assertTrue(second.replayed)
        self.assertEqual(second.batch_ids, first.batch_ids)
        self.assertEqual(registry.height, 1)

        # 同号不同指令类型直接拒绝，防止借重发改单。
        with self.assertRaises(RegistryError):
            registry.transfer("TX", first.batch_ids[0], "别人")

        split = registry.split("TY", first.batch_ids[0], 1)
        self.assertEqual(registry.height, 2)

        # 任意高度回看：高度1时原批还没拆。
        snap = registry.snapshot(1)
        self.assertEqual(len(snap.batches), 1)
        only = snap.batches[0]
        self.assertEqual((only.start, only.end), (1, 2))
        # 当前高度已拆成两段。
        self.assertEqual(len(registry.snapshot().batches), 2)

        # 导出事件流重放，账本逐高度一致。
        events = registry.export_events()
        replayed = Registry.replay(2, events)
        self.assertEqual(
            sorted((b.batch_id, b.start, b.end) for b in replayed._batches.values()),
            sorted(
                (b.batch_id, b.start, b.end) for b in registry._batches.values()
            ),
        )
        self.assertEqual(
            replayed._seen_txn.keys(), registry._seen_txn.keys()
        )

    def test_retire_requires_explicit_beneficiary_and_purpose(self):
        registry = Registry()
        batch_id = registry.issue("T1", "甲", 2024, 1, 1, "链主").batch_ids[0]
        with self.assertRaises(RegistryError):
            registry.retire("T2", batch_id, "", PURPOSE)
        with self.assertRaises(RegistryError):
            registry.retire("T3", batch_id, FACTORY, "  ")


class PackagingRuleTests(unittest.TestCase):
    def test_next_round_only_touches_remaining_serials(self):
        registry, _ = build_registry()
        packager = build_packager(registry)
        first = packager.label_pending("L-1")
        self.assertEqual(first.carton_count, 2)

        # 新增一只盒的订单；上一轮已贴序号不得再领，本轮无合格余量 → 0 盒。
        packager.add_order(
            ProductionOrder.create(
                "丁单", 1, 1, {("甲", 2024), ("乙", 2025), ("丙", 2026)}
            )
        )
        second = packager.label_pending("L-2")
        self.assertEqual(second.carton_count, 0)
        self.assertEqual(second.receipts, ())
        self.assertEqual(second.leftover, ())
        self.assertEqual(second.remaining["丁单"], 1)

        # 再退役一枚新序号后，下一轮只动余量即可签成。
        new_batch = registry.issue("T-NEW", "丙", 2026, 1, 1, "链主").batch_ids[0]
        registry.retire("T-NEW-RET", new_batch, FACTORY, PURPOSE)
        third = packager.label_pending("L-3")
        self.assertEqual(third.carton_count, 1)
        self.assertEqual(
            third.receipts[0].assignments[0].key, UnitKey("丙", 2026, 1)
        )
        packager.verify_receipts(third)

    def test_tie_break_prefers_small_order_then_small_carton(self):
        registry = Registry()
        batch = registry.issue("T1", "甲", 2024, 1, 4, "链主").batch_ids[0]
        registry.retire("T2", batch, FACTORY, PURPOSE)
        packager = PackagingFactory(FACTORY, PURPOSE, registry)
        # 两个订单各两只盒、每盒一枚；四枚序号只能签四只，候选六只。
        packager.add_order(
            ProductionOrder.create("Z单", 2, 1, {("甲", 2024)})
        )
        packager.add_order(
            ProductionOrder.create("A单", 2, 1, {("甲", 2024)})
        )
        result = packager.label_pending("L-1")
        self.assertEqual(result.carton_count, 4)
        signed = [(r.order_id, r.carton_no) for r in result.receipts]
        self.assertEqual(
            signed,
            [("A单", 1), ("A单", 2), ("Z单", 1), ("Z单", 2)],
        )
        # 序号按池序1..4依次落盒，无重复。
        used = [a.key.serial for r in result.receipts for a in r.assignments]
        self.assertEqual(sorted(used), [1, 2, 3, 4])

    def test_receipt_rejects_foreign_retirement(self):
        registry, _ = build_registry(neighbor_owns_2025=True)
        packager = build_packager(registry)
        result = packager.label_pending("L-1")
        # 本厂只签出甲单，且核验通过（邻厂退役单根本没进池）。
        packager.verify_receipts(result)
        self.assertEqual(result.carton_count, 1)

    def test_order_construction_validation(self):
        # 允许名单只有一个项目-年份不再报错：同池多枚不同序号可凑一盒。
        order = ProductionOrder.create("可建", 1, 2, {("甲", 2024)})
        self.assertEqual(order.units_per_carton, 2)
        with self.assertRaises(RegistryError):
            ProductionOrder.create("空", 0, 1, {("甲", 2024)})
        with self.assertRaises(RegistryError):
            ProductionOrder.create("空", 1, 0, {("甲", 2024)})
        with self.assertRaises(RegistryError):
            ProductionOrder.create("空", 1, 1, set())


if __name__ == "__main__":
    unittest.main()
