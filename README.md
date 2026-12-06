# 陶模分层交付、对齐与开窑调度（exercise 2186）

这是一个纯 Python 标准库实现的本地陶模办理系统。它把题面中的“模拟链摘要、块内位置、原图实收、共同基准、坐标原点、叠接授权、坯厚、模头、锁定旧成品、修订重加工、唯一整坯时段和新客户入口”落成可执行规则，并生成可离线打开的格形坯件（HTML + SVG）。

## 直接答案

- **指纹全部正确，并不代表任意同名图层都能互换。** 样包中 9 张图样的摘要指纹、8 张已到原图的 SHA-256 和 14 段模拟链全部校验通过；唯一未到的 `D-STANDALONE-01` 只阻断真正依赖它的 `ORD-MISSING`。
- **能按题面普通单交给外间并照样制出的带层次陶模是定版构建 `BUILD-NORMAL-LEGAL`**：
  - 底坯 `D-BASE-NORMAL` 的两格宽凸缘 `BASE-FLANGE` 位于共同格网 `[2,0,2,1]`；
  - 法定面层 `D-TOP-LEGAL` 的稿纸原点映射为 `transform=[2,0]`，其缺口 `TOP-NOTCH` 从稿纸坐标 `[0,0,2,1]` 变换到物理坐标 `[2,0,2,1]`，与凸缘逐格重合；
  - 原图、链、共同基准、叠接授权、12 mm 约定坯厚和 `HEAD-GRID-12` 均通过；
  - 产出：`output/grid-blank-normal.html` / `.svg`，估算耗料 **56,800 mm³ = 56.8 cm³**。
- **同名真实另一版 `D-TOP-ALT` 不能替换法定面层。** 它自己的构建 `BUILD-TOP-ALT` 指纹和授权都合法，但装入普通单后同时触发：
  1. `SURFACE_VERSION_NOT_REGISTERED_FOR_BUILD`：版本/构建登记不符；
  2. `FEATURE_ALIGNMENT_MISMATCH`：缺口实际在 `[0,0,2,1]`，期望 `[2,0,2,1]`；
  3. `OVERLAP_AUTHOR_NOT_AUTHORIZED`：另一版作者不在普通单叠接授权名单。
  诊断件：`output/normal-swap-alt-blocked.html`。
- **恢复法定面层后，只换额定 8 mm 的薄模头 `HEAD-THIN-8` 仍不能加工**：坯料检查通过，但 `MOLD_HEAD_THICKNESS_BELOW_REQUIRED`（8 < 12 mm）。诊断件：`output/normal-thin-head-blocked.html`；换回 `HEAD-GRID-12` 后立即出件。
- **开窑前本次选定工艺为 `stacked_whole`（乙的同尺寸双层获准叠成、整坯一次定形）**：
  - 乙 `ORD-B` 使用唯一整坯时段 `SLOT-WHOLE-01`，`used_by=ORD-B`；
  - 乙拿到实际坯件：`output/order-b-whole-blank.html` / `.svg`，耗料 43.2 cm³；
  - 甲修订 `REV-A-01` 后只需重加工块 `BLK-A-PATTERN`（`团云纹 → 回字纹`，2×2 格，增量耗料 1,600 mm³）；
  - 甲的 `A-BASE-BODY`、`A-INSERT-FRAME` 等未改块全部仍可复用；
  - 甲的修订分析件：`output/order-a-revision-plan.html`。
- **备选工艺 `modular_inset` 也已实现并验证**：若选择甲的可复刻独立嵌层路线，则甲产出 `output/order-a-inset-replaceable.html`，只重做修订局部块，且 `SLOT-WHOLE-01` 保持空闲，可留给乙。
- **新客户办理入口**：`web/intake.html` 是可直接打开的表单；也可启动本地服务：

  ```bash
  python -m clay_mold serve --host 127.0.0.1 --port 8765
  # 浏览器打开 http://127.0.0.1:8765/
  ```

  CLI 录入样例：

  ```bash
  python -m clay_mold intake --input examples/new-customer.json
  ```

  已用另一组 5×5 层位和 `HEAD-XY-12` 通过 HTTP API 端到端验证，生成 `output/intake/NEW-CUST-WEB-01.*`。

## 快速运行

