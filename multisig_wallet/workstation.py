"""成员工作站：发起人预览、两条路线的签署入口与离线交接。

每个工作站只持有本成员的钥匙；跨站接力通过 JSON 交接包完成，不共享内存。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .canonical import digest
from .ledger import Ledger
from .models import PayOp, Proposal, payop_from_tuple
from .policy import PolicyBook
from .scoped import ScopedRoute
from .sealed import SealedRoute
from .signing import KeyStore


class Workstation:
    def __init__(
        self,
        name: str,
        member: str | None,
        book: PolicyBook,
        ledger: Ledger,
        keys: KeyStore,
        verify_book: KeyStore | None = None,
    ):
        self.name = name
        self.member = member
        self.book = book
        self.ledger = ledger
        self.keys = keys
        # 验签簿含全部成员的验签材料，用于核验他人的跨站确认；
        # 签名仍只走 keys（成员自己的钥匙站）
        self._verify_book = verify_book or keys
        verify_keys = KeyStore(
            {**self._verify_book.secrets, **keys.secrets}
        )
        self.sealed = SealedRoute(book, ledger, verify_keys)
        self.scoped = ScopedRoute(book, ledger, verify_keys)
        self._sign_keys = keys

    # ---- 发起人能力 -----------------------------------------------------

    def draft_proposal(self, batch: str, ops: list, at_height: int) -> Proposal:
        """起草提案：前置条件固定为当前链状态摘要。"""
        from .models import ops_from_tuples

        return Proposal(
            batch=batch,
            created_height=at_height,
            ops=ops_from_tuples(ops),
            precondition=self.ledger.state_hash(),
        )

    def preview_identity(self, member: str, height: int) -> dict[str, Any]:
        """身份预览：该成员在每一政策版本下的角色与当前是否在册。"""
        return self.book.preview_identity(member, height)

    def preview_balances(self) -> dict[str, Any]:
        """成员可复演的当前余额视图（含状态摘要）。"""
        return self.ledger.money_view()

    def preview_route(self, route: str, batch: str, height: int) -> dict[str, Any]:
        if route == "sealed":
            return self.sealed.preview(batch)
        return self.scoped.preview(batch, height)

    # ---- 签署（非本工作站成员会在钥匙站处被拒绝） ------------------------

    def sign_sealed(self, proposal: Proposal, height: int):
        if self.member is None or not self._sign_keys.can_sign(self.member):
            raise PermissionError("本工作站不持有该成员钥匙，不能签单")
        is_first = proposal.batch not in self.sealed.batches
        # 签名强制走成员私钥站，验签簿里的他人材料不能用于代签
        route = SealedRoute(self.book, self.ledger, self._sign_keys)
        route.batches = self.sealed.batches  # 同链同批次视图
        return route.confirm(
            proposal, self.member, height, first_seal=is_first
        )

    def sign_scoped(
        self,
        batch: str,
        payee: str,
        currency: str,
        allow_band: tuple[int, int],
        height: int,
        also_pay: list | None = None,
        balance_band: tuple[int, int] | None = None,
        alternatives: tuple[tuple[str, str], ...] = (),
    ):
        if self.member is None or not self._sign_keys.can_sign(self.member):
            raise PermissionError("本工作站不持有该成员钥匙，不能签单")
        # 接受 PayOp 对象、完整 ["pay", ...] 元组或简写 [payee, currency, amount]
        if also_pay is None:
            pay = None
        elif isinstance(also_pay, PayOp):
            pay = also_pay
        else:
            pay_tuple = also_pay if also_pay[0] == "pay" else ["pay", *also_pay]
            pay = payop_from_tuple(pay_tuple)
        # 签名强制走成员私钥站，验签簿只用于核验他人
        route = ScopedRoute(self.book, self.ledger, self._sign_keys)
        route.consents = self.scoped.consents
        return route.add_consent(
            batch=batch,
            member=self.member,
            payee=payee,
            currency=currency,
            allow_band=allow_band,
            height=height,
            also_pay=pay,
            balance_band=balance_band,
            alternatives=alternatives,
        )

    # ---- 离线交接 -------------------------------------------------------

    def handoff(self, batch: str, out: str | Path) -> Path:
        return self.sealed.export_bundle(batch, out)

    def export_draft(self, batch: str, out: str | Path) -> Path:
        """导出未到齐的封存草稿，供下一站接力追加确认。"""
        b = self.sealed.batches[batch]
        draft = {
            "kind": "sealed-draft",
            "proposal": b.proposal.body(),
            "seal": b.seal,
            "locked_policy": b.locked_policy,
            "frozen_need": b.frozen_need,
            "confirmations": [c.record() for c in b.confirmations],
        }
        return self.write_json(draft, out)

    def receive_draft(self, path: str | Path):
        """下一站接收草稿并在本站建立同批次。"""
        return self.sealed.seed_from_draft(self.read_json(path))

    @staticmethod
    def write_json(obj: Any, path: str | Path) -> Path:
        path = Path(path)
        path.write_text(
            json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return path

    @staticmethod
    def read_json(path: str | Path) -> Any:
        return json.loads(Path(path).read_text(encoding="utf-8"))

    def bundle_fingerprint(self, path: str | Path) -> str:
        """对收到的交接包整体取摘要，供两站比对“同一份提案”。"""
        return digest(self.read_json(path))
