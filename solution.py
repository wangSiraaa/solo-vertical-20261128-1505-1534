"""顶层便捷 API（隐藏实现包名，便于外部脚本/评测直接 import）。

典型用法：

    from solution import ConversionWindow, CharityShop, run_demo

    report = run_demo("output")
"""

from meal_vouchers import (  # noqa: F401
    BatchItemResult,
    CaseResult,
    CharityShop,
    ConversionRecord,
    ConversionWindow,
    Disposition,
    DonationApproval,
    ExchangeConfirmation,
    NewVoucher,
    OldVoucher,
    PortionLot,
    Route,
    ShiftRunner,
    SplitDevice,
    TableOrder,
    VoucherError,
    evaluate_order,
    run_split_batch,
    run_whole_batch,
)
from meal_vouchers.scenarios import run_acceptance_shift, run_batch_100, run_demo

__all__ = [
    "ConversionWindow", "ConversionRecord", "CharityShop", "SplitDevice",
    "ShiftRunner", "CaseResult", "BatchItemResult",
    "evaluate_order", "run_split_batch", "run_whole_batch",
    "Disposition", "DonationApproval", "ExchangeConfirmation", "NewVoucher",
    "OldVoucher", "PortionLot", "Route", "TableOrder", "VoucherError",
    "run_demo", "run_acceptance_shift", "run_batch_100",
]


if __name__ == "__main__":  # python3 solution.py -> 运行全流程演示
    import sys

    from meal_vouchers.cli import main

    raise SystemExit(main(sys.argv[1:] or ["demo"]))
