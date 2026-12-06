# 本地纸面组合偏离与换仓研究台

一个完全本地、仅依赖 Python 3.11 标准库的教学/审计原型。它把“风险带偏离快照”、
整手与深度约束、费用和单班换手额度、真实纸面成交、现金流/涨跌分离，以及越带触发
状态机串成一条可复现流水线。

完整中文实验报告见 [`reports/REPORT.md`](reports/REPORT.md)，机器可读全量结果见
[`reports/desk_report.json`](reports/desk_report.json)。

## 运行

```bash
cd /workspace
python -m rebalance_desk.cli run --out reports
python -m unittest rebalance_desk.tests.test_desk -v
```

运行后会生成：

- `reports/REPORT.md`：面向人的结论、逐拍表格、成交、episode 和额度报告。
- `reports/desk_report.json`：全部场景的结构化结果。
- `reports/snapshots.jsonl`：不可回写快照审计记录。
- `reports/fills.jsonl`：主组合真实成交与对照分支纸面成交（带 `scenario` 标签）。
- `reports/decisions.jsonl`：每拍规划、约束和执行结果。
- `reports/ledger_events.jsonl`：现金、外部流、成交和费用事件。

## 本交付选择的路线

题目允许“固定再平衡时点”或“越过风险带触发”二选一；本项目交付
**越带触发（band-cross trigger）**：

1. 每拍先建立只追加的 `Snapshot`，其中保存目标版本、完整目标权重、风险带、
   报价时间 `data_as_of`、快照获知时间 `taken_at/visible_through`、当时现金和有效份数。
2. 按每条风险线自己的 band 计算 `deviation = actual_weight - target_weight`；
   只有 `abs(deviation) > band` 才形成触发压力。现金残差线可设置更宽的 band。
3. 规划器围绕价值缺口枚举可行整手组合，影子执行买卖价、费用、现金、深度和
   gross 换手上限，选择使“越带压力”最小的组合；若没有任何整手组合改善，
   不下单并保留原因。
4. 执行时严格按 `SELL -> BUY` 排序；卖出腿先成交，再执行买入腿，两笔成交都进入
   纸面台账和 `fills`。
5. `BandTriggerController` 管理 episode：
   - 首次触发但深度/额度不足：`OPEN_BLOCKED` / `OPEN_PENDING`，原因保留；
   - 下一拍同线反向越带：旧 episode 置 `SUPERSEDED`，旧方向意图不会用新数据执行；
   - 后续快照确认回到带内：`CLOSED_IN_BAND`，残余意向取消；
   - 成交后若当拍影子估值已带内，先进入 `EXECUTED_PENDING_CONFIRMATION`，
     等下一份可见快照确认收口。

## 内置场景结果摘要

### Alpha：微小越带不一定换仓

组合 `P-TEACH-ALPHA` 含两个虚构商品指数、两张虚构票券和现金：

- `CI_ENERGY`：曜石能源指数，3,000 份（30 手）
- `CI_GRAIN`：穹谷谷物指数，2,500 份（25 手）
- `NT_SHORT`：北辰短期票券，2,000 份（20 手）
- `NT_LONG`：北辰两年票券，2,000 份（20 手）
- 现金：100,000.00 CNY；每手 100 份；费率 0.02%；单班 gross 上限 25,000 CNY。

时间线：

| 节拍 | 现象 | 结果 |
|---|---|---|
| 09:30 T0 | 目标 v1 下最大偏离 ±0.20pp，band ±0.25pp | 不触发 |
| 09:35 T1 | `NT_LONG` +0.2797pp，仅越带约 0.03pp；一手约 10,147 CNY，会过度修正 | `NO_FEASIBLE_TRADE`，无成交 |
| 09:40 T2 | `NT_SHORT` -0.80pp、`NT_LONG` +0.80pp | 卖 1 手 `NT_LONG` @103.97；买 1 手 `NT_SHORT` @96.03 |
| 09:45 T3 | 成交后新价格快照：+0.1602pp / -0.2398pp | 均回到 band 内 |
| 09:50 T4 | 正式目标换版 v2，`NT_LONG` 目标 20%→25% | 旧 T1/T2 快照仍为 v1；T4 剩余额度 5,000 不足一手，阻断留痕 |

Alpha 本班真实成交 2 笔，gross 换手段用 20,000.00 / 25,000.00；
期末现金 100,790.00，持仓为 `CI_ENERGY=3000、CI_GRAIN=2500、NT_SHORT=2100、NT_LONG=1900`。
v1 目标下偏离从 09:35 T1 首次越带持续到 09:45 T3 复入，共 10 分钟；T2 成交后 5 分钟得到复入确认。
T4 改用 v2 目标属于另一个目标版本审计区间，不混入 v1 持续时间。

