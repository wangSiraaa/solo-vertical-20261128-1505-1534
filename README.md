# 强制退仓编排模拟程序（forced-exit）

> 同一份压力模型换了一家托管行，强制退出清单为什么变了？
>
> **结论先行**：压力估值层（批准的合成单价压力表、具名仓簿、付款单）两次运行完全相同
> （C1 客户 X=6、Y=4、目标 6）。变化来自**托管结算柜独立持有的凭据与质押核验**：
> 旧柜 `CUST-OLD` 下 `C1-X` 凭据可用、本窗实退 6，最小路线只动 X 即足额，Y 按
> “同一时点多个足额方案优先少动仓位”留仓；新柜 `CUST-NEW` 的质押档案
> `PL-C1-X-001` 证明 `C1-X` 早在 2026-05-11 即质押且不能释放，X 被托管硬约束剔出
> 可执行清单（纯估值清单仍写 X，但执行路线改为只退 Y 的真实 4），6 元目标留下
> **2 元欠款**，X 作为质押冻结的尾部头寸保留并可按 `pledge_id / order_id / receipt_no` 回查。
>
> 复现：`python3 -m forced_exit run switch_c1_compare`（完整对照报告见
> `output/forced_exit_report.md`）。

本项目用纯 Python 标准库实现，无第三方依赖，Python ≥ 3.10。

## 1. 题面要求 → 实现落点

| 题面要求 | 实现 |
| --- | --- |
| 批准合成单价压力表 + 具名仓簿合起来核，列出可立即平掉 / 等下一窗口 / 不可拆还券组合 | `data/pressure_prices.json`、`data/positions.json`；`forced_exit/planning.py` 的 `build_units` / `custody_view`；报告第 2 节四桶 `IMMEDIATE / NEXT_WINDOW / LOCKED_COMBO / BLOCKED` |
| 每项出清有当窗真正可用净回款与留下的余头寸风险 | `UnitCustodyView.window_realizable`（托管口径）与 `UnitValuation.net_valued`（压力表口径）并列；`engine.build_residuals` 给出每条尾部的压力敞口与原因码 |
| 来源文件可更正已批准负债数 | `data/corrections.json` + `data/source_files/`；`pricing.effective_obligations` 应用 `CORR-LIAB-C1-7`（O-C1-1 6→7，保留 `corrected_from`）；另有压力表更正 `CORR-PRICE-X-5`（X 6→5） |
| 报告须说明保留尾部头寸原因 | 残尾原因码：`NOT_SELECTED_MIN_MOVES / PLEDGED_BLOCKED / CREDENTIAL_UNAVAILABLE / RECEIPT_MISSING / COMBO_WAITING_OTHER_LEG / BATCH_GATE_PENDING / VALUATION_ONLY`，报告第 6、7 节逐条中文说明 |
| 同一场景评估组合内互相抵消的腿，不得把分开估值的最好净回款相加 | `pricing.build_snapshot` 保证一次请求只有一张快照；`pricing.value_unit` 按带符号现金流净额化。C4 场景 Z 多空各一 @6 → 净 0，而错误绝对值相加为 12（测试 `test_z_long_short_net_to_zero_not_sum_of_best`） |
| 不可拆组合不得推荐为单腿 | 组合以 `COMBO(atomic)` 为最小枚举单元，子集枚举整体出现；C3 锁组合场景的候选单元只有 `PAIR-C3-LOCKED`，路线中不可能出现单独的 C3-A/C3-B |
| 托管柜独立持有凭据、实到账回款、付款截止；消费计划、以实落账款冲减目标 | `custody.CustodyDesk`（凭据/质押/回执/账页/付款台账/时间线）；`CustodyDesk.post_arrival` 是“托管实到账”录入功能 |
| 同一时点多个足额方案优先少动仓位 | `planning.rank_route` 排序键：估值覆盖足额 → 托管付清 → 未付缺口 → 动腿数 → 单元数 → 路线 id；`c1_baseline` 中 `ROUTE-C1-X` 排名第一 |
| 未付款按所选路线承诺记欠款或待确认，原单可回查 | `ShortfallRecord(ARREARS/PENDING, OPEN/CURED/RESOLVED)`；`ExitOrder`、`PaymentRecord`、回执号、账页分录全部带稳定 id；`trace_residual` 汇总回查索引 |
| 小例三步扰动（基线 / X→5 须 X+Y / 质押真实最多 4 留 2 欠） | 场景 `c1_baseline`、`c1_price_x5`、`c1_pledge_new_custodian` + 对比 `switch_c1_compare`，测试 `TestSmallExampleC1` |
| 新客户成对归还、缺一边回执不得记全额已办 | `c2_pair_missing_receipt`（P 回执 3 已到冻结、Q 回执 MISSING → 组合 WAITING、6 元记 PENDING）；`c2_pair_recovery` 与测试 `test_07_post_arrival_api_recovers_pair` 演示补录后联合核销结清 |
| 当班预授权保守完整批次，齐腿一起核销才释放现金；晚腿卡住整批 | `CommitMode.BATCH`：`CustodyDesk._release_batch_if_complete`；`c3_batch_independent`：第 1 格 A 的 4 到账仍冻结，O-C3-1 的 2 记 ARREARS，第 2 格 B 到账、整批释放 8 后补 2 付 4 |
| 每出一腿后重算，已入账现金先用于不可延义务 | `CommitMode.ITEM` + `_cutoff_waterfall`（严格按 `due_cell` 排序，未到期单不提前付）；`c3_item_independent`：第 1 格真实 4 到账先付 2、留 2，第 2 格再付 4 |
| 同对改成不可拆成对合同后逐项方式也要等两腿齐 | `c3_pair_locked_item`（ITEM + atomic combo）：第 1 格不付款、记欠 2，第 2 格齐腿释放后补付；与 `c3_pair_locked_batch` 时点一致 |
| 提供估值出清请求、托管实到账、剩余头寸回查功能；复核者另录新价格与新质押 | 公共 API：`engine.valuation_liquidation_request`、`custody.CustodyDesk.post_arrival`、`engine.trace_residual`；`review.ReviewDesk.record_price/record_pledge` + CLI `review price/pledge` + HTTP `/api/review/*` |

