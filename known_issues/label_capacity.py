"""Two homogeneous ordinary orders with enough genuine retired units."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from credential_registry import PackagingFactory, ProductionOrder, Registry, RegistryError


def apply_labels(first, second):
    registry = Registry()
    issued = registry.issue("issued", "学用项目", 2025, 1, first + second, "本厂")
    registry.retire("retired", issued.batch_ids[0], "本厂", "演示贴盒")
    factory = PackagingFactory("本厂", "演示贴盒", registry)
    factory.add_order(ProductionOrder.create("01", first, 1, {("学用项目", 2025)}))
    factory.add_order(ProductionOrder.create("02", second, 1, {("学用项目", 2025)}))
    result = factory.label_pending("labels")
    factory.verify_receipts(result)
    assert len({code for receipt in result.receipts for code in receipt.unit_codes}) == result.carton_count
    return result.carton_count


if __name__ == "__main__":
    assert apply_labels(2, 2) == 4
    print("正常对照：两单各 2 盒足额签收，无重复序号。")
    try:
        actual = apply_labels(12, 13)
    except RegistryError as error:
        raise AssertionError(f"WEB2_1813_G3: 合规双单 25 盒被拒绝：{error}") from None
    assert actual == 25, f"WEB2_1813_G3: 应签 25 盒，实签 {actual}"
