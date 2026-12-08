"""虚构出版社「自治选稿席」。

* :mod:`pressdesk.crypto`  —— 纯标准库 Ed25519 与规范化 JSON
* :mod:`pressdesk.ledger`  —— 只增选票链、封票点、截止质询
* :mod:`pressdesk.election` —— 排序复票（IRV）、冻结判定、选举凭证
* :mod:`pressdesk.library` —— 原稿袋、保密级别/当日保密约、原子工单与借还台账
"""

from .crypto import PublicKey, SigningKey, canonical_json, digest
from .election import (
    Candidate,
    Credential,
    ElectionAuthority,
    ElectionResult,
    RoundRecord,
    tally,
)
from .ledger import Ballot, Block, CutoffAnswer, Ledger, LocatedBallot, Seal, SignedBallot
from .library import (
    Bag,
    BranchLibrary,
    Clearance,
    FulfillmentDenied,
    NDA,
    WorkOrder,
)

__all__ = [
    "PublicKey",
    "SigningKey",
    "canonical_json",
    "digest",
    "Candidate",
    "Credential",
    "ElectionAuthority",
    "ElectionResult",
    "RoundRecord",
    "tally",
    "Ballot",
    "Block",
    "CutoffAnswer",
    "Ledger",
    "LocatedBallot",
    "Seal",
    "SignedBallot",
    "Bag",
    "BranchLibrary",
    "Clearance",
    "FulfillmentDenied",
    "NDA",
    "WorkOrder",
]
