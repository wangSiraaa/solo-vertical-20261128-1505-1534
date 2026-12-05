"""Self-contained local SVG/HTML rendering for grid-shaped clay blanks."""

from __future__ import annotations

import html
from pathlib import Path
from string import Template
from typing import Any, Dict, List

from .core import rect_cells

PALETTE = ["#2563eb", "#d97706", "#059669", "#7c3aed", "#dc2626", "#0891b2"]


def _esc(value: Any) -> str:
    return html.escape(str(value if value is not None else ""))


def _short_label(feature: Dict[str, Any]) -> str:
    label = feature.get("label") or feature.get("id") or ""
    return str(label)


def render_svg(plan: Dict[str, Any]) -> str:
    geometry = plan.get("geometry", {})
    grid = geometry.get("grid", {})
    cols = int(grid.get("cols", 6))
    rows = int(grid.get("rows", 6))
    cell = 46
    ml, mt, mr, mb = 64, 70, 36, 42
    width = ml + cols * cell + mr
    height = mt + rows * cell + mb

    def sx(x: float) -> float:
        return ml + x * cell

    def sy(y: float, h: float) -> float:
        return mt + (rows - y - h) * cell

    parts: List[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'width="100%" role="img" aria-label="格形陶模坯件">',
        '<defs>',
        '<pattern id="notchHatch" patternUnits="userSpaceOnUse" width="9" height="9" '
        'patternTransform="rotate(45)">'
        '<line x1="0" y1="0" x2="0" y2="9" stroke="#1d4ed8" stroke-width="2" opacity="0.45"/>'
        '</pattern>',
        '<marker id="arrow" markerWidth="10" markerHeight="10" refX="8" refY="3" '
        'orient="auto" markerUnits="strokeWidth">'
        '<path d="M0,0 L0,6 L9,3 z" fill="#334155"/></marker>',
        '</defs>',
        f'<rect x="0" y="0" width="{width}" height="{height}" fill="#fffaf2"/>',
        f'<rect x="{ml}" y="{mt}" width="{cols * cell}" height="{rows * cell}" '
        f'rx="4" fill="#e7b77f" stroke="#7c4a21" stroke-width="3"/>',
    ]

    # Coordinate labels and grid lines.
    for x in range(cols + 1):
        parts.append(f'<line x1="{sx(x)}" y1="{mt}" x2="{sx(x)}" y2="{mt + rows * cell}" '
                     f'stroke="#6b4423" stroke-opacity="0.28" stroke-width="1"/>')
    for y in range(rows + 1):
        parts.append(f'<line x1="{ml}" y1="{mt + y * cell}" x2="{ml + cols * cell}" '
                     f'y2="{mt + y * cell}" stroke="#6b4423" stroke-opacity="0.28" stroke-width="1"/>')
    for x in range(cols):
        parts.append(f'<text x="{sx(x + 0.5)}" y="{mt - 12}" text-anchor="middle" '
                     f'font-size="12" fill="#7c4a21">{x}</text>')
    for y in range(rows):
        # Physical y is bottom-up; label the physical coordinate at row center.
        physical_y = y
        svg_center_y = sy(physical_y, 1) + cell / 2 + 4
        parts.append(f'<text x="{ml - 12}" y="{svg_center_y}" text-anchor="end" '
                     f'font-size="12" fill="#7c4a21">{physical_y}</text>')

    # Layers and block features.
    for layer_index, layer in enumerate(geometry.get("layers", [])):
        color = PALETTE[layer_index % len(PALETTE)]
        for feature in layer.get("features", []):
            rect = feature.get("rect", [0, 0, 1, 1])
            x, y, w, h = (float(v) for v in rect)
            rx, ry, rw, rh = sx(x), sy(y, h), w * cell, h * cell
            is_notch = feature.get("type") == "notch" or feature.get("material") is False or feature.get("cutout")
            if is_notch:
                parts.append(f'<rect x="{rx:.1f}" y="{ry:.1f}" width="{rw:.1f}" height="{rh:.1f}" '
                             f'fill="#eef4ff" stroke="#1d4ed8" stroke-width="2.5" stroke-dasharray="7 4"/>')
                parts.append(f'<rect x="{rx:.1f}" y="{ry:.1f}" width="{rw:.1f}" height="{rh:.1f}" '
                             f'fill="url(#notchHatch)" stroke="none"/>')
            else:
                opacity = 0.20 if not feature.get("locked_outer") else 0.12
                parts.append(f'<rect x="{rx:.1f}" y="{ry:.1f}" width="{rw:.1f}" height="{rh:.1f}" '
                             f'fill="{color}" fill-opacity="{opacity}" stroke="{color}" '
                             f'stroke-width="2.2" rx="2"/>')
            if feature.get("locked_outer"):
                parts.append(f'<rect x="{rx:.1f}" y="{ry:.1f}" width="{rw:.1f}" height="{rh:.1f}" '
                             f'fill="none" stroke="#3f2410" stroke-width="4.5" rx="3"/>')

            label = _short_label(feature)
            if feature.get("revised") and feature.get("pattern"):
                label = f"改·{feature['pattern']}"
            if label and rw >= 24 and rh >= 16:
                font_size = 12 if len(label) <= 8 else 10
                text_color = "#1f2937" if not is_notch else "#1e3a8a"
                parts.append(
                    f'<text x="{rx + rw / 2:.1f}" y="{ry + rh / 2 + 4:.1f}" text-anchor="middle" '
                    f'font-size="{font_size}" font-weight="600" fill="{text_color}">{_esc(label)}</text>'
                )
            if feature.get("revised"):
                parts.append(f'<circle cx="{rx + rw - 10:.1f}" cy="{ry + 10:.1f}" r="8" '
                             f'fill="#dc2626" stroke="#fff" stroke-width="2"/>')
                parts.append(f'<text x="{rx + rw - 10:.1f}" y="{ry + 14:.1f}" text-anchor="middle" '
                             f'font-size="12" font-weight="700" fill="#fff">改</text>')

        # Mark the paper-origin mapping when it differs from the base datum.
        transform = layer.get("transform") or [0, 0]
        if list(transform) != [0, 0]:
            ox, oy = float(transform[0]), float(transform[1])
            cx, cy = sx(ox), sy(oy, 0)
            parts.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="5" fill="#334155"/>')
            parts.append(f'<text x="{cx + 8:.1f}" y="{cy - 8:.1f}" font-size="11" fill="#334155">'
                         f'稿纸原点→({ox:g},{oy:g})</text>')

    # Alignment overlays.
    for result in plan.get("alignment", []):
        expected = result.get("expected_rect")
        actual = result.get("actual_rect")
        if expected:
            x, y, w, h = (float(v) for v in expected)
            parts.append(f'<rect x="{sx(x):.1f}" y="{sy(y, h):.1f}" width="{w * cell:.1f}" '
                         f'height="{h * cell:.1f}" fill="none" stroke="#d97706" stroke-width="5" '
                         f'rx="2" opacity="0.9"/>')
        if actual and actual != expected:
            x, y, w, h = (float(v) for v in actual)
            parts.append(f'<rect x="{sx(x):.1f}" y="{sy(y, h):.1f}" width="{w * cell:.1f}" '
                         f'height="{h * cell:.1f}" fill="none" stroke="#dc2626" stroke-width="4" '
                         f'stroke-dasharray="9 5" rx="2"/>')
        elif actual and result.get("ok"):
            x, y, w, h = (float(v) for v in actual)
            parts.append(f'<rect x="{sx(x) + 3:.1f}" y="{sy(y, h) + 3:.1f}" width="{w * cell - 6:.1f}" '
                         f'height="{h * cell - 6:.1f}" fill="none" stroke="#15803d" stroke-width="3" '
                         f'stroke-dasharray="8 4" rx="2"/>')
        label = "缺口对准凸缘" if result.get("ok") else "对齐失败"
        rect_for_label = expected or actual
        if rect_for_label:
            x, y, w, h = (float(v) for v in rect_for_label)
            parts.append(f'<text x="{sx(x + w / 2):.1f}" y="{sy(y + h, h) - 8:.1f}" text-anchor="middle" '
                         f'font-size="14" font-weight="700" fill="{"#15803d" if result.get("ok") else "#dc2626"}">'
                         f'{_esc(label)}</text>')

    parts.append("</svg>")
    return "".join(parts)


