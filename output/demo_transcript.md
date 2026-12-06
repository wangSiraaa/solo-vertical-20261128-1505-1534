# 社区餐券换面额 · 转换窗口与公益店办理实录

生成时钟（脚本固定）：2026-12-02T12:00:00+08:00

## 一、规则总览

- 升级合约：每 2 份旧餐量（两张旧券）换 1 张面值 2 份的新券；同持有人可混用不同捐助人的份量。
- 用途跟随真实餐量：每份 PortionLot 在兑换时快照捐款批准范围；ELDER 受限份只能老人餐，CHILDREN/自定义宴席受限份只能对应宴席，ALL 通用份可去所有会场。
- 旧号用过不可重复换：转换窗口以 used_old_nos + 转换登记簿去重，确认记录不可重放。
- 公益店独立掌握宴席种类、可交餐位与已领取簿；只接到转换凭据才上餐；餐位扣减后不重复使用，领取按 lot_id 去重。
- 路线一（选定完成）：保留每份独立来源，可在可拆券柜台分宴交餐；遇整券设备先经唯一可拆券设备换发为单份券。
- 路线二（对照实现）：两份有共同适用宴席时签整券走旧式整刷机；需求拆开时回到可验证分份记录再换。
- 隐私边界：领券人视图只有份数与适用宴席；店员视图可验用途并查来源旧号/捐款编号。
- 输入开放：捐款编号与宴席 code（含儿童餐、低糖餐等自定义宴席）均由 JSON 输入登记，无需改代码。

## 情形一 · 正确兑换：一份老人量 + 一份通用量，老桌两餐位拿两份

转换窗口收到 OLD-E1（持有人 H-WANG，捐款 D-ELDER 批准仅限老人餐）与 OLD-G1（同持有人，捐款 D-ALL 批准面向所有会场）及确认 C-NAR-01，按“两份旧餐量 -> 一张面值两份新券”签发 NV-NAR-0001。

新券两个分份的用途快照为 ELDER 与 ALL；整券共同适用宴席为 {ELDER}，因此老桌（老人餐，2 个餐位）用旧式整刷机签整券即可交两份。

已领取簿（真实交餐 2 份，餐位扣减后 ELDER 剩余 0）

| 领取记录 | 宴席 | 桌单 | 凭据/分份 | 来源旧号 | 捐款编号 | 用途 |
| --- | --- | --- | --- | --- | --- | --- |
| CLM-00001 | 老人餐 | T-NAR-A | NV-NAR-0001/P1 | OLD-E1 | D-ELDER | ELDER |
| CLM-00002 | 老人餐 | T-NAR-A | NV-NAR-0001/P2 | OLD-G1 | D-ALL | ALL |

**领券人凭条（办理前；无捐赠来源细节）**

```json
{
  "凭证号": "NV-NAR-0001",
  "持有人": "H-WANG",
  "凭证类型": "新面额餐券",
  "面值份数": 2,
  "当前可兑份数": 2,
  "整券可共同适用宴席": [
    "老人餐"
  ],
  "分份用途（不含捐款来源）": [
    {
      "份次": 1,
      "可用于": "老人餐",
      "状态": "可用"
    },
    {
      "份次": 2,
      "可用于": "所有会场",
      "状态": "可用"
    }
  ],
  "提示": "分份来源已留存；跨宴席使用需在可拆券柜台办理或先换发。"
}
```

**店员核验视图（交餐后；用途 + 来源编号）**

