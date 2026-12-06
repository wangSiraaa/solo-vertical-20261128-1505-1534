# 虚构交通链碳排里程归集与出证（carbonchain）

一套可实际运行的计算与发布软件：源头是固定小型区块文件，归集站把同一
共享飞行的多家申报去重成净可纳入里程，出证方按机场期界、合并合同和披露
授权决定某一天能否结算，并以不可覆盖的报告版本族对外发布。

## 目录

| 文件 | 职责 |
| --- | --- |
| `carbonchain/model.py` | 领域枚举（正式/维修、明细/见证授权）与不可变里程片 |
| `carbonchain/blocks.py` | 固定小型区块文件：哈希链、来源签认、追加式更正 |
| `carbonchain/station.py` | 归集站：区间并集去重、维修排除、分段依据、上游争议 |
| `carbonchain/authority.py` | 出证方：期界/合同/授权门控、两种披露模式、报告版本族 |
| `carbonchain/bootstrap.py` | 演示与测试共用的造数入口 |
| `carbonchain/cli.py` | 两个可实际运行的业务入口 |
| `tests/test_carbonchain.py` | 题面全部规则的 21 项可执行验收 |

## 核心规则如何落地

1. **同一实航段不得二计**：归集站对正式片做区间并集（`station.py`
   `_merge_intervals`），甲 0–80 + 乙 60–100 → 净里程 100；重叠 60–80
   同时登记为 `UpstreamDispute`，结论固定为 `union-counted-once`。
2. **维修调机另走独立合同**：`Label.MAINTENANCE` 永远不进净里程，只进
   `excluded` 留痕，例如无实航的维修片被排除。
3. **更正按生效区间转换，不猜订单号**：更正只能追加带 `supersedes` 与
   `effective_from` 的新片；`BlockStore.active_pieces(as_of)` 按生效日
   解析在效片链。同一订单号 OB-200 的三条片只由生效日决定区间。
4. **固定小区块、可验不可改**：每块容量固定（演示为 2 片），块间 SHA-256
   哈希链；任何事后改写在 `BlockStore.load/verify` 时抛 `BlockTampered`。
5. **机场自己的期界与不可追溯合同**：报表期按机场账户登记判断；并表授权
   起点晚于出证日时返回 `contract-not-retroactive`，新授权不能补发旧班次。
6. **版本族 + 原编号回查**：同一航班的报告归一个 `family`（RPT-0001），
   新版本记 `supersedes_report`，旧报告（80km）与新报告（100km）各自按
   原编号永久可读。
7. **两种明确不同的披露授权**
   - `detail`：受托清算席可见双方经签原始明细；受托席缺席或任一授权
     撤回/过期即延办，且不读取、不缓存明细，过期访问权不得继续使用。
   - `witness`：承运商不交业务明细，只就**已核准共认坐标**交截取后的
     区间见证；坐标未核准或缺一方见证时暂候（`awaiting-common-coordinates`
     /`common-coordinates-unapproved`）。
8. **披露粒度**：机场只拿站级公开视图（净里程、覆盖范围、排除量），
   `--detail` 也不改变；细到承运商的账只给登记在效的审计人；承运商可
   持有效授权经同一受托人追自己那一侧的分段来历。

## 运行

```bash
# 造数（calc=里程五连场景；disclosure=授权切换场景）
python3 -m carbonchain.cli init --store /tmp/demo --demo calc

# 入口一：批外客户递合并请求 → 新报告（exit 0）或延办（exit 2）
python3 -m carbonchain.cli request --store /tmp/demo \
    --flight CAX-7788 --airport HGH --date 2026-01-20 --mode trustee

# 入口二：按原编号回查（RPT- 报告 / RQ- 请求，含延办结论）
python3 -m carbonchain.cli query --store /tmp/demo \
    --ref RPT-0001-001 --requester HGH
python3 -m carbonchain.cli query --store /tmp/demo \
    --ref RQ-0004 --requester HGH            # 回查延办
python3 -m carbonchain.cli query --store /tmp/demo \
    --ref RPT-0001-001 --requester AUDITOR-1 --detail --on-day 2026-04-10

# 测试
python3 -m unittest tests.test_carbonchain -v
```

## 演示场景与预期

里程五连（`--demo calc`）：

| 出证日 | 在效片 | 净里程 | 说明 |
| --- | --- | --- | --- |
| 2026-01-20 | 甲 0–80、乙 60–100、维修片排除 | **100** | 重叠只计一次 |
| 2026-02-05 | 乙更正为 60–80（全在甲内） | **80** | 更正按生效日生效 |
| 2026-03-10 | 乙恢复 60–100 | **100** | 恢复片替代更正片 |
| 2026-03-10（授权起点改 3/15 后） | — | 延办 | `contract-not-retroactive` |

授权切换（`--demo disclosure`，实现的是题面第一项）：

| 出证日 | 模式 | 结果 |
| --- | --- | --- |
| 2026-04-10 | trustee | 出 100（明细授权在效，受托席在场） |
| 2026-05-10 | trustee | 延办 `detail-grant-missing-or-expired`，不得用过期明细 |
| 2026-05-10 | witness | 出 100（共认坐标 5/2 已核准；报告只含 WIT- 见证号，无片坐标） |
| 2026-05-01 | witness | 延办 `awaiting-common-coordinates`（坐标未就绪） |
