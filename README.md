# 违约基金演练台（Default-Fund Drill Platform）

为虚构清算所实现的一套离线、可复算、带签章单据的违约基金演练程序。全部金额使用
`fractions.Fraction` 精确有理数，支持 `1/3`、`19/2` 等比例分摊，不做浮点截断。

## 直接运行

```bash
# 运行课程主持人端到端季账，并把全部单据写入 ./output
python3 -m fund_drill.cli demo --output output

# 运行 10 个单元/端到端测试
python3 -m fund_drill.cli selftest

# 校验某张金库日结联的 HMAC-SHA256 签章
python3 -m fund_drill.cli verify-manifest \
  output/manifests/MF-TREASURY-B-20261202.json \
  --key course-treasury-b-hmac-key
```

也可以执行：

```bash
./run_demo.sh
```

仅依赖 Python 3.11 标准库。演示密钥写在 `fund_drill/demo.py`，只用于演练；真实部署应把
HMAC 密钥替换为本地签名软件管理的密钥或非对称签名密钥。

## 题目算例的答案

题设数字：

- 第一、二层（违约人保证金、清算所本级专款）耗尽后，残余损失为 **14**；
- 事件发生时甲、乙预付层实际余额分别为 **4、2**；
- 预付层按余额比例全部耗尽：甲扣 **4**、乙扣 **2**，追缴缺口为 **8**；
- 甲、乙事前权重均为 `1`；
- 本季累计上限剩余分别为甲 **3**、乙 **9**；已开出但未付款的单也占上限。

无约束时各应分 `8 × 1/2 = 4`。甲的临时份额 4 超过剩余上限 3，因此甲只签
`CALL-002-A=3` 并触顶；甲留下的 1 个单位在未达限的乙中按同权重续分，乙最终签
`CALL-002-B=5`。

**第三张/本轮关键追缴单由乙补足差额：甲 3、乙 5。**

变体：

- 确认损失少 2：第一/二层后残余 12，预付层仍消耗 6，缺口 6，结果为 **甲 3、乙 3**；
- 乙柜有 5，但 2 已先锁给别案，当日只能支付/到账 3，`CALL-002-B` 保留已开未付 2；
  次日乙补入自有资金后以新拨款 `APR-20261203-B-001=2` 跨日补交，按实际到账结案。

生成的可读答案见 [`output/ANSWER.md`](output/ANSWER.md)，完整课程账见
[`output/course-ledger.md`](output/course-ledger.md)。

## 选择的回单路线

本程序实现题目中的第二条路线：

> 各金库当日把本案“已确认到账 + 在途”的回单形成签章日结联，交给清算所导入；
> 清算所按同一拨款编号/回单编号复核、去重，并以最终实际到账冲减尚欠。

实现位置：

- `fund_drill/treasury.py`：独立金库、到期顺序、准部分交、别案锁款、拨款、回单、签章日结联；
- `fund_drill/manifests.py`：验签、导入、按 `receipt_id` 和 `appropriation_id` 去重、
  在途转到达、冲突拦截、重复送达识别；
- `fund_drill/signing.py`：确定性 canonical JSON + HMAC-SHA256 签章/验签；
- `fund_drill/reports.py`：按日签出会员收款、尚欠、上限、基金真正能动用金额，
  以及会员自算单和课程追踪 Markdown。

若某柜交付日结联后断联，已导入并验签的日结联仍可支持当日对账；本路线不依赖关账时的
实时索回单应答。日结范围以 `receipt_cutoff` 为界，之后才实际到账的拨款进入其到账日账。

## 核心业务规则

1. 每个事件具名登记：事件 ID、名称、时间、确认损失、违约人、违约人保证金、
   清算所本级专款、存续成员、权重、季上限和事件时预付余额。
2. 支用次序固定：
   `违约人保证金 → 清算所本级专款 → 存续成员预付余额（按事件时实际余额比例）→ 追缴单`。
3. 预付层最多用完；每成员的消耗立即写回其 `prepay_balance`，下一次事件使用扣后余额。
4. 追缴按事前正权重比例分配；成员的可开额度为
   `cap_total - cap_used`，其中 `cap_used` 包含本周期所有已签发单，即使尚未付款。
5. 某户先触顶后，剩余缺口在其余未达限户中按权重迭代续分；所有户都触顶仍有缺口时，
   记为 `unissued_cap_shortfall`，不得预支下一季上限。
