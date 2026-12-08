# 组网课堂 · 退出登记簿（Exit Registry Classroom）

一个零第三方依赖的 Python 程序，把“本地确认链排队 → 每日权重配额 → 机架健康热备核算 → 最优腾柜回收 → 拆机登记/卡号查询 → 并发保护或临办重算”做成可运行、可测试的课堂闭环。

## 1. 从空目录安装并运行

要求 Python 3.10+（开发验证环境为 Python 3.11）。

```bash
# 1. 进入本项目目录（源码、pyproject.toml、tests 都在其中）
cd /workspace

# 2. 可选：创建虚拟环境
python3 -m venv .venv
source .venv/bin/activate

# 3. 安装为命令行程序；本项目没有第三方依赖
python -m pip install -e .

# 4. 运行全部规定场景，生成 JSON/Markdown 交接材料
exit-ledger demo --out output
```

如果环境离线且构建隔离无法下载 setuptools，可使用系统已有的 setuptools/wheel：

```bash
python -m pip install -e . --no-build-isolation
```

不安装也可以直接用源码运行（根目录 `main.py` 会自动加入 `src/`）：

```bash
python3 main.py demo --out output
# 或
PYTHONPATH=src python -m exit_registry.cli demo --out output
./run_demo.sh          # 运行演示 + 全部 unittest
./run_tests.sh         # 只运行测试
```

测试也可直接执行：

```bash
PYTHONPATH=src python -m unittest discover -s tests -v
```

## 2. 生成的交接材料

运行 `exit-ledger demo --out output` 后：

| 文件 | 内容 |
| --- | --- |
| `output/classroom-report.json` | 全量机器可读结果、链事件、每日分配、约束报告、并发轨迹 |
| `output/课堂退出登记簿报告.md` | 全部场景的综合运行报告 |
| `output/退出明细.md` | 按生效日交给运营方的排队/份额/日末有效权重明细 |
| `output/最优回收单.md` | 两组共用热备夜班的最优回收顺序、余量、拆机后卡号查询 |
| `output/接班人交接单.md` | 面向接班人的合并交接单 |
| `output/concurrency-trace.json` | 保护路线与临办确认路线的并发顺序轨迹 |
| `output/final-exit-plan.json` | 最终夜班退出计划与已登记批次 |

## 3. 规定场景的实际结论

| 规定情形 | 程序结果 |
| --- | --- |
| 甲退 2、乙退 3，首日配额 5；只拆乙，H 为真实健康热备且要求留 1 台 | 首日按链序分配甲 2、乙 3；乙最后一份当日生效。拆 B 后 H 同时计入 G1/G2，并满足 G1 与 BR-1 各 1 台健康热备，**保护路线和临办确认路线都成功登记乙机拆机**。 |
| 第一天配额据确认链改成 4 | 甲先占 2，乙只分到 2，余 1 保留队首；次日配额继续分配乙 1。首晚 `2026-12-02` 乙未全退，**优化器按链上生效日拦截，首晚不可拆**。 |
| 配额仍为 5，但 H 当天下午实报故障 | 乙虽已链上全退，故障后 G1/BR-1 健康余量为 0；**两条路线都在实际故障后重算并退回乙机拆机单**；保护路线同时释放短期保护。 |
| 两组共用健康热备 H 的夜班 | H 同时列入 G1、G2；最终候选 A/B/C/E 按价格和约束枚举。最优可兑现批次为 **AST-A001 + AST-B002 + AST-C004，总价 390**；同价 120 的 A、B 在搬运顺序中按资产号排列为 A 后 B。E 报价 500 但它是 G3/BR-3 唯一热备，选择即违规，故排除。 |
| 第二批拆“已全退、仍在架、担任本案热备”的 H：保护路线 | 第一案 P1-B 对 `{B,H}` 持有短期保护；第二批 P2-H 的真实线程等待到 P1-B 实办并释放。P1 后 B 已下架，P2 重算发现再拆 H 会使 GC/BR-CONC 余量为 0，**第二批挂起**，最终架上 B 已拆、H 健康在架。 |
| 同一试验的临办确认路线 | 候选清单不预锁；第二批 P2-H 在同一套原机架记录中先临办成功，因为当时 B 仍在架且健康，可计入拆 H 后的组余量。随后 P1-B 临办重算时 H 已下架，**第一案按新真实余量挂起/需重排**，最终 H 已拆、B 仍在架。 |

以上结果均由 `tests/` 中的 20 个 unittest 断言覆盖。

## 4. 核心规则如何落地

### 4.1 确认链是唯一排队顺序

`exit_registry.chain.ConfirmationChain` 保存本地确认链事件，排序键为：

```text
(batch_no, height, tx_index)  # 批号、高度、交易位置
```

提交时间、调用顺序、资产号都不能改变退出队列。坐标重复会直接报错。

`weight_registered`、`quota_set/quota_changed`、`exit_submitted` 均按链坐标依次重放。退出受理时记录该坐标点上的整数权重并锁定整笔退出量；之后的新权重快照不会改写受理锁定值或历史日末权重。

### 4.2 每日独立配额与队首余数

`exit_registry.exits.build_exit_plan`：

1. 按链坐标得到退出案队列；
2. 每个生效日使用当日独立配额，配额不结转；
3. 从队首开始分配 `min(剩余份额, 当日剩余配额)`；
4. 某笔只分到一部分时，其 `remaining_after > 0`，下一日仍排在队首；
5. 每个生效日结束时，只按当日及以前已生效的分配减少验证人有效权重；
6. 只有 `last_effective_day <= 夜班日期` 的机器才进入可拆候选。

