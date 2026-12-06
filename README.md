# 模拟基金策略经理席 · 有证据的晋级审计台

回答标题之问：**只赛过两场的策略能不能让在岗模型让位，不看场次多少，只看预先登记的两两对赛在「同一行情片段、双方均已结算」下产生了哪些先后约束，以及全部合法完整名次里挑战者对在岗者的最小保证领先数是否达到任命条款约定的门槛。**

本仓库是一个零第三方依赖（Python 3.11 标准库）的可运行审计系统，覆盖：

- 每场纸面成交的手续费后损益；关赛未平仓数量只按该场事先约定的末价结清；
- 逐段（同一行情片段、双方都已结算）净收益比较 → 胜段多者立先后约束，平段不计；缺指定片段不出结论（缺卷单）；胜段相等出同分单；
- 不跨场相加收益造总名次；约束图上精确求解「最小保证领先数 + 规范见证完整名次」（子集 DP，并有暴力枚举对拍测试）；
- 赛事台说明哪些先后被数据强制、哪些仍可互换；成环时点名导致冲突的对赛；
- 任命委员会凭**评比证 + 任命条款**两份独立凭单决定换任：所有满足全部有效约束的完整名次都领先到门槛才核准；成环或本期必办对赛未齐一律暂缓；
- 全季评比证（自包含、可离线独立重演）与指定对的单发评比证（只带必要对局及证明）两条交付路，恢复齐件后对同一请求给出相同保障名次与合法见证；
- 结算更正的版本化留档与影响报告，可看见某场更正如何推翻/恢复先前留档结论；
- 二十队、两条不相干对赛只覆盖四队的交付复核（含暂停期把挑战者改为从未办过的丁），以及三队链、订正为平、门槛升 3、环、同分单、缺卷单、未上场队等全部规定情形。

## 快速运行

```bash
# 1) 跑完整排练：生成 out/ 下全部凭单、回执、决定、对账与总报告（约 20 秒）
python3 -m sim_audit.demo

# 2) 单元/契约测试（19 个用例，含 DP 与暴力枚举对拍）
python3 -m unittest discover -s tests -v

# 3) 独立核验一份评比证（重算签封 + 重放每场结算 + 重建约束 + 查环）
python3 -m sim_audit.cli verify out/certificates/CERT-S20-FULL-v1.json

# 4) 只凭凭证与门槛做一次任命决定（全新进程、只读文件与密钥）
python3 -m sim_audit.cli decide \
  --cert out/certificates/CERT-S3-CHAIN-v1.json \
  --terms out/terms/TERMS-S3-T1-K2.json \
  --out /tmp/decision.json

# 5) 核验已签决定
python3 -m sim_audit.cli verify-decision out/decisions/DEC-S3-v1-T1-APPROVE.json
```

首次运行 demo 会在 `keys/` 生成赛事台印章 `desk.key` 与任命委员会印章 `committee.key`（HMAC-SHA256 签封密钥；仅为排练用途）。`out/reports/AUDIT_REPORT.md` 是带全部数字与 37 项自检的总报告。

## 目录与模块