6. 金库只处理本会员的单，按到期顺序逐单支付，允许部分交；不能跨会员搬款。
7. 清算所不读取金库余额、授权日期或别案锁款；这些事实只通过金库签章回单/日结联进入账本。
8. 只有 `arrived` 回单冲减 `paid_confirmed`；`in_transit` 单独列示，不计入已收。
9. 每日账分开列示：
   - 当日确认收款 / 当日在途回单；
   - 单已开却未付（`issued_but_unpaid`）；
   - 上限不足而未开（`cap_shortfall_unissued`）；
   - 基金真正能动用金额（剩余本级专款 + 剩余预付层 + 已确认到账追缴现金）。

## 课程季数据

`demo.py` 编排了一个结算周期 `COURSE-2026-W49`，包含两次连续违约：

| 事件 | 损失 | 保证金 | 本级专款 | 预付层消耗 | 追缴单 | 付款结果 |
|---|---:|---:|---:|---:|---|---|
| `EVT-001` 2026-12-01 | 32 | 4 | 6 | 甲8/乙4，预付层耗尽 | `CALL-001-A=5`、`CALL-001-B=5` | 两柜当日足付 |
| `EVT-002` 2026-12-02 | 26（第一/二层后残余14） | 5 | 7 | 甲4/乙2，预付层耗尽 | `CALL-002-A=3`（触顶）、`CALL-002-B=5` | 甲足付；乙被别案锁2，当日实收3、欠2 |
| `2026-12-03` 跨日补交 | — | — | — | — | `APR-20261203-B-001=2` | 乙尾款到账，`CALL-002-B` 结案 |

`EVT-001` 使甲的季上限从 8 用掉 5，剩余 3；使乙的季上限从 14 用掉 5，剩余 9。
`EVT-001` 后甲/乙预付层曾耗尽，课程脚本记录了明确的预付补足凭证
`TOPUP-20261201-A=4`、`TOPUP-20261201-B=2`，随后形成题设 `EVT-002` 的事件时余额 4/2。

## 输出目录

```text
output/
├── ANSWER.md                         # 直接回答第三张单由谁补足
├── course-ledger.md                  # 课程主持人账 + 单据到受限层追踪
├── worked-examples.json              # 题设算例、少2变体、锁款变体、全员触顶边界
├── summary.json                      # 季账汇总、导入批次、断言结果
├── events/                           # 两个已签章事件分配/开单决策
├── manifests/                        # 五张金库签章日结联（含重复导入演示）
├── statements/                       # 三张清算所签章逐日会员账
├── member-recompute/                 # 甲/乙各自可复算的预付消耗与追缴单
├── treasury/                         # 课程侧独立金库本地记录（现金、锁、拨款、回单）
└── audit/                            # 别案锁款、锁款结算、预付补足、断联索回单受阻凭证
```

## 代码结构

```text
fund_drill/
├── rational.py      # Fraction 精确有理数与 JSON 序列化
├── signing.py       # canonical JSON + HMAC 签章/验签
├── allocation.py    # 两层瀑布、预付比例消耗、上限迭代续分
├── world.py         # 周期成员、事件登记、追缴单、调用状态
├── treasury.py      # 独立金库、付款队列、部分交、别案锁、日结联
├── manifests.py    # 日结联导入、验签、去重、状态迁移
├── reports.py       # 日账、会员自算、课程追踪 Markdown
├── demo.py          # 题设算例 + 两次连续违约 + 跨日补交端到端脚本
└── cli.py           # demo / selftest / verify-manifest
tests/
├── test_allocation.py
└── test_platform.py
```

## 作为库使用

```python
from fund_drill.world import World
from fund_drill.allocation import allocate_calls

world = World("2026-Q4", b"clearing-key")
world.add_member("A", "甲", weight=1, cap_total=10, prepay_balance=4)
world.add_member("B", "乙", weight=1, cap_total=14, prepay_balance=2)
world.house_special_balance = 20

event = world.register_event({
    "event_id": "EVT-001",
    "name": "示例违约",
    "occurred_at": "2026-12-02T09:00:00+08:00",
    "due_at": "2026-12-02T17:00:00+08:00",
    "defaulter_id": "D",
    "confirmed_loss": 26,
    "defaulter_margin_amount": 5,
    "house_fund_amount": 7,
    "survivor_ids": ["A", "B"],
})
```

金库与回单导入见 `fund_drill/demo.py`，可直接复制编排方式。

## 测试覆盖

- 题设标准算例与损失少 2 变体；
- 所有成员触顶后保留未开缺口且不借下季上限；
- 精确有理权重与分数上限；
- 预付比例消耗并真实写回余额；
- 在途回单 → 最终到账 → 日账；
- 实付后退单/退回、退款回柜、同案补齐拨款与审计轨迹；
- 同一日结联重复送达、同拨款编号新回单重复送达；
- 篡改签章被拒绝；
- 别案先锁导致准部分交；
- 端到端生成全套签章单据并验证签名和关键分类。

运行结果：`10 tests OK`。
