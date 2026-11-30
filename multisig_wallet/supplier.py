"""供应方门户：只认链上实际落下来的授权，按发票、退货贷项与分次上限提款。

供应方看不到成员提案，输入只有：

* 链上事实：某币种的累积授权上限、已累计提取（从 Ledger 只读获得）；
* 自己的发票、入库实收数、贷项通知与分次提款上限。

每次提款同时受两道闸：

1. 链上剩余授权（allow - 已 pull）与钱包余额——由 Ledger 强制；
2. 分次提款上限 pull_limit 与“尚未实收的净应付”——由本门户强制。

另支持两种补单核法：总价相同但币种不同的补单拒收；同一授权上仅缩小
一笔货的实收数量则重算净应付。
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .ledger import Ledger, LedgerError


@dataclass
class Invoice:
    id: str
    lot: str
    currency: str
    ordered: int
    received: int
    unit_cost: int
    pull_limit: int

    @property
    def gross(self) -> int:
        return self.received * self.unit_cost

    def row(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "lot": self.lot,
            "currency": self.currency,
            "ordered": self.ordered,
            "received": self.received,
            "unit_cost": self.unit_cost,
            "pull_limit": self.pull_limit,
            "gross": self.gross,
        }


@dataclass
class CreditNote:
    lot: str
    after_invoice: str
    returned: int
    unit_cost: int
    reversed: int = 0  # 因后续缩量改单而折返、留待抵下笔的贷项数量

    @property
    def amount(self) -> int:
        return self.returned * self.unit_cost

    @property
    def reversed_amount(self) -> int:
        return self.reversed * self.unit_cost

    def row(self) -> dict[str, Any]:
        return {
            "lot": self.lot,
            "after": self.after_invoice,
            "returned": self.returned,
            "reversed": self.reversed,
            "unit_cost": self.unit_cost,
            "credit_amount": self.amount,
            "reversed_amount": self.reversed_amount,
        }


@dataclass
class Draw:
    ref: str
    invoice_id: str
    amount: int
    ok: bool
    note: str

    def row(self) -> dict[str, Any]:
        return {
            "ref": self.ref,
            "invoice": self.invoice_id,
            "amount": self.amount,
            "ok": self.ok,
            "note": self.note,
        }


class SupplierPortal:
    def __init__(self, name: str, ledger: Ledger):
        self.name = name
        self.ledger = ledger          # 只允许只读 + supplier_pull
        self.invoices: dict[str, Invoice] = {}
        self.credits: list[CreditNote] = []
        self.draws: list[Draw] = []
        self.amendments: list[dict[str, Any]] = []

    # ---- 装载单据（独立于提案的供应方自有资料） --------------------------

    def load_invoices(self, csv_path: str | Path) -> list[Invoice]:
        with Path(csv_path).open(encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh):
                inv = Invoice(
                    id=row["id"],
                    lot=row["lot"],
                    currency=row["currency"],
                    ordered=int(row["ordered"]),
                    received=int(row["received"]),
                    unit_cost=int(row["unit_cost"]),
                    pull_limit=int(row["pull_limit"]),
                )
                self.invoices[inv.id] = inv
        return list(self.invoices.values())

    def load_credit(self, json_path: str | Path) -> CreditNote:
        data = __import__("json").loads(Path(json_path).read_text("utf-8"))
        anchor = self.invoices[data["after"]]
        note = CreditNote(
            lot=data["lot"],
            after_invoice=data["after"],
            returned=int(data["returned"]),
            unit_cost=anchor.unit_cost,
        )
        self.credits.append(note)
        return note

    # ---- 链上授权：供应方唯一接受的资金来源 ------------------------------

    def onchain_authorization(self, currency: str) -> dict[str, int]:
        cap = self.ledger.allowance(self.name, currency)
        drawn = self.ledger.already_drawn(self.name, currency)
        return {
            "payee": self.name,
            "currency": currency,
            "cap": cap,
            "already_drawn": drawn,
            "remaining_on_chain": cap - drawn,
        }

    def require_authorization(self, currency: str, amount: int) -> None:
        auth = self.onchain_authorization(currency)
        if auth["cap"] <= 0:
            raise LedgerError(
                f"供应方 {self.name} 没有 {currency} 的链上授权，"
                "提案里的意向金额不算数"
            )
        if amount > auth["remaining_on_chain"]:
            raise LedgerError(
                f"申请 {amount} 超过链上剩余授权 {auth['remaining_on_chain']}"
            )

    # ---- 净应付（发票 - 贷项） ------------------------------------------

    def credits_for(self, invoice_id: str) -> int:
        inv = self.invoices[invoice_id]
        return sum(c.amount for c in self.credits if c.after_invoice == invoice_id)

    def net_payable(self, invoice_id: str) -> int:
        inv = self.invoices[invoice_id]
        return inv.gross - self.credits_for(invoice_id)

    def total_net_payable(self, currency: str) -> int:
        return sum(
            self.net_payable(i.id)
            for i in self.invoices.values()
            if i.currency == currency
        )

    # ---- 补单核法 -------------------------------------------------------

    def review_replacement(
        self, invoice_id: str, new_currency: str, same_total: int
    ) -> dict[str, Any]:
        """总价未变但支付币种不同的补单：拒收。"""
        inv = self.invoices[invoice_id]
        ok = new_currency == inv.currency and self.ledger.allowance(
            self.name, new_currency
        ) >= same_total
        decision = {
            "invoice": invoice_id,
            "kind": "currency_change_same_total",
            "old_currency": inv.currency,
            "new_currency": new_currency,
            "total": same_total,
            "accepted": ok,
            "reason": (
                "币种一致且链上授权足够"
                if ok
                else "总价相同也不接受异币补单：链上没有该币种的实际授权"
            ),
        }
        self.amendments.append(decision)
        return decision

    def reduce_received(
        self, invoice_id: str, new_received: int
    ) -> dict[str, Any]:
        """在同一授权上仅缩小一笔货的实收数量，重算净应付。

        若该发票已有退货贷项，而缩量后退货件数不再落在实收范围内，
        对应贷项按合同折返（标记 reversed，留待抵下笔），净应付重算。
        """
        inv = self.invoices[invoice_id]
        if new_received > inv.received:
            raise ValueError("只允许缩小实收数量")
        already_pulled = sum(
            d.amount for d in self.draws if d.ok and d.invoice_id == invoice_id
        )
        new_gross = new_received * inv.unit_cost
        if new_gross < already_pulled:
            raise LedgerError(
                f"缩小后毛额 {new_gross} 小于已提款 {already_pulled}，不能改单"
            )
        old_gross = inv.gross
        reversed_credits = 0
        for note in self.credits:
            if note.after_invoice != invoice_id:
                continue
            # 退货要占用实收名额：退货数大于新实收数时，放不下的退货折返
            if note.returned > new_received:
                valid_return = new_received
                reversed_units = note.returned - valid_return
                object.__setattr__(note, "returned", valid_return)
                object.__setattr__(
                    note, "reversed", note.reversed + reversed_units
                )
                reversed_credits += reversed_units * note.unit_cost
        inv.received = new_received
        decision = {
            "invoice": invoice_id,
            "kind": "reduce_received_same_authorization",
            "received": [old_gross // inv.unit_cost, new_received],
            "gross": [old_gross, new_gross],
            "credit_reversed": reversed_credits,
            "accepted": True,
            "reason": "仍在原链上授权上限内，按新实收数重算净应付；"
            "被挤出收货范围的贷项折返，留待抵下笔",
        }
        self.amendments.append(decision)
        return decision

    # ---- 分次提款 -------------------------------------------------------

    def draw(self, invoice_id: str, amount: int, ref: str) -> Draw:
        inv = self.invoices[invoice_id]
        pulled_for_inv = sum(
            d.amount for d in self.draws if d.ok and d.invoice_id == invoice_id
        )
        # 闸 2a：分次上限
        if amount > inv.pull_limit:
            d = Draw(ref, invoice_id, amount, False,
                     f"超分次提款上限 {inv.pull_limit}")
            self.draws.append(d)
            return d
        # 闸 2b：尚未实收的净应付
        net = self.net_payable(invoice_id)
        if pulled_for_inv + amount > net:
            d = Draw(
                ref, invoice_id, amount, False,
                f"累计将达 {pulled_for_inv + amount}，超净应付 {net}"
                f"（毛额 {inv.gross} - 贷项 {self.credits_for(invoice_id)}）",
            )
            self.draws.append(d)
            return d
        # 闸 1：链上授权与余额
        try:
            self.require_authorization(inv.currency, amount)
            self.ledger.supplier_pull(self.name, inv.currency, amount, ref)
        except LedgerError as exc:
            d = Draw(ref, invoice_id, amount, False, str(exc))
            self.draws.append(d)
            return d
        d = Draw(ref, invoice_id, amount, True,
                 f"已提款，本票累计 {pulled_for_inv + amount}/{net}")
        self.draws.append(d)
        return d

    # ---- 供应方独立复算 -------------------------------------------------

    def reconciliation(self, currency: str) -> dict[str, Any]:
        """从发票与真实提款复算到款，不依赖钱包的任何说法。"""
        invoice_view = []
        for inv in self.invoices.values():
            if inv.currency != currency:
                continue
            pulled = sum(
                d.amount for d in self.draws if d.ok and d.invoice_id == inv.id
            )
            invoice_view.append(
                {
                    "invoice": inv.id,
                    "lot": inv.lot,
                    "gross": inv.gross,
                    "credit": self.credits_for(inv.id),
                    "net_payable": self.net_payable(inv.id),
                    "pull_limit": inv.pull_limit,
                    "received_cash": pulled,
                    "outstanding": self.net_payable(inv.id) - pulled,
                }
            )
        cash = sum(d.amount for d in self.draws if d.ok)
        net = self.total_net_payable(currency)
        auth = self.onchain_authorization(currency)
        return {
            "supplier": self.name,
            "currency": currency,
            "onchain_authorization": auth,
            "invoices": invoice_view,
            "total_gross": sum(
                i.gross for i in self.invoices.values() if i.currency == currency
            ),
            "total_credit": sum(c.amount for c in self.credits),
            "total_net_payable": net,
            "total_cash_received": cash,
            "outstanding": net - cash,
            "draw_attempts": [d.row() for d in self.draws],
            "amendments": list(self.amendments),
        }
