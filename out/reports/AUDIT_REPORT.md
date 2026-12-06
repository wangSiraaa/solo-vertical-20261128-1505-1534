# 模拟基金策略经理席 · 有证据晋级审计报告

生成方式：`python3 -m sim_audit.demo`（零第三方依赖，全部数字由结算/图求解器现场重算）。

## 1. 结论（回应标题之问）

**只赛过两场并不天然产生总名次；能否让在岗模型让位，取决于这两场是否属于预先登记、同行情片段、双方均已结算的对赛，以及它们在全部有效约束下把挑战者对在岗者的「最小保证领先数」顶到多高。**

- 三队链 **甲赢乙、乙赢丙**：约束 `甲≻乙≻丙` 强制唯一完整榜 `[甲,乙,丙]`。挑战者甲对在岗丙的最小保证领先 = **2**；任命约定门槛 2 → **核准交任**。
- 同批乙对丙由乙胜**订正为平**：该场不立约束（同分单留档），只剩 `甲≻乙`；存在合法榜 `[丙,甲,乙]`，此时甲落后丙 1 名，最小保证领先 = **−1** → **不能签**，委员会保留结论并出具阻挡决策。
- 恢复两场胜负、仅把任命门槛升为 **3**：榜单仍是 `[甲,乙,丙]`，但保证领先只有 2 < 3 → **榜单不变、保留现任丙**。
- 二十队赛季两条**不相干**对赛只覆盖四队：`甲≻丙` 是直接边，甲对丙的最小保证领先只有 **1**（门槛 2 不足）；改为从未办过的**丁**挑战丙时，全季约束下最小保证领先 = **−18**（最坏见证 `[甲,丙,乙,戊,队06…队20,丁]`，丙第 2、丁第 20）→ 不能交任。全季签证可离线核第二案；丁-丙单发证须等赛事台恢复后签证；恢复齐件后两路给出相同保障名次与相同见证（`reports/reconciliation_S20_R2-DING.json`）。
- 成环（`环戊≻环己≻环庚≻环戊`，点名 M_C1/M_C2/M_C3）或本期必办对赛缺卷（M_MISS 缺指定片段 r2）→ **暂缓任命**，冲突据与缺卷单分别回执。

## 2. 每场纸面结算（手续费后损益；未平仓按约定末价结清）

### S3-CHAIN 首期两场（v1）

| 对局 | 对阵 | 策略 | 成交笔数 | 纸面手续费 | 关赛未平量 | 约定末价 | 手续费后净损益 | 净收益率 | 裁决 | A胜段 | B胜段 | 平段 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| M_AB | jia vs yi | jia | 3 | 152.0000 | 1000 | 105 | 848.0000 | 0.000848 | WIN_A | 2 | 1 | 0 |
| M_AB | jia vs yi | yi | 3 | 150.5000 | 3000 | 105 | 13849.5000 | 0.0138495 | WIN_A | 2 | 1 | 0 |
| M_BC | yi vs bing | yi | 3 | 149.5000 | 3000 | 102 | 6850.5000 | 0.0068505 | WIN_A | 2 | 1 | 0 |
| M_BC | yi vs bing | bing | 3 | 150.5000 | 1000 | 102 | 849.5000 | 0.0008495 | WIN_A | 2 | 1 | 0 |

> 结算约定：逐笔纸面成交按 5bp 从现金扣除手续费；关赛时未平仓数量只按该场事先约定的 `end_price` 一次性结清（结算平仓不收额外费用）。逐段比较另按每个共同行情片段的登记末价对该片段独立结算，保证双方在同一时间段、同一价格片段上的净收益可比。

### S20-SEASON 两场

| 对局 | 对阵 | 策略 | 成交笔数 | 纸面手续费 | 关赛未平量 | 约定末价 | 手续费后净损益 | 净收益率 | 裁决 | A胜段 | B胜段 | 平段 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| M20_1 | jia vs bing | jia | 3 | 152.0000 | 1000 | 105 | 848.0000 | 0.000848 | WIN_A | 2 | 1 | 0 |
| M20_1 | jia vs bing | bing | 3 | 150.5000 | 3000 | 105 | 13849.5000 | 0.0138495 | WIN_A | 2 | 1 | 0 |
| M20_2 | yi vs wu | yi | 2 | 99.5000 | 2000 | 102 | 4900.5000 | 0.0049005 | WIN_A | 2 | 0 | 0 |
| M20_2 | yi vs wu | wu | 2 | 100.5000 | 2000 | 102 | 2899.5000 | 0.0028995 | WIN_A | 2 | 0 | 0 |