## 2. 快速开始

```bash
# 运行全部 12 个规范场景，生成：
#   output/forced_exit_report.md       （完整中文报告，含托管行对比）
#   output/forced_exit_report.json     （全部结构化结果）
#   output/runs/<scenario_id>.json     （单场景结果）
python3 -m forced_exit demo

# 单个场景的中文报告 / JSON
python3 -m forced_exit run c1_baseline
python3 -m forced_exit run switch_c1_compare
python3 -m forced_exit run c3_batch_independent --json

# 列出场景
python3 -m forced_exit scenarios

# 功能一：估值出清请求（可换托管行、挂更正号）
python3 -m forced_exit valuation --customer C1 --custodian CUST-NEW

# 复核员另录新价格 / 新质押（追加到 data/review_overrides.json，批准正本不改）
python3 -m forced_exit review price  --instrument SYN-Z --net 7 --reviewer 复核甲
python3 -m forced_exit review pledge --leg C1-X --pledgee 某质押权人 --reviewer 复核乙
python3 -m forced_exit run c1_baseline            # 默认叠加复核台账重估

# 可选 HTTP 服务（stdlib）
python3 -m forced_exit serve --port 8000
#   GET  /health | GET /scenarios
#   POST /api/valuation | /api/run | /api/review/price | /api/review/pledge
```

## 3. 测试

```bash
python3 -m unittest discover -s tests -t . -v
# 或 bash run_tests.sh
```

22 个用例覆盖题面全部数字断言（含逐格台账、欠款补付、待确认恢复、净额化、
复核覆盖、CLI 子进程与 HTTP 冒烟）。

## 4. 作为库调用（三大功能面）

```python
from forced_exit import load_workspace, valuation_liquidation_request, run_scenario, trace_residual
from forced_exit.review import ReviewDesk

ws = load_workspace("data")

# 功能一：估值出清请求（同场景快照 + 分桶清单 + 纯估值最小路线）
req = valuation_liquidation_request("C1", custodian_id="CUST-NEW", ws=ws)
print(req.buckets, req.valuation_plan)

# 端到端运行一个规范场景（内部完成规划择优 + 托管逐格结算）
report = run_scenario("c1_pledge_new_custodian", ws=ws)
print(report.headline)
print(report.chosen_route, report.execution["shortfalls"], report.residuals)

# 功能二：托管实到账（有状态柜；也可直接用 report.desk）
desk = report.desk                      # 或 CustodyDesk(...) 自行组装
desk.post_arrival("C2-Q", cell=1, amount=5, receipt_no="RCPT-NEW-...")
desk.run_through(1)

# 功能三：剩余头寸与原单回查
trace = trace_residual(report)
print(trace["residuals"], trace["original_order_trace"])

# 复核员另录（内存或 JSON 台账）
review = ReviewDesk()
review.record_price("SYN-Z", 7, reviewer="复核甲")
review.record_pledge("C1-X", "质押权人", reviewer="复核乙")
report2 = run_scenario("c1_baseline", ws=ws, review=review)
```

## 5. 关键建模约定（避免常见错误）