```json
{
  "凭证号": "NV-NAR-0001",
  "持有人": "H-WANG",
  "凭证类型": "new_voucher",
  "当前状态": "consumed",
  "母券号": null,
  "兑换记录号": "CV-0001",
  "面值份数": 2,
  "整券共同适用范围": [
    "ELDER"
  ],
  "来源链（店员可查）": [
    {
      "分份号": "NV-NAR-0001#P1",
      "来源旧号": "OLD-E1",
      "捐款编号": "D-ELDER",
      "捐款名称": "敬老餐专项捐助",
      "批准用途范围": "ELDER",
      "实际可验用途": "老人餐",
      "是否已交餐": true
    },
    {
      "分份号": "NV-NAR-0001#P2",
      "来源旧号": "OLD-G1",
      "捐款编号": "D-ALL",
      "捐款名称": "社区通用餐捐助",
      "批准用途范围": "ALL",
      "实际可验用途": "所有会场",
      "是否已交餐": true
    }
  ],
  "换发子券": [],
  "转换记录": {
    "conversion_id": "CV-0001",
    "confirmation_id": "C-NAR-01",
    "new_no": "NV-NAR-0001",
    "holder_id": "H-WANG",
    "old_nos": [
      "OLD-E1",
      "OLD-G1"
    ],
    "donation_ids": [
      "D-ELDER",
      "D-ALL"
    ],
    "scopes": [
      "ELDER",
      "ALL"
    ],
    "at": "2026-12-02T12:00:00+08:00"
  }
}
```

## 情形二 · 第一份真实用途换成儿童餐：老桌只符合一份，原两份整单待补

同样的券结构，仅把第一份的捐款批准范围改为 D-CHILD（自定义宴席 CHILDREN 儿童餐）。受限用途跟随真实餐量：NV-NARB-0001 的 P1 只能用于儿童餐，P2（ALL）可用于老人餐。

老人桌 2 份整单在整刷机上评估：相容分份仅 NV-NARB-0001#P2（1/2），整券不可签（原因码 PURPOSE_MISMATCH）。按题目“原两份整单待补”，登记待补 PEND-0001：分份真实捐赠用途与该宴席不符，相容份数不足；本店未扣餐位、未写领取记录。

两种路径可行性评估

| 路径 | 可行 | 原因码 | 说明 |
| --- | --- | --- | --- |
| 整券/旧式整刷机 | False | PURPOSE_MISMATCH | P1=CHILDREN 不能用于 ELDER |
| 分份柜台（本桌单） | False | PURPOSE_MISMATCH | 老人餐相容份只有 P2 一份，不足 2 |

**待补记录**

```json
{
  "pending_id": "PEND-0001",
  "at": "2026-12-02T12:00:00+08:00",
  "order_id": "T-NAR-B",
  "banquet_code": "ELDER",
  "requested": 2,
  "credential_no": "NV-NARB-0001",
  "reason": "PURPOSE_MISMATCH",
  "reason_text": "分份真实捐赠用途与该宴席不符，相容份数不足",
  "detail": {
    "evaluation": {
      "order_id": "T-NAR-B",
      "credential_no": "NV-NARB-0001",
      "banquet_code": "ELDER",
      "requested": 2,
      "free_seats": 2,
      "compatible_lot_ids": [
        "NV-NARB-0001#P2"
      ],
      "whole_feasible": false,
      "whole_reason": "PURPOSE_MISMATCH",
      "split_feasible": false,
      "split_reason": "PURPOSE_MISMATCH",
      "common_banquets": [
        "CHILDREN"
      ]
    }
  },
  "status": "待补"
}
```

## 情形三 · 恢复原券据但只剩一个老人餐位：仍不能交出两份

把第一份用途恢复为 ELDER 后，两个分份对老人桌都相容（整券共同适用 {ELDER}），但公益店 ELDER 剩余可交餐位只有 1。用途合规只是第一道约束，餐位是第二道独立约束。

评估原因码 SEAT_SHORTFALL：该宴席可交餐位不足。整单登记待补，领取簿为空、餐位保持 1，绝不超发。

**待补记录**

```json
{
  "pending_id": "PEND-0001",
  "at": "2026-12-02T12:00:00+08:00",
  "order_id": "T-NAR-C",
  "banquet_code": "ELDER",
  "requested": 2,
  "credential_no": "NV-NARC-0001",
  "reason": "SEAT_SHORTFALL",
  "reason_text": "该宴席可交餐位不足",
  "detail": {
    "evaluation": {
      "order_id": "T-NAR-C",
      "credential_no": "NV-NARC-0001",
      "banquet_code": "ELDER",
      "requested": 2,
      "free_seats": 1,
      "compatible_lot_ids": [
        "NV-NARC-0001#P1",
        "NV-NARC-0001#P2"
      ],
      "whole_feasible": false,
      "whole_reason": "SEAT_SHORTFALL",
      "split_feasible": false,
      "split_reason": "SEAT_SHORTFALL",
      "common_banquets": [
        "ELDER"
      ]
    }
  },
  "status": "待补"
}
```

