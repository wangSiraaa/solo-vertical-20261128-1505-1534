# 自治选稿席（pressdesk）

一个从空工程搭起的、纯 Python 标准库实现的虚构出版社自治选稿系统。它把两套
原本独立的规则咬合在一起：

1. **链上排序复票**：一人一密钥、当季一票；按「最终确定的区块 + 块内位次」取
   封票前最后一张有效票，逐轮排序复票，产出各分馆可复演的轮次记录。
2. **分馆原稿袋**：每份原稿只有一袋，只有本次胜选者本人、在该馆获准级别内、
   持当日有效保密约时才能签收；工单原子、独一份不顶袋、借还全程留痕。

无任何第三方依赖。Ed25519 为纯标准库实现，并与 OpenSSL 的 Ed25519 做过双向
互验（Python 签 → OpenSSL 验、OpenSSL 签 → Python 验均通过）。

## 目录结构

```
pressdesk/
  crypto.py    纯标准库 Ed25519（RFC 8032 曲线）+ 规范化 JSON / 哈希
  ledger.py    只增选票链：区块哈希链接、块内位次、封票、单票截止质询、序列化
  election.py  排序复票（IRV）、严格过半、登记号平手规则、冻结、选举凭证
  library.py   原稿袋、保密级别、当日保密约、原子工单、只增借还台账、跨馆预览
  demo.py      题面七票及全部边界情景的端到端演示
  cli.py       复演 / 查轮次分母 / 查胜选者 / 查领件签名 的命令行
tests/         36 个 unittest，覆盖密码、链、选举、分馆、序列化往返
```

## 投票规则与实现位置

| 题面规则 | 实现 |
| --- | --- |
| 一名有效签名者当季只有一张选票 | `Ledger._scan` 以签名者 id 为键，后者覆盖前者 |
| 按最终区块与块内位次取封票前最后一张有效票 | `Seal.height` + `(height, position)` 全局定序 |
| 可不列全、不可重复 | `SignedBallot.well_formed`；空偏好合法（即用尽票） |
| 每轮交给仍在席的最高志愿，无人在列则退出分母 | `tally` + `_highest_standing`，`Allocation.exhausted` |
| 严格超过当轮有效票半数才出选 | `tallies[c]*2 > denominator`，门槛 `denominator//2+1` |
| 否则淘汰最少票者，平手淘汰登记号靠后者 | `max(tied, key=登记号序)`，登记号序由候选人名册给定 |
| 无人取得有效票则冻结委任 | 分母为 0 或全员淘汰 → `ElectionResult.frozen` |
| 各馆可复演轮次与票的去向 | `RoundRecord.allocations` 逐票记录，`result_hash` 固化 |
| 只查一张改投票是否赶上截止 | `Ledger.cutoff_inquiry` |

## 原稿袋规则与实现位置

| 题面规则 | 实现 |
| --- | --- |
| 每袋只有一份，只给本次胜选者、在获准级别内本人签收 | `BranchLibrary.fulfill` 逐袋核验 + 本人密钥签收 |
| 工单点的几个袋一次齐交 | 任一袋不过即 `FulfillmentDenied`，无任何状态变更 |
| 已借走的不能用另一袋顶替 | `_is_available` 检查在借台账，拒绝并注明独一份 |
| 当日保密约 | `NDA` 带日期与级别，本人 Ed25519 签署，按日核验 |
| 持凭证到不同馆看能给什么 | `BranchLibrary.preview_for`，只读、逐袋给阻挡原因 |
| 归还后原始借用与新选举分别可查 | 只增 `LoanRecord` 台账，归还只置 `returned_at`，不删历史 |

## 快速开始

```bash
# 端到端演示（题面七票 + 改票翻转 + 用尽志愿 + 冻结 + 借还 + 复演）
python3 -m pressdesk.demo

# 命令行复演
python3 -m pressdesk.cli replay --scenario textbook          # 原票：乙胜
python3 -m pressdesk.cli replay --scenario changed --out r.json
python3 -m pressdesk.cli denominator --scenario textbook --round 2
python3 -m pressdesk.cli winner --scenario textbook
python3 -m pressdesk.cli pickups

# 测试
python3 -m unittest discover -s tests
```

## 题面七票的复演结果

登记号序为甲、乙、丙。

**原票**：3 甲 / 2 乙 / 2 丙（次选乙）。

- 第 1 轮：甲 3、乙 2、丙 2，分母 7，无人过半；乙、丙同为最少票，
  按登记号淘汰靠后的**丙**。
- 第 2 轮：两张丙票按次选转给乙 → 甲 3、**乙 4**，乙严格过半出选。
  乙保密约足够即可交指定稿。

**两张丙票封票前改为次选甲**：丙淘汰后转票给甲 → **甲 5 票胜出**；
甲在该馆无保密级别 / 当日保密约，原单开不成（`FulfillmentDenied`）。

**选票照旧而原稿已被合法借出**：即使胜选者本人持凭证，已借出的独一份袋
仍不能再交，也不许拿别的袋顶替。

## 复演与防篡改

- 每个区块对 `(height, prev_hash, timestamp, entries)` 取规范化哈希，首尾相扣；
  `Ledger.verify_chain` 从头重算全部哈希并逐笔验签。
- 封票产出 `Seal.fingerprint`，选举产出 `ElectionResult.result_hash`；
  序列化到 JSON 后在全新 `Ledger` 重放，两个哈希逐字节一致（演示末尾有断言）。
- 篡改任意一张票的偏好都会让所在区块哈希失配，`verify_chain` 抛
  `ChainIntegrityError`。

## 设计取舍

- **身份**：选票交易里存完整 32 字节 Ed25519 公钥用于验签；链上短身份号
  （公钥 sha256 前 8 字节）由 `SignedBallot.signer_id` 派生，二者不混用。
- **无效票**：含重复或名册外候选人的选票结构无效，不覆盖该签名者此前的
  有效票；空偏好是有效票，但从第一轮起就算作用尽。
- **冻结不发凭证**：冻结的选举 `issue_credential` 直接抛 `FrozenElection`，
  分馆因此不可能为不存在的胜选者办任何交接。
