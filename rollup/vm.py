"""离线教学汇总链的短程序虚拟机。

指令只有三种（tape.json 中的元组形式）：
  ["add",  account, amount]          具名账户余额 += amount
  ["send", src, dst, amount]         限额转移：转 min(现有余额, 请求量)
  ["half", src, dst]                 把 src 原余额向下取半转出，余额留在 dst
step 从 1 起，全程整数运算。
"""

from __future__ import annotations

import hashlib
from copy import deepcopy
from typing import Dict, List, Sequence, Tuple

Instruction = list
State = Dict[str, int]


def apply_instruction(state: State, instr: Instruction) -> State:
    """在状态副本上执行一条指令，返回新状态。绝不修改入参。"""
    next_state = deepcopy(state)
    op = instr[0]
    if op == "add":
        _, account, amount = instr
        next_state[account] = next_state.get(account, 0) + amount
    elif op == "send":
        _, src, dst, amount = instr
        moved = min(next_state.get(src, 0), amount)
        next_state[src] = next_state.get(src, 0) - moved
        next_state[dst] = next_state.get(dst, 0) + moved
    elif op == "half":
        _, src, dst = instr
        moved = next_state.get(src, 0) // 2
        next_state[src] = next_state.get(src, 0) - moved
        next_state[dst] = next_state.get(dst, 0) + moved
    else:
        raise ValueError(f"未知指令: {instr!r}")
    return next_state


def replay(
    genesis: State,
    program: Sequence[Instruction],
    through_step: int | None = None,
) -> List[State]:
    """从创世态重放，返回每一步执行后的状态列表（states[step-1] 对应 step）。"""
    if through_step is None:
        through_step = len(program)
    states: List[State] = []
    state = deepcopy(genesis)
    for instr in program[:through_step]:
        state = apply_instruction(state, instr)
        states.append(state)
    return states


def canonical_states(genesis: State, program: Sequence[Instruction]) -> List[State]:
    """诚实执行应得到的全量逐步状态。"""
    return replay(genesis, program)


def serialize_state(state: State, order: Sequence[str]) -> str:
    """按账户次序把余额序列化为英文逗号连接的十进制串。"""
    return ",".join(str(state.get(account, 0)) for account in order)


def state_commitment(state: State, order: Sequence[str]) -> str:
    """单步状态的 SHA-256 承诺。"""
    payload = serialize_state(state, order).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def vector(state: State, order: Sequence[str]) -> Tuple[int, ...]:
    return tuple(state.get(account, 0) for account in order)


def state_from_vector(values: Sequence[int], order: Sequence[str]) -> State:
    return {account: int(value) for account, value in zip(order, values)}