## 路线二（备选办理过程）· 两份共同适用同一宴席时签整券直接交餐

NV-RW-0001 = [ELDER 受限份, ALL 通用份]，共同适用宴席为 ELDER。店员在旧式整刷机上签整券，设备一次性核验两个来源并扣 2 个老人餐位，已领取簿同时保留两条来源编号。

整券交餐记录

| 记录 | 宴席 | 来源旧号 | 捐款编号 | 用途 |
| --- | --- | --- | --- | --- |
| CLM-00001 | 老人餐 | OLD-R1 | D-ELDER | ELDER |
| CLM-00002 | 老人餐 | OLD-R2 | D-ALL | ALL |

## 路线二后续 · 两桌需求拆开：回到可验证分份记录再换

同一类券原本可整券签老人宴；班次中需求拆成老人桌 1 份与儿童桌 1 份。店员不凭记忆，而是回到转换时留存的分份来源记录，经可拆券设备把母券换发为 NV-RW2-0001-S1（ELDER 来源 OLD-S1/D-ELDER）与 NV-RW2-0001-S2（ALL 来源 OLD-S2/D-ALL）。

两张单份换发券分别在老人桌、儿童桌的旧式整刷机上交餐：受限老人份只去老人宴，通用份依“面向所有会场”批准可去儿童宴。母券状态置 reissued，lot_id 不变，重复办理会被已领取簿拦截。

拆开后两桌交餐

| 桌单 | 宴席 | 换发券 | 来源旧号 | 捐款编号 | 结果 |
| --- | --- | --- | --- | --- | --- |
| T-RW-E | 老人餐 | NV-RW2-0001-S1 | OLD-S1 | D-ELDER | 真实交餐 |
| T-RW-C | 儿童餐 | NV-RW2-0001-S2 | OLD-S2 | D-ALL | 真实交餐 |

**换发记录**

```json
{
  "reissue_id": "RIS-0001",
  "at": "2026-12-02T12:00:00+08:00",
  "device_id": "SPLIT-W2",
  "parent_no": "NV-RW2-0001",
  "child_nos": [
    "NV-RW2-0001-S1",
    "NV-RW2-0001-S2"
  ],
  "source_old_nos": [
    "OLD-S1",
    "OLD-S2"
  ],
  "jobs_used_after": 1
}
```

## 最终验收班次 · 第一张老人桌 + 混合老人/儿童份额 + 仅一台可拆券设备

输入 acceptance_shift.json 登记新捐款编号 D-CHILD-2026 与自定义宴席 CHILDREN（儿童餐，4 餐位）、ELDER（6 餐位），以及唯一设备 SPLIT-01（本班换发额度 1 单）。

ACC-1=[ELDER 来源 OLD-A1/D-ELDER, ALL 来源 OLD-A2/D-ALL]：老人桌 T-ACC-E1 要 2 份；评估显示整券与分份两路均可行，按整券路径在旧式整刷机真实交餐 2 份。

ACC-2=[CHILDREN 来源 OLD-B1/D-CHILD-2026, ELDER 来源 OLD-B2/D-ELDER]：老人桌 T-ACC-E2 与儿童桌 T-ACC-C1 各有 1 份合法需求；两用途无共同宴席，经 SPLIT-01 换发为 NV-ACC-0002-S1/S2 后，分别在儿童宴、老人宴真实交餐各 1 份。

ACC-3 同为混合券，第二张需要换发时 SPLIT-01 额度已被 ACC-2 用掉，整券又无共同适用宴席，T-ACC-E3/T-ACC-C2 各登记待补；餐位与领取簿不受影响。

验收班次办理结果（真实交餐 / 换发 / 待补）

