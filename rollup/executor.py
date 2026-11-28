"""执行者递交物：逐步检查点与按段费用申报。

执行者各自从同一父状态与公开指令带出发，递交每步结束时的具名账户余额，
以及每一段（一步为一段）申报的计费工作量。检查点可全量托管，也可只封存
中点与批尾的承诺。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Dict, List, Sequence

from . import vm


@dataclass
class Submission:
    executor: str
    parent: str
    tape: str
    order: List[str]
    # step -> 该步结束后的状态（具名账户余额）
    checkpoints: Dict[int, vm.State] = field(default_factory=dict)
    # step -> 申报的计费工作量
    fee_claims: Dict[int, int] = field(default_factory=dict)

    @property
    def steps(self) -> List[int]:
        return sorted(self.checkpoints)

    def tail(self) -> vm.State:
        return self.checkpoints[max(self.checkpoints)]

    def commitment_at(self, step: int) -> str:
        return vm.state_commitment(self.checkpoints[step], self.order)

    def vector_at(self, step: int):
        return vm.vector(self.checkpoints[step], self.order)


def submission_from_claims(
    executor: str,
    parent: str,
    tape: str,
    order: Sequence[str],
    claimed_states: Sequence[Sequence[int]],
    valid_fees: Sequence[int],
) -> Submission:
    """把 fixtures 里的 claims 数组与 valid_fees 装成递交物。"""
    checkpoints = {
        step: vm.state_from_vector(values, order)
        for step, values in enumerate(claimed_states, start=1)
    }
    fee_claims = {step: int(fee) for step, fee in enumerate(valid_fees, start=1)}
    return Submission(
        executor=executor,
        parent=parent,
        tape=tape,
        order=list(order),
        checkpoints=checkpoints,
        fee_claims=fee_claims,
    )


def load_claims(path: str, parent_receipts: dict, tape: dict) -> Dict[str, Submission]:
    """读取 claims.json 与 parent_receipts.json，组装 X、Y 的递交物。"""
    with open(path, encoding="utf-8") as handle:
        claims_doc = json.load(handle)
    order = claims_doc["order"]
    fees = tape["valid_fees"]
    submissions: Dict[str, Submission] = {}
    for executor in ("X", "Y"):
        receipt = parent_receipts["claims"][executor]
        submissions[executor] = submission_from_claims(
            executor,
            parent=receipt["parent"],
            tape=receipt["tape"],
            order=order,
            claimed_states=claims_doc[executor],
            valid_fees=fees,
        )
    return submissions
