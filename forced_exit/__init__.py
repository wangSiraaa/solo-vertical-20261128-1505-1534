"""强制退仓编排模拟程序（forced-exit orchestration simulator）。

分层结构：
- pricing   ：批准压力表 + 来源更正 + 复核员另录，同一快照内对组合腿净额化；
- planning  ：把具名仓簿拆成“单腿单元 / 不可拆组合单元”，枚举路线并按少动仓位择优；
- custody   ：托管结算柜独立持有凭据、质押、实到账回执与账页现金流；
- settlement：按 ITEM（逐项重算）/ BATCH（整批预授权）两种承诺逐格冲减付款单；
- engine    ：对外三大功能 —— valuation_liquidation_request / CustodyDesk 实到账 / trace_residual；
- reports   ：中文 Markdown / JSON 报告，说明清单变化与保留尾部头寸原因。
"""

from .model import (
    Side,
    CommitMode,
    ReceiptState,
    UnitKind,
    UnitStatus,
    OrderStatus,
    PaymentStatus,
    ShortfallKind,
    ShortfallStatus,
    PriceQuote,
    Position,
    Combo,
    Portfolio,
    Obligation,
    Credential,
    Pledge,
    Receipt,
    CustodianProfile,
    Correction,
)
from .review import ReviewDesk
from .custody import CustodyDesk
from .engine import (
    Workspace,
    load_workspace,
    valuation_liquidation_request,
    run_scenario,
    run_compare,
    trace_residual,
)

__version__ = "1.0.0"

__all__ = [
    "Side",
    "CommitMode",
    "ReceiptState",
    "UnitKind",
    "UnitStatus",
    "OrderStatus",
    "PaymentStatus",
    "ShortfallKind",
    "ShortfallStatus",
    "PriceQuote",
    "Position",
    "Combo",
    "Portfolio",
    "Obligation",
    "Credential",
    "Pledge",
    "Receipt",
    "CustodianProfile",
    "Correction",
    "ReviewDesk",
    "CustodyDesk",
    "Workspace",
    "load_workspace",
    "valuation_liquidation_request",
    "run_scenario",
    "run_compare",
    "trace_residual",
]