| 对象 | 凭据 | 办理路径 | 两路相容 | 结果 | 交餐份数 | 说明 |
| --- | --- | --- | --- | --- | --- | --- |
| T-ACC-E1 | NV-ACC-0001 | 整券/整刷机 | 两路可行 | 真实交餐 | 2 |  |
| NV-ACC-0002 | NV-ACC-0002 | 可拆券设备换发+分宴交餐 | — | 换发→真实交餐（交餐2份） | 2 | 换发 NV-ACC-0002-S1,NV-ACC-0002-S2 |
| NV-ACC-0003 | NV-ACC-0003 | 需要换发但设备额度用尽 | — | 待补 | 0 | DeviceCapacityError: 可拆券设备 SPLIT-01 本班次换发额度 1 单已用尽（已用 1） |

验收班次已领取簿

| 领取记录 | 宴席 | 桌单 | 换发/母券 | 来源旧号 | 捐款编号 | 用途 |
| --- | --- | --- | --- | --- | --- | --- |
| CLM-00001 | 老人餐 | T-ACC-E1 | NV-ACC-0001 | OLD-A1 | D-ELDER | ELDER |
| CLM-00002 | 老人餐 | T-ACC-E1 | NV-ACC-0001 | OLD-A2 | D-ALL | ALL |
| CLM-00003 | 老人餐 | T-ACC-E2 | NV-ACC-0002-S2 | OLD-B2 | D-ELDER | ELDER |
| CLM-00004 | 儿童餐 | T-ACC-C1 | NV-ACC-0002-S1 | OLD-B1 | D-CHILD-2026 | CHILDREN |

验收班次待补簿

| 待补号 | 桌单 | 宴席 | 凭据 | 原因码 | 说明 |
| --- | --- | --- | --- | --- | --- |
| PEND-0001 | T-ACC-E3 | ELDER | NV-ACC-0003 | DEVICE_CAPACITY_EXHAUSTED | 可拆券设备 SPLIT-01 本班额度已用尽，混合券无法换发；整券在不同宴席间无共同适用范围 |
| PEND-0002 | T-ACC-C2 | CHILDREN | NV-ACC-0003 | DEVICE_CAPACITY_EXHAUSTED | 可拆券设备 SPLIT-01 本班额度已用尽，混合券无法换发；整券在不同宴席间无共同适用范围 |

**ACC-2 领券人凭条（办理前；仅份数与适用宴席，无捐赠来源）**

```json
{
  "凭证号": "NV-ACC-0002",
  "持有人": "H-ACC-2",
  "凭证类型": "新面额餐券",
  "面值份数": 2,
  "当前可兑份数": 2,
  "整券可共同适用宴席": [],
  "分份用途（不含捐款来源）": [
    {
      "份次": 1,
      "可用于": "儿童餐",
      "状态": "可用"
    },
    {
      "份次": 2,
      "可用于": "老人餐",
      "状态": "可用"
    }
  ],
  "提示": "分份来源已留存；跨宴席使用需在可拆券柜台办理或先换发。"
}
```

**ACC-2 店员来源核验（办理后母券视图）**

```json
{
  "凭证号": "NV-ACC-0002",
  "持有人": "H-ACC-2",
  "凭证类型": "new_voucher",
  "当前状态": "reissued",
  "母券号": null,
  "兑换记录号": "CV-0002",
  "面值份数": 2,
  "整券共同适用范围": [],
  "来源链（店员可查）": [
    {
      "分份号": "NV-ACC-0002#P1",
      "来源旧号": "OLD-B1",
      "捐款编号": "D-CHILD-2026",
      "捐款名称": "2026新登记儿童营养捐款编号",
      "批准用途范围": "CHILDREN",
      "实际可验用途": "儿童餐",
      "是否已交餐": true
    },
    {
      "分份号": "NV-ACC-0002#P2",
      "来源旧号": "OLD-B2",
      "捐款编号": "D-ELDER",
      "捐款名称": "敬老餐专项捐助",
      "批准用途范围": "ELDER",
      "实际可验用途": "老人餐",
      "是否已交餐": true
    }
  ],
  "换发子券": [
    "NV-ACC-0002-S1",
    "NV-ACC-0002-S2"
  ],
  "转换记录": {
    "conversion_id": "CV-0002",
    "confirmation_id": "CF-ACC-2",
    "new_no": "NV-ACC-0002",
    "holder_id": "H-ACC-2",
    "old_nos": [
      "OLD-B1",
      "OLD-B2"
    ],
    "donation_ids": [
      "D-CHILD-2026",
      "D-ELDER"
    ],
    "scopes": [
      "CHILDREN",
      "ELDER"
    ],
    "at": "2026-12-02T12:00:00+08:00"
  }
}
```