CSS = """
:root { color-scheme: light; }
* { box-sizing: border-box; }
body { margin:0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Noto Sans CJK SC",
       "Microsoft YaHei", sans-serif; background:#f6f1e8; color:#2b2118; }
header { padding:22px 28px; background:#3f2410; color:#fff7ed; }
header h1 { margin:0 0 6px; font-size:22px; }
header p { margin:0; opacity:.86; line-height:1.6; }
main { display:grid; grid-template-columns: minmax(0,1.55fr) minmax(300px,.9fr); gap:18px;
       padding:18px 22px; align-items:start; }
.card { background:#fffdf8; border:1px solid #e2d3bd; border-radius:14px; padding:16px;
        box-shadow:0 2px 10px rgba(80,50,20,.08); }
.card h2 { margin:0 0 12px; font-size:17px; border-left:4px solid #b45309; padding-left:9px; }
.svg-wrap { overflow:auto; }
table { width:100%; border-collapse:collapse; font-size:13px; }
th, td { border-bottom:1px solid #eadfce; padding:7px 6px; text-align:left; vertical-align:top; }
th { color:#7c4a21; background:#fbf3e6; }
.badge { display:inline-block; padding:2px 9px; border-radius:999px; font-size:12px; font-weight:700; }
.ready { background:#dcfce7; color:#166534; }
.blocked { background:#fee2e2; color:#991b1b; }
.info { background:#e0f2fe; color:#075985; }
.warning { background:#fef3c7; color:#92400e; }
.error { background:#fee2e2; color:#991b1b; }
.check { padding:8px 10px; border-radius:9px; margin:7px 0; font-size:13px; line-height:1.55;
         border:1px solid transparent; }
.check.error { background:#fff1f2; border-color:#fecdd3; }
.check.warning { background:#fffbeb; border-color:#fde68a; }
.check.info { background:#f0f9ff; border-color:#bae6fd; }
.muted { color:#78644f; font-size:12px; line-height:1.6; }
.kv { display:grid; grid-template-columns: 118px 1fr; gap:5px 10px; font-size:13px; }
.kv dt { color:#78644f; } .kv dd { margin:0; word-break:break-word; }
footer { padding:0 22px 24px; color:#78644f; font-size:12px; }
@media (max-width: 980px) { main { grid-template-columns:1fr; } }
"""

