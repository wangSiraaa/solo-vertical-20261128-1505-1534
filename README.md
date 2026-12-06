# 学徒工坊 · 断网半班两站同券只兑一次 —— 本机练习链领料账与柜面程序

一套**只在本机运行、纯 Python 标准库**的练习系统：协会用本地签认为每名合格学徒按申领期
签发一张匿名工料券（只有料类、截止、本期一次性 MARKER，没有姓名）；甲、乙两个站点各自管理
料盒编号、柜位当天是否开放和真正交接；柜面入口核验**签发簿（哈希链）实际生成的资格**后登记
一次交料、划走料盒、出柜面回条；断网站点可安全办理**预先绑定本站的离线券**，恢复联账后上传
对账。同一张资格即使在两个站印出不同串号，去重永远只认同一个本期 MARKER。

- 一键演练：`bash run_demo.sh`（先跑 28 项内置自检，再跑 42 项剧情断言，全程输出到
  `selfcheck_transcript.txt` / `demo_transcript.txt`，账套在 `demo_workspace/`）
- 柜面网页：`python3 -m workshop.cli web` → http://127.0.0.1:8765 （仅回环地址）
- 所有数据默认写 `./workshop_data/`；演示固定用 `./demo_workspace/`（每次运行清空重建）。
- 不访问网络、不安装第三方包；签认是练习用 HMAC-SHA256 本地签认（可直接使用合成凭据）。

---

## 1. 核心问题的答案：断网半班，两家站点如何只兑掉同一张匿名工料券？

系统用四道互相独立的闸保证“一张券本期只交一盒”，任何一道都不依赖柜员自觉：

1. **凭据可复核且匿名**：券是协会 `issue` 时由签发簿生成的签名信封，柜面用协会本地签认密钥
   验签，并在链上找到对应的 `ISSUE` 块——站点不能凭自报的“有效票”或手抄串号交料。
   券面只有 `MARKER`（每期随机、期次内一次性）、`material`（料类）、`deadline`（截止）、
   `period`（期次）和可选的 `bind_station/offline`；**没有姓名，也没有跨期统一识别号**。
2. **去重只认 MARKER，不认纸面串号**：`print-ticket` 每次打印分配不同 `PSN-...` 柜面串号，
   但票内签名载荷的 MARKER 不变。链簿折叠出的每个 MARKER 最多接受一条 `REDEEM`；
   同一 `--request-id`（来单号）重输幂等返回原回条，不划第二个盒。
3. **断网站只安全受理“断网前制备 + 绑定本站”的离线券**：甲站断线时凭断网前封存的签发簿
   快照 + 本站柜账核验，离线登记 `LOCAL_REDEEM`、划盒、出离线回条；同一券十分钟后到仍联账的
   乙站，虽然乙站链上此刻还看不到甲站的离线交料（MARKER 仍显示未消耗、柜里也有盒），
   但券的 `bind_station=A`，乙站在交料前直接 `E_BINDING_MISMATCH` 拒绝。这正是题目允许的
   “预先绑定领用站的离线券”路线。
   - 系统也实现了另一条路线（题目二选一的另一个选项，并由自检覆盖）：通用票在断网站只做
     `defer` 待联账受理（不划盒），持票人到联账站点正常兑料；恢复联系后 `sync` 把受理单
     收口为 `CLOSED_ELSEWHERE`。
4. **恢复联系后对账与冲突审计**：甲站 `sync` 把离线交料以 `source=OFFLINE_SYNC` 的
   `REDEEM` 入链（带原始交接时间、回条号、盒号、离线事件号），重复同步幂等。若历史上真的
   出现两份同 MARKER 交料（例如两站都离线各自交了），同步时链上**绝不写第二条 REDEEM**，
   而是落 `reports/conflicts.jsonl` 并在 `reconcile` 报告里把该标记标为 `double_spend`、
   给出物理交料次数（自检第 9 项人为构造了这种双花并断言被抓到）。

**撤销语义**：协会 `revoke` 只在链上追加 `REVOKE` 块（区块高度即“有效高度”，链只追加不可改）。
撤销之后任何兑料被 `E_REVOKED` 拒绝，即使柜里有盒、库存原样不动；撤销**之前**已经写入的
`REDEEM`、回条和柜门事件永久保留，回条查询阶段显示 `CONSUMED_THEN_REVOKED`。
`restore` 追加 `RESTORE` 恢复发券证据；但若站点当班库存为 0，资格虽仍可查证，交料会得到
`E_NO_BOX`，柜员/库管走 `backorder` 生成与 MARKER 串联的 `WAIT_STOCK` 欠料单（链上
`BACKORDER` 事件 + 本地欠料单文本，可凭单号追查）。