1. **两层数字不混用**：压力表/更正/复核价给出“压力估值净回款”，用于强制清单的模型口径；
   托管柜回执给出“真正走到账页的交割回款”和格次，用于结算冲减。路线选择以估值覆盖为
   强制清单 mandate，同时把托管凭据/质押作为**硬闸门**、回执格次作为**时间约束**；
   执行结果（结余/欠款/待确认）全部来自托管账页。
2. **组合净额化只用一张快照**：`build_snapshot` 在一次请求内唯一；多空互抵腿按
   `side.sign * quantity * net_unit` 求和。不存在“每条腿各自挑最好价格再相加”的入口。
3. **不可拆组合是原子单元**：枚举子集时 `COMBO(atomic)` 要么整体入选要么不入选；
   结算时任一腿缺确认回执，组合不核销、现金不释放，缺边情形记 `PENDING` 而非全额已办。
4. **两种承诺的现金闸门**：
   - `ITEM`：单腿回执即释放；原子组合等所有腿齐；每个截止格只处理 `due_cell <= c` 的单，
     按 `(due_cell, 可延性, id)` 排序 waterfall。
   - `BATCH`：批次内所有单元都 DELIVERED 后才一次性 RELEASE；截止未付先记 `ARREARS`，
     后续格到账后按到期顺序补付并把原记录置 `CURED`（原记录保留历史）。
5. **更正与复核只做叠加留痕**：`data/pressure_prices.json`、`data/positions.json`、
   `data/obligations.json`、`data/custodians.json` 为批准/柜端正本；来源更正见
   `data/corrections.json` 与 `data/source_files/`；复核记录写 `data/review_overrides.json`
   （或 `--path`/临时路径），优先级 复核 > 来源更正 > 批准。

## 6. 目录结构

```
data/
  pressure_prices.json        批准的合成单价压力表
  positions.json              具名仓簿（C1–C4，含组合/互抵组合）
  obligations.json            各客户付款单与截止格
  corrections.json            来源文件更正台账（价格 + 负债数）
  source_files/               更正来源文件原件（合成）
  custodians.json             两家托管柜：凭据/质押/独立回执
  scenarios.json              12 个规范场景（题面全部小例/压力例）
  review_overrides.json        复核员另录台账（初始空）
forced_exit/
  model.py                    领域模型与枚举
  loader.py                   数据加载与索引
  pricing.py                  单快照估值与同场景净额化
  review.py                   复核覆盖台账
  planning.py                出清单元、托管视图、路线枚举与择优
  custody.py                 托管结算柜 + 逐格结算/欠款/待确认
  engine.py                   三大功能 + 场景运行 + 托管行对比
  reports.py                  中文 Markdown 报告
  cli.py / __main__.py        命令行
  api.py                      可选 HTTP API（stdlib）
tests/                        22 个 unittest 用例
output/                       demo 生成的报告与逐场景 JSON
run_tests.sh                  一键测试 + 演示
```

## 7. 12 个规范场景与题面映射

| 场景 | 对应题面情节 | 预期核心结果 |
| --- | --- | --- |
| `c1_baseline` | 凑 6；X 实退 6、Y 4，均可用 | 只退 X，Y 少动留仓，付清 6 |
| `c1_price_x5` | 仅压力表 X 降为 5 | 最小清单 X+Y（5+4≥6） |
| `c1_liability_7` | 来源更正已批准负债 6→7 | X+Y（6+4≥7），付 7 |
| `c1_pledge_new_custodian` | 恢复 X=6；新柜证明 X 质押不可释放 | 只退 Y 实 4，欠 2，X 质押尾部 |
| `switch_c1_compare` | 标题问题：同模型换托管行对比 | 旧柜 X 付清；新柜 Y+欠 2，差异表+回答 |
| `c2_pair_missing_receipt` | 新客户成对归还、缺一边回执 | 组合 WAITING，6 元 PENDING，不记全额 |
| `c2_pair_recovery` | 缺边回执第 1 格补到 | 齐腿联合核销，付清 6，记录 RESOLVED |
| `c3_item_independent` | 双格时序·逐项 | 第1格 4 到先付 2；第2格付 4 |
| `c3_batch_independent` | 双格时序·整批 | 第1格记欠 2；第2格齐批释放补付 |
| `c3_pair_locked_item` | 同对改不可拆合同·逐项 | 逐项也等两腿齐，第1格记欠、第2格结清 |
| `c3_pair_locked_batch` | 锁组合 + 整批 | 与上一时点一致 |
| `c4_netting_same_scenario` | 同场景互抵腿估值 | Z 多空净额 0（错误相加 12）；复核改价仍净额 0 |
