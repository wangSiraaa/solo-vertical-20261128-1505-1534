"""领域模型：枚举与不可变的申报里程片。"""

from __future__ import annotations

import enum
from dataclasses import dataclass


class Label(str, enum.Enum):
    """航段标签：正式运行 vs 维修调机（另走独立合同）。"""

    OFFICIAL = "official"
    MAINTENANCE = "maintenance"


class GrantKind(str, enum.Enum):
    """承运商披露授权的两种明确不同的形态。

    DETAIL  向受托清算席开放经签原始明细（受托人可看双方完整业务明细）
    WITNESS 不交出业务明细，只就获准共认坐标交截取后的区间见证
    """

    DETAIL = "detail"
    WITNESS = "witness"


@dataclass(frozen=True, slots=True)
class Piece:
    """一条申报的实测里程片（来源固定区块中的一条记录）。

    block_seq/piece_seq 是来源签认坐标，order_no 是订单号——订单号
    只用于溯源，绝不能用来猜测更正生效区间。
    """

    piece_id: str
    flight: str
    segment: str
    start_km: int          # 里程表头（千米，闭区间起点）
    end_km: int            # 里程表尾（千米，闭区间终点的下一整数点）
    label: Label
    reporter: str
    order_no: str
    effective_from: str    # 该记录自身的生效起点（ISO 日期）
    supersedes: str | None  # 若为更正片，指向被更正的 piece_id
    signature: str
    block_seq: int
    piece_seq: int

    @property
    def length(self) -> int:
        return self.end_km - self.start_km

    @property
    def is_correction(self) -> bool:
        return self.supersedes is not None


@dataclass(frozen=True, slots=True)
class AttestedBlock:
    """固定小型区块文件在内存中的对应物：块体 + 签认 + 哈希链值。"""

    seq: int
    pieces: tuple[Piece, ...]
    prev_hash: str
    self_hash: str
    signature: str