**ACC-2-S1 换发子券店员核验**

```json
{
  "凭证号": "NV-ACC-0002-S1",
  "持有人": "H-ACC-2",
  "凭证类型": "split_child",
  "当前状态": "consumed",
  "母券号": "NV-ACC-0002",
  "兑换记录号": "CV-0002",
  "面值份数": 1,
  "整券共同适用范围": [
    "CHILDREN"
  ],
  "来源链（店员可查）": [
    {
      "分份号": "NV-ACC-0002#P1",
      "来源旧号": "OLD-B1",
      "捐款编号": "D-CHILD-2026",
      "捐款名称": "2026新登记儿童营养捐款编号",
      "批准用途范围": "CHILDREN",
      "实际可验用途": "儿童餐",
      "是否已交餐": true
    }
  ],
  "换发子券": []
}
```

**店台账汇总**

```json
{
  "shop_id": "GY-ACCEPT-01",
  "宴席与餐位": [
    {
      "code": "ELDER",
      "名称": "老人餐",
      "总餐位": 6,
      "剩余餐位": 3,
      "已交份数": 3
    },
    {
      "code": "CHILDREN",
      "名称": "儿童餐",
      "总餐位": 4,
      "剩余餐位": 3,
      "已交份数": 1
    }
  ],
  "已领取簿条数": 4,
  "已交餐汇总": {
    "ELDER": 3,
    "CHILDREN": 1
  },
  "待补条数": 2,
  "换发次数": 1,
  "设备": [
    {
      "device_id": "SPLIT-01",
      "name": "班次唯一可拆券设备",
      "reissue_capacity": 1,
      "jobs_used": 1,
      "remaining_jobs": 0
    }
  ]
}
```

## 标题问题 · 一百张旧券换面额后公益店能收下哪几张（50 张新券）

输入信封含 100 张旧券、4 笔捐款批准范围（含新捐款编号 D-CHILD / D-DIA）与 50 条确认；按同持有人两两配对签发 50 张面值两份新券，100 个旧号全部标记用讫，无剩余未用旧券。

公益店班次宴席与餐位：老人餐(ELDER) 30 位；儿童餐(CHILDREN) 14 位；低糖定制餐(DIABETIC) 7 位；社区大众宴(COMMUNITY) 20 位。

选定的分份路线（路线一）逐份匹配用途与餐位、整券原子受理：可完整收下并真实交餐 35 张（共 70 份），待补 15 张（原因分布 {'SEAT_SHORTFALL': 15}）。

对照的整券路线：可签收 33 张，待补 17 张；差异来自混合受限用途券在整券设备上无共同宴席，需换发后才能分宴。

下表列出分份路线全部受理/待补券（完整 JSON 见 output/batch_report.json）。

分份路线受理清单（受理 35 / 待补 15）

