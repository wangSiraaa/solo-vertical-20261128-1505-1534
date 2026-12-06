"""虚构交通链碳排报告：里程归集与出证。

模块划分
--------
- model     领域枚举与不可变里程片
- blocks    固定小型区块文件（哈希链、来源签认）
- station   归集站：净可纳入里程、分段计量依据、上游争议
- authority 出证方：披露粒度、期界、合并合同、授权模式、报告版本
- bootstrap 演示/测试共用的造数入口
- cli       两个可实际运行的业务入口（合并请求 / 按编号回查）
"""

from .model import Label, GrantKind, Piece, AttestedBlock
from .blocks import BlockStore, BlockTampered
from .station import StationFlight, SegmentBasis, CollectionStation
from .authority import (
    Certifier,
    Deferral,
    Issuance,
    Registry,
    DEFERRED,
    ISSUED,
)

__all__ = [
    "Label",
    "GrantKind",
    "Piece",
    "AttestedBlock",
    "BlockStore",
    "BlockTampered",
    "StationFlight",
    "SegmentBasis",
    "CollectionStation",
    "Certifier",
    "Deferral",
    "Issuance",
    "Registry",
    "DEFERRED",
    "ISSUED",
]