**隐私边界**：姓名只允许出现在 `private/roster_map.json` 与 `private/apprentices.txt`
（本地发行名单，用于制备演练材料和 `roster prepare` 批量出券）。链块、站点导出、链导出在
写出前都经过 `privacy_scan`（禁含姓名字段/名单姓名）；`export` 命令自带扫描，泄漏即报错。
MARKER 每期重新随机生成，同一学徒在不同期次得到不可关联的不同标记，不存在跨期统一识别号。
收据/回条同样不含身份。

---

## 2. 目录结构

```
/workspace
├── run_demo.sh                # 一键：selfcheck + demo，产出两份 transcript
├── README.md
├── workshop/                  # 纯标准库 Python 包
│   ├── util.py                # 路径(Home)、演练时钟、规范化JSON、HMAC签认、JSONL/原子写
│   ├── chain.py               # 哈希链块、签认校验、链验证、MARKER 状态折叠
│   ├── credentials.py        # 匿名合成凭据构造/验签、打印票与不同印出串号
│   ├── inventory.py           # 柜位/料盒/当班库存、柜门划盒事件（站点自管柜账）
│   ├── ledger.py              # 业务层：init/issue/revoke/restore/redeem/backorder/
│   │                          #   defer/sync/reconcile/receipt/export/隐私扫描
│   ├── selfcheck.py           # 28 项临时账套断言（含人为双花冲突）
│   ├── demo.py                # 题目剧本端到端演练（42 项断言 + 中文记录）
│   ├── cli.py                 # 命令行柜面入口 `python -m workshop.cli ...`
│   └── web.py                 # 本机网页柜面（127.0.0.1，http.server 单页）
├── selfcheck_transcript.txt   # run_demo.sh 生成的自检记录
├── demo_transcript.txt        # run_demo.sh 生成的完整剧情记录
└── demo_workspace/            # 演示账套（每次 run_demo 清空重建；可删）
    ├── keys/                  # association / station_A / station_B / keeper 本地签认密钥
    ├── chain/blocks.jsonl     # 只追加签发簿/链簿（GENESIS/ISSUE/REVOKE/RESTORE/REDEEM/BACKORDER）
    ├── catalog.json           # 料目：BOARD 板材练习盒 / ELEC 电工练习料盒
    ├── inventory.json         # 柜位与料盒状态（READY/TAKEN/WITHDRAWN）
    ├── network.json           # A/B 联账状态（模拟断网）
    ├── counters.json          # 回条/欠料单/打印串号序号
    ├── private/               # 【唯一允许有姓名】本地发行名单
    │   ├── apprentices.txt
    │   └── roster_map.json    # 姓名 ↔ 本期 MARKER ↔ 凭据文件
    ├── tickets/               # 凭据信封 *.cred.json 与打印票 print_PSN-*.txt
    ├── receipts/SLIP-*.txt    # 柜面回条（无身份）
    ├── backorders/BO-*.txt    # 欠料登记单
    ├── stations/A|b/          # 站点自己的柜账
    │   ├── receipts.jsonl     # 本站回条记录
    │   ├── offline_journal.jsonl  # 离线 LOCAL_REDEEM（带站点签认）
    │   ├── deferred.jsonl     # 断网待联账受理
    │   ├── cabinet_events.jsonl   # 柜门开启/划盒/库存调整事件
    │   ├── chain_snapshot.jsonl   # 断网前签发簿快照
    │   ├── sync_state.json    # 上传/冲突/受理收口状态（幂等）
    │   └── state.json         # 已处理来单号（幂等）
    ├── exports/               # 隐私安全导出（站点 JSON / 链 JSONL）
    ├── reports/               # reconcile_*.json 对账报告、conflicts.jsonl 冲突明细
    ├── prints.jsonl           # 每次打印的串号 ↔ MARKER 记录
    └── demo_result.json       # 演示断言结果与关键单号
```

---

## 3. 快速开始

```bash
cd /workspace

# 方式 A：一键跑完整验证（自检 + 剧情演练），终端与 transcript 同时留痕
bash run_demo.sh

# 方式 B：只跑内置保证测试（在临时目录建账，不碰 demo_workspace）
python3 -m workshop.cli selfcheck

# 方式 C：启动本机网页柜面（然后浏览器打开 http://127.0.0.1:8765）
python3 -m workshop.cli web

# 所有命令都可用 --home / 环境变量 WORKSHOP_HOME 指定账套；
# 演练时钟可用 WORKSHOP_NOW=2026-12-04T14:00:00+08:00 注入（演示脚本已逐拍注入）。
```