| 新券号 | 结果 | 路径 | 原因码 | 分份去向与来源 |
| --- | --- | --- | --- | --- |
| NV100-0001 | 真实交餐 | split | OK | NV100-0001#P1->ELDER(OLD-0001/D-ELDER); NV100-0001#P2->ELDER(OLD-0002/D-ELDER) |
| NV100-0002 | 真实交餐 | split | OK | NV100-0002#P1->ELDER(OLD-0003/D-ELDER); NV100-0002#P2->ELDER(OLD-0004/D-ALL) |
| NV100-0003 | 真实交餐 | split | OK | NV100-0003#P1->ELDER(OLD-0005/D-ALL); NV100-0003#P2->ELDER(OLD-0006/D-ALL) |
| NV100-0004 | 真实交餐 | split | OK | NV100-0004#P1->ELDER(OLD-0007/D-ELDER); NV100-0004#P2->CHILDREN(OLD-0008/D-CHILD) |
| NV100-0005 | 真实交餐 | split | OK | NV100-0005#P1->ELDER(OLD-0009/D-ELDER); NV100-0005#P2->ELDER(OLD-0010/D-ALL) |
| NV100-0006 | 真实交餐 | split | OK | NV100-0006#P1->ELDER(OLD-0011/D-ELDER); NV100-0006#P2->COMMUNITY(OLD-0012/D-ALL) |
| NV100-0007 | 真实交餐 | split | OK | NV100-0007#P1->ELDER(OLD-0013/D-ALL); NV100-0007#P2->COMMUNITY(OLD-0014/D-ALL) |
| NV100-0008 | 真实交餐 | split | OK | NV100-0008#P1->CHILDREN(OLD-0015/D-CHILD); NV100-0008#P2->CHILDREN(OLD-0016/D-CHILD) |
| NV100-0009 | 真实交餐 | split | OK | NV100-0009#P1->CHILDREN(OLD-0017/D-CHILD); NV100-0009#P2->ELDER(OLD-0018/D-ALL) |
| NV100-0010 | 真实交餐 | split | OK | NV100-0010#P1->ELDER(OLD-0019/D-ELDER); NV100-0010#P2->ELDER(OLD-0020/D-ELDER) |
| NV100-0011 | 真实交餐 | split | OK | NV100-0011#P1->ELDER(OLD-0021/D-ELDER); NV100-0011#P2->ELDER(OLD-0022/D-ELDER) |
| NV100-0012 | 真实交餐 | split | OK | NV100-0012#P1->ELDER(OLD-0023/D-ELDER); NV100-0012#P2->COMMUNITY(OLD-0024/D-ALL) |
| NV100-0013 | 真实交餐 | split | OK | NV100-0013#P1->DIABETIC(OLD-0025/D-DIA); NV100-0013#P2->DIABETIC(OLD-0026/D-DIA) |
| NV100-0014 | 真实交餐 | split | OK | NV100-0014#P1->DIABETIC(OLD-0027/D-DIA); NV100-0014#P2->COMMUNITY(OLD-0028/D-ALL) |
| NV100-0015 | 真实交餐 | split | OK | NV100-0015#P1->ELDER(OLD-0029/D-ELDER); NV100-0015#P2->DIABETIC(OLD-0030/D-DIA) |
| NV100-0016 | 真实交餐 | split | OK | NV100-0016#P1->COMMUNITY(OLD-0031/D-ALL); NV100-0016#P2->COMMUNITY(OLD-0032/D-ALL) |
| NV100-0017 | 真实交餐 | split | OK | NV100-0017#P1->ELDER(OLD-0033/D-ELDER); NV100-0017#P2->COMMUNITY(OLD-0034/D-ALL) |
| NV100-0018 | 真实交餐 | split | OK | NV100-0018#P1->CHILDREN(OLD-0035/D-CHILD); NV100-0018#P2->COMMUNITY(OLD-0036/D-ALL) |
| NV100-0019 | 真实交餐 | split | OK | NV100-0019#P1->CHILDREN(OLD-0037/D-CHILD); NV100-0019#P2->CHILDREN(OLD-0038/D-CHILD) |
| NV100-0020 | 真实交餐 | split | OK | NV100-0020#P1->ELDER(OLD-0039/D-ELDER); NV100-0020#P2->CHILDREN(OLD-0040/D-CHILD) |
| NV100-0021 | 真实交餐 | split | OK | NV100-0021#P1->ELDER(OLD-0041/D-ELDER); NV100-0021#P2->COMMUNITY(OLD-0042/D-ALL) |
| NV100-0022 | 真实交餐 | split | OK | NV100-0022#P1->ELDER(OLD-0043/D-ELDER); NV100-0022#P2->ELDER(OLD-0044/D-ELDER) |
| NV100-0023 | 真实交餐 | split | OK | NV100-0023#P1->COMMUNITY(OLD-0045/D-ALL); NV100-0023#P2->COMMUNITY(OLD-0046/D-ALL) |
| NV100-0024 | 真实交餐 | split | OK | NV100-0024#P1->DIABETIC(OLD-0047/D-DIA); NV100-0024#P2->COMMUNITY(OLD-0048/D-ALL) |
| NV100-0025 | 真实交餐 | split | OK | NV100-0025#P1->DIABETIC(OLD-0049/D-DIA); NV100-0025#P2->DIABETIC(OLD-0050/D-DIA) |
| NV100-0026 | 真实交餐 | split | OK | NV100-0026#P1->CHILDREN(OLD-0051/D-CHILD); NV100-0026#P2->COMMUNITY(OLD-0052/D-ALL) |
| NV100-0027 | 真实交餐 | split | OK | NV100-0027#P1->ELDER(OLD-0053/D-ELDER); NV100-0027#P2->COMMUNITY(OLD-0054/D-ALL) |
| NV100-0028 | 真实交餐 | split | OK | NV100-0028#P1->COMMUNITY(OLD-0055/D-ALL); NV100-0028#P2->ELDER(OLD-0056/D-ALL) |
| NV100-0029 | 真实交餐 | split | OK | NV100-0029#P1->ELDER(OLD-0057/D-ELDER); NV100-0029#P2->CHILDREN(OLD-0058/D-CHILD) |
| NV100-0030 | 真实交餐 | split | OK | NV100-0030#P1->ELDER(OLD-0059/D-ELDER); NV100-0030#P2->ELDER(OLD-0060/D-ELDER) |
| NV100-0031 | 待补 | split | SEAT_SHORTFALL | 分份 NV100-0031#P1 的相容宴席 ['DIABETIC'] 均无剩余餐位 |
| NV100-0032 | 待补 | split | SEAT_SHORTFALL | 分份 NV100-0032#P1 的相容宴席 ['DIABETIC'] 均无剩余餐位 |
| NV100-0033 | 真实交餐 | split | OK | NV100-0033#P1->ELDER(OLD-0065/D-ELDER); NV100-0033#P2->COMMUNITY(OLD-0066/D-ALL) |
| NV100-0034 | 真实交餐 | split | OK | NV100-0034#P1->CHILDREN(OLD-0067/D-ALL); NV100-0034#P2->COMMUNITY(OLD-0068/D-ALL) |
| NV100-0035 | 真实交餐 | split | OK | NV100-0035#P1->CHILDREN(OLD-0069/D-CHILD); NV100-0035#P2->COMMUNITY(OLD-0070/D-ALL) |
| NV100-0036 | 待补 | split | SEAT_SHORTFALL | 分份 NV100-0036#P2 的相容宴席 ['DIABETIC'] 均无剩余餐位 |
| NV100-0037 | 真实交餐 | split | OK | NV100-0037#P1->ELDER(OLD-0073/D-ELDER); NV100-0037#P2->CHILDREN(OLD-0074/D-ALL) |
| NV100-0038 | 待补 | split | SEAT_SHORTFALL | 分份 NV100-0038#P2 的相容宴席 ['CHILDREN'] 均无剩余餐位 |
| NV100-0039 | 真实交餐 | split | OK | NV100-0039#P1->COMMUNITY(OLD-0077/D-ALL); NV100-0039#P2->CHILDREN(OLD-0078/D-ALL) |
| NV100-0040 | 待补 | split | SEAT_SHORTFALL | 分份 NV100-0040#P1 的相容宴席 ['ELDER'] 均无剩余餐位 |
| NV100-0041 | 待补 | split | SEAT_SHORTFALL | 分份 NV100-0041#P1 的相容宴席 ['ELDER'] 均无剩余餐位 |
| NV100-0042 | 待补 | split | SEAT_SHORTFALL | 分份 NV100-0042#P1 的相容宴席 ['CHILDREN'] 均无剩余餐位 |
| NV100-0043 | 待补 | split | SEAT_SHORTFALL | 分份 NV100-0043#P1 的相容宴席 ['ELDER'] 均无剩余餐位 |
| NV100-0044 | 待补 | split | SEAT_SHORTFALL | 分份 NV100-0044#P2 的相容宴席 ['ELDER', 'CHILDREN', 'DIABETIC', 'COMMUNITY'] 均无剩余餐位 |
| NV100-0045 | 待补 | split | SEAT_SHORTFALL | 分份 NV100-0045#P1 的相容宴席 ['DIABETIC'] 均无剩余餐位 |
| NV100-0046 | 待补 | split | SEAT_SHORTFALL | 分份 NV100-0046#P1 的相容宴席 ['ELDER'] 均无剩余餐位 |
| NV100-0047 | 待补 | split | SEAT_SHORTFALL | 分份 NV100-0047#P2 的相容宴席 ['ELDER', 'CHILDREN', 'DIABETIC', 'COMMUNITY'] 均无剩余餐位 |
| NV100-0048 | 待补 | split | SEAT_SHORTFALL | 分份 NV100-0048#P1 的相容宴席 ['ELDER'] 均无剩余餐位 |
| NV100-0049 | 待补 | split | SEAT_SHORTFALL | 分份 NV100-0049#P1 的相容宴席 ['CHILDREN'] 均无剩余餐位 |
| NV100-0050 | 待补 | split | SEAT_SHORTFALL | 分份 NV100-0050#P1 的相容宴席 ['DIABETIC'] 均无剩余餐位 |