### S4-EXCEPT 五场

| 对局 | 对阵 | 策略 | 成交笔数 | 纸面手续费 | 关赛未平量 | 约定末价 | 手续费后净损益 | 净收益率 | 裁决 | A胜段 | B胜段 | 平段 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| M_TIE | ta vs tb | ta | 3 | 150.0000 | 3000 | 102 | 5850.0000 | 0.00585 | TIE | 1 | 1 | 1 |
| M_TIE | ta vs tb | tb | 3 | 150.5000 | 1000 | 102 | 849.5000 | 0.0008495 | TIE | 1 | 1 | 1 |
| M_MISS | ma vs mb | ma | 1 | 49.5000 | 1000 | 100 | 950.5000 | 0.0009505 | MISSING_DOCUMENT | 1 | 0 | 0 |
| M_MISS | ma vs mb | mb | 1 | 50.0000 | 1000 | 100 | -50.0000 | -0.00005 | MISSING_DOCUMENT | 1 | 0 | 0 |
| M_C1 | ca vs cb | ca | 2 | 100.0000 | 2000 | 103 | 5900.0000 | 0.0059 | WIN_A | 2 | 0 | 0 |
| M_C1 | ca vs cb | cb | 2 | 102.0000 | 2000 | 103 | 1898.0000 | 0.001898 | WIN_A | 2 | 0 | 0 |
| M_C2 | cb vs cc | cb | 2 | 100.0000 | 2000 | 103 | 5900.0000 | 0.0059 | WIN_A | 2 | 0 | 0 |
| M_C2 | cb vs cc | cc | 2 | 102.0000 | 2000 | 103 | 1898.0000 | 0.001898 | WIN_A | 2 | 0 | 0 |
| M_C3 | cc vs ca | cc | 2 | 100.0000 | 2000 | 103 | 5900.0000 | 0.0059 | WIN_A | 2 | 0 | 0 |
| M_C3 | cc vs ca | ca | 2 | 102.0000 | 2000 | 103 | 1898.0000 | 0.001898 | WIN_A | 2 | 0 | 0 |

## 3. 约束、强制先后与可互换性

- 约束只来自「同一指定片段集合上双方都已结算」的逐段净收益比较：胜段多者立 `winner≻loser`；胜段相等（含平段）立**同分单**、不立约束；缺指定片段立**缺卷单**、该对赛暂不产生结论。
- 各场行情不共用时，**绝不把全场收益相加造总名次**；名次完全由两两约束图的拓扑语义决定。
- 赛事台对全季图给出：传递闭包中的强制先后对（数据强制）与无可达关系的可互换对（存在两种翻转的合法榜）。S20 全证 `ranking_analysis` 记录了全部 2 条强制对与 188 个可互换对、16 支未上场队（20 队共 190 个队对，其余即强制对）。
- 成环时 `cycle_conflicts` 列出每个简单环及其**导致冲突的对赛 match_id / 来源胜段 tally / 证据哈希**（见 `receipts/RCP-CYCLE-S4-EXCEPT.json`）。

## 4. 两份独立凭单与更正复办

- **评比证**（赛事台 seal，HMAC-SHA256 签封 + canonical SHA-256，内嵌全部 raw spec 与结算；交付方式：可拷贝的自包含签封 JSON 文件 + `cli verify` 离线重演）：
  - 全季证（带走整季约束）：`certificates/CERT-S3-CHAIN-v1.json`, `certificates/CERT-S3-CHAIN-v2-CORRECTED-TIE.json`, `certificates/CERT-S3-CHAIN-v3-RESTORED.json`, `certificates/CERT-S20-FULL-v1.json`, `certificates/CERT-S4-EXCEPT-v1.json`
  - 单发对证（只带必要对局及证明）：`certificates/PAIR-S20-JIA-BING-v1.json`, `certificates/PAIR-S20-DING-BING-v1.json`（丁-丙证仅含 M20_1，因为丙的最早位置被 `甲≻丙` 约束，而不相干的 M20_2 不影响保障值）。
