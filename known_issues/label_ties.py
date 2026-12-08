"""Identifier order settles a lawful tie for a single simulated label."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from credential_registry import PackagingFactory, ProductionOrder, Registry


def award(order_ids):
    registry = Registry()
    issued = registry.issue("issued", "本厂项目", 2025, 1, 1, "本厂")
    registry.retire("retired", issued.batch_ids[0], "本厂", "教学贴盒")
    factory = PackagingFactory("本厂", "教学贴盒", registry)
    for order in order_ids:
        factory.add_order(ProductionOrder.create(order, 1, 1, {("本厂项目", 2025)}))
    result = factory.label_pending("labels")
    factory.verify_receipts(result)
    return [receipt.order_id for receipt in result.receipts]


if __name__ == "__main__":
    assert award(("01", "02")) == ["01"]
    print("正常对照：按 01、02 登记只签 01。")
    reverse = award(("02", "01"))
    assert reverse == ["01"], f"WEB2_1813_G2: 倒序登记时签给 {reverse}"