`run_demo.sh` 跑完后，`demo_transcript.txt` 就是题目六幕剧情的完整可复核记录，
`demo_workspace/` 里保留了全部链块、回条、柜事件、对账报告和导出文件，可以接着手工查询。

---

## 4. 剧情剧本（与 `workshop/demo.py` 一一对应）

演示固定时钟为 2026-12-04（期次 `P202612`，截止 `2026-12-31T18:00+08:00`）：

| 幕 | 时钟 | 剧情与系统动作 | 断言要点 |
|---|---|---|---|
| 第零幕 | 08:30–08:36 | `init` 建期次与链；乙站板材柜位 2 盒、电工柜位 1 盒；甲站电工柜位 1 盒 | 链 GENESIS、柜位/料盒就位 |
| 第一幕 | 08:40–09:01 | 林一的 BOARD 合规票 M1 签发；乙站 `redeem` 指定 `BOX-B-BOARD-01` → 柜门划走、回条 `SLIP-B-…-0001`；同 REQ 重输 | 盒 TAKEN、1 次划盒；重输幂等不二次交料 |
| 第二幕 2a | 09:10–09:12 | 链上 `revoke` M1（已兑）；凭回条查询 | 阶段 `CONSUMED_THEN_REVOKED`，交料记录保留 |
| 第二幕 2b | 09:20–09:30 | 赵二的未取票 M2 签发后 `revoke`；乙站持票用 `BOX-B-BOARD-02` 兑 | `E_REVOKED`；盒仍 READY，库存不动 |
| 第三幕 | 09:40–09:57 | `restore` M2；库管 `stock set --ready-count 0`（BOX-B-BOARD-02 → WITHDRAWN）；`redeem` 报 `E_NO_BOX`；`backorder` 出 `BO-B-…-0001`；链查 M2 | 资格可查证、阶段 `BACKORDER_WAIT`、欠料可追 |
| 第四幕 签发/打印 | 13:30–13:41 | 陈三的 ELEC 离线券 M-A（`--bind-station A --offline`）；周四的通用独立券 M-B；M-A 在甲、乙各打印一次，串号 `PSN-A-…` ≠ `PSN-B-…` 但 MARKER 相同 | 串号不同、MARKER 相同 |
| 第四幕 断线 | 13:50 | `link set A offline`（自动封存链快照）；B 仍 online | 快照高度含全部已发券 |
| 到柜① | 14:00 | M-A 到断线甲站：离线验签+快照+本站账 → 划走 `BOX-A-ELEC-01`，回条 `SLIP-A-…-0001`，事件待传 | 真交料 1 盒、离线回条 |
| 到柜② | 14:10 | 同一 M-A 的乙站串号打印票到联账乙站，指定 `BOX-B-ELEC-01` | `E_BINDING_MISMATCH`；乙盒仍 READY；给出换站续办指引 |
| 到柜③ | 14:20–14:25 | M-B 独立资格在乙站联账兑 `BOX-B-ELEC-01`，回条 `SLIP-B-…-0002`；同 REQ 重输幂等 | 真交料；乙站全天 2 次划盒（上午板材+此单） |
| 第五幕 | 15:00–15:05 | A 恢复联账 → `sync` 上传 M-A 的 REDEEM（链高度 #12，来源 OFFLINE_SYNC）；再 sync 幂等；`reconcile` | 4 个标记物理兑销：M1=1（撤销前）、M2=0+1 欠料、M-A=1（甲）、M-B=1（乙）；全天交料 3 盒；无双花 |
| 第六幕 | 15:10 | `export --station B`、`export --chain`；对链块与导出全文 grep 四个姓名 | 0 姓名泄漏；姓名对照只在 `private/roster_map.json` |
| 尾声 | 15:20–15:23 | `receipt query --slip SLIP-A-…-0001`；`chain verify`；`chain marker M-A`；再查 `SLIP-B-…-0002` | 回条查到 CONSUMED/OFFLINE_SYNC；链时间线 ISSUE→REDEEM 唯一完整 |

最终链高度 12：`GENESIS, ISSUE M1, REDEEM B, REVOKE M1, ISSUE M2, REVOKE M2,
RESTORE M2, BACKORDER M2, ISSUE M-A, ISSUE M-B, REDEEM B(M-B), REDEEM A(M-A 同步)`。

---

## 5. 手动操作手册（按角色）