| 路径 | 职责 |
| --- | --- |
| `sim_audit/canon.py` | canonical JSON（键排序、紧凑分隔、Decimal 精确串）与 SHA-256 内容哈希 |
| `sim_audit/signing.py` | 双印章 HMAC-SHA256 签封/验封、凭证信封 |
| `sim_audit/settlement.py` | 平均成本纸面账本（多空/部分平仓/反手）、手续费、约定末价结清、整场损益与逐段净收益、裁决（WIN_A/WIN_B/TIE/MISSING_DOCUMENT） |
| `sim_audit/graph.py` | 约束图、简单环枚举（带冲突对赛来源）、传递强制关系/可互换对、弱连通必要边投影、**O(N·2ᴺ) 精确最小保证领先 DP + 字典序最小见证**、见证合法性校验 |
| `sim_audit/vouchers.py` | 同分单/缺卷单/未上场通知/环冲突据/排队回执；任命条款、全季评比证、单发对证、任命决定的载荷构造；`replay_certificate` 独立重演 |
| `sim_audit/desk.py` | 赛事台：预登记校验、对局受理、**更正版本归档**、当前视图、全证/单发证签发、暂停与排队 |
| `sim_audit/committee.py` | 任命席评估（验签→重演→赛季一致→阻断检查→精确求解→门槛判定）、两路对账、更正影响分析 |
| `sim_audit/scenarios.py` | 全部剧本的确定性纸面成交与行情片段（数字均由引擎算出） |
| `sim_audit/demo.py` | 端到端排练与产物/报告生成，内含 37 项断言与 CLI 全新进程旁证 |
| `sim_audit/cli.py` | `verify` / `decide` / `verify-decision` 离线命令 |
| `tests/test_audit.py` | 契约测试：结算、DP 对拍、三队更正链、S20 两路对账、S4 回执与环、签封篡改 |
| `out/` | 排练产物：`certificates/ terms/ decisions/ receipts/ reports/` |

## 核心规则的形式化

设赛季名册为全部 N 支队伍（含未上场队，因为名次表是**完整**名次）。每条有效约束是有向边 `w → l`，表示任一合法完整名次（拓扑序）中 `pos(w) < pos(l)`。

对任命请求（挑战者 c、在岗者 i、门槛 k）定义最小保证领先：

```
g(c,i) = min_{拓扑序 O} ( pos_O(i) - pos_O(c) )
```

- `g ≥ k` 且图无环、本期必办对赛全部有终局裁决 → `APPROVE_HANDOVER`（核准实交）；
- 可求解但 `g < k` → `RETAIN_INCUMBENT`（保留现任；返回达到 g 的规范见证，即最不利合法榜）；
- 约束成环 → `SUSPEND_CYCLE`，附每个环的冲突对赛；
- 必办对赛存在缺卷/未结算 → `SUSPEND_MISSING_DOCUMENTS`；
- 凭证验签/重演失败或赛季不符 → `INVALID_VOUCHER`；
- 单发证路在赛事台暂停时无凭证可用 → `WAITING_PAIR_VOUCHER` + 排队回执。

DP 以 `f[mask]` 表示已放置集合 mask 时的最小剩余加权代价：把 i 放在第 p 位贡献 +p，把 c 放在第 p 位贡献 −p，其余为 0；`f[0]` 即 g。重建时按名册顺序贪心取字典序最小最优序，因此同一求解器在全图与充分投影上会给出同一规范见证（S20 丁-丙案已断言逐字相同）。

**为什么单发证可以只带必要对局**：对 (c,i) 的最优值只可能受 c/i 所在弱连通分量内的边影响；赛事台用弱连通闭包取必要边，并在签发时断言「子集 g = 全图 g」且规范见证相同（`sufficiency` 字段）。任命席仍在单发证约束上独立复算，并核验内嵌的赛事台签封见证合法且最优；恢复后两路对账再做一次交叉确认。

## 规定情形与预期结果（与 `out/reports/AUDIT_REPORT.md` 对应）

