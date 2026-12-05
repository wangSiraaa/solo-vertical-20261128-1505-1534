# 街坊修缮预算：成套授权 + 付款柜复核（练习 2184）

离线、纯 Python 标准库实现的一套**可复核的成套授权与施工付款凭据系统**。
输入严格限定为 **6 个工项、20 张票**，金额全部使用虚构记账单位 **CU**。
运行 `./run_demo.sh` 即可重建数据、跑 17 项单元验收、执行 53 项端到端判定并打印重开查询。

```bash
./run_demo.sh                 # 一键全流程（约 1 秒，无第三方依赖）
python3 -m renovote.cli demo  # 只跑端到端情景，证据写入 out/
python3 -m unittest discover -s tests -v
```

---

## 1. 题目要求与本交付的对应关系

| 题目要点 | 落地方式 | 证据 |
|---|---|---|
| 票 + 当轮限额 + 已公示先决条件结成**能复核的成套授权** | `renovote/engine.py` 按整包原子计票，先过 PRE-1..PRE-6 先决条件与轮次上限，再出授权书 | `out/authorization_baseline.json`、`out/demo_report.json` |
| 不得把分别过半的排水、夜灯从不同票拼成未获同意的组合 | 每张票只对一个完整包/一条通用边界表达同意；匹配器要求 `required_roles` 在**同一候选包**内齐备；R 阵营与 L+N 阵营票集互不相交 | 测试 `test_coalitions_are_disjoint_no_stitching`、demo 中 `no_stitched_DRN-R+NLT_combo_authorized` |
| 批准额度明确落到何项，未过部分不得变零钱 | 授权书逐行给出 `approved_quota`（DRN 4200 / NLT 1500 / WAL 1800）；付款柜只认授权行额度与消耗台账；轮次上限余量 2500 明确标 `not_assigned` | 授权书 `approved_lines`、`budget_discipline`；测试 `test_approved_quota_lands_per_item...` |
| 付款柜凭现场实收工作量、价格、验收时限出收款方可查凭据 | `renovote/cabinet.py` 校验实收量×单价、验收状态与时限、收款方一致、行额度余额；凭据带 `voucher_hash` 与 HMAC `verify_code`，可按收款号查询验真 | `out/voucher_DRN.json`、`out/voucher_WAL.json`、`out/query_results.json` |
| 一笔排水已验收且够款的正常单 | PR-001 / `WR-DRN-L-01`：140 米 × 30 = **4200 CU**，验收 2026-11-30 在时限 2026-12-10 内，恰好用满 DRN 行额度 | 收款号 `RCPT-2026-0001` |
| 同一份申请只撤一张刚好使其过半的票 → 查回无授权 | 撤掉第 11 张关键票 V11 后 P-LNW 为 10/20（该轮门槛固定 11），授权为空；同一 PR-001 重判为 `REJECTED / NO_AUTHORIZATION` | `out/scenarios/minus_v11/` |
| 改回真授权、只撤排水现场验收 → 同一笔不能付 | 票恢复后授权恢复；`WR-DRN-L-01` 验收置为 withdrawn → `REJECTED / ACCEPTANCE_NOT_QUALIFIED` | `out/scenarios/acceptance_withdrawn/payment_decision_drn_no_acceptance.json` |
| 另一已核合格工项承诺仍有效可独立办理 | 同包 WAL（围墙）验收合格，在排水被撤验收的同一情景库中独立开出 `RCPT-WAL-S2-0001` = 1800 CU | `out/scenarios/acceptance_withdrawn/store/vouchers.json` |
| 重开后按提案号与收款号查询 | 存储为自包含 JSON + 哈希链；新进程 `cli query --proposal/--receipt/--payee` | `out/query_results.json`、`run_demo.sh` 第 4 段 |
| 封票后施工前的超?不超上限且满足公开条件的替代明细；选一种票制即可 | 采用**条件票变更边界制（策略 B）**：通用边界匹配替代明细；审计可消费意见、补签判断；导入**真实可导入**的新投票 `data/import/new_vote.json` 与新验收 `data/import/new_acceptance.json`，并完成替代项付款 | `out/late_branch_report.json`、`out/store_late/` |
| 不靠写死两组方案识别同意 | 匹配只看角色、互斥角色、行/包额度、公示条件标签；测试用全新杜撰 ID `DRN-FUTURE-XYZ-9` 验证可被同一条件票识别，并断言 `engine.py` 源码不含 `DRN-L/DRN-R` | `tests/test_exercise.py::test_matching_is_generic...` |

---

## 2. 六个工项与轮次限额

`data/items.json`（恰好 6 项，CU 为虚构记账单位）：

