"""随机小规模暴力对照：包装厂选盒结果 = 字典序最小的最大可行集合。"""

import itertools
import random
import unittest

from credential_registry import (
    PackagingFactory,
    ProductionOrder,
    Registry,
    UnitKey,
)

FACTORY = "本厂"
PURPOSE = "教学用途"


def brute_force_best(candidates, pools):
    """枚举全部子集，返回 (最大盒数, 字典序最小可行集合的索引元组)。"""

    # 候选天然按优先级排序，索引元组最小即字典序最小。
    best_key = None
    for r in range(len(candidates), -1, -1):
        for combo in itertools.combinations(range(len(candidates)), r):
            chosen = [candidates[i] for i in combo]
            if feasible(chosen, pools):
                key = combo
                if best_key is None or key < best_key:
                    best_key = key
        if best_key is not None:
            return best_key
    return ()


def feasible(chosen, pools):
    # 与生产代码同构的独立小实现：逐盒贪心 + 回溯太重，这里直接 DFS 指派。
    if not chosen:
        return True
    remaining = {py: list(keys) for py, keys in pools.items()}

    def assign(idx):
        if idx == len(chosen):
            return True
        _oid, _no, units, allowed = chosen[idx]
        # 从允许的池中有序挑 units 枚，回溯尝试。
        options = [py for py in sorted(allowed) if py in remaining]

        def pick(option_idx, need):
            if need == 0:
                return assign(idx + 1)
            if option_idx == len(options):
                return False
            py = options[option_idx]
            # 不用该池。
            if pick(option_idx + 1, need):
                return True
            # 从该池取 k 枚（1..min(need, 池余量)）。
            for k in range(1, min(need, len(remaining[py])) + 1):
                taken = remaining[py][:k]
                remaining[py] = remaining[py][k:]
                if pick(option_idx + 1, need - k):
                    return True
                remaining[py] = taken + remaining[py]
            return False

        return pick(0, units)

    return assign(0)


class BruteForceComparisonTests(unittest.TestCase):
    def test_random_instances_match_brute_force(self):
        rng = random.Random(20261201)
        projects = ["甲", "乙", "丙"]
        years = [2024, 2025]
        for trial in range(200):
            registry = Registry()
            packager = PackagingFactory(FACTORY, PURPOSE, registry)
            # 随机造 1..3 个项目-年份池，每池 0..3 枚退役序号。
            pools: dict[tuple[str, int], list[UnitKey]] = {}
            serial_holder = {}
            for p in projects:
                for y in years:
                    if rng.random() < 0.45:
                        continue
                    qty = rng.randint(0, 3)
                    if qty == 0:
                        continue
                    batch_id = registry.issue(
                        f"T-{trial}-{p}-{y}", p, y, 1, qty, "链主"
                    ).batch_ids[0]
                    registry.retire(
                        f"R-{trial}-{p}-{y}", batch_id, FACTORY, PURPOSE
                    )
                    pools[(p, y)] = [UnitKey(p, y, s) for s in range(1, qty + 1)]
                    serial_holder[(p, y)] = qty

            # 随机 1..4 个订单，每订单 1..2 盒，每盒 1..2 枚，允许名单随机。
            order_count = rng.randint(1, 4)
            all_py = list(pools.keys())
            for oi in range(order_count):
                if not all_py:
                    break
                allowed = frozenset(
                    rng.sample(all_py, rng.randint(1, len(all_py)))
                )
                packager.add_order(
                    ProductionOrder.create(
                        f"O{oi}",
                        rng.randint(1, 2),
                        rng.randint(1, 2),
                        allowed,
                    )
                )

            candidates = packager._build_candidates()
            actual = packager._choose_max_cartons(candidates, pools)
            expected_idx = brute_force_best(candidates, pools)
            actual_idx = tuple(candidates.index(c) for c in actual)
            self.assertEqual(
                actual_idx,
                expected_idx,
                msg=f"trial {trial} 选盒结果与暴力最优不一致",
            )

            # 端到端跑一轮，核验回执与无重复占号。
            result = packager.label_pending(f"L-{trial}")
            self.assertEqual(result.carton_count, len(expected_idx))
            packager.verify_receipts(result)
            seen = set()
            for receipt in result.receipts:
                for a in receipt.assignments:
                    self.assertNotIn(a.key, seen)
                    seen.add(a.key)

    def test_dedup_state_keeps_distinct_suffixes(self):
        """状态去重的等价类必须是「占号集合 + 下一候选位置」，不能只看占号。

        三池 X/Y/Z 各三枚，8 只候选盒（订单按下列顺序登记）：
          O0: 1 枚只收 X
          O1: 2 枚只收 Z
          O2: 1 枚只收 Z
          O3: 1 枚只收 Z
          O4: 2 枚只收 Y
          O5: 2 枚只收 X
          O6: 1 枚 X/Y/Z 皆收
          O7: 1 枚 Y/Z 皆收
        枚举中存在「占号相同、但下一候选位置不同」的状态对：只按占号去重
        会丢掉后缀更长的那个，最终只签得出 6 盒；按 (占号, 下一位置) 去重
        才能签出 7 盒。该实例由随机搜索对照两种实现得到。
        """

        registry = Registry()
        for project in ("X", "Y", "Z"):
            batch_id = registry.issue(
                f"I-{project}", project, 2024, 1, 3, "链主"
            ).batch_ids[0]
            registry.retire(f"R-{project}", batch_id, FACTORY, PURPOSE)
        packager = PackagingFactory(FACTORY, PURPOSE, registry)
        specs = [
            ("O0", 1, {("X", 2024)}),
            ("O1", 2, {("Z", 2024)}),
            ("O2", 1, {("Z", 2024)}),
            ("O3", 1, {("Z", 2024)}),
            ("O4", 2, {("Y", 2024)}),
            ("O5", 2, {("X", 2024)}),
            ("O6", 1, {("X", 2024), ("Y", 2024), ("Z", 2024)}),
            ("O7", 1, {("Y", 2024), ("Z", 2024)}),
        ]
        for order_id, units, allowed in specs:
            packager.add_order(
                ProductionOrder.create(order_id, 1, units, allowed)
            )

        result = packager.label_pending("L-DEDUP")
        self.assertEqual(result.carton_count, 7)
        signed = [r.order_id for r in result.receipts]
        self.assertEqual(
            signed, ["O0", "O2", "O3", "O4", "O5", "O6", "O7"]
        )
        packager.verify_receipts(result)
        # 唯一没签出的是 O1。
        self.assertEqual(packager.remaining_cartons("O1"), 1)


if __name__ == "__main__":
    unittest.main()