```bash
# 1. 生成确定性样包和原始 SVG（仓库已附带生成结果，可跳过）
python scripts/build_demo_package.py

# 2. 运行全部 11 个单元/HTTP 测试
python -m unittest discover -s tests -v

# 3. 运行题面全场景，生成 output/ 下所有报告和 HTML/SVG 坯件
python -m clay_mold demo

# 4. 只做包审计 / 材料台视图
python -m clay_mold audit --package examples/package.json --json output/audit-report.json
python -m clay_mold desk --package examples/package.json --json output/material-desk.json

# 5. 单独评估普通单 / 替换另一版面层 / 换薄模头
python -m clay_mold produce ORD-NORMAL
python -m clay_mold produce ORD-NORMAL --top D-TOP-ALT
python -m clay_mold produce ORD-NORMAL --head HEAD-THIN-8

# 6. 分别执行窑前两种工艺
python -m clay_mold session stacked_whole
python -m clay_mold session modular_inset

# 7. 新客户入口
python -m clay_mold intake --input examples/new-customer.json
python -m clay_mold serve
```

或直接运行 `./run_demo.sh`。

## 目录结构

```text
clay_mold/
  core.py        # 指纹/模拟链、几何变换、审计、订单闸门、修订调度、intake 校验
  render.py      # 无外部依赖的 SVG/HTML 格形坯件渲染
  cli.py         # audit/produce/session/intake/demo/serve 与本地 HTTP API
  __main__.py    # python -m clay_mold
web/
  intake.html    # 新客户层位置+工具录入表单（file:// 可导出 JSON，http 可存档）
examples/
  package.json   # 题面确定性样包：链、图样、构建、材料、订单、修订
  originals/     # 各作者另送的原始 SVG（SHA-256 已绑定）
  new-customer.json
scripts/
  build_demo_package.py
tests/
  test_clay_mold.py
output/          # demo 生成的报告、HTML/SVG、受理单和索引
```

## 包数据契约（接入真实包时）

- `drawings[]`：`drawing_id/name/author/version/grid/thickness_mm/blocks[]`；`summary_digest` 是对
  `{drawing_id,name,author,version,grid,blocks}` 的规范 JSON SHA-256。
- `drawings[].original_path`：相对于 `package.json` 的原图文件；`original_sha256` 绑定实收文件。
  `received=false` 且文件缺失表示原图未到。
- `chain[]`：模拟链段，hash payload 为
  `{seq,kind,subject_id,digest,prev_hash}` 的规范 JSON SHA-256。
- `builds[]`：每个合法构建指定 `base_datum_id`、网格、层 `drawing_id + transform=[dx,dy]`、
  叠接区域和作者授权。同名图样可以有不同 `drawing_id/version/transform/build_id`。
- `orders[]`：引用 `build_id`，给出约定坯厚、坯料、模头、工位、对齐要求和可选整坯时段。
- `materials`：坯料体积/厚度、模头额定坯厚、工位、唯一 `whole_blank_slots`、不可再切旧成品。
- `revisions[]`：已批准修订及目标块；引擎据此输出块级重加工集合和可复用块集合。
- 新客户 intake JSON 可直接使用 `examples/new-customer.json` 的结构；网页表单提交同一 schema。

## 闸门顺序

1. 模拟链、摘要指纹、原图文件指纹和实收状态；
2. 构建/基准/格距引用完整性；
3. 替换层是否属于本构建的定版登记；
4. 稿纸原点变换后，缺口格子集合是否等于凸缘格子集合，并检查是否越出共同格网；
5. 锁定外缘和叠接作者授权；
6. 坯料厚度/体积、模头额定坯厚、工位；
7. 整坯时段占用；
8. 修订目标块、重加工耗料和未改块复用。

任一 error 都会使订单状态为 `blocked`；阻断时仍可生成诊断 HTML/SVG，但不会被标记为可交付坯件。

## 验证记录

- `python -m unittest discover -s tests`：**11 tests OK**，包含链/指纹、材料台可用层与重做区域、同名异版、对齐、
  薄模头、缺图局部阻断、A 修订复用、B 时段占用、intake 校验和本地 HTTP 表单。
- `python -m clay_mold demo`：`DEMO_OK`，所有 SVG 通过 XML 解析。
- 本地服务手工验证：`GET /` 200；`POST /api/intake` 对另一组 5×5 层位返回 `accepted=true`；
  生成的坯件 URL `GET /artifacts/intake/intake-NEW-CUST-WEB-01.html` 200。