每人只允许一笔未结案：同一验证人存在未关闭退出案时再次受理会抛出 `DuplicateOpenExit`；退出量超过受理时点整数权重会抛出 `InsufficientLockedWeight`。

### 4.3 机架、支路、服务组与故障

`exit_registry.rack.RackRecord` 保存：

- 真实节点：资产号、卡号、名称、所属电源支路、服务组清单、硬件可拆标志、机架状态、退出案关联和回收价；
- 电源支路及其必须留在架上的健康热备台数；
- 服务组及其成员和要求热备数；
- 带时间和原因的故障事件；
- 状态版本、事件流、保护预约、已登记批次和卡号查询。

`evaluate_constraints()` 在假设批次下架后统一核算：

- 每个服务组剩余健康节点数是否达到要求；
- 每条电源支路剩余健康节点数是否达到要求；
- 故障节点和已移除节点不计健康余量；
- 同一台健康机可同时属于多个组，并在每个组中分别计数。

### 4.4 最优回收单

`exit_registry.optimize.optimize_recycling()` 只考虑：

- 机架状态为 `installed`；
- `hardware_removable=True`；
- 关联退出案在指定夜班前已全部生效。

随后枚举课堂规模的非空子集，要求包含运营员指定的必办节点（例如“只拆乙”时 mandatory=`AST-B002`），并满足全部组/支路余量。目标是回收价总和最大；同总价按排序后的资产号列表做确定性字典序兜底。输出搬运顺序按 `(-价格, 资产号)` 排列，因此同价机器按资产号排序。

### 4.5 两条并发路线

#### 路线 A：原机架记录短期保护（`protected`）

`RackLedger.reserve_protected()` 在形成批次后，对以下节点建立 active reservation：

- 本批候拆节点；
- 受影响服务组/支路中用于满足余量的留架热备见证节点。

其他拆机案尝试拆除任一被保护节点时会收到 `ProtectionConflict`；等待模式使用条件变量，在第一案 `commit_removal()` 并通知后继续。实办提交仍在同一把锁内重新核算当前故障和余量；失败则取消预约并退回工单。

#### 路线 B：候拆清单不保护，临办重算（`late-confirm`）

形成候选清单时只保存优化结果，不写保护。办理时在 `RackLedger.locked()` 临界区内重新调用优化器、重读当前机架版本/故障/节点状态，然后由 `commit_removal()` 在同一次登记中：

- 核定留架热备和约束余量；
- 写入拆机批次；
- 将节点状态改为 `removed`；
- 追加 `node_removed` / `removal_committed` 事件；
- 将机架记录 `version` 递增并写入批次版本。

两条路线遇到实际故障都会重新执行约束核算，不会使用形成清单时的旧快照。

## 5. 作为库使用的最小示例

```python
from exit_registry.chain import ChainCoord, ChainEvent, ConfirmationChain
from exit_registry.exits import build_exit_plan
from exit_registry.rack import RackLedger
from exit_registry.optimize import optimize_recycling

chain = ConfirmationChain([
    ChainEvent(ChainCoord(1, 100, 0), "weight_registered",
               {"validator_id": "B", "node_id": "AST-B002", "weight": 3}),
    ChainEvent(ChainCoord(1, 101, 0), "exit_submitted",
               {"case_id": "EXIT-B", "validator_id": "B",
                "node_id": "AST-B002", "units": 3}),
    ChainEvent(ChainCoord(1, 102, 0), "quota_set",
               {"date": "2026-12-02", "quota": 5}),
])

plan = build_exit_plan(chain, "2026-12-02", 5)
ledger = RackLedger()
# 先导入 RackRecord / Node / ServiceGroup / PowerBranch，再：
batch_plan = optimize_recycling(
    ledger.record, plan, "2026-12-02T22:00:00+08:00",
    prices={"AST-B002": 88},
    mandatory_ids=["AST-B002"],
    candidate_ids=["AST-B002"],
)
ledger.commit_removal(
    "B-001", "2026-12-02T22:00:00+08:00", "late-confirm",
    batch_plan.selected_ids, "2026-12-02T22:10:00+08:00",
    batch_plan.total_price, batch_plan.prices,
)
print(ledger.query_card("CARD-B002"))
```

完整可运行的数据构造和场景编排见 `src/exit_registry/scenarios.py`。

## 6. 代码结构

```text
main.py                     # 免安装启动器
pyproject.toml              # 可安装包定义与 exit-ledger 命令
run_demo.sh                 # 演示 + 测试
run_tests.sh                # 测试入口
src/exit_registry/
  chain.py                  # 确认链坐标、事件重放、时点权重
  exits.py                  # 受理锁定、每日配额分配、生效日权重
  rack.py                   # 机架/支路/服务组/故障/版本/保护/登记/卡号查询
  optimize.py               # 约束枚举与最优回收单、确定性排序
  scenarios.py              # 题目全部规定场景、两条并发路线编排与线程试验
  report.py                 # JSON/Markdown 交接材料
  cli.py / __main__.py      # exit-ledger demo
tests/                      # 20 个 unittest
output/                     # 已生成的课堂报告和交接单
```

## 7. 设计边界

- 优化器面向课堂规模（节点/候选数较小），使用精确子集枚举；没有引入第三方求解器。
- 并发保护是进程内线程条件变量 + 版本化机架记录的参考实现；同一套 `RackLedger` 临界区和预约状态也适合进一步换成 SQLite/文件锁后端。
- 所有时间戳和数据均为题目对应的课堂固定夹具；程序不依赖网络、数据库或外部服务。
