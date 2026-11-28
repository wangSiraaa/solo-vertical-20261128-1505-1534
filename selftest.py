"""语义自测：不看打印，直接断言题目要求的每个结论。"""

from __future__ import annotations

from teachingchain.block import Block, GENESIS_PREV
from teachingchain.codec import dec_i64, dec_u64, enc_i64, enc_u64
from teachingchain.node import BlockOnlyNode, NodeError
from teachingchain.replay import replay
from teachingchain.records import MemberIndex
from teachingchain.roster import threshold
from teachingchain.scenario import (
    NORMAL_CAPACITY,
    SHORT_CAPACITY,
    run_scenario,
)
from teachingchain.evidence import write_evidence
from teachingchain.packer import Packer
from teachingchain.records import reg


def test_codec() -> None:
    for value in (0, 1, 127, 128, 300, 2**40):
        assert dec_u64(enc_u64(value), 0) == (value, len(enc_u64(value)))
    for value in (-5, -1, 0, 1, 7, -7, 2**33):
        assert dec_i64(enc_i64(value), 0) == (value, len(enc_i64(value)))
    print("codec 编解码往返: OK")


def test_capacity_is_real_bytes() -> None:
    result = run_scenario("normal")
    for raw, block in zip(result.raw_blocks, result.packer.blocks):
        rebuilt = Block.decode(raw)
        assert rebuilt.hash == block.hash
        assert len(raw) <= NORMAL_CAPACITY
    print("区块按实际编码字节限容、哈希往返: OK")


def test_normal_rotation() -> None:
    result = run_scenario("normal")

    # 两轮换届都实际启用新人：r1 三人，r2 加入 dave
    r1 = result.node.snapshots[1]
    r2 = result.node.snapshots[2]
    assert set(r1) == {"alice", "bob", "carol"}
    assert set(r2) == {"alice", "bob", "carol", "dave"}
    assert "dave" not in r1 and "dave" in r2

    # 增权生效、换代生效
    assert r2["alice"].weight == 30
    assert r2["bob"].gen == 2

    # r3 退出真实生效
    r3 = result.node.snapshots[3]
    assert "carol" not in r3
    assert r3["alice"].weight == 30

    # 门槛向上取整
    assert threshold(60) == 40 and threshold(90) == 60 and threshold(80) == 54

    # C1 父轮达标且直接子点 C2 相邻轮达标 => 确认；竞争点不确认
    conf = result.confirmations
    assert conf["C1"]["confirmed"] is True
    assert conf["C1p"]["confirmed"] is False
    assert conf["C2"]["confirmed"] is False  # 还没有 r3 达标的直接子点投票

    # 无效票全部被拒收
    rejected = [
        line for line in result.booth.log if line.startswith("[拒收]")
    ]
    assert len(rejected) == 4

    # 节点与打包器名单一致
    assert all(result.rosters_match.values())
    print("正常两轮换届（注册/增权/换代/退出 + 新人启用 + C1 确认）: OK")


def test_short_block_defers_delta() -> None:
    result = run_scenario("short_block")

    # h7 被缩短
    h7 = result.packer.blocks[6]
    assert len(result.raw_blocks[6]) <= SHORT_CAPACITY

    # 增权提交被顺延到 r3
    rollover_sids = {
        ev.sid for ev in result.packer.events if ev.kind == "rollover"
    }
    delta_sids = [
        sub.sid
        for sub in result.packer.submissions
        if sub.record.tag == 2  # TAG_DELTA
    ]
    assert any(sid in rollover_sids for sid in delta_sids)

    # r2 名单里 alice 仍是 20（增权未生效），r3 才变成 30
    assert result.node.snapshots[2]["alice"].weight == 20
    assert result.node.snapshots[3]["alice"].weight == 30

    # r2 实际总权重 72、门槛 48，原票面按名单缩水后只凑到 47
    # => C2 不达标 => C1 不确认
    conf = result.confirmations
    c2_tally = conf["C1"]["direct_children"][0]["tally"]
    assert c2_tally["quorum"] == 48
    assert c2_tally["accumulated"] == 47
    assert conf["C1"]["confirmed"] is False

    # 票面 30 与名单 20 不符时按名单计票
    moved_alice = [
        v for v in result.booth.tallies[("C2", 2)].counted
        if v.member_id == "alice"
    ][0]
    assert moved_alice.claimed_weight == 30
    assert moved_alice.weight_used == 20
    print("缩短早班块 -> 增权顺延 -> 原票面不够数 -> 不能确认: OK")