| 工项 code | 名称 | 角色 role | 公示候选额度 | 说明 |
|---|---|---|---:|---|
| `DRN` | 排水改造工程 | `drainage` | 4200 | 同一工项内有互斥明细 `DRN-L` 左线 4200、`DRN-R` 右线 3600，及封票后替代 `DRN-ALT` 4050 |
| `NLT` | 夜灯安装 | `night_light` | 1500 | 先决条件 PRE-2：必须与同批一条排水同包 |
| `WAL` | 围墙修缮 | `wall_repair` | 1800 | 成套包内的独立可付款行 |
| `PAV` | 路面修补 | `paving` | 1200 | 另有合格验收，但提案未过半 |
| `CAM` | 监控补强 | `security_camera` | 900 | 仅 1 票 |
| `GRN` | 绿化补植 | `greening` | 700 | 仅 1 票 |

当轮预算上限 `budget_cap = 10000 CU`（`data/round.json`）。
已公示先决条件 PRE-1～PRE-6 与两条公开条件标签 `PUB-DRN-SPEC-A/B` 均在 `round.json` 中，计票与付款前逐条机检。

**过半规则**：赞成数须严格超过有效票半数；20 张封票时门槛 = `floor(20/2)+1 = 11`。
对同一封票轮次做撤票突变复核时，门槛固定为该轮公示的 11（撤票降低支持数，不偷偷缩小分母）；
若导入的是一次**新投票事件**（21 张），新组合的严格门槛按 21 重算为 11。

---

## 3. 二十张票与基线计票（两种票制都认可的预算）

票文件 `data/ballots.json`，每张票带组名、签署时间、同意表达式与确定性 HMAC 签名
（`data/keys.json` 为随数据公开的虚构演练密钥，`cli verify-ballots` 可验）。

| 票号 | 组别 | 票制/同意表达式 | 识别的候选 |
|---|---|---|---|
| V01–V07 | G01–G07 | **直签票**：`exact_package` 钉死 `P-LNW@rev-1` 已公布整包（左排水+夜灯+围墙） | P-LNW |
| V08–V11 | G08–G11 | **条件票**：`scope` 边界 `B-COMBO-LNW`（必备角色 drainage/night_light/wall_repair；drainage 互斥；行上限 4200/1500/1800；包上限 7500；须满足 `PUB-DRN-SPEC-A`；允许边界内替代） | P-LNW（基线明细满足边界） |
| V12–V15 | G12–G15 | 直签 `P-R@rev-1`（只接受右排水） | P-R |
| V16 | G16 | 直签 `P-PAV` | P-PAV |
| V17 | G17 | 直签 `P-CAM` | P-CAM |
| V18 | G18 | 直签 `P-GRN` | P-GRN |
| V19 | G19 | 条件边界 `B-R-ONLY`（仅 drainage、行/包上限 3600、须 A 条件、允许替代） | P-R |
| V20 | G20 | 条件边界 `B-PAV`（paving ≤ 1200，按实收结算） | P-PAV |

计票结果（`out/authorization_baseline.json`，含每张票的匹配轨迹）：

| 提案 | 赞成 | 票号 | 门槛 | 先决条件 | 结论 |
|---|---:|---|---:|---|---|
| **P-LNW@rev-1**（左排水 4200 + 夜灯 1500 + 围墙 1800 = 7500） | **11** | V01–V11 | 11 | 全过 | **唯一成套授权** `AUTH-LH-2026-Q4-P-LNW@rev-1` |
| P-R@rev-1（右排水 3600） | 5 | V12–V15, V19 | 11 | 全过 | 未过半，不授权 |
| P-PAV | 2 | V16, V20 | 11 | 过 | 不授权 |
| P-CAM | 1 | V17 | 11 | 过 | 不授权 |
| P-GRN | 1 | V18 | 11 | 过 | 不授权 |

**“原先两种票制都能认可的预算”** 即 P-LNW：它同时被 7 张已公布整包直签票和 4 张明写替代边界的条件票认可，
是唯一跨过严格过半门槛的成套组合。注意 V01–V11 中**每一张都是关键票**（11 票恰好最低过半，
逐张撤票扫描见 `out/scenarios/minus_v11/pivotal_sweep.json`，撤任意一张都降到 10 且授权消失）；
题目指定的“刚好使方案获过半认可的票”取 V11（G11 关键第 11 票）。

### 预算落项纪律

授权书把 7500 CU 逐行落到：`DRN=4200`（明细 DRN-L）、`NLT=1500`、`WAL=1800`。
轮次上限 10000 与授权总额之差 **2500 是“未指派余量”**，授权书明文声明它不是可跨项动用的零钱；
付款柜的任何支取都必须命中某条授权行的剩余额度（`consumptions.json` 台账逐笔登记）。
因此：已验收的 PAV（1200）因 P-PAV 仅 2 票而**不能付**；NLT 因验收 pending 不能付；
拿 PAV 工作量去 P-LNW 授权下支取会被 `ITEM_NOT_AUTHORIZED` 拒绝；6000 的排水工作量会被 `QUOTA_EXCEEDED` 拒绝。