HTML_TEMPLATE = Template("""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>$title</title>
<style>$css</style>
</head>
<body>
<header>
  <h1>$title</h1>
  <p>$subtitle</p>
</header>
<main>
  <section class="card">
    <h2>本地格形坯件（SVG，可直接打开/打印）</h2>
    <div class="svg-wrap">$svg</div>
    <p class="muted">坐标为共同物理格网，原点在左下；橙框为凸缘/基准特征，蓝斜纹为面层缺口。
       红“改”标记表示作者刚批准的修订块。</p>
  </section>
  <aside>
    <section class="card">
      <h2>办理结论</h2>
      <p><span class="badge $status_class">$status_text</span></p>
      <dl class="kv">$meta_rows</dl>
    </section>
    <section class="card" style="margin-top:16px">
      <h2>校验与工序记录</h2>
      $checks_html
    </section>
  </aside>
</main>
<footer>由 clay_mold 标准库引擎生成；本文件无外部依赖，可离线打开。</footer>
</body>
</html>
""")


def _checks_html(checks: List[Dict[str, Any]]) -> str:
    if not checks:
        return '<p class="muted">无额外检查项。</p>'
    rows = []
    for check in checks:
        code = _esc(check.get("code"))
        message = _esc(check.get("message"))
        rows.append(f'<div class="check {check.get("severity", "info")}"><strong>[{code}]</strong> '
                    f'{message}</div>')
    return "".join(rows)


def render_blank_html(plan: Dict[str, Any], title: str, subtitle: str = "") -> str:
    status = plan.get("status", "recorded")
    status_text = {"ready": "可出件 / 校验通过", "blocked": "暂不能加工",
                   "recorded": "已录入办理"}.get(status, status)
    status_class = "ready" if status == "ready" else "blocked" if status == "blocked" else "info"

    meta_items: List[tuple[str, Any]] = [
        ("订单/受理号", plan.get("order_id") or plan.get("intake_id")),
        ("客户", plan.get("customer")),
        ("构建", f"{plan.get('build_id', '')} {plan.get('build_name', '')}".strip()),
        ("共同基准", plan.get("geometry", {}).get("base_datum_id")),
        ("格网", f"{plan.get('geometry', {}).get('grid', {}).get('cols')}×"
                 f"{plan.get('geometry', {}).get('grid', {}).get('rows')}，"
                 f"格距 {plan.get('geometry', {}).get('grid', {}).get('cell_mm')}mm"),
        ("估算耗料", f"{plan.get('material_usage_mm3', 0):.1f} mm³ "
                     f"（{plan.get('material_usage_cm3', round(plan.get('material_usage_mm3', 0) / 1000, 2))} cm³）"),
    ]
    rework = plan.get("rework") or {}
    if rework:
        meta_items.append(("修订重加工块", ", ".join(rework.get("changed_block_ids", [])) or "无"))
        meta_items.append(("未改可复用块", ", ".join(rework.get("reusable_block_ids", [])) or "无"))
        meta_items.append(("修订增量耗料", f"{rework.get('incremental_clay_mm3', 0):.1f} mm³"))
    slot = plan.get("slot")
    if slot:
        meta_items.append(("整坯时段", f"{slot.get('id')} → {slot.get('reserved_for') or slot.get('used_by') or '空闲'}"))

    meta_rows = "".join(f"<dt>{_esc(k)}</dt><dd>{_esc(v) if v is not None else ''}</dd>"
                        for k, v in meta_items if v not in (None, ""))
    return HTML_TEMPLATE.substitute(
        title=_esc(title), subtitle=_esc(subtitle), css=CSS, svg=render_svg(plan),
        status_class=status_class, status_text=_esc(status_text),
        meta_rows=meta_rows, checks_html=_checks_html(plan.get("checks", [])),
    )


def write_artifact(plan: Dict[str, Any], outdir: str | Path, basename: str,
                    title: str = "", subtitle: str = "") -> Dict[str, Path]:
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    svg_path = outdir / f"{basename}.svg"
    html_path = outdir / f"{basename}.html"
    svg_path.write_text(render_svg(plan), encoding="utf-8")
    html_path.write_text(render_blank_html(plan, title, subtitle), encoding="utf-8")
    return {"svg": svg_path, "html": html_path}
