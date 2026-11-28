"""侧支批次：与争议批共享旧前缀、但从不同已确认父状态出发。

parent_receipts.json 中的 side-confirmed 与 X 共享第 1 步，之后执行
一条独立的已确认指令（send p r 1），形成父状态 [4,3,1]；Z 从这个
父状态起跑自己的短程序。争议台对 X/Y 的裁决不能顺手作废 Z。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List

from . import vm


@dataclass
class SideBranch:
    claim: str
    parent: str
    shared_through_step: int
    parent_state: vm.State
    program: List[vm.Instruction]
    reported: List[vm.State]
    valid_fees: List[int]
    order: List[str]

    def verify(self) -> bool:
        """侧支自证：从独立父状态重放，检查承包人申报的每一步。"""
        canonical = vm.replay(self.parent_state, self.program)
        return all(
            vm.vector(actual, self.order) == vm.vector(reported, self.order)
            for actual, reported in zip(canonical, self.reported)
        )

    def confirmed_steps(self) -> Dict[int, bool]:
        ok = self.verify()
        return {step: ok for step in range(1, len(self.program) + 1)}

    def fees(self) -> Dict[int, int]:
        return {step: fee for step, fee in enumerate(self.valid_fees, start=1)}


def load_side_branch(path: str) -> Dict[str, SideBranch]:
    import json

    with open(path, encoding="utf-8") as handle:
        doc = json.load(handle)
    order = doc["order"]
    parents = doc["parents"]
    branches: Dict[str, SideBranch] = {}
    for claim, receipt in doc["claims"].items():
        if "parent" not in receipt or receipt["parent"] == "root":
            continue
        parent = parents[receipt["parent"]]
        branches[claim] = SideBranch(
            claim=claim,
            parent=receipt["parent"],
            shared_through_step=parent["shares_with"] and parent["through_step"],
            parent_state=vm.state_from_vector(parent["state"], order),
            program=receipt["program"],
            reported=[
                vm.state_from_vector(values, order) for values in receipt["reported"]
            ],
            valid_fees=receipt["valid_fees"],
            order=list(order),
        )
    return branches
