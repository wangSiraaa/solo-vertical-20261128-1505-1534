"""教学链：换届打包器 + 只收区块的新节点 + 投票台确认重放。

模块划分
--------
codec    规范字节编码（整数/字符串/字节串/列表/记录/区块）
records  四类换届前置记录（注册/增权/换代/退出）与字典项、成员索引
block    区块结构、限容与哈希
roster   名册状态机：按生效轮折叠表项，计算门槛
packer   换届打包器：发布截止、顺延、容量受限的逐块打包
node     只收区块的新节点：从实收块恢复当轮名单
vote     投票台：虚构选票、父子检查点、逐张重放与确认判定
scenario 正常两轮换届 + 两个故障注入实验
"""

BLOCKS_PER_ROUND = 6
PUBLISH_DEADLINE_OFFSET = 0  # 截止块：每轮第 1 块（含），错过即顺延
VOTE_START_OFFSET = 1        # 收票起：每轮第 2 块起本轮成员表冻结
THRESHOLD_NUMERATOR = 2
THRESHOLD_DENOMINATOR = 3


def round_of_height(height: int) -> int:
    """高度从 1 开始；每轮 6 块。返回该高度所属轮次（轮次从 1 开始）。"""
    assert height >= 1
    return (height - 1) // BLOCKS_PER_ROUND + 1


def round_start(round_no: int) -> int:
    return (round_no - 1) * BLOCKS_PER_ROUND + 1


def round_end(round_no: int) -> int:
    return round_no * BLOCKS_PER_ROUND


def publish_deadline(round_no: int) -> int:
    """本轮成员表的发布截止高度：每轮第 1 块（含），到点必须落块。"""
    return round_start(round_no) + PUBLISH_DEADLINE_OFFSET


def vote_start(round_no: int) -> int:
    """从该高度（含）开始收票，本轮成员表冻结，禁止事后改写。"""
    return round_start(round_no) + VOTE_START_OFFSET