---

## 4. 付款柜：凭据、消耗登记与三幕突变

### 4.1 正常单（主存储 `out/store_main/`）

| 收款号（receipt_no） | 申请 | 收款方 | 工项/明细 | 实收×单价 | 金额 | 验收 | 预算消耗 |
|---|---|---|---|---:|---:|---|---|
| `RCPT-2026-0001` | PR-001 | PAYEE-001 城东排水工程队 | DRN / DRN-L | 140 米 × 30 | **4200** | ACC-DRN-L-01，2026-11-30 ≤ 时限 2026-12-10 | DRN 行 4200/4200，余 0 |
| `RCPT-2026-0002` | PR-002 | PAYEE-002 老街围墙修缮班 | WAL / WAL-STD | 50 米 × 36 | **1800** | ACC-WAL-01，2026-12-01 ≤ 2026-12-12 | WAL 行 1800/1800，余 0 |

凭据字段含工作量、价格、验收时限、收款方、预算消耗前后余额，以及：

- `voucher_hash`：除封印字段外全部内容的确定性 SHA-256；
- `verify_code`：付款柜密钥对 `收款号|hash|金额|收款方` 的 HMAC-SHA256 前 20 位。

收款方/复核人无需登录，重开后用 CLI 即可验真（`seal_verification.ok=true`；篡改金额会立即 hash 不符）。
所有事件另写入 `chain.jsonl` 的哈希链（`Store.verify_chain`，主链 7 个事件，校验 `chain ok`）。

### 4.2 突变 A：撤掉 V11 → 查回无授权

`out/scenarios/minus_v11/`：把 V11 从票台账撤下并登记 `vote_withdrawn` 链事件，
对**同一份申请 PR-001、同一份 DRN 验收记录**重新计票与判款：

- P-LNW 匹配数 11 → **10**（门槛仍为该轮固定的 11）；
- `evaluation_minus_V11.json` 中 `authorizations = []`；
- `payment_decision_minus_V11.json`：`REJECTED / ["NO_AUTHORIZATION"]`，理由“查回无授权”。

### 4.3 突变 B：恢复真授权，只撤排水验收

`out/scenarios/acceptance_withdrawn/`：票恢复为完整 20 张 → 授权恢复；
仅把 `WR-DRN-L-01.acceptance.status` 改为 `withdrawn` 后重判同一笔 PR-001：

- `payment_decision_drn_no_acceptance.json`：`REJECTED / ["ACCEPTANCE_NOT_QUALIFIED"]`（授权仍在，故不是 NO_AUTHORIZATION）；
- 同一情景库中 PR-002（WAL，验收仍合格、WAL 行承诺有效）独立判定 `PAYABLE`，
  开出 `RCPT-WAL-S2-0001`（1800 CU）并登记消耗、通过封印与链校验。

### 4.4 重开查询（新进程读盘）

```bash
python3 -m renovote.cli query --proposal P-LNW --store out/store_main
# → 1 份授权 + 2 张凭据，total_paid=6000，链头可验
python3 -m renovote.cli query --receipt RCPT-2026-0001 --store out/store_main
# → found=true，seal_verification.ok=true，DRN 消耗 4200 余 0
python3 -m renovote.cli query --payee PAYEE-002 --store out/store_main
# → RCPT-2026-0002，1800 CU
python3 -m renovote.cli verify-chain --store out/store_main
```

---

## 5. 封票后的迟来替代明细（策略 B：条件票变更边界）

时间线：2026-11-25 18:00 封票（各队此前已见过 DRN-L、DRN-R 两种通行计划）；
2026-11-26 09:00（封票后、一切施工前）到达 `data/late_alternative.json` 的替代明细
`P-LNW@rev-2`：DRN 明细换为 `DRN-ALT`（135 米口径、额度 **4050**，带 `PUB-DRN-SPEC-A/B` 标签），
NLT/WAL 不变；整包 **7350 ≤ 原包 7500 ≤ 轮次上限 10000**，DRN 行 4050 ≤ 原 DRN 额度 4200。

题目允许二选一，本实现采用**预先收载明变更边界的条件票**这一路（引擎同时保留 `exact_package` 直签匹配能力）。
`renovote/late.py::evaluate_substitution` 用与基线完全相同的通用匹配器审计（不比较方案 ID）：

**导入新票之前（原始 20 票）** —— `out/late_substitution_before_import.json`：

- 替代包满足全部先决条件与上限（`admissible_within_published_conditions=true`）；
- 仍可消费的已签意见恰为边界命中的 **V08、V09、V10、V11**（边界 `B-COMBO-LNW`）；
- **V01–V07 七张直签票钉死 `P-LNW@rev-1`**，修订版号不同 → 不随替代转移，列入
  `direct_pinned_to_original_revision_not_transferable`；它们对原 rev-1 的意见仍有效，
  但在替代路径上不可消费；
