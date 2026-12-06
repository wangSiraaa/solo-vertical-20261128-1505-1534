"""社区餐券转换与公益店兑付系统（纯标准库）。

公开入口：
- ConversionWindow   转换窗口：收旧券/捐款批准范围/兑换确认，签发带源新券
- CharityShop       公益店：宴席、餐位、已领取簿、设备、交餐/换发/待补
- ShiftRunner       班次办理编排
- run_demo          运行题目全部情景并产出 output/ 报告
"""

from .conversion import ConversionWindow, ConversionRecord
from .engine import (
    BatchItemResult,
    CaseResult,
    OrderEvaluation,
    ShiftRunner,
    assign_lots_to_banquets,
    evaluate_order,
    run_split_batch,
    run_whole_batch,
)
from .model import (
    Banquet,
    ClaimRecord,
    Disposition,
    DonationApproval,
    ExchangeConfirmation,
    NewVoucher,
    OldVoucher,
    PendingRecord,
    PortionLot,
    ReissueRecord,
    Route,
    SCOPE_ALL,
    TableOrder,
    VoucherError,
)
from .shop import CharityShop, SplitDevice

__version__ = "1.0.0"

__all__ = [
    "ConversionWindow", "ConversionRecord",
    "CharityShop", "SplitDevice",
    "ShiftRunner", "CaseResult", "OrderEvaluation", "BatchItemResult",
    "evaluate_order", "assign_lots_to_banquets",
    "run_split_batch", "run_whole_batch",
    "Banquet", "ClaimRecord", "Disposition", "DonationApproval",
    "ExchangeConfirmation", "NewVoucher", "OldVoucher", "PendingRecord",
    "PortionLot", "ReissueRecord", "Route", "SCOPE_ALL", "TableOrder",
    "VoucherError", "__version__",
]
