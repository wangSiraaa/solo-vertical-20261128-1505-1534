"""三个可逐张重放的场景。

normal      正常两轮换届：注册、增权、换代、退出四类前置记录全部按期落块，
            新人在 r1、r2 两轮分别实际启用；C1 经两轮门槛后确认。
short_block 缩短一个早班块，r2 的增权表项装不进去而顺延到 r3；按 r2 实际
            有效名单重算门槛后，原票面权重不再够数，C2 达不到门槛。
vote_moved  还原区块（与 normal 同链同名单），只把一张子点选票从主支 C2
            移到同高度另一父支 C2'；两支票数（权重和）相同，但 C1 的直接
            子点 C2 缺票，父点仍不能确认——确认看的是同一父支的直接子点。
"""

from __future__ import annotations

from dataclasses import dataclass

from . import round_end
from .node import BlockOnlyNode
from .packer import Packer
from .records import delta, exit_, reg, rotate
from .vote import Checkpoint, Vote, VotingBooth

NORMAL_CAPACITY = 200          # 字节：正常每块编码上限
SHORT_CAPACITY = 135           # 字节：故障注入时 h7 早班块的临时上限
LAST_ROUND = 3


@dataclass
class ScenarioResult:
    name: str
    packer: Packer
    node: BlockOnlyNode
    booth: VotingBooth
    checkpoints: list[Checkpoint]
    votes: list[Vote]
    raw_blocks: list[bytes]
    confirmations: dict
    rosters_match: dict
    description: str


def _build_chain(short_block: bool) -> Packer:
    short_blocks = {7: SHORT_CAPACITY} if short_block else {}
    packer = Packer(LAST_ROUND, NORMAL_CAPACITY, short_blocks)

    # ---- r1 生效：创始成员 + 第一批新人（注册即第一代）----
    packer.submit(reg("alice", 20), target_round=1)
    packer.submit(reg("bob", 15), target_round=1)
    packer.submit(reg("carol", 25), target_round=1)

    # ---- r2 生效：新人 dave 实际启用；bob 换代；alice 增权（FIFO 末位，
    #      缩短早班块时恰好被挤出而顺延）----
    packer.submit(reg("dave", 12), target_round=2)
    packer.submit(rotate("bob", old_gen=1, new_gen=2), target_round=2)
    packer.submit(delta("alice", amount=10, gen=1), target_round=2)

    # ---- r3 生效：carol 退出（退出前置：注册项已落定且代数一致）----
    packer.submit(exit_("carol", gen=1), target_round=3)

    packer.run()
    return packer


def _checkpoints() -> list[Checkpoint]:
    """C1 是 r1 末的父检查点；r2 末同高度出现两个分叉子支 C2 / C2'。"""
    return [
        Checkpoint("C0", 1, round_end(1) - 5, None),       # 根，不参与确认
        Checkpoint("C1", 1, round_end(1), "C0"),
        Checkpoint("C2", 2, round_end(2), "C1"),           # 主支直接子点
        Checkpoint("C2p", 2, round_end(2), "C1p"),         # 另一父支
        Checkpoint("C1p", 1, round_end(1), "C0"),          # 竞争父点
        Checkpoint("C3", 3, round_end(3), "C2"),
    ]


