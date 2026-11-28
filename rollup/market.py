"""计算市场的逐段结算。

结算员只有在拿到争议裁决后才拆开独立提供的报价（jobs.csv 单价）、
接力合同（jobs.csv 的 from_step/to_step 接力位置）和两个承包人真实
开工的段号（claims 的逐步检查点）。

每一段（一步为一段）按三种归属拆开：
  valid_prefix  已做且可用的公共前缀（含分歧后诚实方独立完成的规范段）：
                从所属父状态出发确实履行，且检查点被裁决确认为规范链，
                按合同单价付费；
  wrong_parent  因错误父态/错误中间态而重做的部分：失职方申报，
                客户不付费，其工作量计入承包人自担重做，预付款退回；
  solo_branch   另一分支基于不同已确认父状态自行跑过的费用：
                与争议批隔离，按该分支自己的报价与有效工作量结算。

客户预付款只为真正获确认的计算段托管；未确认段的预付款原路退回。
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence

from .adjudicator import Verdict
from .executor import Submission


@dataclass
class Job:
    provider: str
    claim: str
    from_step: int
    to_step: int
    unit_price: int

    def segments(self) -> List[int]:
        return list(range(self.from_step, self.to_step + 1))


@dataclass
class SegmentLine:
    provider: str
    claim: str
    step: int
    category: str          # valid_prefix | wrong_parent | solo_branch
    work_units: int
    unit_price: int
    amount: int
    prepaid: int
    note: str = ""

    def as_row(self) -> dict:
        return {
            "provider": self.provider,
            "claim": self.claim,
            "step": self.step,
            "category": self.category,
            "work_units": self.work_units,
            "unit_price": self.unit_price,
            "amount": self.amount,
            "prepaid": self.prepaid,
            "note": self.note,
        }


@dataclass
class Settlement:
    lines: List[SegmentLine] = field(default_factory=list)
    paid_by_customer: int = 0
    prepaid_total: int = 0
    prepaid_unconfirmed_refund: int = 0
    redo_borne_by_contractor: int = 0

    def for_provider(self, provider: str) -> List[SegmentLine]:
        return [line for line in self.lines if line.provider == provider]

    def totals_by_provider(self) -> Dict[str, int]:
        totals: Dict[str, int] = {}
        for line in self.lines:
            totals[line.provider] = totals.get(line.provider, 0) + line.amount
        return totals

    def as_rows(self) -> List[dict]:
        return [line.as_row() for line in self.lines]


def load_jobs(path: str) -> List[Job]:
    jobs: List[Job] = []
    with open(path, encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            jobs.append(
                Job(
                    provider=row["provider"],
                    claim=row["claim"],
                    from_step=int(row["from_step"]),
                    to_step=int(row["to_step"]),
                    unit_price=int(row["unit_price"]),
                )
            )
    return jobs


def settle(
    jobs: Sequence[Job],
    submissions: Dict[str, Submission],
    verdict: Verdict,
    branch_confirmed: Optional[Dict[str, Dict[int, bool]]] = None,
    branch_fees: Optional[Dict[str, Dict[int, int]]] = None,
) -> Settlement:
    """按裁决与接力合同逐段出结算件。

    branch_confirmed: 侧支 claim（如 Z）-> 段号 -> 是否经独立父状态确认。
    branch_fees:      侧支 claim -> 段号 -> 该段有效计费工作量。
    """
    branch_confirmed = branch_confirmed or {}
    branch_fees = branch_fees or {}
    settlement = Settlement()

    for job in jobs:
        submission = submissions.get(job.claim)
        for step in job.segments():
            if job.claim in branch_confirmed:
                # 侧支：不同父状态上的另一分支，自行跑过的费用单独结算。
                units = branch_fees.get(job.claim, {}).get(step, 0)
                prepaid = units * job.unit_price
                confirmed = branch_confirmed[job.claim].get(step, False)
                if confirmed:
                    settlement.lines.append(
                        SegmentLine(
                            job.provider, job.claim, step, "solo_branch",
                            units, job.unit_price, prepaid, prepaid,
                            note="基于独立已确认父状态，隔离于争议批",
                        )
                    )
                else:
                    settlement.prepaid_unconfirmed_refund += prepaid
                settlement.prepaid_total += prepaid
                continue

            if submission is None:
                continue

            units = submission.fee_claims.get(step, 0)
            prepaid = units * job.unit_price
            settlement.prepaid_total += prepaid

            if verdict.is_canonical(job.claim, step):
                note = (
                    "共享前缀内的有效工作"
                    if step <= verdict.divergence_step - 1
                    else "分歧后由诚实方独立完成的规范段"
                )
                settlement.lines.append(
                    SegmentLine(
                        job.provider, job.claim, step, "valid_prefix",
                        units, job.unit_price, prepaid, prepaid, note=note,
                    )
                )
            else:
                # 失职方在分歧步及之后的申报：错误父态上的重做，客户不付。
                settlement.lines.append(
                    SegmentLine(
                        job.provider, job.claim, step, "wrong_parent",
                        units, job.unit_price, 0, prepaid,
                        note="错误父态/中间态导致的重做，承包人自担",
                    )
                )
                settlement.redo_borne_by_contractor += prepaid
                settlement.prepaid_unconfirmed_refund += prepaid

    settlement.paid_by_customer = sum(line.amount for line in settlement.lines)
    # 对账恒等式：预付款总额 = 已付 + 退回。
    assert (
        settlement.prepaid_total
        == settlement.paid_by_customer + settlement.prepaid_unconfirmed_refund
    )
    return settlement
