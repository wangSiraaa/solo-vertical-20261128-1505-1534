"""两种托管柜与受理申诉。

即时柜（immediate）：按实际托管的每个账户余额、每步版本收存储款；
源带离线时也能用此前签存的指令片头当场核对具名一步；存储款不足的
低费托管单一律不接。

节约柜（economy）：只封存中点和批尾承诺；原带可回访的询问窗口内最多
问三次，对锁定的短段重算并提交最早分歧的见证；须遵守返件时限，
窗外资料缺失的申诉转待办，而不是当场裁决。

资料齐备时两柜交同一份正常裁决（见 adjudicator.Verdict）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence

from . import vm
from .executor import Submission


class StorageCreditTooLow(RuntimeError):
    """低费托管单：存储款不足以覆盖客户选择的托管形态。"""


@dataclass
class Clock:
    """询问窗口的回合钟，用于返件时限。"""

    query_budget: int
    deadline_per_query: int = 1
    now: int = 0
    queries_used: int = 0

    def within_window(self) -> bool:
        return self.queries_used < self.query_budget

    def tick(self) -> int:
        self.now += 1
        return self.now

    def on_time(self, responded_at: int, asked_at: int) -> bool:
        return responded_at - asked_at <= self.deadline_per_query


@dataclass
class HostedHistory:
    """即时柜签存的一份全量历史：逐步状态 + 已接纳的指令片头。"""

    executor: str
    order: List[str]
    states: Dict[int, vm.State]
    program: List[vm.Instruction]
    cells: int

    def named_step(self, step: int) -> vm.State:
        return self.states[step]

    def verify_named_step(self, step: int) -> bool:
        """源带离线时的当场核对：用签存的指令片头从前态重算这一步。"""
        if step <= 1:
            return True  # 第 1 步由创世态直接派生，无更早前态可查
        prior = self.states[step - 1]
        expected = vm.apply_instruction(prior, self.program[step - 1])
        return vm.vector(expected, self.order) == vm.vector(self.states[step], self.order)


class ImmediateCounter:
    """全量托管即时柜。"""

    def __init__(self, balance_cell_fee: int = 1):
        self.balance_cell_fee = balance_cell_fee
        self.hosted: Dict[str, HostedHistory] = {}
        self.rejected: List[str] = []

    def required_credit(self, accounts: int, steps: int) -> int:
        return accounts * steps * self.balance_cell_fee

    def admit(
        self,
        submission: Submission,
        program: Sequence[vm.Instruction],
        storage_credit: int,
    ) -> HostedHistory:
        steps = len(submission.checkpoints)
        cells = len(submission.order) * steps
        required = cells * self.balance_cell_fee
        if storage_credit < required:
            self.rejected.append(submission.executor)
            raise StorageCreditTooLow(
                f"{submission.executor} 存储款 {storage_credit} < 全量托管所需 {required}"
            )
        history = HostedHistory(
            executor=submission.executor,
            order=list(submission.order),
            states=dict(submission.checkpoints),
            program=list(program),
            cells=cells,
        )
        self.hosted[submission.executor] = history
        return history

    def answer_named_step(self, executor: str, step: int) -> Dict[str, int]:
        """源带离线也能答：直接读签存的那一步版本，并用片头当场自证。"""
        history = self.hosted[executor]
        if not history.verify_named_step(step):
            raise RuntimeError(f"{executor} 第 {step} 步未通过当场核对")
        return dict(history.named_step(step))


@dataclass
class CommitmentSeal:
    """节约柜为一份递交物封存的承诺。"""

    executor: str
    order: List[str]
    steps: List[int]
    commitments: Dict[int, str]


@dataclass
class EconomyAnswer:
    """一次中点询问的返件。"""

    asked_at: int
    responded_at: int
    step: int
    on_time: bool
    matching: Optional[bool]


@dataclass
class EconomyInquiry:
    """节约柜一次申诉的完整询问记录。"""

    sealed_steps: List[int]
    answers: List[EconomyAnswer] = field(default_factory=list)
    queries_used: int = 0
    backlogged: bool = False
    reason: Optional[str] = None


class EconomyCounter:
    """只存承诺的节约柜。

    接纳托管单时可一并签存公开指令带的片头（哈希即可，不留全量状态），
    离线重放时用来核对申请者现场带来的步骤原件是否被调包。
    """

    def __init__(
        self,
        midpoints: Sequence[int],
        commitment_fee: int = 1,
        max_steps_replay: int = 2,
        accepted_program: Optional[Sequence[vm.Instruction]] = None,
    ):
        self.midpoints = list(midpoints)
        self.commitment_fee = commitment_fee
        self.max_steps_replay = max_steps_replay
        self.seals: Dict[str, CommitmentSeal] = {}
        self.rejected: List[str] = []
        # 已接纳并签存的指令片头：step -> 指令，用于离线核原件。
        self.accepted_program: Dict[int, vm.Instruction] = (
            {step: list(instr) for step, instr in enumerate(accepted_program or [], start=1)}
        )

    def verify_original(self, step: int, original: vm.Instruction) -> bool:
        """原件与此前签存的指令片头一致才接受；无片头可依时不拦。"""
        accepted = self.accepted_program.get(step)
        if accepted is None:
            return True
        return list(original) == list(accepted)

    def required_credit(self) -> int:
        return len(self.midpoints) * self.commitment_fee

    def admit(
        self,
        submission: Submission,
        storage_credit: int,
    ) -> CommitmentSeal:
        required = self.required_credit()
        if storage_credit < required:
            self.rejected.append(submission.executor)
            raise StorageCreditTooLow(
                f"{submission.executor} 存储款 {storage_credit} < 承诺托管所需 {required}"
            )
        missing = [step for step in self.midpoints if step not in submission.checkpoints]
        if missing:
            raise RuntimeError(f"{submission.executor} 缺少封存步 {missing}")
        seal = CommitmentSeal(
            executor=submission.executor,
            order=list(submission.order),
            steps=list(self.midpoints),
            commitments={
                step: submission.commitment_at(step) for step in self.midpoints
            },
        )
        self.seals[submission.executor] = seal
        return seal

    def open_inquiry(self) -> EconomyInquiry:
        return EconomyInquiry(sealed_steps=list(self.midpoints))

    def query_midpoint(
        self,
        inquiry: EconomyInquiry,
        clock: Clock,
        submissions: Dict[str, Submission],
        step: int,
        respond: Optional[Callable[[str, int], Optional[vm.State]]] = None,
    ) -> EconomyAnswer:
        """询问双方在某一步的承诺是否一致。

        封存承诺在本地，比对承诺不需要原带；原带或步骤原件只在随后的
        锁定短段重算阶段才需要。超时或一方拒返按待办处理。
        """
        if inquiry.queries_used >= clock.query_budget:
            inquiry.backlogged = True
            inquiry.reason = "询问次数用尽"
            raise RuntimeError(inquiry.reason)
        asked_at = clock.now
        clock.tick()
        inquiry.queries_used += 1
        clock.queries_used = inquiry.queries_used

        responded_at = clock.now
        clock.tick()
        on_time = clock.on_time(responded_at, asked_at)
        if not on_time:
            inquiry.backlogged = True
            inquiry.reason = f"第 {step} 步返件超时"
            return EconomyAnswer(asked_at, responded_at, step, False, None)

        values = []
        for executor, submission in submissions.items():
            if respond is not None:
                state = respond(executor, step)
                if state is None:
                    inquiry.backlogged = True
                    inquiry.reason = f"{executor} 未在时限内返件"
                    return EconomyAnswer(asked_at, responded_at, step, False, None)
            else:
                state = submission.checkpoints[step]
            values.append(vm.state_commitment(state, submission.order))
        answer = EconomyAnswer(asked_at, responded_at, step, True, values[0] == values[1])
        inquiry.answers.append(answer)
        return answer

    def replay_locked_segment(
        self,
        genesis: vm.State,
        program: Sequence[vm.Instruction],
        left_step: int,
        divergence_step: int,
    ) -> List[vm.State]:
        """对锁定的短段（不超过 max_steps_replay 步）从原带重算。"""
        span = divergence_step - left_step
        if span > self.max_steps_replay:
            raise RuntimeError(
                f"锁定段长 {span} 超过重算上限 {self.max_steps_replay}"
            )
        if left_step == 0:
            base = genesis
        else:
            base = vm.replay(genesis, program, left_step)[-1]
        return vm.replay(base, program[left_step:divergence_step])