| 剧本 | 数据 | 结果 | 产物 |
| --- | --- | --- | --- |
| 三队链 v1 | 甲赢乙 2:1 段、乙赢丙 2:1 段；条款 甲 challenger / 丙 incumbent / k=2 | g=2，唯一链榜 `[甲,乙,丙]` → **核准交任** | `CERT-S3-CHAIN-v1.json`、`TERMS-S3-T1-K2.json`、`DEC-S3-v1-T1-APPROVE.json` |
| 更正为平 | M_BC 第三段改为双方同量同价同费 → 胜段 1:1 + 1 平段，裁决 TIE，撤边 | 同条款下 g=−1，规范见证 `[丙,甲,乙]`（丙可在甲前）→ **不能签** | `CERT-S3-CHAIN-v2-CORRECTED-TIE.json`、`RCP-TIE-M_BC-corrected-v2.json`、`DEC-S3-v2-T1-BLOCKED.json`、`reports/impact_S3_BC_v1_to_v2.json` |
| 恢复 + 升门槛 | M_BC 恢复乙胜；条款换版 k=3 | 榜单不变 `[甲,乙,丙]`，g=2<3 → **保留现任** | `CERT-S3-CHAIN-v3-RESTORED.json`、`TERMS-S3-T3-K3.json`、`DEC-S3-v3-T3-RETAIN.json` |
| 二十队 R1 | 20 队；M20_1 甲>丙（2:1）、M20_2 乙>戊（2:0），不相干；k=2 | 甲对丙 g=1（直接边只能保证相邻 1 名）→ 保留；全证路与甲丙单发证路对账一致 | `CERT-S20-FULL-v1.json`、`PAIR-S20-JIA-BING-v1.json`、两份 R1 决定、`reconciliation_S20_R1-JIA.json` |
| 二十队 R2 | 暂停期挑战者改从未办过的丁；k=2 | 全证离线 g=−18，见证 `[甲,丙,乙,戊,队06…队20,丁]`；暂停期单发证被拒并出排队回执；恢复后 `PAIR-S20-DING-BING-v1`（仅 M20_1）两路 g/见证/裁决全同 | `TERMS-S20-T2-DING-K2.json`、`DEC-S20-R2-DING-FULL-OFFLINE.json`、`RCP-PAIRQ-S20-R2-DING-BING.json`、`PAIR-S20-DING-BING-v1.json`、`DEC-S20-R2-DING-PAIR.json`、`reconciliation_S20_R2-DING.json`、CLI 旁证 `DEC-CLI-S20-R2-DING-OFFLINE.json` |
| 特例季 | 同分对（1:1+平段）、缺卷对（缺 r2）、三方环 戊>己>庚>戊、两支未上场队 | 四类回执齐备；任命请求 SUSPEND_CYCLE 且 blockers 含 missing_fixtures，环报告点名 M_C1/M_C2/M_C3 | `CERT-S4-EXCEPT-v1.json`、`receipts/RCP-TIE-M_TIE.json`、`RCP-MISS-M_MISS.json`、`RCP-CYCLE-S4-EXCEPT.json`、`RCP-UNPLAYED-S4-EXCEPT.json`、`DEC-S4-CA-CB-SUSPENDED.json` |

## 独立重演与防篡改

- 每份凭证信封包含 `payload`、`canonical_sha256`、`seal_id`、`signature`；验封先重算 canonical 哈希再做 HMAC 常量时间比较。
- 全季证内嵌每场的**原始成交规格 `spec` 与结算结果 `settlement`**；`cli verify` 重新调用结算引擎，比对 `settlement_hash`、裁决与段 tally，再由 WIN 结算重建全部约束与签名字段比对，最后建图查环。篡改任一成交/约束都会使重演或签封失败（测试 `TestSealAndTamper` 覆盖）。
- 更正不删旧档：`TournamentDesk.match_versions` 保留每版结算，每张证书有 `cert_id/version/prev_cert_id`，决定绑定所用 `terms_hash` 与 `cert_hash`；`correction_impact` 输出变更对赛、旧/新裁决、旧/新保障值与结论是否翻转。

## 设计边界

- 金额全程 `Decimal`（上下文精度 40），比较精确；费率为每笔名义额 5bp 的剧本参数，可在 `scenarios.py` 替换。
- 段结算采用「每个共同片段以该片段登记末价独立结清」的可审计口径；整场损益的关赛平仓严格只用比赛事先约定的 `end_price`（剧本中取最后一段末价，两者可在规格中分别设置并由测试锁定行为）。
- 签封使用 HMAC-SHA256（对称印章，密钥文件随排练工作区提供）；信封格式与验签入口与算法解耦，替换为 Ed25519 等非对称签名不需要改动审计逻辑。
- 求解器精确处理 N≤约 20 的名册；更大名册可改用同一 `g` 的约束传播/分支定界，凭证与决定格式不变。