**分份路线汇总**

```json
{
  "新券总数": 50,
  "可收下并交餐": 35,
  "待补/拒收": 15,
  "已交份数": 70,
  "待补券号": [
    "NV100-0031",
    "NV100-0032",
    "NV100-0036",
    "NV100-0038",
    "NV100-0040",
    "NV100-0041",
    "NV100-0042",
    "NV100-0043",
    "NV100-0044",
    "NV100-0045",
    "NV100-0046",
    "NV100-0047",
    "NV100-0048",
    "NV100-0049",
    "NV100-0050"
  ],
  "待补原因分布": {
    "SEAT_SHORTFALL": 15
  }
}
```

**整券路线汇总（对照）**

```json
{
  "新券总数": 50,
  "可收下并交餐": 33,
  "待补/拒收": 17,
  "已交份数": 66,
  "待补券号": [
    "NV100W-0004",
    "NV100W-0015",
    "NV100W-0020",
    "NV100W-0025",
    "NV100W-0029",
    "NV100W-0031",
    "NV100W-0032",
    "NV100W-0036",
    "NV100W-0040",
    "NV100W-0041",
    "NV100W-0042",
    "NV100W-0043",
    "NV100W-0045",
    "NV100W-0046",
    "NV100W-0048",
    "NV100W-0049",
    "NV100W-0050"
  ],
  "待补原因分布": {
    "NEED_REISSUE": 6,
    "SEAT_SHORTFALL": 11
  }
}
```