- **任命条款**（任命委员会独立 seal）：`terms/TERMS-S3-T1-K2.json, terms/TERMS-S3-T3-K3.json, terms/TERMS-S20-T1-JIA-K2.json, terms/TERMS-S20-T2-DING-K2.json, terms/TERMS-S4-CA-CB-K1.json`
- **决定**（委员会 seal，绑定 terms_hash 与 cert_hash）：
  - `decisions/DEC-S3-v1-T1-APPROVE.json`
- `decisions/DEC-S3-v2-T1-BLOCKED.json`
- `decisions/DEC-S3-v3-T3-RETAIN.json`
- `decisions/DEC-S20-R1-JIA-FULL.json`
- `decisions/DEC-S20-R1-JIA-PAIR.json`
- `decisions/DEC-S20-R2-DING-FULL-OFFLINE.json`
- `decisions/DEC-S20-R2-DING-PAIR.json`
- `decisions/DEC-S4-CA-CB-SUSPENDED.json`
- `decisions/DEC-CLI-S20-R2-DING-OFFLINE.json`
- **回执**：
  - `receipts/RCP-TIE-M_BC-corrected-v2.json`
- `receipts/RCP-PAIRQ-S20-R2-DING-BING.json`
- `receipts/RCP-TIE-M_TIE.json`
- `receipts/RCP-MISS-M_MISS.json`
- `receipts/RCP-CYCLE-S4-EXCEPT.json`
- `receipts/RCP-UNPLAYED-S4-EXCEPT.json`
- **更正影响报告**（旧留档结论 vs 新证复算）：
  - `reports/impact_S3_BC_v1_to_v2.json`
- `reports/impact_S3_BC_v2_to_v3.json`
- `reports/reconciliation_S20_R1-JIA.json`
- `reports/reconciliation_S20_R2-DING.json`

S3 更正链：v1 证 + T1(k=2) → `APPROVE_HANDOVER g=2`；BC 订正为平 → v2 证 + 同 T1 → `RETAIN g=-1`（`impact_S3_BC_v1_to_v2.json` 记录约束 `乙≻丙` 消失、旧核准结论被推翻，旧决定文件仍留档）；恢复胜负 → v3 链复原，改用 T3(k=3) → `RETAIN g=2`。任何时刻旧证书与旧决定都未被覆盖删除。

## 5. 二十队交付演练时间线与两路对账

1. 赛事台签全季证 `CERT-S20-FULL-v1`（带走 20 队名册与全部约束）。
2. R1 甲挑战丙(k=2)：全证离线决定与 `PAIR-S20-JIA-BING-v1` 单发证决定对账 `reconciled=true`（g=1，同一见证）。
3. 赛事台暂停计算；委员会把挑战者改为从未办过的丁，条款换版 `TERMS-S20-T2-DING-K2`。
4. 任命席用**已持有的整份签证**离线核第二案：g=−18，见证 W_DC；暂停期丁-丙单发证请求被拒并出 `RCP-PAIRQ-S20-R2-DING-BING.json` 排队回执。
5. 服务恢复、齐件后赛事台签发 `PAIR-S20-DING-BING-v1`（必要对局 M20_1 + 充分性证明：子集与全图保障值/规范见证相同）。
6. 单发证路复算 g=−18 并核验赛事台签封见证合法最优；两路对账 `reconciliation_S20_R2-DING.json`：terms 哈希、保障名次、见证顺序、裁决全部相同。
7. 全新进程 CLI 仅读文件与密钥完成 `verify` 与 `decide`（见 `reports/cli_offline_proof.json`），与演示内结论逐字一致。

## 6. 自检