def test_vote_moved_same_weight_other_branch() -> None:
    normal = run_scenario("normal")
    moved = run_scenario("vote_moved")

    # 区块完全相同（还原块）
    assert moved.raw_blocks == normal.raw_blocks
    assert moved.node.digest_at[2] == normal.node.digest_at[2]

    # r2 全部子票权重和相同（同一组票，仅挪了一张到另一父支）：
    # 两支合计 normal=57+25=82，moved=45+37=82
    def round2_total(conf):
        return sum(
            c["tally"]["accumulated"]
            for cp in conf.values()
            for c in cp["direct_children"]
            if c["round"] == 2
        )
    assert round2_total(normal.confirmations) == round2_total(
        moved.confirmations
    ) == 82

    # 但 C1 的直接子点 C2 自身不再达标，父点不能确认
    c2 = next(
        c for c in moved.confirmations["C1"]["direct_children"]
        if c["child_id"] == "C2"
    )
    assert c2["tally"]["accumulated"] == 45
    assert c2["reached"] is False
    assert moved.confirmations["C1"]["confirmed"] is False
    assert normal.confirmations["C1"]["confirmed"] is True
    print("同票挪到另一父支：票数相同但直接子点未达标 -> 仍不能确认: OK")


def test_dict_missing_defers_index() -> None:
    """容量只放得下一条提交时，第二条的字典没落块，索引连带顺延。"""
    # 头 36 + 字典(24+1) + 索引(12+1) = 74，恰够一条提交，第二条被挤出
    packer = Packer(last_round=2, capacity=74)
    packer.submit(reg("alice", 20), target_round=1)
    packer.submit(reg("bob", 15), target_round=1)
    packer.run()

    # 第一条 r1 生效；第二条字典没赶上 r1 截止，整条（字典+索引）顺延 r2
    assert "alice" in packer.snapshots[1].roster
    assert "bob" not in packer.snapshots[1].roster
    assert "bob" in packer.snapshots[2].roster

    # 任何已落块的索引都能在同一区块或更早区块找到其字典（无引用先行）
    dict_heights = {}
    index_heights = {}
    for block in packer.blocks:
        for item in block.items:
            if type(item).__name__ == "DictEntry":
                dict_heights[item.dict_id] = block.height
            elif isinstance(item, MemberIndex):
                index_heights[item.dict_id] = block.height
    assert all(
        dict_heights[dict_id] <= height
        for dict_id, height in index_heights.items()
    )
    print("字典未及时落块 -> 索引连带顺延，且无引用先行: OK")


def test_node_rejects_index_before_dict() -> None:
    """手工伪造一个索引先于字典的区块，只收区块的节点必须拒收。"""
    from teachingchain.records import DictEntry

    entry = DictEntry("D01", "G1-S01", 1, reg("alice", 20))
    orphan_index = MemberIndex("D01", "alice", 1)
    bad_block = Block(1, GENESIS_PREV, [orphan_index])
    raw = bad_block.encode()

    node = BlockOnlyNode()
    try:
        node.receive_block(raw)
    except NodeError as exc:
        assert "未落块字典项" in str(exc)
    else:
        raise AssertionError("引用先行的区块应当被节点拒收")
    print("节点拒收引用先行（字典缺失）的成员索引: OK")


def test_replay_from_evidence(tmp_root: str = "/tmp/tc_selftest") -> None:
    import shutil
    shutil.rmtree(tmp_root, ignore_errors=True)
    for name in ("normal", "short_block", "vote_moved"):
        result = run_scenario(name)
        out_dir = write_evidence(result, tmp_root)
        report = replay(out_dir)
        assert report["all_passed"], [
            c for c in report["checks"] if not c["ok"]
        ]
    print("证据目录独立重放（哈希/名单/验票/确认）: OK")


def main() -> None:
    test_codec()
    test_capacity_is_real_bytes()
    test_normal_rotation()
    test_short_block_defers_delta()
    test_vote_moved_same_weight_other_branch()
    test_dict_missing_defers_index()
    test_node_rejects_index_before_dict()
    test_replay_from_evidence()
    print("\n全部语义自测通过。")


if __name__ == "__main__":
    main()
