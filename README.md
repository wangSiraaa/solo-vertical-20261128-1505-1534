# certplay — 证书短链接失效后的署名重建与播放页出具

脱机工具，用于：当创作证书上的短链接失效、归档迁移把页面搬到新柜、同一短链先后
指向两种不同字节时，**档案员**如何核对旧页、**馆方**如何给新买家出具可打开的播放页，
并始终尊重创作者对**语言版**与**公开名称**的选择，以及各版的**可发布字段**。

核心原则：**署名来自链上证书所承诺的清单，不来自页面“看起来”写了什么。**
两个页面标题、可见签名一模一样，但只要字节摘要不同，链接别名就**不能**改变承诺来源。

## 数据模型（链上内容树，按字节寻址）

| 对象 | 作用 | 寻址 |
|------|------|------|
| `Certificate`（创作证书） | 记作品、发行期、清单摘要；署名可为 `direct`（直接写明）或 `ledger`（指向署名清册） | 规范化载荷摘要 + 发行社签名 |
| `WorkManifest`（作品清单） | 每个语言版承诺一个内容片摘要、可发布字段、脚注行数 | 同上 |
| `RightsLedger`（署名清册） | 在**特定发行期生效**、带**语言顺序**，逐语言授予公开名称（可含化名）与可发布性 | 同上 |
| `MigrationTable`（获签迁移表） | 迁移后某发行期某语言应落在哪个柜、摘要为何 | 迁移方签名 |
| `PageBytes`（内容片） | 实际字节；摘要 `sha256(bytes)` | 按字节 |
| `Corpus` | **真实载入**的以上全部 + 各柜物理持有清单 + 在哪些柜开着 | — |

签名在此练习中用无依赖的 HMAC 代替非对称签名（发行社持签名密钥，验签密钥公开给
馆方）。要验证的性质一致：签名对象不可被静默改写，可离线复验。

## 命令行

```bash
# 档案员：核对某证书承诺的署名材料，标出缺档 / 冒名替代载体
python3 -m certplay.cli --corpus corpus audit --cert cert-yamemuro
python3 -m certplay.cli --corpus corpus audit --cert cert-yamemuro \
    --alternate-issuance 乙展期      # 另用一个发行期请求会得到什么

# 馆方：给新买家生成可打开的一份播放页
python3 -m certplay.cli --corpus corpus page --cert cert-yamemuro \
    --buyer 买家 --single-language ja \
    --name-range '{"ja":["山室・別名"]}' --out out/page.html

# 可携带证据（目录条目；断档时现场重验旧件）
python3 -m certplay.cli --corpus corpus folio --cert cert-yamemuro \
    --language ja --out out/entry.json
python3 -m certplay.cli --corpus corpus verify-folio --entry out/entry.json

# 以“领页请求”为查档范围：按承诺与迁移链取所需语言的最小材料
python3 -m certplay.cli --corpus corpus fetch --cert cert-yamemuro \
    --language ja --language zh --available-cabinet 新柜
```

`audit` / `page` / `folio` / `fetch` 在存在缺档、冒名字节或全不可发布时以退出码 3
提示调用方。

## 关键行为

- **同字节才算同承诺**：迁移表指向的摘要 ≠ 清单承诺摘要时，判为 `migration_mismatch`
  并**拒绝出页**，即使新柜页面上的标题与可见签名与原版一致。
- **缺档只暂缓该语言**：某语言内容片未载入时，仅暂缓该语言并以
  `missing_language_material` 记录；其余语言照常出页。**绝不**用另一期次的创作者顶替。
- **语言顺序与化名**：出页时按清册语言顺序；公开名称取创作者许可的公开名，
  馆方当前公开范围收窄时可落到创作者已许可的化名（仍出自**同一发行期**清册）；
  若收窄到创作者未许可的名字，则拒绝该语言。
- **各版可发布字段**：清单 / 清册标注的可发布字段之外的内容不会进入播放页
  （例如字幕、副标题可被压制）。
- **发行期窗口**：清册只在其生效窗口内适用；窗口关闭则不得据其署名。

## 两种投递策略（任选一套，均已实现）

1. **目录条目 + 可携带证据**（`folio.py`）：为常售发行作随目录条目的自包含证据包，
   内嵌签名链对象与所需语言的实际字节，以馆方证据密钥封缄；`verify_portable` 在
   **不调用发行社**的情况下重算每个地址与签名，可现场重验旧件。缺档语言不会被伪装成
   承诺嵌入。
2. **领页请求即查档范围**（`fetch_material`）：按发行承诺与迁移链只取**所需语言**的
   最小材料；后期新增语言可随请求取到；搬柜未开时只返回到货的常用语，其余标记
   `cabinet_not_arrived` 待取，不静默丢弃。

## 复验样例（发出 / 未发均有依据）

```bash
python3 -m scripts.seed /tmp/corpus --variant alias   # 构造冒名字节陷阱等
python3 -m scripts.demo /tmp/demo                     # 完整验收流程
```

`result.json` 分别列出：

- `released_parts`：每个发出语言的 `promised_digest`、显示名、来源发行期；
- `withheld_basis`：每个未发语言的承诺摘要 + 类型化原因；
- `portable_entry_verify.ok`：对发出页面的离线复验结果。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

变体：`true` / `full` / `alias`（新柜迁移指向乙展期字节）/ `missing` /
`missing-ja`。验收者更换实际内容片后重请求（见
`TestAcceptanceWorkflow.test_reaccept_with_fresh_fragment`），不依赖样例中预制的署名。
