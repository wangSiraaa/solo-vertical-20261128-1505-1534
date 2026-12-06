#!/usr/bin/env python3
"""Build the deterministic demo package for exercise 2186.

It writes:
  examples/originals/*.svg  -- separately delivered original drawings
  examples/package.json     -- registered summaries, simulated chain, builds,
                               materials, orders and the A/B revision event

Run from the repository root:  python scripts/build_demo_package.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from clay_mold.core import hash_canonical, sha256_file, summary_fingerprint  # noqa: E402

EXAMPLES = ROOT / "examples"
ORIGINALS = EXAMPLES / "originals"
GENESIS = "0" * 64


def svg_for_drawing(drawing: dict) -> str:
    grid = drawing.get("grid", {})
    cols = int(grid.get("cols", 6))
    rows = int(grid.get("rows", 6))
    cell = 34
    ml, mt = 54, 58
    width = ml + cols * cell + 30
    height = mt + rows * cell + 46
    colors = {
        "body": "#b45309", "flange": "#d97706", "surface_field": "#2563eb",
        "notch": "#1d4ed8", "independent_motif": "#059669", "insert_frame": "#7c3aed",
        "pattern": "#dc2626", "locked_outer": "#3f2410", "relief": "#0891b2",
        "stack_layer": "#0f766e",
    }
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#fffaf2"/>',
        f'<text x="{ml}" y="28" font-size="18" font-weight="700" fill="#3f2410">'
        f'{drawing["name"]} / {drawing["drawing_id"]} / {drawing.get("version", "")}</text>',
        f'<rect x="{ml}" y="{mt}" width="{cols * cell}" height="{rows * cell}" '
        f'fill="#f3e2c7" stroke="#7c4a21" stroke-width="2"/>',
    ]
    for x in range(cols + 1):
        parts.append(f'<line x1="{ml + x * cell}" y1="{mt}" x2="{ml + x * cell}" '
                     f'y2="{mt + rows * cell}" stroke="#7c4a21" stroke-opacity=".25"/>')
    for y in range(rows + 1):
        parts.append(f'<line x1="{ml}" y1="{mt + y * cell}" x2="{ml + cols * cell}" '
                     f'y2="{mt + y * cell}" stroke="#7c4a21" stroke-opacity=".25"/>')
    for block in drawing.get("blocks", []):
        x, y, w, h = block["rect"]
        rx = ml + x * cell
        ry = mt + (rows - y - h) * cell
        rw, rh = w * cell, h * cell
        color = colors.get(block.get("type", ""), "#475569")
        is_cut = block.get("type") == "notch" or block.get("material") is False
        fill = "#eef4ff" if is_cut else color
        opacity = "0.18" if not is_cut else "1"
        parts.append(f'<rect x="{rx}" y="{ry}" width="{rw}" height="{rh}" rx="3" '
                     f'fill="{fill}" fill-opacity="{opacity}" stroke="{color}" stroke-width="2.5"/>')
        label = block.get("label") or block["id"]
        if rw >= 50 and rh >= 22:
            parts.append(f'<text x="{rx + rw / 2}" y="{ry + rh / 2 + 5}" text-anchor="middle" '
                         f'font-size="12" font-weight="600" fill="#1f2937">{label}</text>')
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def build_drawings() -> list[dict]:
    return [
        {
            "drawing_id": "D-BASE-NORMAL",
            "name": "底坯图样",
            "author": "陶模社·底坯组",
            "version": "N-2026.11-final",
            "grid": {"cols": 8, "rows": 6, "cell_mm": 10},
            "thickness_mm": 8,
            "received": True,
            "original_path": "originals/d-base-normal.svg",
            "blocks": [
                {"id": "BASE-BODY", "label": "锁定外缘底坯", "type": "body",
                 "rect": [0, 0, 8, 6], "locked_outer": True, "material": True},
                {"id": "BASE-FLANGE", "label": "两格宽凸缘", "type": "flange",
                 "rect": [2, 0, 2, 1], "material": True},
            ],
        },
        {
            "drawing_id": "D-TOP-LEGAL",
            "name": "面层图样",
            "author": "林砚（面层作者）",
            "version": "TOP-N-origin-2",
            "grid": {"cols": 8, "rows": 6, "cell_mm": 10},
            "thickness_mm": 4,
            "received": True,
            "original_path": "originals/d-top-legal.svg",
            "blocks": [
                {"id": "TOP-FIELD", "label": "法定面层格场", "type": "surface_field",
                 "rect": [-2, 0, 8, 6], "material": True},
                {"id": "TOP-NOTCH", "label": "面层缺口", "type": "notch",
                 "rect": [0, 0, 2, 1], "material": False, "alignment_role": "notch"},
            ],
        },
        {
            "drawing_id": "D-BASE-ALT",
            "name": "底坯图样",
            "author": "陶模社·西坊",
            "version": "ALT-LEFT-1",
            "grid": {"cols": 8, "rows": 6, "cell_mm": 10},
            "thickness_mm": 8,
            "received": True,
            "original_path": "originals/d-base-alt.svg",
            "blocks": [
                {"id": "BASE-ALT-BODY", "label": "另一构建锁定外缘", "type": "body",
                 "rect": [0, 0, 8, 6], "locked_outer": True, "material": True},
                {"id": "BASE-ALT-FLANGE", "label": "左侧两格凸缘", "type": "flange",
                 "rect": [0, 0, 2, 1], "material": True},
            ],
        },
        {
            "drawing_id": "D-TOP-ALT",
            "name": "面层图样",
            "author": "周渠（另一版作者）",
            "version": "TOP-ALT-left-origin",
            "grid": {"cols": 8, "rows": 6, "cell_mm": 10},
            "thickness_mm": 4,
            "received": True,
            "original_path": "originals/d-top-alt.svg",
            "blocks": [
                {"id": "ALT-FIELD", "label": "另一版面层", "type": "surface_field",
                 "rect": [0, 0, 8, 6], "material": True},
                {"id": "ALT-NOTCH", "label": "另版缺口", "type": "notch",
                 "rect": [0, 0, 2, 1], "material": False, "alignment_role": "notch"},
            ],
        },
        {
            "drawing_id": "D-STANDALONE-01",
            "name": "独立配图画样",
            "author": "独立作者·岑",
            "version": "IND-01-summary-only",
            "grid": {"cols": 4, "rows": 4, "cell_mm": 10},
            "thickness_mm": 4,
            "received": False,
            "original_path": "originals/d-standalone-missing.svg",
            "original_sha256": None,
            "blocks": [
                {"id": "STANDALONE-MOTIF", "label": "独立图样块", "type": "independent_motif",
                 "rect": [0, 0, 4, 4], "material": True},
            ],
        },
        {
            "drawing_id": "D-A-BASE",
            "name": "甲单底坯",
            "author": "陶模社·甲单组",
            "version": "A-BASE-1",
            "grid": {"cols": 6, "rows": 6, "cell_mm": 10},
            "thickness_mm": 8,
            "received": True,
            "original_path": "originals/d-a-base.svg",
            "blocks": [
                {"id": "A-BASE-BODY", "label": "甲底坯锁定外缘", "type": "body",
                 "rect": [0, 0, 6, 6], "locked_outer": True, "material": True},
            ],
        },
        {
            "drawing_id": "D-A-INSERT",
            "name": "甲单独立嵌片",
            "author": "作者·甲纹样（苏）",
            "version": "A-INSERT-v1",
            "grid": {"cols": 4, "rows": 4, "cell_mm": 10},
            "thickness_mm": 4,
            "received": True,
            "original_path": "originals/d-a-insert.svg",
            "blocks": [
                {"id": "A-INSERT-FRAME", "label": "可复刻嵌片框", "type": "insert_frame",
                 "rect": [0, 0, 4, 4], "material": True,
                 "independent": True, "replicable": True, "replaceable": True},
                {"id": "BLK-A-PATTERN", "label": "局部纹样·团云", "type": "pattern",
                 "rect": [1, 1, 2, 2], "material": True, "pattern": "团云纹"},
            ],
        },
        {
            "drawing_id": "D-B-LAYER-1",
            "name": "乙双层·下层",
            "author": "陶模社·乙单组",
            "version": "B-L1-1",
            "grid": {"cols": 6, "rows": 6, "cell_mm": 10},
            "thickness_mm": 6,
            "received": True,
            "original_path": "originals/d-b-layer-1.svg",
            "blocks": [
                {"id": "B1-OUTER", "label": "乙下层锁定外缘", "type": "locked_outer",
                 "rect": [0, 0, 6, 6], "locked_outer": True, "material": True},
                {"id": "B1-RELIEF", "label": "下层格纹", "type": "relief",
                 "rect": [1, 1, 4, 4], "material": True},
            ],
        },
        {
            "drawing_id": "D-B-LAYER-2",
            "name": "乙双层·上层",
            "author": "乙客户授权叠层",
            "version": "B-L2-1",
            "grid": {"cols": 6, "rows": 6, "cell_mm": 10},
            "thickness_mm": 6,
            "received": True,
            "original_path": "originals/d-b-layer-2.svg",
            "blocks": [
                {"id": "B2-FIELD", "label": "同尺寸上层格面", "type": "stack_layer",
                 "rect": [0, 0, 6, 6], "material": True},
                {"id": "B2-PATTERN", "label": "上层叠合纹", "type": "pattern",
                 "rect": [1, 1, 4, 4], "material": True},
            ],
        },
    ]


def build_package() -> dict:
    ORIGINALS.mkdir(parents=True, exist_ok=True)
    drawings = build_drawings()

    # Write separately delivered originals and bind their actual file hashes.
    for drawing in drawings:
        drawing["summary_digest"] = summary_fingerprint(drawing)
        if drawing.get("received"):
            path = EXAMPLES / drawing["original_path"]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(svg_for_drawing(drawing), encoding="utf-8")
            drawing["original_sha256"] = sha256_file(path)

    datums = [
        {"id": "DATUM-PHYS-0", "name": "同一物理格网基准（左下原点，10mm/格）",
         "origin_cell": [0, 0], "cell_mm": 10},
    ]

    builds = [
        {
            "build_id": "BUILD-NORMAL-LEGAL",
            "name": "普通单·法定对槽面层",
            "status": "finalized",
            "base_datum_id": "DATUM-PHYS-0",
            "grid": {"cols": 8, "rows": 6, "cell_mm": 10},
            "layers": [
                {"layer_id": "L-BASE", "drawing_id": "D-BASE-NORMAL", "role": "bottom", "transform": [0, 0]},
                {"layer_id": "L-TOP", "drawing_id": "D-TOP-LEGAL", "role": "surface", "transform": [2, 0]},
            ],
            "overlaps": [
                {"id": "OV-NORMAL-FLANGE", "region_rect": [2, 0, 2, 1],
                 "layers": ["L-BASE", "L-TOP"], "authorized": True,
                 "authors": ["陶模社·底坯组", "林砚（面层作者）"],
                 "authorization_ref": "AUTH-OV-2186-NORMAL"},
            ],
            "author_redo": {"D-BASE-NORMAL": ["BASE-FLANGE"], "D-TOP-LEGAL": ["TOP-NOTCH"]},
        },
        {
            "build_id": "BUILD-TOP-ALT",
            "name": "同名面层·另一合法构建",
            "status": "finalized",
            "base_datum_id": "DATUM-PHYS-0",
            "grid": {"cols": 8, "rows": 6, "cell_mm": 10},
            "layers": [
                {"layer_id": "L-BASE-ALT", "drawing_id": "D-BASE-ALT", "role": "bottom", "transform": [0, 0]},
                {"layer_id": "L-TOP-ALT", "drawing_id": "D-TOP-ALT", "role": "surface", "transform": [0, 0]},
            ],
            "overlaps": [
                {"id": "OV-ALT-LEFT", "region_rect": [0, 0, 2, 1],
                 "layers": ["L-BASE-ALT", "L-TOP-ALT"], "authorized": True,
                 "authors": ["陶模社·西坊", "周渠（另一版作者）"],
                 "authorization_ref": "AUTH-OV-2186-ALT"},
            ],
            "note": "与法定普通单的面层同名且指纹可验，但原点、版本和构建登记不同。",
        },
        {
            "build_id": "BUILD-MISSING-DEP",
            "name": "依赖未到独立图样的构建",
            "status": "registered_awaiting_original",
            "base_datum_id": "DATUM-PHYS-0",
            "grid": {"cols": 8, "rows": 6, "cell_mm": 10},
            "layers": [
                {"layer_id": "L-BASE-M", "drawing_id": "D-BASE-NORMAL", "role": "bottom", "transform": [0, 0]},
                {"layer_id": "L-IND", "drawing_id": "D-STANDALONE-01", "role": "independent", "transform": [0, 0]},
            ],
            "overlaps": [
                {"id": "OV-IND", "region_rect": [0, 0, 4, 4],
                 "layers": ["L-BASE-M", "L-IND"], "authorized": True,
                 "authors": ["陶模社·底坯组", "独立作者·岑"],
                 "authorization_ref": "AUTH-OV-2186-IND"},
            ],
        },
        {
            "build_id": "BUILD-A-INSET",
            "name": "甲单·可更换独立嵌片",
            "status": "finalized",
            "base_datum_id": "DATUM-PHYS-0",
            "grid": {"cols": 6, "rows": 6, "cell_mm": 10},
            "layers": [
                {"layer_id": "L-A-BASE", "drawing_id": "D-A-BASE", "role": "bottom", "transform": [0, 0]},
                {"layer_id": "L-A-INSERT", "drawing_id": "D-A-INSERT", "role": "replaceable_inset", "transform": [1, 1]},
            ],
            "overlaps": [
                {"id": "OV-A-INSERT", "region_rect": [1, 1, 4, 4],
                 "layers": ["L-A-BASE", "L-A-INSERT"], "authorized": True,
                 "authors": ["陶模社·甲单组", "作者·甲纹样（苏）"],
                 "authorization_ref": "AUTH-A-REPLACEABLE-INSET"},
            ],
            "author_redo": {"D-A-INSERT": ["BLK-A-PATTERN"]},
            "replaceable_inset_layer_id": "L-A-INSERT",
        },
        {
            "build_id": "BUILD-B-STACK",
            "name": "乙单·同尺寸双层整坯",
            "status": "finalized",
            "base_datum_id": "DATUM-PHYS-0",
            "grid": {"cols": 6, "rows": 6, "cell_mm": 10},
            "layers": [
                {"layer_id": "L-B1", "drawing_id": "D-B-LAYER-1", "role": "lower_stack", "transform": [0, 0]},
                {"layer_id": "L-B2", "drawing_id": "D-B-LAYER-2", "role": "upper_stack", "transform": [0, 0]},
            ],
            "overlaps": [
                {"id": "OV-B-STACK", "region_rect": [0, 0, 6, 6],
                 "layers": ["L-B1", "L-B2"], "authorized": True,
                 "authors": ["陶模社·乙单组", "乙客户授权叠层"],
                 "authorization_ref": "AUTH-B-STACK-ONESHOT"},
            ],
            "one_shot_whole": True,
        },
    ]

    materials = {
        "clay_batches": [
            {"id": "CLAY-COMMON-12", "name": "通用12mm约定坯料", "thickness_mm": 12,
             "available_volume_mm3": 300000, "usable": True},
        ],
        "mold_heads": [
            {"id": "HEAD-GRID-12", "name": "12mm约定格形模头", "rated_blank_thickness_mm": 12,
             "compatible_grids": ["8x6", "6x6"], "available": True},
            {"id": "HEAD-THIN-8", "name": "旧8mm薄模头", "rated_blank_thickness_mm": 8,
             "compatible_grids": ["8x6", "6x6"], "available": True},
        ],
        "stations": [
            {"id": "STATION-GRID", "type": "grid_blank", "name": "格形坯件工位", "available": True},
            {"id": "STATION-INSET", "type": "inset_rework", "name": "嵌片复刻/局部重加工工位", "available": True},
            {"id": "STATION-WHOLE", "type": "whole_blank", "name": "整坯一次定形工位", "available": True},
        ],
        "whole_blank_slots": [
            {"id": "SLOT-WHOLE-01", "name": "开窑前最后一次整坯加工时段",
             "kind": "whole_blank_processing", "available": True, "used_by": None},
        ],
        "old_finished": [
            {"id": "OLD-FIN-LOCKED-01", "name": "不能再切的旧成品", "outer_rect": [0, 0, 8, 6],
             "locked_outer_edge": True, "reworkable": False, "cuttable": False,
             "note": "锁定外缘已归档；新材料只能围绕/保护它，不能再切。"},
        ],
    }

    orders = [
        {
            "order_id": "ORD-NORMAL",
            "customer": "普通单客户",
            "build_id": "BUILD-NORMAL-LEGAL",
            "required_blank_thickness_mm": 12,
            "clay_batch_id": "CLAY-COMMON-12",
            "mold_head_id": "HEAD-GRID-12",
            "station_id": "STATION-GRID",
            "alignment": [
                {"id": "ALN-NORMAL-NOTCH-FLANGE", "surface_layer": "L-TOP",
                 "surface_feature": "TOP-NOTCH", "surface_type": "notch",
                 "reference_layer": "L-BASE", "reference_feature": "BASE-FLANGE",
                 "reference_type": "flange", "expected_rect": [2, 0, 2, 1]},
            ],
            "deliverable": "local_grid_blank",
        },
        {
            "order_id": "ORD-MISSING",
            "customer": "南窑·独立配图订单",
            "build_id": "BUILD-MISSING-DEP",
            "required_blank_thickness_mm": 12,
            "clay_batch_id": "CLAY-COMMON-12",
            "mold_head_id": "HEAD-GRID-12",
            "station_id": "STATION-GRID",
            "note": "只依赖 D-STANDALONE-01；该原图未到。",
        },
        {
            "order_id": "ORD-A",
            "customer": "甲",
            "build_id": "BUILD-A-INSET",
            "required_blank_thickness_mm": 12,
            "clay_batch_id": "CLAY-COMMON-12",
            "mold_head_id": "HEAD-GRID-12",
            "station_id": "STATION-INSET",
            "revision_ids": ["REV-A-01"],
            "process_options": ["modular_inset", "whole_blank"],
        },
        {
            "order_id": "ORD-B",
            "customer": "乙",
            "build_id": "BUILD-B-STACK",
            "required_blank_thickness_mm": 12,
            "clay_batch_id": "CLAY-COMMON-12",
            "mold_head_id": "HEAD-GRID-12",
            "station_id": "STATION-WHOLE",
            "whole_blank_slot_id": "SLOT-WHOLE-01",
            "process": "stacked_whole",
        },
    ]

    revisions = [
        {
            "revision_id": "REV-A-01",
            "order_id": "ORD-A",
            "build_id": "BUILD-A-INSET",
            "drawing_id": "D-A-INSERT",
            "author": "作者·甲纹样（苏）",
            "status": "approved",
            "approved_at": "2026-12-04T15:20:00+08:00",
            "change_type": "local_pattern",
            "target_block_id": "BLK-A-PATTERN",
            "old_pattern": "团云纹",
            "new_pattern": "回字纹",
            "rework_scope": "block_only",
            "rework_authorization": True,
            "updated_block": {"id": "BLK-A-PATTERN", "type": "pattern",
                              "rect": [1, 1, 2, 2], "pattern": "回字纹", "revision": "r2"},
            "note": "作者刚批准改独立嵌片的局部纹样；嵌片可复刻且保留更换能力。",
        },
    ]

    # Simulated hash chain over drawing summaries and finalized build registrations.
    chain: list[dict] = []
    previous = GENESIS
    seq = 0
    for drawing in drawings:
        entry = {"seq": seq, "kind": "drawing_summary", "subject_id": drawing["drawing_id"],
                 "digest": drawing["summary_digest"], "prev_hash": previous}
        entry["hash"] = hash_canonical({k: entry[k] for k in
                                        ("seq", "kind", "subject_id", "digest", "prev_hash")})
        chain.append(entry)
        previous = entry["hash"]
        seq += 1
    for build in builds:
        digest = hash_canonical(build)
        entry = {"seq": seq, "kind": "build_registration", "subject_id": build["build_id"],
                 "digest": digest, "prev_hash": previous}
        entry["hash"] = hash_canonical({k: entry[k] for k in
                                        ("seq", "kind", "subject_id", "digest", "prev_hash")})
        chain.append(entry)
        previous = entry["hash"]
        seq += 1

    package = {
        "schema_version": "1.0",
        "package_id": "CLAY-MOLD-EXERCISE-2186",
        "title": "陶模分层核验、对齐、材料工具与开窑调度样包",
        "created_for": "Standalone vertical software exercise 2186",
        "chain": chain,
        "datums": datums,
        "drawings": drawings,
        "builds": builds,
        "materials": materials,
        "orders": orders,
        "revisions": revisions,
    }
    package_path = EXAMPLES / "package.json"
    package_path.write_text(json.dumps(package, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {package_path}")
    print(f"wrote {len([p for p in ORIGINALS.glob('*.svg')])} original SVG files to {ORIGINALS}")
    print(f"chain entries: {len(chain)}")


if __name__ == "__main__":
    build_package()
