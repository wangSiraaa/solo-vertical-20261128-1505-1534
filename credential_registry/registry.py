"""凭证登记器内核。

核心概念
--------
* 一枚虚拟单位 = (项目 project, 年份 year, 独立序号 serial)，即 :class:`UnitKey`。
  不同年份的同号不是同一枚；不同项目的同号也不是同一枚。
* 发行批 :class:`Batch` 是一段闭区间整数序号 [start, end]，状态为在册（active）
  或已退役（retired，整批锁定）。
* 拆 / 并 / 过户只作用于在册批；退役指令必须由当时实有者签给明确的受益工厂与
  用途，永久锁住确切序号。已退役批不能再拆、并、过户或转售。
* 重发指令沿交易号幂等：同一 txn_id 的第二笔指令原样返回第一笔的结果，不改账，
  也不新增事件。
* 同一 (project, year) 下区间不得重叠（含已退役批，退役序号仍占号），杜绝两批
  重复编号；不能用总额冲抵。
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field, replace
from typing import Optional


class RegistryError(Exception):
    """所有登记器业务校验错误的基类。"""


# --------------------------------------------------------------------------- #
# 数据结构
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class UnitKey:
    """一枚虚拟单位的唯一身份：项目 + 年份 + 序号，缺一不可。"""

    project: str
    year: int
    serial: int

    def __str__(self) -> str:  # pragma: no cover - 仅用于展示
        return f"{self.project}-{self.year}#{self.serial}"


@dataclass
class Batch:
    """一段整数区间发行批。

    ``retirement_id`` 非空表示该批已被对应退役单整批锁死。
    """

    batch_id: str
    project: str
    year: int
    start: int
    end: int
    owner: str
    retirement_id: Optional[str] = None

    @property
    def retired(self) -> bool:
        return self.retirement_id is not None

    @property
    def quantity(self) -> int:
        return self.end - self.start + 1


@dataclass(frozen=True)
class Retirement:
    """一张退役单：实有者签给受益工厂及用途，永久锁确切序号。"""

    retirement_id: str
    txn_id: str
    project: str
    year: int
    start: int
    end: int
    owner: str
    beneficiary_factory: str
    purpose: str

    def covers(self, key: UnitKey) -> bool:
        return (
            key.project == self.project
            and key.year == self.year
            and self.start <= key.serial <= self.end
        )


@dataclass(frozen=True)
class InstructionResult:
    """一笔指令的回执。``replayed=True`` 表示这是同号重发、账本未变。"""

    op: str
    txn_id: str
    replayed: bool
    batch_ids: tuple[str, ...] = ()
    retirement_id: Optional[str] = None
    payload: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Snapshot:
    """某一高度（指令序号）上的账本只读视图。"""

    height: int
    batches: tuple[Batch, ...]
    retirements: tuple[Retirement, ...]


# --------------------------------------------------------------------------- #
# 登记器
# --------------------------------------------------------------------------- #


class Registry:
    def __init__(self) -> None:
        self._batches: dict[str, Batch] = {}
        self._retirements: dict[str, Retirement] = {}
        # txn_id -> 首次执行的回执；重发一律走这里，保证幂等。
        # 另用集合记交易号：InstructionResult 是值等价 dataclass，不能拿它当
        # dict 判空依据，避免相等值造成缓存错配。
        self._seen_txn: dict[str, InstructionResult] = {}
        self._txn_ids: set[str] = set()
        # 仅追加事件流，height = 已执行的非重发指令数。
        self._events: list[dict] = []
        self._batch_seq = 0
        self._retire_seq = 0

    # ------------------------------------------------------------------ #
    # 基础查询
    # ------------------------------------------------------------------ #

    @property
    def height(self) -> int:
        return len(self._events)

    def get_batch(self, batch_id: str) -> Batch:
        if batch_id not in self._batches:
            raise RegistryError(f"批 {batch_id} 不存在")
        return self._batches[batch_id]

    def get_retirement(self, retirement_id: str) -> Retirement:
        if retirement_id not in self._retirements:
            raise RegistryError(f"退役单 {retirement_id} 不存在")
        return self._retirements[retirement_id]

    def all_retirements(self) -> tuple[Retirement, ...]:
        """全部退役单（只读视图），供包装厂筛选本厂本用途真单。"""

        return tuple(self._retirements.values())

    def snapshot(self, height: Optional[int] = None) -> Snapshot:
        """取任意高度上的账本视图（height 缺省即当前高度）。"""

        if height is None:
            height = self.height
        if not 0 <= height <= self.height:
            raise RegistryError(f"高度 {height} 越界，当前高度 {self.height}")
        replayed = Registry.replay(height, self.export_events())
        return replayed._snapshot_now()

    def _snapshot_now(self) -> Snapshot:
        return Snapshot(
            height=self.height,
            batches=tuple(self._batches.values()),
            retirements=tuple(self._retirements.values()),
        )

    # ------------------------------------------------------------------ #
    # 指令入口（统一做交易号幂等）
    # ------------------------------------------------------------------ #

    def issue(
        self,
        txn_id: str,
        project: str,
        year: int,
        start: int,
        end: int,
        owner: str,
    ) -> InstructionResult:
        return self._dispatch(
            txn_id,
            "issue",
            lambda: self._issue(txn_id, project, year, start, end, owner),
        )

    def split(self, txn_id: str, batch_id: str, cut: int) -> InstructionResult:
        """按整数区间拆分：``cut`` 为左段枚数，左段为 [start, start+cut-1]。"""

        return self._dispatch(
            txn_id, "split", lambda: self._split(txn_id, batch_id, cut)
        )

    def merge(
        self, txn_id: str, batch_id_a: str, batch_id_b: str
    ) -> InstructionResult:
        return self._dispatch(
            txn_id, "merge", lambda: self._merge(txn_id, batch_id_a, batch_id_b)
        )

    def transfer(
        self, txn_id: str, batch_id: str, new_owner: str
    ) -> InstructionResult:
        return self._dispatch(
            txn_id, "transfer", lambda: self._transfer(txn_id, batch_id, new_owner)
        )

    def retire(
        self,
        txn_id: str,
        batch_id: str,
        beneficiary_factory: str,
        purpose: str,
    ) -> InstructionResult:
        return self._dispatch(
            txn_id,
            "retire",
            lambda: self._retire(
                txn_id, batch_id, beneficiary_factory, purpose
            ),
        )

    def _dispatch(self, txn_id: str, op: str, fn) -> InstructionResult:
        if not isinstance(txn_id, str) or not txn_id:
            raise RegistryError("交易号不能为空")
        if txn_id in self._txn_ids:
            # 同号重发：原指令原样回执（翻 replayed 标志），账本不动、事件流不增。
            prior = self._seen_txn[txn_id]
            if prior.op != op:
                raise RegistryError(
                    f"交易号 {txn_id} 已用于 {prior.op}，不能改作 {op}"
                )
            return replace(prior, replayed=True)
        result = fn()
        if result.txn_id != txn_id or result.op != op:  # 防御性检查
            raise RegistryError("内部错误：回执与指令不符")
        self._txn_ids.add(txn_id)
        self._seen_txn[txn_id] = result
        self._events.append(
            {
                "op": op,
                "txn_id": txn_id,
                "result": {
                    "batch_ids": list(result.batch_ids),
                    "retirement_id": result.retirement_id,
                    "payload": copy.deepcopy(result.payload),
                },
            }
        )
        return result

    # ------------------------------------------------------------------ #
    # 指令实现
    # ------------------------------------------------------------------ #

    def _issue(self, txn_id, project, year, start, end, owner) -> InstructionResult:
        self._check_text(project, "项目")
        self._check_text(owner, "所有者")
        if not isinstance(year, int) or year < 0:
            raise RegistryError("年份须为非负整数")
        if not isinstance(start, int) or not isinstance(end, int) or start < 1:
            raise RegistryError("序号区间起点须为正整数")
        if end < start:
            raise RegistryError(f"区间 [{start}, {end}] 为空或倒置")
        candidate = Batch(
            batch_id="",
            project=project,
            year=year,
            start=start,
            end=end,
            owner=owner,
        )
        # 同项目同年份编号不得与任何现存批（含已退役批，退役序号仍占号）重叠。
        for existing in self._batches.values():
            if (
                existing.project == project
                and existing.year == year
                and self._overlap(existing, candidate)
            ):
                raise RegistryError(
                    f"{project}-{year} 序号 [{start},{end}] 与批 "
                    f"{existing.batch_id}[{existing.start},{existing.end}] 重叠，"
                    "不能发行重复编号"
                )
        batch_id = self._new_batch_id()
        candidate.batch_id = batch_id
        self._batches[batch_id] = candidate
        return InstructionResult(
            op="issue",
            txn_id=txn_id,
            replayed=False,
            batch_ids=(batch_id,),
            payload={
                "project": project,
                "year": year,
                "start": start,
                "end": end,
                "owner": owner,
            },
        )

    def _split(self, txn_id: str, batch_id: str, cut: int) -> InstructionResult:
        batch = self.get_batch(batch_id)
        if batch.retired:
            raise RegistryError(f"批 {batch_id} 已退役，不能再拆售")
        if not isinstance(cut, int) or cut <= 0 or cut >= batch.quantity:
            raise RegistryError(
                f"cut 须为 1..{batch.quantity - 1} 之间的整数（批内 {batch.quantity} 枚）"
            )
        left_id = self._new_batch_id()
        right_id = self._new_batch_id()
        left = Batch(
            left_id,
            batch.project,
            batch.year,
            batch.start,
            batch.start + cut - 1,
            batch.owner,
        )
        right = Batch(
            right_id,
            batch.project,
            batch.year,
            batch.start + cut,
            batch.end,
            batch.owner,
        )
        del self._batches[batch_id]
        self._batches[left_id] = left
        self._batches[right_id] = right
        return InstructionResult(
            op="split",
            txn_id=txn_id,
            replayed=False,
            batch_ids=(left_id, right_id),
            payload={"source": batch_id, "cut": cut},
        )

    def _merge(
        self, txn_id: str, batch_id_a: str, batch_id_b: str
    ) -> InstructionResult:
        a = self.get_batch(batch_id_a)
        b = self.get_batch(batch_id_b)
        if batch_id_a == batch_id_b:
            raise RegistryError("不能与自身合并")
        if a.retired or b.retired:
            raise RegistryError("已退役批不能再合并")
        if a.project != b.project or a.year != b.year or a.owner != b.owner:
            raise RegistryError("只有同项目、同年份、同所有者的批可合并")
        # 必须首尾相接，合并后仍为一个无洞整数区间，且不得与第三批重叠。
        lo, hi = sorted((a, b), key=lambda x: x.start)
        if lo.end + 1 != hi.start:
            raise RegistryError(
                f"批 {batch_id_a}[{a.start},{a.end}] 与 {batch_id_b}"
                f"[{b.start},{b.end}] 不相邻，无法并成连续区间"
            )
        merged_id = self._new_batch_id()
        merged = Batch(merged_id, lo.project, lo.year, lo.start, hi.end, lo.owner)
        for other in self._batches.values():
            if other.batch_id in (batch_id_a, batch_id_b):
                continue
            if (
                other.project == merged.project
                and other.year == merged.year
                and self._overlap(other, merged)
            ):
                raise RegistryError(
                    f"合并区间与批 {other.batch_id}[{other.start},{other.end}] 重叠"
                )
        del self._batches[batch_id_a]
        del self._batches[batch_id_b]
        self._batches[merged_id] = merged
        return InstructionResult(
            op="merge",
            txn_id=txn_id,
            replayed=False,
            batch_ids=(merged_id,),
            payload={"sources": [batch_id_a, batch_id_b]},
        )

    def _transfer(
        self, txn_id: str, batch_id: str, new_owner: str
    ) -> InstructionResult:
        batch = self.get_batch(batch_id)
        if batch.retired:
            raise RegistryError(f"批 {batch_id} 已退役，不能过户")
        self._check_text(new_owner, "新所有者")
        if new_owner == batch.owner:
            raise RegistryError("新所有者与当前所有者相同，无需过户")
        old_owner = batch.owner
        batch.owner = new_owner
        return InstructionResult(
            op="transfer",
            txn_id=txn_id,
            replayed=False,
            batch_ids=(batch_id,),
            payload={"batch_id": batch_id, "from": old_owner, "to": new_owner},
        )

    def _retire(
        self,
        txn_id: str,
        batch_id: str,
        beneficiary_factory: str,
        purpose: str,
    ) -> InstructionResult:
        batch = self.get_batch(batch_id)
        if batch.retired:
            raise RegistryError(
                f"批 {batch_id} 已随退役单 {batch.retirement_id} 锁定"
            )
        self._check_text(beneficiary_factory, "受益工厂")
        self._check_text(purpose, "用途")
        # 指令由当时实有者签发：所有者身份随单永久记录。
        retirement_id = self._new_retirement_id()
        retirement = Retirement(
            retirement_id=retirement_id,
            txn_id=txn_id,
            project=batch.project,
            year=batch.year,
            start=batch.start,
            end=batch.end,
            owner=batch.owner,
            beneficiary_factory=beneficiary_factory,
            purpose=purpose,
        )
        batch.retirement_id = retirement_id
        self._retirements[retirement_id] = retirement
        return InstructionResult(
            op="retire",
            txn_id=txn_id,
            replayed=False,
            batch_ids=(batch_id,),
            retirement_id=retirement_id,
            payload={
                "batch_id": batch_id,
                "owner": batch.owner,
                "beneficiary_factory": beneficiary_factory,
                "purpose": purpose,
            },
        )

    # ------------------------------------------------------------------ #
    # 对证书持有人的查询服务
    # ------------------------------------------------------------------ #

    def holder_report(self, owner: str, height: Optional[int] = None) -> dict:
        """指出任意高度上：哪些编号可转、哪些编号被哪张退役单封牢。

        返回::

            {
              "transferable": [UnitKey, ...],
              "locked": [(UnitKey, retirement_id), ...],
            }
        """

        view = (
            self.snapshot(height) if height is not None else self._snapshot_now()
        )
        transferable: list[UnitKey] = []
        locked: list[tuple[UnitKey, str]] = []
        for batch in view.batches:
            if batch.owner != owner:
                continue
            for serial in range(batch.start, batch.end + 1):
                key = UnitKey(batch.project, batch.year, serial)
                if batch.retired:
                    locked.append((key, batch.retirement_id))
                else:
                    transferable.append(key)
        transferable.sort(key=lambda k: (k.project, k.year, k.serial))
        locked.sort(key=lambda item: (item[0].project, item[0].year, item[0].serial))
        return {"transferable": transferable, "locked": locked}

    def locate_unit(self, key: UnitKey, height: Optional[int] = None) -> dict:
        """按 (项目, 年份, 序号) 定位单枚单位；不同年份同号互不相认。"""

        view = (
            self.snapshot(height) if height is not None else self._snapshot_now()
        )
        for batch in view.batches:
            if (
                batch.project == key.project
                and batch.year == key.year
                and batch.start <= key.serial <= batch.end
            ):
                return {
                    "key": key,
                    "batch_id": batch.batch_id,
                    "owner": batch.owner,
                    "status": "retired" if batch.retired else "active",
                    "retirement_id": batch.retirement_id,
                }
        return {"key": key, "status": "not_found"}

    # ------------------------------------------------------------------ #
    # 事件流与重放
    # ------------------------------------------------------------------ #

    def export_events(self) -> list[dict]:
        """导出仅追加事件流，供教学演示重放。"""

        return copy.deepcopy(self._events)

    @classmethod
    def replay(cls, height: int, events: list[dict]) -> "Registry":
        """沿事件流重放到指定高度，得到与当时逐笔执行一致的账本。"""

        if not 0 <= height <= len(events):
            raise RegistryError(f"高度 {height} 越界，事件流长度 {len(events)}")
        registry = cls()
        for event in events[:height]:
            registry._apply_event(event)
        return registry

    def _apply_event(self, event: dict) -> None:
        op = event["op"]
        txn_id = event["txn_id"]
        payload = event["result"]["payload"]
        if op == "issue":
            self.issue(
                txn_id,
                payload["project"],
                payload["year"],
                payload["start"],
                payload["end"],
                payload["owner"],
            )
        elif op == "split":
            self.split(txn_id, payload["source"], payload["cut"])
        elif op == "merge":
            self.merge(txn_id, payload["sources"][0], payload["sources"][1])
        elif op == "transfer":
            self.transfer(txn_id, payload["batch_id"], payload["to"])
        elif op == "retire":
            self.retire(
                txn_id,
                payload["batch_id"],
                payload["beneficiary_factory"],
                payload["purpose"],
            )
        else:  # pragma: no cover
            raise RegistryError(f"未知事件类型 {op}")

    # ------------------------------------------------------------------ #
    # 内部工具
    # ------------------------------------------------------------------ #

    def _new_batch_id(self) -> str:
        self._batch_seq += 1
        return f"B{self._batch_seq:04d}"

    def _new_retirement_id(self) -> str:
        self._retire_seq += 1
        return f"R{self._retire_seq:04d}"

    @staticmethod
    def _overlap(a: Batch, b: Batch) -> bool:
        return max(a.start, b.start) <= min(a.end, b.end)

    @staticmethod
    def _check_text(value: str, label: str) -> None:
        if not isinstance(value, str) or not value.strip():
            raise RegistryError(f"{label}不能为空")
