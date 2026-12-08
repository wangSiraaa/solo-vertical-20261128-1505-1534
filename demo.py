"""题面四情形的可运行演示：

    python3 demo.py

纯标准库，不接外部交易、不涉实物排放。
"""

from credential_registry import (
    PackagingFactory,
    ProductionOrder,
    Registry,
    UnitKey,
)

本厂 = "本厂"
邻厂 = "邻厂"
用途 = "包装用途"


def 建账(乙枚受益邻厂: bool = False) -> tuple[Registry, PackagingFactory]:
    账本 = Registry()
    甲批 = 账本.issue("发-甲", "甲", 2024, 1, 3, "链主").batch_ids[0]
    乙批 = 账本.issue("发-乙", "乙", 2025, 1, 1, "链主").batch_ids[0]
    账本.retire("退-甲", 甲批, 本厂, 用途)
    账本.retire(
        "退-乙", 乙批, 邻厂 if 乙枚受益邻厂 else 本厂, 用途
    )
    包装厂 = PackagingFactory(本厂, 用途, 账本)
    包装厂.add_order(
        ProductionOrder.create("甲单", 1, 2, {("甲", 2024)})
    )
    包装厂.add_order(
        ProductionOrder.create("乙单", 1, 2, {("甲", 2024), ("乙", 2025)})
    )
    return 账本, 包装厂


def 打印回执(轮次):
    print(f"  签出 {轮次.carton_count} 只完整盒：")
    for 回执 in 轮次.receipts:
        码 = "、".join(回执.unit_codes)
        print(f"    {回执.order_id}-{回执.carton_no} 号盒 ← {码}")
    if 轮次.leftover:
        print("  余下未贴序号：" + "、".join(str(k) for k in 轮次.leftover))
    print("  各订单剩余待贴：" + str(轮次.remaining))


def 情形一():
    print("【情形一】甲2024三枚 + 乙2025一枚，全部同厂同用途退役")
    账本, 包装厂 = 建账()
    轮次 = 包装厂.label_pending("贴-1")
    打印回执(轮次)
    包装厂.verify_receipts(轮次)
    assert 轮次.carton_count == 2


def 情形二():
    print("【情形二】2025 那枚受益者其实是邻厂")
    账本, 包装厂 = 建账(乙枚受益邻厂=True)
    轮次 = 包装厂.label_pending("贴-1")
    打印回执(轮次)
    包装厂.verify_receipts(轮次)
    assert 轮次.carton_count == 1
    assert 轮次.receipts[0].order_id == "甲单"


def 情形三():
    print("【情形三】仍有四枚，但两单都限定只收 2024")
    账本, _ = 建账()
    包装厂 = PackagingFactory(本厂, 用途, 账本)
    包装厂.add_order(
        ProductionOrder.create("甲单", 1, 2, {("甲", 2024)})
    )
    包装厂.add_order(
        ProductionOrder.create("乙单", 1, 2, {("甲", 2024)})
    )
    轮次 = 包装厂.label_pending("贴-1")
    打印回执(轮次)
    包装厂.verify_receipts(轮次)
    assert 轮次.carton_count == 1


def 情形四():
    print("【情形四】区间拆单重开两次，核不出同一序号贴两只盒")
    账本, 包装厂 = 建账()
    新批 = 账本.issue("发-拆", "甲", 2024, 4, 5, "链主").batch_ids[0]
    首拆 = 账本.split("拆-1", 新批, 1)
    重拆 = 账本.split("拆-1", 新批, 1)  # 同交易号重发
    print(f"  重发标志 replayed={重拆.replayed}，回执批号一致："
          f"{重拆.batch_ids == 首拆.batch_ids}，账本高度仍为 {账本.height}")
    左, 右 = 首拆.batch_ids
    账本.retire("退-左", 左, 本厂, 用途)
    账本.retire("退-右", 右, 本厂, 用途)
    包装厂.add_order(
        ProductionOrder.create(
            "丙单", 3, 2, {("甲", 2024), ("乙", 2025)}
        )
    )
    轮次 = 包装厂.label_pending("贴-1")
    打印回执(轮次)
    包装厂.verify_receipts(轮次)
    # 六枚序号各只出现一次。
    全部码 = [码 for 回执 in 轮次.receipts for 码 in 回执.unit_codes]
    assert len(全部码) == len(set(全部码))
    # 贴盒指令同号重发也是幂等的。
    重发轮次 = 包装厂.label_pending("贴-1")
    assert 重发轮次.replayed and 重发轮次.carton_count == 3
    print("  贴盒指令重发 replayed=True，未产生新盒、未重复占号")


def 登记器规则演示():
    print("【附】登记器内核：防重号、退役封牢、任意高度查询")
    账本 = Registry()
    账本.issue("发-1", "甲", 2024, 1, 3, "链主")
    try:
        账本.issue("发-2", "甲", 2024, 3, 5, "链主")
    except Exception as exc:  # noqa: BLE001 - 演示需要
        print(f"  重叠发行被拒：{exc}")
    批 = 账本.issue("发-3", "甲", 2025, 1, 2, "链主").batch_ids[0]
    账本.retire("退-1", 批, 本厂, 用途)
    for 指令 in (
        lambda: 账本.split("试拆", 批, 1),
        lambda: 账本.transfer("试过户", 批, "别人"),
    ):
        try:
            指令()
        except Exception as exc:  # noqa: BLE001
            print(f"  退役后操作被拒：{exc}")
    报告 = 账本.holder_report("链主")
    print("  可转编号：" + "、".join(map(str, 报告["transferable"])))
    print(
        "  封牢编号："
        + "、".join(f"{k}(由{rid})" for k, rid in 报告["locked"])
    )
    print(
        "  定位 甲-2024#1："
        + str(账本.locate_unit(UnitKey("甲", 2024, 1))["status"])
        + "；甲-2025#1 与甲-2024#1 是两枚不同单位"
    )
    快照 = 账本.snapshot(1)
    print(f"  高度1快照含 {len(快照.batches)} 个批（当前高度 {账本.height}）")


if __name__ == "__main__":
    情形一()
    情形二()
    情形三()
    情形四()
    登记器规则演示()
    print("\n全部断言通过。")
