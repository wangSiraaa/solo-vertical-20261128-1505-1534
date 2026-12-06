#!/usr/bin/env python3
"""生成确定性的输入数据：

- data/old_vouchers_100.json：100 张旧券（10 个持有人各 10 张）、4 笔捐款批准范围、
  50 条两两兑换确认、公益店班次宴席与餐位；
- data/acceptance_shift.json：最终验收班次配置（新捐款编号 D-CHILD-2026、
  自定义宴席 CHILDREN、唯一可拆券设备 SPLIT-01 额度 1）。

运行：python3 scripts/build_fixtures.py
"""

from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from meal_vouchers.scenarios import DEFAULT_ACCEPTANCE_CONFIG  # noqa: E402

DATA = os.path.join(ROOT, "data")
CLOCK = "2026-12-02T12:00:00+08:00"

# 范围代号 -> 捐款/宴席 code
E = "ELDER"      # 老人餐（受限）
G = "ALL"        # 所有会场（通用批准）
C = "CHILDREN"   # 儿童餐（自定义宴席）
D = "DIABETIC"   # 低糖定制餐（自定义宴席）

DONATIONS = [
    {"donation_id": "D-ELDER", "name": "敬老餐专项捐助", "scope": E},
    {"donation_id": "D-ALL", "name": "社区通用餐捐助", "scope": G},
    {"donation_id": "D-CHILD", "name": "儿童营养捐助", "scope": C},
    {"donation_id": "D-DIA", "name": "低糖友好捐助", "scope": D},
]

# 每个持有人 5 对（每对 2 份），共 10 人 50 对 100 张旧券。
# 刻意覆盖：同受限对、受限+通用对、双通用、跨受限混合（须拆分）等结构。
HOLDER_PAIRS: dict[str, list[tuple[str, str]]] = {
    "H01": [(E, E), (E, G), (G, G), (E, C), (E, G)],
    "H02": [(E, G), (G, G), (C, C), (C, G), (E, E)],
    "H03": [(E, E), (E, G), (D, D), (D, G), (E, D)],
    "H04": [(G, G), (E, G), (C, G), (C, C), (E, C)],
    "H05": [(E, G), (E, E), (G, G), (D, G), (D, D)],
    "H06": [(C, G), (E, G), (G, G), (E, C), (E, E)],
    "H07": [(D, D), (D, G), (E, G), (G, G), (C, G)],
    "H08": [(E, D), (E, G), (C, C), (G, G), (E, E)],
    "H09": [(E, G), (C, G), (E, C), (G, G), (D, G)],
    "H10": [(E, E), (G, G), (E, G), (C, C), (D, G)],
}

SCOPE_TO_DONATION = {E: "D-ELDER", G: "D-ALL", C: "D-CHILD", D: "D-DIA"}

BANQUETS = [
    {"code": E, "name": "老人餐", "seats": 30, "custom": False},
    {"code": C, "name": "儿童餐", "seats": 14, "custom": True},
    {"code": D, "name": "低糖定制餐", "seats": 7, "custom": True},
    {"code": "COMMUNITY", "name": "社区大众宴", "seats": 20, "custom": True},
]


def build_envelope() -> dict:
    old_vouchers: list[dict] = []
    confirmations: list[dict] = []
    old_seq = 0
    conf_seq = 0
    scope_totals: dict[str, int] = {}
    pair_types: dict[str, int] = {}

    for holder in sorted(HOLDER_PAIRS):
        for pair in HOLDER_PAIRS[holder]:
            conf_seq += 1
            pair_key = "+".join(pair)
            pair_types[pair_key] = pair_types.get(pair_key, 0) + 1
            old_nos = []
            for scope in pair:
                old_seq += 1
                old_no = f"OLD-{old_seq:04d}"
                old_nos.append(old_no)
                scope_totals[scope] = scope_totals.get(scope, 0) + 1
                old_vouchers.append({
                    "old_no": old_no,
                    "holder_id": holder,
                    "donation_id": SCOPE_TO_DONATION[scope],
                    "meal_portions": 1,
                    "note": f"{holder} 名下旧餐量（用途 {scope}）",
                })
            confirmations.append({
                "confirmation_id": f"CF-{conf_seq:03d}",
                "old_nos": old_nos,
                "holder_id": holder,
                "confirmed_at": CLOCK,
                "note": "合约升级兑换确认（两份旧餐量->一张两份新券）",
            })

    assert old_seq == 100, old_seq
    assert conf_seq == 50, conf_seq
    print("用途份数分布：", scope_totals)
    print("配对类型分布：", pair_types)

    return {
        "meta": {
            "title": "一百张社区餐券换面额 · 批量输入信封",
            "clock": CLOCK,
            "rule": "每两份旧餐量组成一张面值两份新券；同持有人可混用不同捐助人份量",
        },
        "banquets": BANQUETS,
        "donations": DONATIONS,
        "old_vouchers": old_vouchers,
        "exchange_confirmations": confirmations,
    }


def main() -> None:
    os.makedirs(DATA, exist_ok=True)
    envelope = build_envelope()
    path = os.path.join(DATA, "old_vouchers_100.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(envelope, f, ensure_ascii=False, indent=2)
    print("wrote", path, f"({len(envelope['old_vouchers'])} old vouchers, "
          f"{len(envelope['exchange_confirmations'])} confirmations)")

    acc_path = os.path.join(DATA, "acceptance_shift.json")
    with open(acc_path, "w", encoding="utf-8") as f:
        json.dump(DEFAULT_ACCEPTANCE_CONFIG, f, ensure_ascii=False, indent=2)
    print("wrote", acc_path)


if __name__ == "__main__":
    main()