def _normal_votes() -> list[Vote]:
    votes = []
    # ---- r1：C1 达到 40/60 门槛；竞争父点 C1p 只有 15，达不到 ----
    votes += [
        Vote("C1", 1, "alice", 1, 20),
        Vote("C1", 1, "carol", 1, 25),
        Vote("C1p", 1, "bob", 1, 15),
    ]
    # ---- r2：主支 C2 收到 57，达到 82 权重下的门槛 ceil(164/3)=55，C1 确认 ----
    votes += [
        Vote("C2", 2, "alice", 1, 30),   # 增权后名单权重 30
        Vote("C2", 2, "bob", 2, 15),     # 换代后必须用第 2 代票面
        Vote("C2", 2, "dave", 1, 12),    # r2 新人首投
        Vote("C2p", 2, "carol", 1, 25),  # 竞争支永远凑不齐
    ]
    # ---- 演示验票规则的无效票（均被拒收，不影响门槛）----
    votes += [
        Vote("C2", 2, "bob", 1, 15),     # 换代前的旧代数票
        Vote("C2", 2, "carol", 9, 25),   # 不存在的代数
        Vote("C3", 3, "carol", 1, 25),   # carol 已在 r3 退出
        Vote("C3", 3, "erin", 1, 10),    # 从未注册的投票人
    ]
    return votes


def _short_block_votes() -> list[Vote]:
    """增权延期后 alice 在 r2 仍只有 20，票面 30 与名单不符，按 20 计票。"""
    votes = []
    votes += [
        Vote("C1", 1, "alice", 1, 20),
        Vote("C1", 1, "carol", 1, 25),
        Vote("C1p", 1, "bob", 1, 15),
    ]
    # 与 normal 完全相同的票面，但 r2 实际名单总权重 72、门槛 48；
    # alice 按名单 20 计票后三支合计 47，原票面不再够数
    votes += [
        Vote("C2", 2, "alice", 1, 30),
        Vote("C2", 2, "bob", 2, 15),
        Vote("C2", 2, "dave", 1, 12),
        Vote("C2p", 2, "carol", 1, 25),
    ]
    votes += [
        Vote("C2", 2, "bob", 1, 15),
        Vote("C3", 3, "alice", 1, 30),  # r3 增权才生效，权重回到 30
    ]
    return votes


def _vote_moved_votes() -> list[Vote]:
    """区块与 normal 完全相同，仅 dave 的子点选票从 C2 移到同高度 C2p。"""
    votes = []
    votes += [
        Vote("C1", 1, "alice", 1, 20),
        Vote("C1", 1, "carol", 1, 25),
        Vote("C1p", 1, "bob", 1, 15),
    ]
    votes += [
        Vote("C2", 2, "alice", 1, 30),
        Vote("C2", 2, "bob", 2, 15),
        Vote("C2p", 2, "dave", 1, 12),  # 被移动的一张子点选票
        Vote("C2p", 2, "carol", 1, 25),
    ]
    return votes


def run_scenario(name: str) -> ScenarioResult:
    descriptions = {
        "normal": "正常两轮换届：四类前置记录按期落块，新人 r1/r2 分别启用",
        "short_block": "缩短 h7 早班块：增权表项顺延 r3，r2 原票面不再够数",
        "vote_moved": "还原区块，仅移动一张子点选票到同高度另一父支",
    }
    short = name == "short_block"
    packer = _build_chain(short_block=short)
    raw_blocks = [b.encode() for b in packer.blocks]

    # 新节点：空目录启动，只收区块，先恢复名单
    node = BlockOnlyNode()
    node.receive_chain(raw_blocks)

    rosters_match = {}
    for round_no, snap in packer.snapshots.items():
        rosters_match[round_no] = (
            snap.digest == node.digest_at[round_no]
        )

    checkpoints = _checkpoints()
    booth = VotingBooth(checkpoints, node.snapshots)

    if name == "normal":
        votes = _normal_votes()
    elif name == "short_block":
        votes = _short_block_votes()
    else:
        votes = _vote_moved_votes()
    booth.deliver_all(votes)

    return ScenarioResult(
        name=name,
        packer=packer,
        node=node,
        booth=booth,
        checkpoints=checkpoints,
        votes=votes,
        raw_blocks=raw_blocks,
        confirmations=booth.confirmations(),
        rosters_match=rosters_match,
        description=descriptions[name],
    )


def all_scenarios() -> list[ScenarioResult]:
    return [run_scenario(name) for name in ("normal", "short_block", "vote_moved")]