### 现金流与涨跌分离

独立区间中，期初 NAV 1,000,000.00；外部现金预算 +80,000；中间外部追加
`NT_SHORT` 1,000 份（按 99.00 计 99,000）；期末 NAV 1,189,500.00。

桥接结果：

- NAV 变化：+189,500.00
- 外部现金流：+80,000.00
- 外部追加仓位价值：+99,000.00
- 交易费用/价差短差：0（该 demo 无交易）
- 正确价格涨跌 P&L：**+10,500.00**
- 恒等式残差：0.00

因此不能把 189,500 的 NAV 增加全部当成收益。

### 目标改动与深度对照

同一 T2 可见数据下三个分支：

1. `A_base_v1_full_depth`：v1 + 正常深度 → 卖 `NT_LONG` 1 手、买 `NT_SHORT` 1 手，
   期末两条风险线均在带内。
2. `B_target_v2_one_line_changed`：仅把 `NT_LONG` 正式目标从 20% 改为 25%
   （现金残差 10%→5%）→ `NT_LONG` 反转为低配，建议腿变为买入 `NT_LONG` 2 手，
   成交 20,806.00；这证明改目标会改变应换腿。
3. `C_restore_v1_reduce_nt_long_bid_depth_to_zero`：恢复 v1，同时把恢复后卖出方向
   `NT_LONG` 的 bid 报价数量降为 0 → 卖腿阻断，只买入 `NT_SHORT` 1 手
   （9,603.00）；期末 `NT_LONG` 仍为 +0.80pp，作为未调偏离保留。

### Boundary：边界抖动与反向信号收口

组合 `P-BOUNDARY-JITTER` 含两个商品指数和两张票券，触发线为 `CI_BOUND`，
band ±0.70pp，单班 gross 上限 10,000 CNY。

| 时间 | 快照偏离 | 处理 |
|---|---|---|
| 10:00 T0 | 0 | 带内 |
| 10:05 T1 | `CI_BOUND` +0.7389pp，首次真越带；bid depth=0 | `OPEN_BLOCKED`，无成交、额度仍为 0 |
| 10:10 T2 | `CI_BOUND` -0.7614pp，反向越带；旧卖单 episode 被 `SUPERSEDED` | 额度只够 1 手，买入 `CI_BOUND` 100 份 @97.04，成交额 9,704.00，费 1.94 |
| 10:15 T3 | `CI_BOUND` +0.4801pp，复入带内 | episode `CLOSED_IN_BAND`，残余意向取消 |

市场越带持续 10 分钟（`S-BOUND-T1` → `S-BOUND-T3`，两个越带快照）；
真实成交后 5 分钟得到复入确认。本班额度耗用 **9,704.00 / 10,000.00**，剩余 296.00。
期末现金 40,294.06，持仓 `CI_BOUND=5100、CI_ANCHOR=1500、NT_BOUND=2500、NT_ANCHOR=500`。

## 代码结构

```text
rebalance_desk/
  model.py          # 不可变领域对象、枚举、Decimal 类型
  ledger.py         # 纸面台账、估值、现金流/P&L 桥接
  snapshots.py      # 偏离计算、只追加快照存储
  rebalance.py      # 整手枚举、深度/费用/额度约束、执行
  engine.py         # DeskEngine 与越带 episode 状态机
  scenarios.py      # 两个教学组合、对照实验和确定性行情/目标
  reporting.py      # Markdown 报告渲染
  artifacts.py      # JSON/JSONL 写出
  cli.py            # python -m rebalance_desk.cli run
  tests/test_desk.py # 7 个行为测试
```

## 替换行情和风险目标

所有数据都是本地确定性构造，不访问网络。可在 `rebalance_desk/scenarios.py` 中：

- 修改 `alpha_quotes_t*` / `boundary_quotes_t*` 的 `ref/bid/ask/depth_lots`；
- 用 `make_target(...)` 发布新的 `RiskTarget` 版本（权重必须合计为 1）；
- 修改 `SessionConstraints(turnover_cap=...)`、`Instrument.lot_size`、`fee_rate`；
- 新增场景函数并在 `build_report()` 中调用，即可扩展新的行情和目标组合。

快照一旦写入 `SnapshotStore` 或 `reports/snapshots.jsonl` 就不提供更新接口；
目标换版只会产生新 `version` 和新快照，旧快照仍保留当时使用的目标与获知时点。