- [x] S3 cert v1 replay 
- [x] S3 v1 甲取代丙 k=2 核准 — verdict=APPROVE_HANDOVER g=2 witness=['jia', 'yi', 'bing']
- [x] S3 cert v2 replay 
- [x] S3 v2 只剩甲>乙约束 — [('M_AB', 'jia', 'yi')]
- [x] S3 更正影响：核准被推翻 — 对赛 M_BC（yivsbing）由 WIN_A （约束 yi>bing）更正为 TIE（约束 None）；同一任命条款下，留档结论 APPROVE_HANDOVER（保障领先 2）变为 RETAIN_INCUMBENT（保障领先 -1）。
- [x] S3 订正为平后不能签（丙可在甲前） — g=-1 witness=['bing', 'jia', 'yi']
- [x] S3 cert v3 replay 
- [x] S3 v3 链条恢复 
- [x] S3 门槛升3后榜单不变但保留现任 — verdict=RETAIN_INCUMBENT g=2
- [x] S20 全季评比证独立重演 — roster=20 constraints=2
- [x] S20 全证带走全季约束且仅两条 
- [x] S20 强制关系恰为两条直接边 — forced=[['jia', 'bing'], ['yi', 'wu']]
- [x] S20 未上场队含丁 
- [x] S20 R1 全证：甲对丙最小保证领先=1（直接边，门槛2不足） — g=1 witness=['jia', 'bing', 'yi', 'ding']...
- [x] S20 单发甲丙证重演 
- [x] S20 甲丙单发证只带 M20_1 必要对局 
- [x] S20 R1 两路一致 — {"same_terms": true, "same_guaranteed_lead": true, "same_witness_order": true, "same_verdict": true, "both_witnesses_legal": true, "reconciled": true}
- [x] S20 R2 全证离线核第二案：丁对丙 g=-18 — g=-18 witness_tail=['t19', 't20', 'ding']
- [x] S20 暂停期间新一对单发证被拒 
- [x] S20 丁丙单发证重演 
- [x] S20 丁丙单发证只带 M20_1（丙的前置链），不带不相干 M20_2 
- [x] S20 R2 单发证复算 g=-18 且见证为赛事台签封见证 — pair g=-18 same_witness=True
- [x] S20 R2 两路相同保障名次+合法见证 — {"same_terms": true, "same_guaranteed_lead": true, "same_witness_order": true, "same_verdict": true, "both_witnesses_legal": true, "reconciled": true}
- [x] S4 评比证重演 
- [x] S4 环被检出且点名 M_C1/M_C2/M_C3 — [{"cycle_id": "CYCLE-001", "teams": ["ca", "cb", "cc", "ca"], "conflicting_matches": [{"edge_id": "EDGE-M_C1", "match_id": "M_C1", "fixture_id": "F_C1", "pair": ["ca", "cb"], "source_tally": {"wins_a": 2, "wins_b": 0, "tie_segments": 0, "compared_segments": 2}, "evidence_hash": "d116499cf598ad116366066f5f2378fdb0563586adc0d3cf72a95cbd9626c41e"}, {"edge_id": "EDGE-M_C2", "match_id": "M_C2", "fixtur
- [x] S4 必办状态含 MISSING_DOCUMENT 且 tie 为 SETTLED_TIE 
- [x] S4 四类回执齐备 
- [x] S4 同分单确有依据（胜段相等） 
- [x] S4 缺卷单列明缺失片段 r2 
- [x] S4 未上场队受理 u1/u2 
- [x] S4 任命暂缓（环+缺卷双阻断） — verdict=SUSPEND_CYCLE blockers=['cycle', 'missing_fixtures']
- [x] cli_verify_full_s20 exit0 
- [x] cli_verify_pair_r2 exit0 
- [x] cli_verify_s3_v1 exit0 
- [x] cli decide R2 exit0/2 
- [x] CLI 全新进程离线结论与演示内全证结论一致 — cli g=-18 verdict=RETAIN_INCUMBENT
- [x] 全部凭单签封校验 — envelopes=27 bad=0

全部 37 项断言通过。复演命令：

```bash
python3 -m sim_audit.demo
python3 -m unittest discover -s tests -v
python3 -m sim_audit.cli verify out/certificates/CERT-S20-FULL-v1.json
python3 -m sim_audit.cli decide --cert out/certificates/CERT-S20-FULL-v1.json     --terms out/terms/TERMS-S20-T2-DING-K2.json --out /tmp/r2.json
```