- 严格按“修订版作为新组合”重计：4 票 < 门槛 11，`supplementary_signature_required=true`
  （报告同时如实给出这一严格视角，不掩盖 4/11 的差距）。

**实际可导入的一次新投票** —— `data/import/new_vote.json`（信封 `import_kind=ballot`，票号 **V21**，
G01 封票后补签，HMAC 签名可验）：它本身是一条**不含任何方案 ID** 的通用范围同意
（同样的角色/互斥/额度/条件标签边界，并额外要求 `PUB-DRN-SPEC-B`）。
`cli`/库函数 `load_imported_ballot` 验签后入票台账并记 `ballot_imported` 链事件；
导入后 rev-2 匹配为 `[V08,V09,V10,V11,V21]`（`out/late_substitution_after_import.json`）。

**实际可导入的新验收** —— `data/import/new_acceptance.json`（`import_kind=work_record`，
`WR-DRN-ALT-01`：实收 135 米 × 30 = 4050，验收 2026-12-03 在时限 2026-12-10 内），
导入后记 `acceptance_imported` 链事件。

**授权与最终付出**：依据轮次已公示的 `amendment_policy=conditional_boundary`（PRE-6），
边界条件票的在效同意把授权延续到同提案号修订版，签发修正授权
`AUTH-LH-2026-Q4-P-LNW@rev-2-AMEND`（`amendment_basis` 列明 carried 票 V08–V11、
补签票 V21、严格计票 5/11 与政策依据）。随后对替代项办理付款：

- 决策 `PAYABLE` → 收款号 **`RCPT-LATE-2026-0001`**，收款方 PAYEE-001 城东排水工程队；
- **后面到底付出了什么：4050 CU**，为 `DRN-ALT` 替代排水 135 米 × 30，
  全额登记消耗到修正授权的 `DRN` 行（批准 4050 / 已耗 4050 / 余 0）；
- 凭据封印 `seal_ok=true`，分支哈希链完好，新进程可按收款号查到并验真：

```bash
python3 -m renovote.cli late          # 重放整条迟来分支（可重复运行，自动重置分支库）
python3 -m renovote.cli query --receipt RCPT-LATE-2026-0001 --store out/store_late
```

> 设计立场说明：系统把“严格重新过半”与“公示边界内的条件票延续”两套口径都写进报告。
> 若主办方选择题目中的另一条路（只受理已公布整包直签票），则 V08–V11 的边界延续不适用、
> V01–V07 又不覆盖 rev-2，结论会是“替代明细须先补签凑足 11 票才能付款”——
> 引擎的 `exact_package` 匹配与 `evaluate_round(threshold_override=...)` 同样支持该口径，
> 无需改识别逻辑。

---

## 6. 可复核性与目录

```
renovote/            # 纯标准库包
  crypto.py          # 规范化 JSON、SHA-256、HMAC 签名、哈希链
  repository.py      # data/ 输入加载
  engine.py          # 通用同意匹配 + 计票 + 先决条件 + 成套授权（不含任何方案 ID 硬编码）
  cabinet.py         # 付款资格判定、凭据签发/验真、预算行消耗
  store.py           # JSON 状态 + chain.jsonl 事件链 + 提案号/收款号/收款方查询
  late.py            # 迟来替代审计、新票/新验收导入、修正授权、替代付款闭环
  demo.py            # 53 项端到端判定编排
  cli.py             # demo/authorize/query/verify-chain/late/verify-ballots
scripts/build_fixtures.py  # 确定性再生成 data/（含签名）
data/                # 六个工项、二十张票、提案、收款方、工作量/验收、申请、迟来替代、导入文件、虚构密钥
tests/test_exercise.py     # 17 个 unittest 验收（含突变与泛化匹配）
out/                 # 运行产物：授权书、凭据、突变决策、查询结果、各分支存储与哈希链、demo_report.json
run_demo.sh          # 一键复跑
```

复核入口建议顺序：

1. `python3 scripts/build_fixtures.py && python3 -m unittest discover -s tests -v`；
2. `python3 -m renovote.cli demo`（末尾应见 `53/53 项检查通过；总判定 ALL PASS`，退出码 0）；
3. 查看 `out/demo_report.json` 的 `checks`（每条 name/ok/detail）与 `artifacts` 路径；
4. 用第 4、5 节的 CLI 查询命令在**新进程**中按提案号/收款号复核凭据与消耗；
5. `python3 -m renovote.cli verify-chain --store out/store_main` 与 `--store out/store_late` 校验链完整性。

所有金额单位均为虚构记账单位 CU；密钥与账户提示均为演练用虚构值。