> 下面示例用默认账套 `./workshop_data`；演示账套请加 `WORKSHOP_HOME=/workspace/demo_workspace`
> 或 `--home /path/to/home`。加 `--json` 可拿机器可读输出。

### 5.1 协会（签发簿 / 撤销 / 恢复）

```bash
# 建账（换申领期：换新的 WORKSHOP_HOME，或 init --period-id P202701 --period-label ...）
python3 -m workshop.cli init

# 发一张匿名券（姓名只写进本机 private 名单；链与票上没有姓名）
python3 -m workshop.cli issue --material ELEC --deadline "2026-12-31T18:00:00+08:00" --name 学徒甲
# 普通通用券：两站联账后任一站可核兑
python3 -m workshop.cli issue --material BOARD --deadline "2026-12-31T18:00:00+08:00"
# 断网半班专用：预先绑定甲站的离线券（断网前就要发给甲站/放进其快照）
python3 -m workshop.cli issue --material ELEC --deadline "2026-12-31T18:00:00+08:00" \
    --bind-station A --offline --name 学徒丙

# 用本地名单批量制备演练材料（名字只进 private 名单与 drill_pack/ 本地包）
printf '学徒一\n学徒二\n' > private/names.txt
python3 -m workshop.cli roster prepare --names-file private/names.txt \
    --material ELEC --deadline "2026-12-31T18:00:00+08:00"
python3 -m workshop.cli roster list

# 有效高度撤销 / 恢复发券证据
python3 -m workshop.cli revoke  --marker MK-202612-XXXXXXXX --reason "演练撤销"
python3 -m workshop.cli restore --marker MK-202612-XXXXXXXX --reason "恢复发券证据"

# 把凭据打印成带独立柜面串号的票（同一 MARKER 可在不同站多次打印）
python3 -m workshop.cli print-ticket --cred tickets/MK-202612-XXXXXXXX.cred.json --station A
python3 -m workshop.cli print-ticket --cred tickets/MK-202612-XXXXXXXX.cred.json --station B
```

### 5.2 库管（柜位 / 料盒 / 当班库存 / 重办入口）

```bash
python3 -m workshop.cli slot ensure --station B --material BOARD \
    --slot-id SLOT-B-BOARD-01 --date 2026-12-04          # 建立并开放当天柜位（--closed 可建为关闭）
python3 -m workshop.cli box add --slot-id SLOT-B-BOARD-01 --box-id BOX-B-BOARD-01   # 料盒上架
python3 -m workshop.cli slot close --slot-id SLOT-B-BOARD-01                       # 当天关闭该类柜位
python3 -m workshop.cli stock set --station B --material BOARD --date 2026-12-04 --ready-count 0
                                                                                   # 当班库存调零（多余 READY 盒转 WITHDRAWN，已 TAKEN 不动）
python3 -m workshop.cli cabinet status [--station B]                              # 柜位/盒实况
```

“换期次、凭据、柜位重办”的入口：换期次用新账套或 `init --period-id ...`；换凭据重新
`issue`；换柜位用 `slot/box/stock` 重建；整套剧情可 `rm -rf demo_workspace && bash run_demo.sh`
原样重放（时钟由脚本注入，结果可重复）。

### 5.3 柜员（站点领料入口）

```bash
# 模拟断网/联账（置 offline 时自动给站点封存当前签发簿快照）
python3 -m workshop.cli link set A offline
python3 -m workshop.cli link status

# 核心动作：核验签发簿资格 + 登记一次交料 + 划盒 + 出回条
#   --cred 可以是 *.cred.json，也可以是 print-ticket 产出的打印票 txt（自动抽取 @@CRED@@ 载荷）
python3 -m workshop.cli redeem --station A --cred tickets/MK-....cred.json \
    --box-id BOX-A-ELEC-01 --request-id REQ-20261204-001 [--print-sn PSN-A-...]
#   不传 --box-id 时自动取该站该类当天第一个 READY 盒

# 资格有效但没盒：登记可追欠料
python3 -m workshop.cli backorder --station B --cred tickets/MK-....cred.json

# 断网站遇到通用票：只登记到柜、不交料，等联账续办
python3 -m workshop.cli defer --station A --cred tickets/MK-....cred.json --request-id REQ-X

# 凭柜面领料号（或欠料单号）查标记消耗
python3 -m workshop.cli receipt query --slip SLIP-A-20261204-0001
```

柜面拒绝码（稳定，便于程序/教案处理）：