**旧号防重检查**

```json
[
  {
    "name": "首条确认记录重放被拒",
    "ok": true,
    "detail": "ConfirmationError: 兑换确认记录 CF-001 已处理过，不得重复兑换"
  },
  {
    "name": "旧号 OLD-0001/OLD-0002 重复兑换被拒",
    "ok": true,
    "detail": "旧号 OLD-0001 已用过，不可重复换"
  }
]
```

## 附：结论

- 全部自动核验项 16/16 通过。
- 情形一（NV-NAR-0001=[老人,通用]，老桌2餐位）：真实交餐 2 份。
- 情形二（首份用途改为儿童餐）：老人桌仅 1 份相容，原两份整单登记待补（PURPOSE_MISMATCH）。
- 情形三（用途恢复但老人餐位仅剩1）：仍登记待补（SEAT_SHORTFALL），不超发。
- 验收班次：首单 NV-ACC-0001 经整券路径真实交餐 2 份（两路均可行）；混合券 NV-ACC-0002 经 SPLIT-01 换发后老人/儿童各真实交餐 1 份；混合券 NV-ACC-0003 因唯一拆券设备额度（1单）用尽，两桌登记待补。
- 一百张旧券 -> 50 张两份新券，旧号全部用讫；分份路线下公益店可完整收下 35 张，整券路线下可签收 33 张；明细见 output/batch_report.json。
