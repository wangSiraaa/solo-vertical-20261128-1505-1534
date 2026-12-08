"""包装厂生产批签收（贴凭证）模块。

包装厂另管逐个生产批（订单）的：
* 实产盒数与每盒应贴单位数；
* 接单方认可的项目-年份名单；
* 本厂、本用途的用途标识。

只有「受益工厂=本厂、用途=本用途」的已退役真单里的序号可用于贴盒。
多笔待贴订单联合求最多能签收的完整盒数；并列时按订单号、盒号由小到大优先
满足。每盒须凑齐规定单位、全部落在该批允许名单内，且一枚序号只能贴一只盒。
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, replace
from typing import Optional

from .registry import (
    Registry,
    RegistryError,
    Retirement,
    UnitKey,
)


# --------------------------------------------------------------------------- #
# 数据结构
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class ProductionOrder:
    """一笔生产批（订单）：产多少盒、每盒几枚、认可哪些 (项目, 年份)。"""

    order_id: str
    total_cartons: int
    units_per_carton: int
    allowed: frozenset[tuple[str, int]]

    @classmethod
    def create(
        cls,
        order_id: str,
        total_cartons: int,
        units_per_carton: int,
        allowed: set[tuple[str, int]] | frozenset[tuple[str, int]],
    ) -> "ProductionOrder":
        if not isinstance(order_id, str) or not order_id.strip():
            raise RegistryError("订单号不能为空")
        if not isinstance(total_cartons, int) or total_cartons <= 0:
            raise RegistryError("实产盒数须为正整数")
        if not isinstance(units_per_carton, int) or units_per_carton <= 0:
            raise RegistryError("单件应贴单位数须为正整数")
        allowed = frozenset(allowed)
        if not allowed:
            raise RegistryError("允许名单不能为空")
        for item in allowed:
            if (
                not isinstance(item, tuple)
                or len(item) != 2
                or not isinstance(item[0], str)
                or not isinstance(item[1], int)
            ):
                raise RegistryError("允许名单元素须为 (项目, 年份) 二元组")
        # 注意：不要求 units_per_carton <= 名单大小，因为同一项目-年份池里
        # 可以有多枚不同序号；能否凑齐由贴盒阶段的实际余量决定。
        return cls(order_id, total_cartons, units_per_carton, allowed)


@dataclass(frozen=True)
class UnitAssignment:
    """一枚序号贴到一只盒上的记录，可核到实际退役批与唯一码。"""

    key: UnitKey
    retirement_id: str
    unit_code: str


@dataclass(frozen=True)
class CartonReceipt:
    """一只完整签出的纸盒回执。"""

    receipt_id: str
    label_id: str
    order_id: str
    carton_no: int
    factory: str
    purpose: str
    assignments: tuple[UnitAssignment, ...]

    @property
    def unit_codes(self) -> tuple[str, ...]:
        return tuple(a.unit_code for a in self.assignments)

    def verify(self, registry: Registry) -> None:
        """对照登记器核验本回执：真退役、本厂本用途、序号与唯一码一致。"""

        seen: set[UnitKey] = set()
        if len(self.assignments) == 0:
            raise RegistryError(f"回执 {self.receipt_id} 没有任何贴付序号")
        for assignment in self.assignments:
            key = assignment.key
            if key in seen:
                raise RegistryError(f"回执 {self.receipt_id} 内序号 {key} 重复")
            seen.add(key)
            located = registry.locate_unit(key)
            if located["status"] != "retired":
                raise RegistryError(f"序号 {key} 不是已退役状态，不能贴盒")
            if located["retirement_id"] != assignment.retirement_id:
                raise RegistryError(
                    f"序号 {key} 的退役单 {located['retirement_id']} 与回执记录 "
                    f"{assignment.retirement_id} 不符"
                )
            retirement = registry.get_retirement(assignment.retirement_id)
            if retirement.beneficiary_factory != self.factory:
                raise RegistryError(
                    f"退役单 {assignment.retirement_id} 受益者是 "
                    f"{retirement.beneficiary_factory}，非本厂 {self.factory}"
                )
            if retirement.purpose != self.purpose:
                raise RegistryError(
                    f"退役单 {assignment.retirement_id} 用途是 "
                    f"{retirement.purpose}，与本用途 {self.purpose} 不符"
                )
            expected_code = self.build_unit_code(retirement, key)
            if expected_code != assignment.unit_code:
                raise RegistryError(
                    f"序号 {key} 唯一码应为 {expected_code}，"
                    f"回执为 {assignment.unit_code}"
                )

    @staticmethod
    def build_unit_code(retirement: Retirement, key: UnitKey) -> str:
        return f"{retirement.retirement_id}:{key.project}:{key.year}:{key.serial}"


@dataclass(frozen=True)
class LabelResult:
    """一轮贴盒的结果。"""

    label_id: str
    replayed: bool
    receipts: tuple[CartonReceipt, ...]
    leftover: tuple[UnitKey, ...]
    remaining: dict[str, int]

    @property
    def carton_count(self) -> int:
        return len(self.receipts)


# --------------------------------------------------------------------------- #
# 最大流（Edmonds-Karp，容量均为小整数）
# --------------------------------------------------------------------------- #


class _Edge:
    def __init__(self, u: int, v: int, capacity: int, meta: Optional[dict] = None):
        self.u = u
        self.v = v
        self.capacity = capacity
        self.flow = 0
        self.meta = meta or {}

    def __repr__(self) -> str:  # pragma: no cover
        return f"_Edge({self.u}->{self.v}, {self.flow}/{self.capacity}, {self.meta})"


class _MaxFlow:
    """源点 -> 项目年份池 -> 候选纸盒 -> 汇点 的可行性网络。"""

    def __init__(self) -> None:
        self.edges: list[_Edge] = []
        self._adj: dict[int, list[int]] = {}

    def add_node(self, node: int) -> None:
        self._adj.setdefault(node, [])

    def add_edge(self, u: int, v: int, capacity: int, meta: Optional[dict] = None):
        self.add_node(u)
        self.add_node(v)
        idx = len(self.edges)
        self.edges.append(_Edge(u, v, capacity, meta))
        # 反向弧紧随正向弧，容量 0，构成残量网络。
        self.edges.append(_Edge(v, u, 0))
        self._adj[u].append(idx)
        self._adj[v].append(idx + 1)
        return idx

    def max_flow(self, source: int, sink: int) -> int:
        total = 0
        while True:
            parent_edge: dict[int, int] = {}
            queue = deque([source])
            parent_edge[source] = -1
            while queue and sink not in parent_edge:
                u = queue.popleft()
                for edge_idx in self._adj[u]:
                    edge = self.edges[edge_idx]
                    residual = edge.capacity - edge.flow
                    if residual > 0 and edge.v not in parent_edge:
                        parent_edge[edge.v] = edge_idx
                        queue.append(edge.v)
            if sink not in parent_edge:
                break
            # 找增广瓶颈。
            add = float("inf")
            node = sink
            while node != source:
                edge = self.edges[parent_edge[node]]
                add = min(add, edge.capacity - edge.flow)
                node = edge.u
            node = sink
            while node != source:
                edge_idx = parent_edge[node]
                self.edges[edge_idx].flow += add
                self.edges[edge_idx ^ 1].flow -= add
                node = self.edges[edge_idx].u
            total += add
        return total


# --------------------------------------------------------------------------- #
# 包装厂
# --------------------------------------------------------------------------- #


class PackagingFactory:
    def __init__(self, factory_name: str, purpose: str, registry: Registry):
        if not factory_name or not purpose:
            raise RegistryError("厂名与用途均不能为空")
        self.factory_name = factory_name
        self.purpose = purpose
        self.registry = registry
        self._orders: dict[str, ProductionOrder] = {}
        # 订单登记次序即并列时的订单号优先级（由小到大），不依赖字符码位排序。
        self._order_rank: dict[str, int] = {}
        # 已贴过的序号全局占号：已贴过的不能再领。
        self._used: set[UnitKey] = set()
        # 每订单已贴盒数；盒号永远从 1 起按序签出。
        self._labeled_count: dict[str, int] = {}
        self._label_cache: dict[str, LabelResult] = {}

    # ------------------------------------------------------------------ #
    # 订单管理
    # ------------------------------------------------------------------ #

    def add_order(self, order: ProductionOrder) -> None:
        if order.order_id in self._orders:
            raise RegistryError(f"订单 {order.order_id} 已登记")
        self._orders[order.order_id] = order
        self._order_rank[order.order_id] = len(self._order_rank)
        self._labeled_count[order.order_id] = 0

    def remaining_cartons(self, order_id: str) -> int:
        order = self._orders[order_id]
        return order.total_cartons - self._labeled_count[order_id]

    def overview(self) -> dict[str, dict]:
        """各订单待贴盒号与允许名单一览。"""

        result = {}
        for order_id, order in self._orders.items():
            done = self._labeled_count[order_id]
            result[order_id] = {
                "pending_carton_nos": list(range(done + 1, order.total_cartons + 1)),
                "units_per_carton": order.units_per_carton,
                "allowed": set(order.allowed),
            }
        return result

    # ------------------------------------------------------------------ #
    # 贴盒（联合优化）
    # ------------------------------------------------------------------ #

    def label_pending(self, label_id: str) -> LabelResult:
        """对全部待贴纸盒联合求最多完整盒数；同 label_id 重发幂等。"""

        if not isinstance(label_id, str) or not label_id:
            raise RegistryError("贴盒指令号不能为空")
        cached = self._label_cache.get(label_id)
        if cached is not None:
            return replace(cached, replayed=True)

        candidates = self._build_candidates()
        pools = self._build_eligible_pools()
        chosen = self._choose_max_cartons(candidates, pools)
        receipts, leftover = self._assign_serials(label_id, chosen, pools)

        # 落账：占号 + 推进各订单已贴盒数。
        for receipt in receipts:
            self._used.update(a.key for a in receipt.assignments)
            self._labeled_count[receipt.order_id] += 1

        result = LabelResult(
            label_id=label_id,
            replayed=False,
            receipts=tuple(receipts),
            leftover=tuple(leftover),
            remaining={
                order_id: self.remaining_cartons(order_id)
                for order_id in self._orders
            },
        )
        self._label_cache[label_id] = result
        return result

    # ------------------------------------------------------------------ #
    # 候选盒与合格退役池
    # ------------------------------------------------------------------ #

    def _build_candidates(self) -> list[tuple[str, int, int, frozenset]]:
        """待贴候选盒，按 (订单登记次序, 盒号) 由小到大排好。"""

        ranked = sorted(
            self._orders, key=lambda oid: self._order_rank[oid]
        )
        candidates: list[tuple[str, int, int, frozenset]] = []
        for order_id in ranked:
            order = self._orders[order_id]
            done = self._labeled_count[order_id]
            for carton_no in range(done + 1, order.total_cartons + 1):
                candidates.append(
                    (order_id, carton_no, order.units_per_carton, order.allowed)
                )
        return candidates

    def _build_eligible_pools(self) -> dict[tuple[str, int], list[UnitKey]]:
        """只收本厂、本用途的已退役真单；剔除已贴序号。"""

        pools: dict[tuple[str, int], list[UnitKey]] = {}
        for retirement in self.registry.all_retirements():
            if (
                retirement.beneficiary_factory != self.factory_name
                or retirement.purpose != self.purpose
            ):
                continue
            for serial in range(retirement.start, retirement.end + 1):
                key = UnitKey(retirement.project, retirement.year, serial)
                if key in self._used:
                    continue
                pools.setdefault((key.project, key.year), []).append(key)
        for keys in pools.values():
            keys.sort(key=lambda k: (k.year, k.project, k.serial))
        return pools

    # ------------------------------------------------------------------ #
    # 最大盒数 + 字典序优先（精确子集枚举 + 状态去重）
    # ------------------------------------------------------------------ #

    # 单轮候选盒的教学规模上限；超过会提示拆轮处理。
    MAX_CANDIDATES_PER_LABEL = 24

    def _choose_max_cartons(
        self,
        candidates: list[tuple[str, int, int, frozenset]],
        pools: dict[tuple[str, int], list[UnitKey]],
    ) -> list[tuple[str, int, int, frozenset]]:
        """求盒数最多、并列时 (订单登记次序, 盒号) 字典序最小的纸盒集合。

        精确子集枚举：候选按优先级编号 0..n-1，逐层扩展可行前缀。状态按
        「占号集合 + 下一候选位置」联合去重——两者相同的两个状态，未来能扩
        的候选后缀完全一致，只留索引元组字典序更小的那个即可，不会丢解；
        只按占号集合去重则不行（后缀不同，扩展空间也不同）。

        剪枝规则：

        * 不可行的纳入分支直接丢弃（它的任何超集也不可行）；
        * 剩余候选不足以超过当前最大盒数时停止扩该分支。

        复杂度随候选数指数增长，故限定教学规模上限；更大场景应改用整数
        规划。每层取最小索引元组，得到的即字典序最小的最大可行集合。
        """

        if not candidates:
            return []
        n = len(candidates)
        if n > self.MAX_CANDIDATES_PER_LABEL:
            raise RegistryError(
                f"单轮待贴候选盒 {n} 只超过教学上限 "
                f"{self.MAX_CANDIDATES_PER_LABEL}，请分成多轮签收"
            )

        # 每元素：(可行候选索引元组, 占号集合 frozenset[UnitKey])。
        layers: list[list[tuple[tuple[int, ...], frozenset]]] = [
            [((), frozenset())]
        ]
        max_size = 0
        best_combo: tuple[int, ...] = ()
        for size in range(1, n + 1):
            # (占号集合, 下一位置) -> 已保留的最小索引元组。
            seen: dict[tuple[frozenset, int], tuple[int, ...]] = {}
            next_states: list[tuple[tuple[int, ...], frozenset]] = []
            for combo, _old in layers[size - 1]:
                start = combo[-1] + 1 if combo else 0
                # 剩余候选不足以让本层超过历史最大盒数时提前收工。
                if len(combo) + (n - start) <= max_size:
                    continue
                for j in range(start, n):
                    trial = combo + (j,)
                    footprint = self._footprint_if_feasible(
                        [candidates[k] for k in trial], pools
                    )
                    if footprint is None:
                        continue
                    dedup_key = (footprint, j + 1)
                    kept = seen.get(dedup_key)
                    if kept is not None:
                        # 等价状态只留字典序更小的索引元组。
                        if trial < kept:
                            seen[dedup_key] = trial
                        continue
                    seen[dedup_key] = trial
                    next_states.append((trial, footprint))
            if not next_states:
                break
            # 同一去重键可能先被大元组占位、后被小元组替换，重建一次状态表。
            next_states = [
                (combo, footprint)
                for (footprint, _next_pos), combo in seen.items()
            ]
            layers.append(next_states)
            max_size = size
            best_combo = min(state[0] for state in next_states)
        return [candidates[k] for k in best_combo]

    def _footprint_if_feasible(
        self,
        chosen: list[tuple[str, int, int, frozenset]],
        pools: dict[tuple[str, int], list[UnitKey]],
    ) -> Optional[frozenset]:
        """可行则返回一个确定性占号集合；不可行返回 None。"""

        if not chosen:
            return frozenset()
        flow = _MaxFlow()
        source = 0
        flow.add_node(source)
        py_nodes: dict[tuple[str, int], int] = {}
        next_node = 1
        for py in pools:
            node = next_node
            next_node += 1
            py_nodes[py] = node
            flow.add_edge(source, node, len(pools[py]), meta={"py": py})
        sink = next_node
        next_node += 1
        for idx, (_oid, _no, units, allowed) in enumerate(chosen):
            carton_node = next_node
            next_node += 1
            flow.add_edge(carton_node, sink, units)
            for py in allowed:
                if py in py_nodes:
                    flow.add_edge(
                        py_nodes[py],
                        carton_node,
                        units,
                        meta={"py": py, "carton_idx": idx},
                    )
        total_demand = sum(item[2] for item in chosen)
        if flow.max_flow(source, sink) != total_demand:
            return None
        per_carton: dict[int, dict[tuple[str, int], int]] = {}
        for edge in flow.edges:
            if edge.flow > 0 and "carton_idx" in edge.meta:
                per_carton.setdefault(edge.meta["carton_idx"], {})[
                    edge.meta["py"]
                ] = edge.flow
        used: set[UnitKey] = set()
        for idx in range(len(chosen)):
            for py, amount in sorted(per_carton.get(idx, {}).items()):
                for key in pools[py]:
                    if amount == 0:
                        break
                    if key not in used:
                        used.add(key)
                        amount -= 1
        return frozenset(used)

    # ------------------------------------------------------------------ #
    # 序号分配与回执
    # ------------------------------------------------------------------ #

    def _assign_serials(
        self,
        label_id: str,
        chosen: list[tuple[str, int, int, frozenset]],
        pools: dict[tuple[str, int], list[UnitKey]],
    ) -> tuple[list[CartonReceipt], list[UnitKey]]:
        if not chosen:
            leftover = sorted(
                (key for keys in pools.values() for key in keys),
                key=lambda k: (k.project, k.year, k.serial),
            )
            return [], leftover

        flow = _MaxFlow()
        source = 0
        flow.add_node(source)
        py_nodes: dict[tuple[str, int], int] = {}
        next_node = 1
        for py in pools:
            node = next_node
            next_node += 1
            py_nodes[py] = node
            flow.add_edge(source, node, len(pools[py]), meta={"py": py})
        sink = next_node
        next_node += 1
        carton_nodes: dict[int, int] = {}
        for idx, (_order_id, _no, units, allowed) in enumerate(chosen):
            carton_node = next_node
            next_node += 1
            carton_nodes[idx] = carton_node
            flow.add_edge(carton_node, sink, units)
            for py in sorted(allowed):
                if py not in py_nodes:
                    continue
                flow.add_edge(
                    py_nodes[py],
                    carton_node,
                    units,
                    meta={"py": py, "carton_idx": idx},
                )
        total_demand = sum(item[2] for item in chosen)
        achieved = flow.max_flow(source, sink)
        if achieved != total_demand:  # 防御性检查：选择阶段已保证可行
            raise RegistryError("内部分配失败：可行解未能落成具体序号")

        # 从满流网络抽出每只盒从各 (项目, 年份) 拿到几枚，再按池序取确定序号。
        per_carton_py: dict[int, dict[tuple[str, int], int]] = {
            idx: {} for idx in range(len(chosen))
        }
        for edge in flow.edges:
            if edge.flow > 0 and "carton_idx" in edge.meta:
                per_carton_py[edge.meta["carton_idx"]][edge.meta["py"]] = edge.flow

        receipts: list[CartonReceipt] = []
        consumed: set[UnitKey] = set()
        for idx, (order_id, carton_no, _units, _allowed) in enumerate(chosen):
            assignments: list[UnitAssignment] = []
            for py in sorted(per_carton_py[idx]):
                for _ in range(per_carton_py[idx][py]):
                    key = self._take_from_pool(pools[py], consumed)
                    retirement_id = self._retirement_id_of(key)
                    retirement = self.registry.get_retirement(retirement_id)
                    code = CartonReceipt.build_unit_code(retirement, key)
                    assignments.append(
                        UnitAssignment(
                            key=key,
                            retirement_id=retirement_id,
                            unit_code=code,
                        )
                    )
            assignments.sort(key=lambda a: (a.key.project, a.key.year, a.key.serial))
            receipts.append(
                CartonReceipt(
                    receipt_id=f"{label_id}:{order_id}:{carton_no:03d}",
                    label_id=label_id,
                    order_id=order_id,
                    carton_no=carton_no,
                    factory=self.factory_name,
                    purpose=self.purpose,
                    assignments=tuple(assignments),
                )
            )

        leftover = sorted(
            (
                key
                for keys in pools.values()
                for key in keys
                if key not in consumed
            ),
            key=lambda k: (k.project, k.year, k.serial),
        )
        receipts.sort(key=lambda r: (r.order_id, r.carton_no))
        return receipts, leftover

    @staticmethod
    def _take_from_pool(
        pool: list[UnitKey], consumed: set[UnitKey]
    ) -> UnitKey:
        for key in pool:
            if key not in consumed:
                consumed.add(key)
                return key
        raise RegistryError("内部分配失败：池内序号不足")  # pragma: no cover

    def _retirement_id_of(self, key: UnitKey) -> str:
        located = self.registry.locate_unit(key)
        if located["status"] != "retired" or not located["retirement_id"]:
            raise RegistryError(f"序号 {key} 未处于退役状态")  # pragma: no cover
        return located["retirement_id"]

    # ------------------------------------------------------------------ #
    # 核验
    # ------------------------------------------------------------------ #

    def verify_receipts(self, result: LabelResult) -> None:
        """对一轮签出的全部纸盒回执做登记器核验 + 跨盒序号唯一性核验。"""

        all_keys: set[UnitKey] = set()
        for receipt in result.receipts:
            receipt.verify(self.registry)
            order = self._orders[receipt.order_id]
            if len(receipt.assignments) != order.units_per_carton:
                raise RegistryError(
                    f"回执 {receipt.receipt_id} 贴付数 "
                    f"{len(receipt.assignments)} 不等于每盒规定 "
                    f"{order.units_per_carton}"
                )
            for assignment in receipt.assignments:
                py = (assignment.key.project, assignment.key.year)
                if py not in order.allowed:
                    raise RegistryError(
                        f"订单 {receipt.order_id} 允许名单不含 {py}，"
                        f"回执 {receipt.receipt_id} 违规"
                    )
                if assignment.key in all_keys:
                    raise RegistryError(
                        f"序号 {assignment.key} 被两只盒重复贴付"
                    )
                all_keys.add(assignment.key)