| 码 | 含义 |
|---|---|
| `E_BAD_CREDENTIAL` / `E_BAD_SIGNATURE` / `E_BAD_TICKET` | 凭据结构/签认/票面载荷核验失败，自报票不放行 |
| `E_NOT_IN_BOOK` / `E_ISSUE_NOT_FOUND` / `E_NOT_IN_SNAPSHOT` | 签发簿（或断网快照）里查不到该资格 |
| `E_PERIOD_MISMATCH` / `E_DEADLINE(_PASSED)` | 期次不符或已截止 |
| `E_REVOKED` | 标记已在有效高度撤销（撤销前交料记录仍保留） |
| `E_ALREADY_REDEEMED` | 该 MARKER 本期已兑过（附原回条/高度） |
| `E_BINDING_MISMATCH` | 站绑券在非绑定站点出示，拒绝并指引换站 |
| `E_OFFLINE_GENERIC` | 断网站不能安全受理通用券（请用站绑离线券或 defer/换站） |
| `E_SLOT_CLOSED` / `E_NO_BOX` / `E_BOX_NOT_READY` | 柜位未开放/无可用盒/盒状态不可划 |
| `E_STOCK_AVAILABLE` | 有盒却登记欠料时提示直接兑 |
| `E_CHAIN_BROKEN` / `E_SNAPSHOT_BROKEN` | 哈希链/签认校验失败 |
| `E_PRIVACY_LEAK` | 导出隐私扫描发现身份信息 |

### 5.4 恢复联账、对账与查询

```bash
python3 -m workshop.cli link set A online
python3 -m workshop.cli sync --station A          # 上传离线 REDEEM、收口 deferred、刷新快照；可重复执行
python3 -m workshop.cli reconcile                 # 每 MARKER 一行：阶段/链兑次数/物理交料/欠料/冲突
python3 -m workshop.cli reconcile --json          # 机器可读，报告落 reports/reconcile_*.json
python3 -m workshop.cli chain verify              # 重算哈希链与全部区块签认
python3 -m workshop.cli chain blocks              # 列出区块
python3 -m workshop.cli chain marker --marker MK-202612-XXXXXXXX   # 该标记完整时间线

# 隐私安全导出（自动扫描姓名）
python3 -m workshop.cli export --station B
python3 -m workshop.cli export --chain
```

### 5.5 网页柜面

```bash
python3 -m workshop.cli web --host 127.0.0.1 --port 8765
```
页面提供：链路状态与断网/恢复按钮、凭据下拉（来自 `tickets/*.cred.json`）或粘贴票文本、
站点/料盒/来单号输入、交料/欠料/待联账受理、回条查询、MARKER 时间线、链校验、对账表。
网页与 CLI 调用同一账层，规则完全一致。

---

## 6. 状态机与计数口径

每个 MARKER 由链上事件折叠出阶段 `phase`：

- `OPEN`：已签发、未撤销、未交料（可兑；若无盒则柜面引导欠料）
- `BACKORDER_WAIT`：资格有效，已有 `WAIT_STOCK` 欠料记录（标记仍未消耗）
- `REVOKED`：已撤销且从未交料（任何兑料被拒）
- `CONSUMED`：已有恰好一条链上 `REDEEM`（本期交料一次，终态）
- `CONSUMED_THEN_REVOKED`：先交料后撤销——**交料与回条永久保留**

`reconcile` 的“物理交料次数” = 链上 REDEEM 数 + 本站待传离线交料数 + 冲突离线事件数；
`double_spend` 在链上多条 REDEEM、存在 `CONFLICT_DUP` 或物理次数 > 1 时置真。
正常剧情（含本演示）所有标记该值均为 1（未兑的 M2 为 0）。

---

## 7. 练习性质与边界说明

- 这是**教学/演练用的单机练习链**：哈希链保证“改账即被 `chain verify` 发现”，HMAC 本地
  签认保证“只有持有协会/站点密钥文件的本机程序能生成合法区块/凭据”。它不是多人共识的
  分布式区块链，密钥也不是真实 PKI；`keys/*.key` 是练习密钥，请勿用于真实业务。
- “断网”由 `network.json` 与站点快照模拟：离线路径刻意**不读主链**，只信断网前快照和本站
  journal，因此演练能真实暴露并验证跨站双花的防线与收口流程。
- 程序不发起任何网络连接（网页服务仅监听 `127.0.0.1`）；不依赖第三方 Python 包，
  Python 3.10+ 即可（开发环境为 3.11）。
- 已验证：`python3 -m workshop.cli selfcheck` 28/28 通过；`python3 -m workshop.demo`
  42/42 断言通过（见两份 transcript）。
