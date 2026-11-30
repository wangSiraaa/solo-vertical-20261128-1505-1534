"""模拟链上账本：余额、累积授权额度、冻结预算、批号幂等与状态摘要。

这是一条教学用的确定性链：

* ``allow`` 只登记“累积可提上限”，钱不离开钱包；
* ``pay`` 立刻划账；
* ``revoke`` 把剩余额度降到已提取量，未提部分从未离钱包，无需转回；
* 供应方提款（pull）同时受链上剩余额度与钱包余额约束；
* 批号（batch）是幂等键：重复提交同一批号只回原始收据，绝不二次落账。
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any

from .canonical import digest
from .models import AllowOp, Operation, PayOp, RevokeOp


@dataclass(frozen=True)
class OpResult:
    op: list
    ok: bool
    note: str = ""


@dataclass(frozen=True)
class ExecutionReceipt:
    """一次落链的收据，两个工作站凭它独立确认“究竟执行了什么”。"""

    batch: str
    height: int
    policy: str
    source: str                       # "sealed" | "scoped"
    ops: list
    state_before: str
    state_after: str
    results: tuple[OpResult, ...]
    seal: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "batch": self.batch,
            "height": self.height,
            "policy": self.policy,
            "source": self.source,
            "ops": self.ops,
            "state_before": self.state_before,
            "state_after": self.state_after,
            "results": [
                {"op": r.op, "ok": r.ok, "note": r.note} for r in self.results
            ],
            "seal": self.seal,
        }


class LedgerError(RuntimeError):
    pass


class Ledger:
    def __init__(self, funds: dict[str, int], height: int = 0):
        self.height = height
        self.balances: dict[str, int] = dict(funds)
        # (payee, currency) -> 累积可提上限
        self.allowances: dict[tuple[str, str], int] = {}
        # (payee, currency) -> 已累计提取
        self.drawn: dict[tuple[str, str], int] = {}
        # currency -> 封存路线冻结的预算
        self.frozen: dict[str, int] = {}
        self.receipts: dict[str, ExecutionReceipt] = {}
        self.log: list[dict[str, Any]] = []

    # ---- 基本读取 -------------------------------------------------------

    def clone(self) -> "Ledger":
        return copy.deepcopy(self)

    def key(self, payee: str, currency: str) -> tuple[str, str]:
        return (payee, currency)

    def allowance(self, payee: str, currency: str) -> int:
        return self.allowances.get(self.key(payee, currency), 0)

    def already_drawn(self, payee: str, currency: str) -> int:
        return self.drawn.get(self.key(payee, currency), 0)

    def remaining_allowance(self, payee: str, currency: str) -> int:
        k = self.key(payee, currency)
        return self.allowances.get(k, 0) - self.drawn.get(k, 0)

    def available(self, currency: str) -> int:
        """可动用余额 = 总余额 - 封存冻结。"""
        return self.balances.get(currency, 0) - self.frozen.get(currency, 0)

    def state_hash(self) -> str:
        """前置条件用的状态摘要：只含对外资金事实。

        冻结预算是钱包内部的可动用标记，不属于前置条件锁定的资金事实，
        因此第一份批准冻结预算后，执行处重算前置条件仍然吻合。
        """
        return digest(
            {
                "balances": dict(sorted(self.balances.items())),
                "allowances": {
                    f"{p}|{c}": v for (p, c), v in sorted(self.allowances.items())
                },
                "drawn": {
                    f"{p}|{c}": v for (p, c), v in sorted(self.drawn.items())
                },
            }
        )

    def tick(self) -> int:
        """出一个空块推进链高度（用于跨政策版本）。"""
        self.height += 1
        return self.height

    # ---- 冻结预算（封存路线第一份批准时） --------------------------------

    def freeze_budget(self, batch: str, ops: list[Operation]) -> dict[str, int]:
        need: dict[str, int] = {}
        for op in ops:
            if isinstance(op, PayOp):
                need[op.currency] = need.get(op.currency, 0) + op.amount
            # allow 是额度不是划账，教学合同里冻结只预留立即支付的预算
        for currency, amount in need.items():
            if self.available(currency) < amount:
                raise LedgerError(
                    f"批号 {batch} 冻结失败：{currency} 可动用 "
                    f"{self.available(currency)} < 需冻结 {amount}"
                )
            self.frozen[currency] = self.frozen.get(currency, 0) + amount
        self.log.append(
            {"height": self.height, "event": "freeze", "batch": batch, "need": need}
        )
        return need

    def release_frozen(self, need: dict[str, int]) -> None:
        for currency, amount in need.items():
            self.frozen[currency] -= amount
            if self.frozen[currency] == 0:
                del self.frozen[currency]

    # ---- 批次执行 -------------------------------------------------------

    def apply_batch(
        self,
        batch: str,
        ops: list[Operation],
        policy: str,
        source: str,
        seal: str | None = None,
        unfreeze: dict[str, int] | None = None,
    ) -> ExecutionReceipt:
        """按批号幂等执行一组操作；全部成功才落账。"""
        if batch in self.receipts:
            return self.receipts[batch]

        before = self.state_hash()
        results: list[OpResult] = []
        snapshot = copy.deepcopy(
            (self.balances, self.allowances, self.drawn, self.frozen)
        )
        try:
            for op in ops:
                self._apply_one(op, results)
        except LedgerError as exc:
            # 整批回滚，稍后可用同一批号重试
            (
                self.balances,
                self.allowances,
                self.drawn,
                self.frozen,
            ) = copy.deepcopy(snapshot)
            results.append(OpResult(op=[], ok=False, note=f"中止回滚: {exc}"))
            raise

        if unfreeze:
            self.release_frozen(unfreeze)

        receipt = ExecutionReceipt(
            batch=batch,
            height=self.height,
            policy=policy,
            source=source,
            ops=[op.to_tuple() for op in ops],
            state_before=before,
            state_after=self.state_hash(),
            results=tuple(results),
            seal=seal,
        )
        self.receipts[batch] = receipt
        self.log.append(
            {
                "height": self.height,
                "event": "execute",
                "batch": batch,
                "source": source,
                "policy": policy,
                "ops": receipt.ops,
                "receipt": receipt.state_after,
            }
        )
        return receipt

    def _apply_one(self, op: Operation, results: list[OpResult]) -> None:
        if isinstance(op, AllowOp):
            k = self.key(op.payee, op.currency)
            if op.amount < self.drawn.get(k, 0):
                raise LedgerError(
                    f"授权 {op.amount} 低于已提取 {self.drawn[k]}，不能缩小到已提款之下"
                )
            old = self.allowances.get(k, 0)
            self.allowances[k] = op.amount
            results.append(
                OpResult(
                    op=op.to_tuple(),
                    ok=True,
                    note=f"上限 {old} -> {op.amount}",
                )
            )
        elif isinstance(op, PayOp):
            if self.available(op.currency) < op.amount:
                raise LedgerError(
                    f"余额不足：{op.currency} 可动用 {self.available(op.currency)} "
                    f"< {op.amount}"
                )
            self.balances[op.currency] -= op.amount
            results.append(OpResult(op=op.to_tuple(), ok=True, note="已划账"))
        elif isinstance(op, RevokeOp):
            k = self.key(op.payee, op.currency)
            if k not in self.allowances:
                raise LedgerError(f"不存在对 {op.payee} 的 {op.currency} 授权，无法撤销")
            remaining = self.allowances[k] - self.drawn.get(k, 0)
            self.allowances[k] = self.drawn.get(k, 0)
            results.append(
                OpResult(
                    op=op.to_tuple(),
                    ok=True,
                    note=f"剩余 {remaining} 已收回（未提款，本就在钱包内）",
                )
            )
        else:  # pragma: no cover - 类型穷尽
            raise LedgerError(f"未知操作 {op!r}")

    # ---- 供应方提款（链上部分；净应付复核在供应方门户） -------------------

    def supplier_pull(
        self, payee: str, currency: str, amount: int, ref: str
    ) -> dict[str, Any]:
        k = self.key(payee, currency)
        if k not in self.allowances:
            raise LedgerError(f"拒绝提款 {ref}：{payee} 没有 {currency} 链上授权")
        remaining = self.remaining_allowance(payee, currency)
        if amount > remaining:
            raise LedgerError(
                f"拒绝提款 {ref}：提 {amount} 超剩余授权 {remaining}"
            )
        if amount > self.balances.get(currency, 0):
            raise LedgerError(f"拒绝提款 {ref}：钱包 {currency} 余额不足")
        self.drawn[k] = self.drawn.get(k, 0) + amount
        self.balances[currency] -= amount
        event = {
            "height": self.height,
            "event": "pull",
            "payee": payee,
            "currency": currency,
            "amount": amount,
            "ref": ref,
            "cumulative_drawn": self.drawn[k],
        }
        self.log.append(event)
        return event

    # ---- 复演视图 -------------------------------------------------------

    def money_view(self) -> dict[str, Any]:
        return {
            "height": self.height,
            "balances": dict(sorted(self.balances.items())),
            "frozen": dict(sorted(self.frozen.items())),
            "allowances": {
                f"{p}|{c}": {"cap": cap, "drawn": self.drawn.get((p, c), 0)}
                for (p, c), cap in sorted(self.allowances.items())
            },
            "state_hash": self.state_hash(),
        }
