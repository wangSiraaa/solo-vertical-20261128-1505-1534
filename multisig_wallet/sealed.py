"""路线一：封存整批。

第一份批准时：

1. 重核前置条件（提案创建高度的状态摘要仍吻合）；
2. 封存整批操作序列（seal 哈希），之后任何人改动一个数字都会断封；
3. 冻结立即支付所需预算；
4. 锁定第一份批准时的政策版本——之后中途换成员、改阈值都不影响本批。

到齐锁定政策的权重阈值后，可离线导出交接包给操作员；操作员在另一台
工作站独立验封、验确认链与 HMAC 标签、重核前置条件，再原样落链。
批号是幂等键，前置条件不满足时整批不落账、可原样重试。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .canonical import short
from .ledger import Ledger
from .models import Confirmation, Proposal, ops_from_tuples
from .policy import PolicyBook, Policy
from .signing import KeyStore, seal_message

GENESIS_PREV = "0" * 64


class RetryableError(RuntimeError):
    """前置条件等可恢复失败：整批未动账，用同一批号稍后重试。"""


@dataclass
class SealedBatch:
    proposal: Proposal
    seal: str
    locked_policy: str
    frozen_need: dict[str, int]
    confirmations: list[Confirmation] = field(default_factory=list)
    members_seen: set[str] = field(default_factory=set)

    def weight_collected(self, book: PolicyBook) -> int:
        locked = book.get(self.locked_policy)
        return sum(
            locked.weight_of(c.member)
            for c in self.confirmations
            if locked.is_member(c.member)
        )

    def reached_quorum(self, book: PolicyBook) -> bool:
        locked = book.get(self.locked_policy)
        return self.weight_collected(book) >= locked.quorum


class SealedRoute:
    def __init__(self, book: PolicyBook, ledger: Ledger, keys: KeyStore):
        self.book = book
        self.ledger = ledger
        self.keys = keys
        self.batches: dict[str, SealedBatch] = {}

    # ---- 批准 -----------------------------------------------------------

    def confirm(
        self,
        proposal: Proposal,
        member: str,
        height: int,
        first_seal: bool = False,
    ) -> Confirmation:
        seal = proposal.seal_hash()
        batch = self.batches.get(proposal.batch)

        sign_policy = self.book.at(height)
        if batch is None:
            if not first_seal:
                # 陌生工作站不能把旧提案当成自己的新批次首签，
                # 必须先 receive_draft 接力（中途换成员的站点由此被挡住）
                raise PermissionError(
                    f"批号 {proposal.batch} 在本站不存在：请先接收封存草稿"
                    "接力，不能由新成员重新首签"
                )
            # 第一份批准：封存 + 冻结 + 锁政策。
            # 前置条件只在此处与执行处核验；冻结之后状态哈希合法变化，
            # 后续确认只认封存哈希与成员资格。
            if proposal.precondition != self.ledger.state_hash():
                raise RetryableError(
                    f"批号 {proposal.batch} 前置条件不吻合："
                    f"提案 {short(proposal.precondition)} vs "
                    f"当前 {short(self.ledger.state_hash())}，请刷新后用同批号重试"
                )
            need = self.ledger.freeze_budget(proposal.batch, proposal.ops)
            batch = SealedBatch(
                proposal=proposal,
                seal=seal,
                locked_policy=sign_policy.version,
                frozen_need=need,
            )
            self.batches[proposal.batch] = batch
        else:
            if batch.seal != seal:
                raise ValueError(
                    f"批号 {proposal.batch} 的操作序列与封存哈希不一致，"
                    "整批封存后不得改动"
                )

        locked = self.book.get(batch.locked_policy)
        if not locked.is_member(member):
            raise PermissionError(
                f"{member} 不在封存时政策 {batch.locked_policy} 的成员名册内，"
                "中途更换的成员不能追认已封存批次"
            )
        if member in batch.members_seen:
            raise ValueError(f"{member} 已批准过批号 {proposal.batch}")

        prev = batch.confirmations[-1].hash() if batch.confirmations else GENESIS_PREV
        tag = self.keys.sign(member, seal_message(seal, sign_policy.version, self.book))
        rec = Confirmation(
            height=height,
            member=member,
            batch=proposal.batch,
            policy=sign_policy.version,
            seal=seal,
            tag=tag,
            prev_hash=prev,
            weight=locked.weight_of(member),
        )
        batch.confirmations.append(rec)
        batch.members_seen.add(member)
        return rec

    # ---- 跨站接力：导入前序确认 ------------------------------------------

    def import_confirmation(self, record: dict[str, Any]) -> Confirmation:
        """把另一工作站出具的确认导入本站（验签、验封存、接链）。"""
        rec = Confirmation(
            height=record["height"],
            member=record["member"],
            batch=record["batch"],
            policy=record["policy"],
            seal=record["seal"],
            tag=record["tag"],
            prev_hash=record["prev_hash"],
            weight=record["weight"],
        )
        batch = self.batches.get(rec.batch)
        if batch is None:
            raise PermissionError(
                f"本站没有批号 {rec.batch} 的封存批次，无法导入确认；"
                "请先导入封存包草稿"
            )
        if rec.seal != batch.seal:
            raise ValueError("导入确认绑定的封存哈希与本站批次不符")
        prev = batch.confirmations[-1].hash() if batch.confirmations else GENESIS_PREV
        if rec.prev_hash != prev:
            raise ValueError(f"导入的确认链在 {rec.member} 处接不上")
        if not self.keys.verify(
            rec.member, seal_message(rec.seal, rec.policy, self.book), rec.tag
        ):
            raise PermissionError(f"{rec.member} 的确认标签验不过")
        if rec.member in batch.members_seen:
            raise ValueError(f"{rec.member} 已在本站确认过")
        locked = self.book.get(batch.locked_policy)
        if not locked.is_member(rec.member):
            raise PermissionError(
                f"{rec.member} 不在封存政策 {batch.locked_policy} 名册内"
            )
        batch.confirmations.append(rec)
        batch.members_seen.add(rec.member)
        return rec

    def seed_from_draft(self, draft: dict[str, Any]) -> SealedBatch:
        """从首站的封存包草稿在本站建立同一批次（含首份确认）。

        两台工作站对同一条链是同一视图：首站的冻结已发生在链上，
        本站只读取 frozen_need 作为批次元数据，不重复冻结。
        """
        proposal = Proposal(
            batch=draft["proposal"]["batch"],
            created_height=draft["proposal"]["at"],
            ops=ops_from_tuples(draft["proposal"]["ops"]),
            precondition=draft["proposal"]["precondition"],
            required_policy=draft["locked_policy"],
        )
        if proposal.seal_hash() != draft["seal"]:
            raise ValueError("草稿封存哈希不符")
        batch = SealedBatch(
            proposal=proposal,
            seal=draft["seal"],
            locked_policy=draft["locked_policy"],
            frozen_need=dict(draft["frozen_need"]),
        )
        self.batches[proposal.batch] = batch
        for row in draft["confirmations"]:
            # 名册/标签/链接检查在 import_confirmation 内逐条生效
            self.import_confirmation(row)
        return batch

    # ---- 验包（操作员工作站独立使用） ------------------------------------

    def verify_bundle(self, bundle: dict[str, Any]) -> SealedBatch:
        """独立验证离线交接包，返回内存中的封存批次。"""
        if bundle["kind"] != "sealed-bundle":
            raise ValueError("不是封存整批交接包")
        proposal = Proposal(
            batch=bundle["proposal"]["batch"],
            created_height=bundle["proposal"]["at"],
            ops=ops_from_tuples(bundle["proposal"]["ops"]),
            precondition=bundle["proposal"]["precondition"],
            required_policy=bundle["locked_policy"],
        )
        if proposal.seal_hash() != bundle["seal"]:
            raise ValueError("封存哈希与提案体不符，包被篡改")

        locked = self.book.get(bundle["locked_policy"])
        prev = GENESIS_PREV
        seen: set[str] = set()
        confs: list[Confirmation] = []
        for row in bundle["confirmations"]:
            rec = Confirmation(
                height=row["height"],
                member=row["member"],
                batch=row["batch"],
                policy=row["policy"],
                seal=row["seal"],
                tag=row["tag"],
                prev_hash=row["prev_hash"],
                weight=row["weight"],
            )
            if rec.seal != bundle["seal"]:
                raise ValueError(f"确认 {rec.member} 绑定的封存哈希不符")
            if rec.prev_hash != prev:
                raise ValueError(f"确认链在 {rec.member} 处断裂")
            if not self.keys.verify(
                rec.member,
                seal_message(rec.seal, rec.policy, self.book),
                rec.tag,
            ):
                raise PermissionError(f"{rec.member} 的确认标签验不过")
            if rec.member in seen:
                raise ValueError(f"{rec.member} 重复确认")
            seen.add(rec.member)
            prev = rec.hash()
            confs.append(rec)

        weight = sum(
            locked.weight_of(c.member) for c in confs if locked.is_member(c.member)
        )
        if weight < locked.quorum:
            raise PermissionError(
                f"权重 {weight} 未达封存政策 {locked.version} 的阈值 {locked.quorum}"
            )
        return SealedBatch(
            proposal=proposal,
            seal=bundle["seal"],
            locked_policy=locked.version,
            frozen_need=dict(bundle["frozen_need"]),
            confirmations=confs,
            members_seen=seen,
        )

    # ---- 离线交接 -------------------------------------------------------

    def export_bundle(self, batch_id: str, path: str | Path) -> Path:
        batch = self.batches[batch_id]
        if not batch.reached_quorum(self.book):
            raise PermissionError("同意未到齐，不能导出执行包")
        bundle = {
            "kind": "sealed-bundle",
            "proposal": batch.proposal.body(),
            "seal": batch.seal,
            "locked_policy": batch.locked_policy,
            "frozen_need": batch.frozen_need,
            "confirmations": [c.record() for c in batch.confirmations],
            "exported_at_height": self.ledger.height,
        }
        path = Path(path)
        path.write_text(
            json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return path

    # ---- 执行 -----------------------------------------------------------

    def execute_local(self, batch_id: str, height: int):
        """发起方工作站直接执行（联网场景）。"""
        batch = self.batches[batch_id]
        return self._execute(batch, height)

    def execute_bundle(self, bundle_path: str | Path, height: int):
        """操作员工作站验离线包后执行。"""
        bundle = json.loads(Path(bundle_path).read_text(encoding="utf-8"))
        batch = self.verify_bundle(bundle)
        # 同链视图下冻结已在首站发生；离线操作员若面对独立账本，
        # 应先重放至同一状态摘要，这里不重复加冻结，执行时按 frozen_need 释放
        return self._execute(batch, height)

    def _execute(self, batch: SealedBatch, height: int):
        if batch.proposal.batch in self.ledger.receipts:
            return self.ledger.receipts[batch.proposal.batch]  # 幂等重试
        if not batch.reached_quorum(self.book):
            locked = self.book.get(batch.locked_policy)
            raise PermissionError(
                f"权重 {batch.weight_collected(self.book)} "
                f"< 阈值 {locked.quorum}"
            )
        if height < batch.confirmations[-1].height:
            raise ValueError("执行高度不能早于最后一份确认")
        if self.ledger.height < height:
            while self.ledger.height < height:
                self.ledger.tick()
        if batch.proposal.precondition != self.ledger.state_hash():
            raise RetryableError(
                f"批号 {batch.proposal.batch} 执行时前置条件漂移，"
                "整批未动账，可刷新后用同批号重试"
            )
        return self.ledger.apply_batch(
            batch=batch.proposal.batch,
            ops=batch.proposal.ops,
            policy=batch.locked_policy,
            source="sealed",
            seal=batch.seal,
            unfreeze=dict(batch.frozen_need),
        )

    # ---- 预览 -----------------------------------------------------------

    def preview(self, batch_id: str) -> dict[str, Any]:
        batch = self.batches[batch_id]
        locked: Policy = self.book.get(batch.locked_policy)
        return {
            "batch": batch_id,
            "route": "sealed",
            "seal": short(batch.seal),
            "locked_policy": locked.version,
            "quorum": locked.quorum,
            "weight_collected": batch.weight_collected(self.book),
            "consents": [
                {
                    "member": c.member,
                    "height": c.height,
                    "signed_under": c.policy,
                    "weight_in_locked_policy": c.weight,
                    "drift": c.policy != locked.version,
                }
                for c in batch.confirmations
            ],
            "frozen_need": dict(batch.frozen_need),
            "final_ops_if_executed": [
                op.to_tuple() for op in batch.proposal.ops
            ],
        }
