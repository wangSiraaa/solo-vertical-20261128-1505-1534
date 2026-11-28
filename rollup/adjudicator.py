"""批次争议台。

两份递交物批尾相同但中途有分歧时，找到最早无法由前态及公开指令
产生的变更：从共享父状态重放指令带，逐段比对，第一个不一致的步即
分歧步，该步及其后所有步对失职方均不成立。

与争议批共用旧前缀、但基于不同父状态的另一批（侧支，如 Z）不被
顺手作废：裁决只约束同一父状态、同一指令带上的争议双方。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from . import vm
from .executor import Submission
from .storage import Clock, EconomyCounter, EconomyInquiry


@dataclass
class DivergenceWitness:
    """最早分歧的一步见证：前态 + 公开指令 + 双方各自申报的后态。"""

    step: int
    instruction: vm.Instruction
    parent_state: vm.State
    honest_state: vm.State
    faulty_state: vm.State
    honest_executor: str
    faulty_executor: str

    def explain(self, order: Sequence[str]) -> str:
        return (
            f"第 {self.step} 步指令 {self.instruction} 作用于前态 "
            f"{vm.serialize_state(self.parent_state, order)} 只能产生 "
            f"{vm.serialize_state(self.honest_state, order)}"
            f"（{self.honest_executor}），而 {self.faulty_executor} 申报 "
            f"{vm.serialize_state(self.faulty_state, order)}，无法由前态与公开指令产生。"
        )


@dataclass
class Verdict:
    batch_id: str
    parent: str
    tape: str
    order: List[str]
    honest: str
    faulty: str
    divergence_step: int
    shared_prefix_steps: List[int]
    rejected_steps: List[int]
    tail_equal: bool
    witness: DivergenceWitness
    canonical_states: List[vm.State]
    # 不受本裁决约束的侧支批次
    untouched_branches: List[str] = field(default_factory=list)
    mode: str = "immediate"
    # 离线分段裁决时只有部分步获得确认；全量重放裁决时为 None（诚实方全段确认）
    confirmed_steps: Optional[List[int]] = None

    def is_canonical(self, executor: str, step: int) -> bool:
        """该执行者该步的检查点是否被确认为规范链的一部分。"""
        if executor != self.honest:
            return False
        if self.confirmed_steps is not None:
            return step in self.confirmed_steps
        return 1 <= step <= len(self.canonical_states)

    def summary(self) -> str:
        return (
            f"批次 {self.batch_id}（父状态 {self.parent}）：最早分歧在第 "
            f"{self.divergence_step} 步，{self.honest} 诚实、{self.faulty} 失职；"
            f"共享前缀 {self.shared_prefix_steps}，"
            f"{self.faulty} 自第 {self.divergence_step} 步起的申报全部作废，"
            f"批尾相同={self.tail_equal}；侧支 {self.untouched_branches or '无'} 不受影响。"
        )


def find_divergence(
    submissions: Dict[str, Submission],
    genesis: vm.State,
    program: Sequence[vm.Instruction],
) -> Tuple[int, str, str, List[vm.State]]:
    """逐段重放，返回 (分歧步, 诚实方, 失职方, 规范逐步状态)。"""
    names = sorted(submissions)
    if len(names) != 2:
        raise ValueError("争议台只受理同批两份递交物")
    first, second = names
    order = submissions[first].order
    if submissions[first].parent != submissions[second].parent:
        raise ValueError("父状态不同的两批不能在同一争议台对质")
    canonical = vm.canonical_states(genesis, program)
    for step, expected in enumerate(canonical, start=1):
        expected_vec = vm.vector(expected, order)
        first_ok = submissions[first].vector_at(step) == expected_vec
        second_ok = submissions[second].vector_at(step) == expected_vec
        if first_ok and not second_ok:
            return step, first, second, canonical
        if second_ok and not first_ok:
            return step, second, first, canonical
        if not first_ok and not second_ok:
            raise RuntimeError(f"第 {step} 步双方都偏离规范链，无法裁决")
    raise RuntimeError("两份递交物与规范链完全一致，不存在争议")


def build_witness(
    divergence_step: int,
    honest: str,
    faulty: str,
    submissions: Dict[str, Submission],
    genesis: vm.State,
    program: Sequence[vm.Instruction],
) -> DivergenceWitness:
    if divergence_step == 1:
        parent_state = dict(genesis)
    else:
        parent_state = vm.replay(genesis, program, divergence_step - 1)[-1]
    return DivergenceWitness(
        step=divergence_step,
        instruction=program[divergence_step - 1],
        parent_state=parent_state,
        honest_state=dict(submissions[honest].checkpoints[divergence_step]),
        faulty_state=dict(submissions[faulty].checkpoints[divergence_step]),
        honest_executor=honest,
        faulty_executor=faulty,
    )


def adjudicate(
    batch_id: str,
    submissions: Dict[str, Submission],
    genesis: vm.State,
    program: Sequence[vm.Instruction],
    sibling_branches: Optional[Sequence[str]] = None,
    mode: str = "immediate",
) -> Verdict:
    divergence_step, honest, faulty, canonical = find_divergence(
        submissions, genesis, program
    )
    order = submissions[honest].order
    total = len(program)
    tail_equal = submissions[honest].vector_at(total) == submissions[faulty].vector_at(total)
    witness = build_witness(
        divergence_step, honest, faulty, submissions, genesis, program
    )
    return Verdict(
        batch_id=batch_id,
        parent=submissions[honest].parent,
        tape=submissions[honest].tape,
        order=order,
        honest=honest,
        faulty=faulty,
        divergence_step=divergence_step,
        shared_prefix_steps=list(range(1, divergence_step)),
        rejected_steps=list(range(divergence_step, total + 1)),
        tail_equal=tail_equal,
        witness=witness,
        canonical_states=canonical,
        untouched_branches=list(sibling_branches or []),
        mode=mode,
    )


def _agreed_base(
    counter: EconomyCounter,
    submissions: Dict[str, Submission],
    low: int,
    genesis: vm.State,
) -> Optional[vm.State]:
    """取锁定段左端的共同基底。

    low==0 时基底是创世态；否则双方在 low 步的具名状态都必须与各自
    封存承诺一致且彼此相同。
    """
    order = next(iter(submissions.values())).order
    if low == 0:
        return dict(genesis)
    vectors = {}
    for name, submission in submissions.items():
        state = submission.checkpoints[low]
        seal = counter.seals[name].commitments.get(low)
        if seal is None or vm.state_commitment(state, order) != seal:
            return None
        vectors[name] = vm.vector(state, order)
    if len(set(vectors.values())) != 1:
        return None
    return dict(next(iter(submissions.values())).checkpoints[low])


def adjudicate_economy(
    batch_id: str,
    submissions: Dict[str, Submission],
    genesis: vm.State,
    program: Sequence[vm.Instruction],
    counter: EconomyCounter,
    clock: Clock,
    tape_available: bool,
    sibling_branches: Optional[Sequence[str]] = None,
    step_originals: Optional[Dict[int, vm.Instruction]] = None,
) -> Tuple[Optional[Verdict], EconomyInquiry]:
    """节约柜路径：先用封存承诺做二分询问，再锁定短段重算取证。

    询问只在封存的中点/批尾承诺上进行，不需要原带；一旦分歧被夹进
    长度不超过 max_steps_replay 的短段，就停止询问并取证：
      - 原带可回访：从创世态全量重放，交与即时柜同一份正常裁决；
      - 原带消失但申请者带来锁定段每一步的指令原件：以双方在吻合
        中点处的具名状态为基底（须与封存承诺一致），对原件重放，
        交离线分段裁决（仅锁定段得到确认）；
      - 资料仍缺失：转待办，不当场裁决。
    """
    step_originals = step_originals or {}
    inquiry = counter.open_inquiry()
    sealed = sorted(counter.midpoints)
    low, high = 0, max(sealed)

    # 阶段一：承诺二分，把分歧夹进可在重算上限内解决的短段。
    while clock.within_window() and high - low > counter.max_steps_replay:
        target = (low + high + 1) // 2
        step = min((candidate for candidate in sealed if candidate > low),
                   key=lambda candidate: abs(candidate - target), default=None)
        if step is None or step >= high:
            break
        answer = counter.query_midpoint(inquiry, clock, submissions, step)
        if inquiry.backlogged:
            return None, inquiry
        if answer.matching:
            low = step
        else:
            high = step

    if high - low > counter.max_steps_replay:
        inquiry.backlogged = True
        inquiry.reason = "三次询问内未能把分歧夹进可重算短段"
        return None, inquiry

    order = next(iter(submissions.values())).order
    divergence_step: Optional[int] = None
    honest = faulty = ""

    if tape_available:
        # 阶段二（在线）：从创世态重放，逐段找出最早分歧。
        canonical = vm.canonical_states(genesis, program)
        for step in range(low + 1, high + 1):
            expected_vec = vm.vector(canonical[step - 1], order)
            ok = {
                name: submission.vector_at(step) == expected_vec
                for name, submission in submissions.items()
            }
            if all(ok.values()):
                continue
            if not any(ok.values()):
                inquiry.backlogged = True
                inquiry.reason = f"重算后第 {step} 步双方均不成立"
                return None, inquiry
            divergence_step = step
            honest = next(name for name, good in ok.items() if good)
            faulty = next(name for name, good in ok.items() if not good)
            break
        if divergence_step is None:
            inquiry.backlogged = True
            inquiry.reason = "锁定短段内未发现分歧"
            return None, inquiry
        counter.replay_locked_segment(genesis, program, low, divergence_step)
        verdict = adjudicate(
            batch_id, submissions, genesis, program,
            sibling_branches=sibling_branches, mode="economy",
        )
        return verdict, inquiry

    # 阶段二（离线）：原带消失，只能依靠申请者带来的步骤指令原件。
    needed = set(range(low + 1, high + 1))
    if not needed.issubset(step_originals):
        inquiry.backlogged = True
        inquiry.reason = (
            f"step {sorted(needed)} 的原件缺失（原带已离线），转待办"
        )
        return None, inquiry
    tampered = [
        step for step in sorted(needed)
        if not counter.verify_original(step, step_originals[step])
    ]
    if tampered:
        inquiry.backlogged = True
        inquiry.reason = f"step {tampered} 的原件与签存指令片头不符，拒绝离线裁决"
        return None, inquiry
    base = _agreed_base(counter, submissions, low, genesis)
    if base is None:
        inquiry.backlogged = True
        inquiry.reason = "离线重放缺少经封存承诺背书的共同基底，转待办"
        return None, inquiry

    state = base
    parent_state = dict(base)
    for step in range(low + 1, high + 1):
        parent_state = dict(state)
        state = vm.apply_instruction(state, step_originals[step])
        expected_vec = vm.vector(state, order)
        ok = {
            name: submission.vector_at(step) == expected_vec
            for name, submission in submissions.items()
        }
        if all(ok.values()):
            continue
        if not any(ok.values()):
            inquiry.backlogged = True
            inquiry.reason = f"按原件重放后第 {step} 步双方均不成立"
            return None, inquiry
        divergence_step = step
        honest = next(name for name, good in ok.items() if good)
        faulty = next(name for name, good in ok.items() if not good)
        break

    if divergence_step is None:
        inquiry.backlogged = True
        inquiry.reason = "锁定短段内未发现分歧"
        return None, inquiry

    witness = _offline_witness(
        divergence_step, honest, faulty, submissions, parent_state,
        step_originals[divergence_step],
    )
    verdict = Verdict(
        batch_id=batch_id,
        parent=submissions[honest].parent,
        tape=submissions[honest].tape,
        order=order,
        honest=honest,
        faulty=faulty,
        divergence_step=divergence_step,
        shared_prefix_steps=list(range(1, divergence_step)),
        rejected_steps=list(range(divergence_step, len(program) + 1)),
        tail_equal=(
            submissions[honest].vector_at(len(program))
            == submissions[faulty].vector_at(len(program))
        ),
        witness=witness,
        canonical_states=vm.canonical_states(genesis, program),
        untouched_branches=list(sibling_branches or []),
        mode="economy-offline",
        # 离线只确认：经承诺背书的共享前缀 + 原件重放覆盖到的锁定段。
        confirmed_steps=list(range(1, high + 1)),
    )
    return verdict, inquiry


def _offline_witness(
    divergence_step: int,
    honest: str,
    faulty: str,
    submissions: Dict[str, Submission],
    base_state: vm.State,
    instruction: vm.Instruction,
) -> DivergenceWitness:
    honest_state = dict(submissions[honest].checkpoints[divergence_step])
    faulty_state = dict(submissions[faulty].checkpoints[divergence_step])
    return DivergenceWitness(
        step=divergence_step,
        instruction=instruction,
        parent_state=dict(base_state),
        honest_state=honest_state,
        faulty_state=faulty_state,
        honest_executor=honest,
        faulty_executor=faulty,
    )
