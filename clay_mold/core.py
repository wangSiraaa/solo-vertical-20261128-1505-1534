"""Core domain rules for the layered clay-mold exercise.

The module is intentionally standard-library only.  A package is a JSON
document plus separately delivered original drawing files.  The rules here
encode the audit, alignment, material/tool, revision and scheduling checks
described by the exercise.
"""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# Serialization / fingerprints
# ---------------------------------------------------------------------------

def canonical_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def hash_canonical(obj: Any) -> str:
    return hashlib.sha256(canonical_json(obj).encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_json(path: str | Path) -> Dict[str, Any]:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def dump_json(path: str | Path, obj: Any) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def drawing_summary(drawing: Dict[str, Any]) -> Dict[str, Any]:
    """The registered summary: named drawing, version, grid and block positions."""
    return {
        key: drawing.get(key)
        for key in ("drawing_id", "name", "author", "version", "grid", "blocks")
    }


def summary_fingerprint(drawing: Dict[str, Any]) -> str:
    return hash_canonical(drawing_summary(drawing))


# ---------------------------------------------------------------------------
# Geometry helpers.  Cell coordinates use a bottom-left origin: [x, y, w, h].
# ---------------------------------------------------------------------------

Rect = List[int]


def rect_cells(rect: Iterable[int]) -> set[Tuple[int, int]]:
    x, y, w, h = (int(v) for v in rect)
    return {(x + i, y + j) for i in range(w) for j in range(h)}


def transform_rect(rect: Iterable[int], transform: Optional[Iterable[int]]) -> Rect:
    dx, dy = list(transform or [0, 0])[:2]
    x, y, w, h = (int(v) for v in rect)
    return [x + int(dx), y + int(dy), w, h]


def find_by_id(items: Iterable[Dict[str, Any]], item_id: str) -> Optional[Dict[str, Any]]:
    for item in items or []:
        if item.get("id") == item_id or item.get("order_id") == item_id or item.get("build_id") == item_id:
            return item
    return None


def drawing_map(pkg: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    return {d["drawing_id"]: d for d in pkg.get("drawings", [])}


def canonical_placement(pkg: Dict[str, Any], drawing_id: str) -> Tuple[List[int], Optional[str]]:
    """Return the transform used by the drawing's own finalized build."""
    for build in pkg.get("builds", []):
        for layer in build.get("layers", []):
            if layer.get("drawing_id") == drawing_id:
                return list(layer.get("transform", [0, 0])), build.get("build_id")
    return [0, 0], None


# ---------------------------------------------------------------------------
# Package / chain audit
# ---------------------------------------------------------------------------

def add_check(checks: List[Dict[str, Any]], code: str, severity: str, message: str,
              **details: Any) -> Dict[str, Any]:
    check = {"code": code, "severity": severity, "message": message, "details": details}
    checks.append(check)
    return check


def verify_chain(pkg: Dict[str, Any]) -> List[Dict[str, Any]]:
    checks: List[Dict[str, Any]] = []
    previous = "0" * 64
    for entry in pkg.get("chain", []):
        entry_prev = entry.get("prev_hash")
        if entry_prev != previous:
            add_check(checks, "CHAIN_LINK_BROKEN", "error",
                      f"模拟链第 {entry.get('seq')} 段前后指针不一致",
                      seq=entry.get("seq"), expected_prev=previous, actual_prev=entry_prev)
        payload = {
            "seq": entry.get("seq"),
            "kind": entry.get("kind"),
            "subject_id": entry.get("subject_id"),
            "digest": entry.get("digest"),
            "prev_hash": entry_prev,
        }
        expected_hash = hash_canonical(payload)
        if entry.get("hash") != expected_hash:
            add_check(checks, "CHAIN_HASH_MISMATCH", "error",
                      f"模拟链第 {entry.get('seq')} 段指纹不匹配",
                      seq=entry.get("seq"), expected=expected_hash, actual=entry.get("hash"))
        previous = entry.get("hash") or expected_hash
    if not pkg.get("chain"):
        add_check(checks, "CHAIN_EMPTY", "warning", "包内没有模拟链登记段")
    if not any(c["severity"] == "error" for c in checks):
        add_check(checks, "CHAIN_OK", "info", "模拟链指针与段指纹全部通过")
    return checks


def verify_package(pkg: Dict[str, Any], base_dir: str | Path) -> Dict[str, Any]:
    base_dir = Path(base_dir)
    checks = verify_chain(pkg)
    drawings_report: List[Dict[str, Any]] = []

    for drawing in pkg.get("drawings", []):
        did = drawing["drawing_id"]
        expected_summary = drawing.get("summary_digest")
        actual_summary = summary_fingerprint(drawing)
        summary_ok = expected_summary == actual_summary
        if not summary_ok:
            add_check(checks, "SUMMARY_FINGERPRINT_MISMATCH", "error",
                      f"图样 {did} 的摘要/块位置指纹不一致", drawing_id=did,
                      expected=expected_summary, actual=actual_summary)

        receipt = {
            "drawing_id": did,
            "name": drawing.get("name"),
            "version": drawing.get("version"),
            "summary_ok": summary_ok,
            "received": bool(drawing.get("received")),
            "original_ok": False,
        }
        if not drawing.get("received"):
            add_check(checks, "ORIGINAL_NOT_RECEIVED", "error",
                      f"独立/作者原图 {did} 尚未实收；只能阻断真正依赖它的构建",
                      drawing_id=did, original_path=drawing.get("original_path"))
            drawings_report.append(receipt)
            continue

        original_path = base_dir / drawing.get("original_path", "")
        if not original_path.is_file():
            add_check(checks, "ORIGINAL_FILE_MISSING", "error",
                      f"已登记实收的原图文件不存在：{drawing.get('original_path')}",
                      drawing_id=did, path=str(original_path))
        else:
            actual_file_hash = sha256_file(original_path)
            receipt["original_sha256"] = actual_file_hash
            if drawing.get("original_sha256") and actual_file_hash != drawing["original_sha256"]:
                add_check(checks, "ORIGINAL_DIGEST_MISMATCH", "error",
                          f"原图 {did} 的文件指纹与登记不符", drawing_id=did,
                          expected=drawing.get("original_sha256"), actual=actual_file_hash)
            else:
                receipt["original_ok"] = True
                add_check(checks, "ORIGINAL_OK", "info",
                          f"原图 {did} 已实收且文件指纹一致", drawing_id=did)
        drawings_report.append(receipt)

    for build in pkg.get("builds", []):
        datum_ids = {d.get("id") for d in pkg.get("datums", [])}
        if build.get("base_datum_id") not in datum_ids:
            add_check(checks, "DATUM_NOT_REGISTERED", "error",
                      f"构建 {build.get('build_id')} 的共同基准未登记",
                      build_id=build.get("build_id"), datum_id=build.get("base_datum_id"))
        for layer in build.get("layers", []):
            if layer.get("drawing_id") not in drawing_map(pkg):
                add_check(checks, "LAYER_DRAWING_MISSING", "error",
                          f"构建 {build.get('build_id')} 引用了不存在的图样",
                          build_id=build.get("build_id"), drawing_id=layer.get("drawing_id"))

    old_products = pkg.get("materials", {}).get("old_finished", [])
    locked_old = [o for o in old_products if o.get("locked_outer_edge") or not o.get("reworkable", True)]
    if locked_old:
        add_check(checks, "OLD_FINISHED_LOCKED", "info",
                  "旧成品保持锁定外缘且不得再切：" + ", ".join(o["id"] for o in locked_old),
                  old_product_ids=[o["id"] for o in locked_old])

    errors = [c for c in checks if c["severity"] == "error"]
    return {
        "package_id": pkg.get("package_id"),
        "title": pkg.get("title"),
        "fingerprints_ok": not any(c["code"] in {"CHAIN_HASH_MISMATCH", "CHAIN_LINK_BROKEN",
                                                 "SUMMARY_FINGERPRINT_MISMATCH",
                                                 "ORIGINAL_DIGEST_MISMATCH"} for c in checks),
        "complete": not errors,
        "checks": checks,
        "drawings": drawings_report,
        "blocked_drawing_ids": [d["drawing_id"] for d in drawings_report if not d["original_ok"]],
    }


def material_desk(pkg: Dict[str, Any], base_dir: str | Path) -> Dict[str, Any]:
    """Material-desk view: verified usable layers, common datum and remake regions."""
    base_dir = Path(base_dir)
    audit = verify_package(pkg, base_dir)
    receipt_by_id = {item["drawing_id"]: item for item in audit["drawings"]}
    drawings = drawing_map(pkg)

    usable_layers: List[Dict[str, Any]] = []
    for build in pkg.get("builds", []):
        for layer in build.get("layers", []):
            drawing_id = layer.get("drawing_id")
            drawing = drawings.get(drawing_id, {})
            receipt = receipt_by_id.get(drawing_id, {})
            usable = bool(drawing and receipt.get("summary_ok") and receipt.get("original_ok"))
            reasons = []
            if not drawing:
                reasons.append("图样未登记")
            if not receipt.get("summary_ok"):
                reasons.append("摘要/块位置指纹未过")
            if not receipt.get("original_ok"):
                reasons.append("原图未实收或文件指纹不符")
            usable_layers.append({
                "build_id": build.get("build_id"),
                "layer_id": layer.get("layer_id"),
                "role": layer.get("role"),
                "drawing_id": drawing_id,
                "drawing_name": drawing.get("name"),
                "version": drawing.get("version"),
                "author": drawing.get("author"),
                "transform": layer.get("transform", [0, 0]),
                "usable": usable,
                "blocking_reasons": reasons,
            })

    reworkable_regions: List[Dict[str, Any]] = []
    for build in pkg.get("builds", []):
        for drawing_id, block_ids in build.get("author_redo", {}).items():
            drawing = drawings.get(drawing_id, {})
            blocks = {b.get("id"): b for b in drawing.get("blocks", [])}
            for block_id in block_ids or []:
                block = blocks.get(block_id, {})
                reworkable_regions.append({
                    "source": "build_author_redo",
                    "build_id": build.get("build_id"),
                    "drawing_id": drawing_id,
                    "block_id": block_id,
                    "rect": block.get("rect"),
                    "note": "构建登记中作者准许重做的区域",
                })

    for revision in pkg.get("revisions", []):
        if revision.get("status") != "approved":
            continue
        target_block = find_by_id(drawings.get(revision.get("drawing_id"), {}).get("blocks", []),
                                  revision.get("target_block_id") or "")
        reworkable_regions.append({
            "source": "approved_revision",
            "revision_id": revision.get("revision_id"),
            "order_id": revision.get("order_id"),
            "build_id": revision.get("build_id"),
            "drawing_id": revision.get("drawing_id"),
            "block_id": revision.get("target_block_id"),
            "rect": (revision.get("updated_block") or {}).get("rect") or (target_block or {}).get("rect"),
            "old_pattern": revision.get("old_pattern"),
            "new_pattern": revision.get("new_pattern"),
            "note": revision.get("note"),
        })

    materials = pkg.get("materials", {})
    return {
        "package_id": pkg.get("package_id"),
        "common_datums": pkg.get("datums", []),
        "usable_layers": usable_layers,
        "reworkable_regions": reworkable_regions,
        "protected_old_finished": materials.get("old_finished", []),
        "whole_blank_slots": materials.get("whole_blank_slots", []),
        "audit": {
            "fingerprints_ok": audit["fingerprints_ok"],
            "complete": audit["complete"],
            "error_count": len([c for c in audit["checks"] if c["severity"] == "error"]),
        },
    }


# ---------------------------------------------------------------------------
# Geometry assembly and production evaluation
# ---------------------------------------------------------------------------

def build_layer_geometry(pkg: Dict[str, Any], layer: Dict[str, Any],
                         revisions: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    drawings = drawing_map(pkg)
    drawing = drawings.get(layer.get("drawing_id"), {})
    transform = layer.get("transform", [0, 0])
    revisions = revisions or []
    features: List[Dict[str, Any]] = []

    for block in drawing.get("blocks", []):
        rect = transform_rect(block.get("rect", [0, 0, 1, 1]), transform)
        feature = dict(block)
        feature.update({
            "rect": rect,
            "source_block_id": block.get("id"),
            "layer_id": layer.get("layer_id"),
            "drawing_id": drawing.get("drawing_id"),
            "transform": list(transform),
            "revised": False,
        })
        for revision in revisions:
            if (revision.get("drawing_id") == drawing.get("drawing_id")
                    and revision.get("target_block_id") == block.get("id")
                    and revision.get("status") == "approved"):
                feature["pattern"] = revision.get("new_pattern", feature.get("pattern"))
                feature["revised"] = True
                feature["revision_id"] = revision.get("revision_id")
                updated = revision.get("updated_block") or {}
                if isinstance(updated.get("rect"), list):
                    feature["rect"] = transform_rect(updated["rect"], transform)
        features.append(feature)

    return {
        "layer_id": layer.get("layer_id"),
        "drawing_id": drawing.get("drawing_id"),
        "drawing_name": drawing.get("name"),
        "version": drawing.get("version"),
        "author": drawing.get("author"),
        "role": layer.get("role"),
        "transform": list(transform),
        "thickness_mm": drawing.get("thickness_mm", layer.get("thickness_mm", 0)),
        "override": layer.get("override", False),
        "expected_drawing_id": (layer.get("override") or {}).get("expected_drawing_id")
        if isinstance(layer.get("override"), dict) else None,
        "features": features,
    }


def geometry_volume_mm3(geometry: Dict[str, Any], cell_mm: float) -> Tuple[float, List[Dict[str, Any]]]:
    layer_counts: List[Dict[str, Any]] = []
    total = 0.0
    for layer in geometry.get("layers", []):
        solid: set[Tuple[int, int]] = set()
        cut: set[Tuple[int, int]] = set()
        for feature in layer.get("features", []):
            cells = rect_cells(feature.get("rect", [0, 0, 0, 0]))
            if feature.get("type") == "notch" or feature.get("material") is False or feature.get("cutout"):
                cut.update(cells)
            else:
                solid.update(cells)
        occupied = solid - cut
        volume = len(occupied) * float(cell_mm) ** 2 * float(layer.get("thickness_mm") or 0)
        total += volume
        layer_counts.append({
            "layer_id": layer.get("layer_id"),
            "drawing_id": layer.get("drawing_id"),
            "occupied_cells": len(occupied),
            "thickness_mm": layer.get("thickness_mm"),
            "volume_mm3": round(volume, 3),
        })
    return round(total, 3), layer_counts


def _find_feature(geometry_layer: Dict[str, Any], feature_id: Optional[str],
                  feature_type: Optional[str] = None) -> Optional[Dict[str, Any]]:
    for feature in geometry_layer.get("features", []):
        if feature_id and feature.get("id") == feature_id:
            return feature
    if feature_type:
        for feature in geometry_layer.get("features", []):
            if feature.get("type") == feature_type:
                return feature
    return None


def evaluate_order(pkg: Dict[str, Any], order_id: str,
                   overrides: Optional[Dict[str, Any]] = None,
                   base_dir: str | Path | None = None,
                   used_slots: Optional[set[str]] = None) -> Dict[str, Any]:
    overrides = overrides or {}
    used_slots = used_slots or set()
    checks: List[Dict[str, Any]] = []
    order = find_by_id(pkg.get("orders", []), order_id)
    if order is None:
        raise KeyError(f"订单不存在: {order_id}")
    build = find_by_id(pkg.get("builds", []), order.get("build_id", ""))
    if build is None:
        add_check(checks, "BUILD_NOT_FOUND", "error", f"订单 {order_id} 没有定版构建")
        return {"order_id": order_id, "status": "blocked", "checks": checks}

    drawings = drawing_map(pkg)
    base_dir = Path(base_dir) if base_dir else Path.cwd()

    # Effective layers, allowing the tested "swap in another real surface".
    effective_layers: List[Dict[str, Any]] = []
    for layer in build.get("layers", []):
        effective = dict(layer)
        if overrides.get("surface_drawing_id") and layer.get("role") == "surface":
            actual_id = overrides["surface_drawing_id"]
            if actual_id != layer.get("drawing_id"):
                placement_transform, alternate_build = canonical_placement(pkg, actual_id)
                effective["drawing_id"] = actual_id
                effective["transform"] = placement_transform
                effective["override"] = {
                    "expected_drawing_id": layer.get("drawing_id"),
                    "alternate_build_id": alternate_build,
                }
        effective_layers.append(effective)

    revisions = [r for r in pkg.get("revisions", [])
                 if r.get("order_id") == order_id and r.get("status") == "approved"]
    geometry = {
        "grid": build.get("grid", {}),
        "base_datum_id": build.get("base_datum_id"),
        "layers": [build_layer_geometry(pkg, layer, revisions) for layer in effective_layers],
    }
    cell_mm = float(geometry["grid"].get("cell_mm", 10))
    volume, layer_counts = geometry_volume_mm3(geometry, cell_mm)

    # Drawing fingerprints / original receipts and registration-version checks.
    for layer in geometry["layers"]:
        drawing = drawings.get(layer["drawing_id"])
        if drawing is None:
            add_check(checks, "DRAWING_NOT_FOUND", "error",
                      f"层 {layer['layer_id']} 引用的图样不存在", drawing_id=layer["drawing_id"])
            continue

        if drawing.get("summary_digest") != summary_fingerprint(drawing):
            add_check(checks, "SUMMARY_FINGERPRINT_MISMATCH", "error",
                      f"图样 {drawing['drawing_id']} 摘要指纹不正确", drawing_id=drawing["drawing_id"])

        if not drawing.get("received"):
            add_check(checks, "ORIGINAL_NOT_RECEIVED", "error",
                      f"层 {layer['layer_id']} 依赖的原图 {drawing['drawing_id']} 未到",
                      drawing_id=drawing["drawing_id"], layer_id=layer["layer_id"])
        elif base_dir:
            original_path = base_dir / drawing.get("original_path", "")
            if not original_path.is_file():
                add_check(checks, "ORIGINAL_FILE_MISSING", "error",
                          f"原图文件缺失：{drawing.get('original_path')}", drawing_id=drawing["drawing_id"])
            elif drawing.get("original_sha256") and sha256_file(original_path) != drawing["original_sha256"]:
                add_check(checks, "ORIGINAL_DIGEST_MISMATCH", "error",
                          f"原图 {drawing['drawing_id']} 文件指纹不符", drawing_id=drawing["drawing_id"])

        build_grid = build.get("grid", {})
        drawing_grid = drawing.get("grid", {})
        if drawing_grid.get("cell_mm") and float(drawing_grid["cell_mm"]) != float(build_grid.get("cell_mm", cell_mm)):
            add_check(checks, "GRID_CELL_MISMATCH", "error",
                      f"图样 {drawing['drawing_id']} 格距与构建基准不一致",
                      drawing_cell_mm=drawing_grid.get("cell_mm"), build_cell_mm=build_grid.get("cell_mm"))

        if layer.get("override"):
            expected_id = layer["expected_drawing_id"]
            alternate_build = layer["override"].get("alternate_build_id")
            add_check(
                checks,
                "SURFACE_VERSION_NOT_REGISTERED_FOR_BUILD",
                "error",
                f"替换面层 {drawing.get('name')}@{drawing.get('version')} 虽来源真实且可过摘要，"
                f"但不属于 {build['build_id']} 的定版登记；法定面层应为 {expected_id}",
                expected_drawing_id=expected_id,
                actual_drawing_id=layer["drawing_id"],
                actual_name=drawing.get("name"),
                actual_version=drawing.get("version"),
                alternate_build_id=alternate_build,
            )

        # Every transformed block must remain on the common physical grid.
        cols = int(build.get("grid", {}).get("cols", 0))
        rows = int(build.get("grid", {}).get("rows", 0))
        for feature in layer.get("features", []):
            xs = [c[0] for c in rect_cells(feature["rect"])]
            ys = [c[1] for c in rect_cells(feature["rect"])]
            if xs and (min(xs) < 0 or max(xs) >= cols or min(ys) < 0 or max(ys) >= rows):
                add_check(checks, "LAYER_OUTSIDE_COMMON_GRID", "error",
                          f"特征 {feature.get('id')} 变换后越出共同格网",
                          feature_id=feature.get("id"), rect=feature["rect"], grid=[cols, rows])

    # Alignment requirements: the core ordinary-order gate.
    alignment_results: List[Dict[str, Any]] = []
    layers_by_id = {layer["layer_id"]: layer for layer in geometry["layers"]}
    for requirement in order.get("alignment", []):
        surface_layer = layers_by_id.get(requirement.get("surface_layer"), {})
        reference_layer = layers_by_id.get(requirement.get("reference_layer"), {})
        surface_feature = _find_feature(surface_layer, requirement.get("surface_feature"),
                                        requirement.get("surface_type", "notch"))
        reference_feature = _find_feature(reference_layer, requirement.get("reference_feature"),
                                          requirement.get("reference_type", "flange"))
        expected_rect = requirement.get("expected_rect")
        if expected_rect is None and reference_feature:
            expected_rect = reference_feature.get("rect")
        actual_rect = surface_feature.get("rect") if surface_feature else None
        expected_cells = rect_cells(expected_rect) if expected_rect else set()
        actual_cells = rect_cells(actual_rect) if actual_rect else set()
        ok = bool(surface_feature and reference_feature and expected_cells == actual_cells)
        result = {
            "id": requirement.get("id"),
            "ok": ok,
            "surface_layer": requirement.get("surface_layer"),
            "surface_feature": surface_feature.get("id") if surface_feature else requirement.get("surface_feature"),
            "reference_layer": requirement.get("reference_layer"),
            "reference_feature": reference_feature.get("id") if reference_feature else requirement.get("reference_feature"),
            "expected_rect": expected_rect,
            "actual_rect": actual_rect,
            "expected_cells": sorted(expected_cells),
            "actual_cells": sorted(actual_cells),
        }
        alignment_results.append(result)
        if ok:
            add_check(checks, "FEATURE_ALIGNMENT_OK", "info",
                      f"{result['surface_feature']} 已对准 {result['reference_feature']}："
                      f"格子 {sorted(expected_cells)}", **result)
        else:
            add_check(checks, "FEATURE_ALIGNMENT_MISMATCH", "error",
                      f"面层缺口 {result['surface_feature']} 未对准凸缘 "
                      f"{result['reference_feature']}；期望 {expected_rect}，实际 {actual_rect}",
                      **result)

    # Locked outer boundary and overlap / author permissions.
    for layer in geometry["layers"]:
        for feature in layer.get("features", []):
            if feature.get("locked_outer"):
                add_check(checks, "LOCKED_OUTER_EDGE_PRESERVED", "info",
                          f"锁定外缘 {feature.get('id')} 保留在同一物理基准",
                          feature_id=feature.get("id"), rect=feature.get("rect"))

    materials = pkg.get("materials", {})
    for overlap in build.get("overlaps", []):
        if not overlap.get("authorized"):
            add_check(checks, "OVERLAP_NOT_AUTHORIZED", "error",
                      f"叠接区域 {overlap.get('id')} 未获作者准许", overlap_id=overlap.get("id"))
            continue
        for layer_id in overlap.get("layers", []):
            layer = layers_by_id.get(layer_id)
            if not layer:
                continue
            drawing = drawings.get(layer.get("drawing_id"), {})
            authors = overlap.get("authors") or []
            if authors and drawing.get("author") not in authors:
                add_check(checks, "OVERLAP_AUTHOR_NOT_AUTHORIZED", "error",
                          f"图样作者 {drawing.get('author')} 不在叠接授权名单 {authors} 中",
                          overlap_id=overlap.get("id"), layer_id=layer_id,
                          drawing_id=drawing.get("drawing_id"))
        add_check(checks, "OVERLAP_AUTHORIZED", "info",
                  f"叠接区域 {overlap.get('id')} 已按登记授权处理",
                  overlap_id=overlap.get("id"), region_rect=overlap.get("region_rect"))

    # Clay batch.
    clay_id = overrides.get("clay_batch_id") or order.get("clay_batch_id")
    clay = find_by_id(materials.get("clay_batches", []), clay_id or "")
    if clay is None:
        add_check(checks, "CLAY_BATCH_NOT_FOUND", "error", f"坯料批次不存在：{clay_id}", clay_batch_id=clay_id)
    else:
        if not clay.get("usable", True):
            add_check(checks, "CLAY_BATCH_UNUSABLE", "error", f"坯料 {clay_id} 已标记不可用")
        if float(clay.get("thickness_mm", 0)) < float(order.get("required_blank_thickness_mm", 0)):
            add_check(checks, "CLAY_THICKNESS_BELOW_REQUIRED", "error",
                      f"坯料厚度 {clay.get('thickness_mm')}mm 达不到约定 "
                      f"{order.get('required_blank_thickness_mm')}mm", clay_batch_id=clay_id)
        if float(clay.get("available_volume_mm3", 0)) < volume:
            add_check(checks, "CLAY_VOLUME_INSUFFICIENT", "error",
                      f"坯料体积不足：需要 {volume}mm³，可用 {clay.get('available_volume_mm3')}mm³",
                      required_mm3=volume, available_mm3=clay.get("available_volume_mm3"))
        else:
            add_check(checks, "CLAY_MATERIAL_READY", "info",
                      f"坯料 {clay_id} 齐备，估算耗料 {volume:.1f}mm³（{volume / 1000:.2f}cm³）",
                      clay_batch_id=clay_id, usage_mm3=volume)

    # Mold head / tool thickness.  A thin head is the canonical "materials are
    # present but the assembly cannot be formed" failure.
    head_id = overrides.get("mold_head_id") or order.get("mold_head_id")
    head = find_by_id(materials.get("mold_heads", []), head_id or "")
    required_thickness = float(order.get("required_blank_thickness_mm", 0))
    if head is None:
        add_check(checks, "MOLD_HEAD_NOT_FOUND", "error", f"模头不存在：{head_id}", mold_head_id=head_id)
    else:
        if not head.get("available", True):
            add_check(checks, "MOLD_HEAD_UNAVAILABLE", "error", f"模头 {head_id} 当前不可用")
        rated = float(head.get("rated_blank_thickness_mm", 0))
        if rated < required_thickness:
            add_check(checks, "MOLD_HEAD_THICKNESS_BELOW_REQUIRED", "error",
                      f"模头 {head_id} 额定坯厚 {rated:g}mm，低于约定坯厚 "
                      f"{required_thickness:g}mm；材料仍齐但模头装不成/压不出",
                      mold_head_id=head_id, rated_blank_thickness_mm=rated,
                      required_blank_thickness_mm=required_thickness)
        else:
            add_check(checks, "MOLD_HEAD_READY", "info",
                      f"模头 {head_id} 额定坯厚 {rated:g}mm，满足约定 {required_thickness:g}mm",
                      mold_head_id=head_id)

    station_id = order.get("station_id")
    station = find_by_id(materials.get("stations", []), station_id or "")
    if station_id and station is None:
        add_check(checks, "STATION_NOT_FOUND", "warning", f"加工工位未登记：{station_id}", station_id=station_id)

    slot_info: Optional[Dict[str, Any]] = None
    slot_id = order.get("whole_blank_slot_id")
    if slot_id:
        slot = find_by_id(materials.get("whole_blank_slots", []), slot_id)
        if slot is None:
            add_check(checks, "WHOLE_SLOT_NOT_FOUND", "error", f"整坯时段不存在：{slot_id}")
        elif slot_id in used_slots or slot.get("used_by"):
            occupant = order_id if slot_id in used_slots else slot.get("used_by")
            add_check(checks, "WHOLE_SLOT_ALREADY_USED", "error",
                      f"唯一整坯时段 {slot_id} 已被 {occupant} 使用", slot_id=slot_id, used_by=occupant)
            slot_info = dict(slot)
        else:
            slot_info = {"id": slot_id, "available": True, "reserved_for": order_id}
            add_check(checks, "WHOLE_SLOT_AVAILABLE", "info",
                      f"整坯时段 {slot_id} 可留给 {order_id} 一次定形", slot_id=slot_id)

    # Revision / incremental rework analysis.
    rework_tasks: List[Dict[str, Any]] = []
    changed_block_ids: List[str] = []
    layer_by_drawing = {layer.get("drawing_id"): layer.get("layer_id") for layer in build.get("layers", [])}
    for revision in revisions:
        target_id = revision.get("target_block_id")
        drawing_id = revision.get("drawing_id")
        drawing = drawings.get(drawing_id, {})
        target_block = find_by_id(drawing.get("blocks", []), target_id or "") if target_id else None
        target_rect = (revision.get("updated_block") or {}).get("rect") or (target_block or {}).get("rect")
        cells = len(rect_cells(target_rect)) if target_rect else 0
        layer_id = layer_by_drawing.get(drawing_id)
        layer_geom = layers_by_id.get(layer_id, {})
        thickness = float(layer_geom.get("thickness_mm") or 0)
        rework_volume = cells * cell_mm ** 2 * thickness
        task = {
            "revision_id": revision.get("revision_id"),
            "order_id": order_id,
            "drawing_id": drawing_id,
            "layer_id": layer_id,
            "block_id": target_id,
            "scope": revision.get("rework_scope", "block_only"),
            "change_type": revision.get("change_type"),
            "old_pattern": revision.get("old_pattern"),
            "new_pattern": revision.get("new_pattern"),
            "approved_by": revision.get("author"),
            "rework_cells": cells,
            "rework_clay_mm3": round(rework_volume, 3),
            "action": "只重加工修订指向的局部块；独立嵌片保留更换能力",
        }
        rework_tasks.append(task)
        if target_id:
            changed_block_ids.append(target_id)
        add_check(checks, "REVISION_REWORK_BLOCK", "warning",
                  f"修订 {revision.get('revision_id')} 要求重新加工块 {target_id}："
                  f"{revision.get('old_pattern')} → {revision.get('new_pattern')}", **task)
        allowed_redo = build.get("author_redo", {}).get(revision.get("drawing_id"), [])
        if allowed_redo and target_id not in allowed_redo and not revision.get("rework_authorization"):
            add_check(checks, "REDO_SCOPE_NOT_AUTHORIZED", "error",
                      f"修订目标 {target_id} 不在构建 {build.get('build_id')} 登记的作者准许重做范围 {allowed_redo} 内")
        else:
            add_check(checks, "REDO_SCOPE_CONFIRMED", "info",
                      f"重加工块 {target_id} 属于构建登记准许范围或已有作者最新批准")

    all_block_ids = [b.get("id") for d in pkg.get("drawings", [])
                     if d.get("drawing_id") in {l.get("drawing_id") for l in build.get("layers", [])}
                     for b in d.get("blocks", [])]
    reusable_block_ids = sorted(set(all_block_ids) - set(changed_block_ids))

    errors = [c for c in checks if c["severity"] == "error"]
    return {
        "order_id": order_id,
        "customer": order.get("customer"),
        "build_id": build.get("build_id"),
        "build_name": build.get("name"),
        "status": "ready" if not errors else "blocked",
        "checks": checks,
        "geometry": geometry,
        "alignment": alignment_results,
        "layer_material": layer_counts,
        "material_usage_mm3": volume,
        "material_usage_cm3": round(volume / 1000.0, 3),
        "clay_batch": clay,
        "mold_head": head,
        "slot": slot_info,
        "rework": {
            "tasks": rework_tasks,
            "changed_block_ids": sorted(set(changed_block_ids)),
            "reusable_block_ids": reusable_block_ids,
            "incremental_clay_mm3": round(sum(t["rework_clay_mm3"] for t in rework_tasks), 3),
        },
        "overrides": overrides,
    }


# ---------------------------------------------------------------------------
# Pre-kiln session choice
# ---------------------------------------------------------------------------

def run_session_plan(pkg: Dict[str, Any], plan: str,
                     base_dir: str | Path | None = None) -> Dict[str, Any]:
    """Execute one chosen工艺 in an isolated copy of the slot ledger."""
    if plan not in {"stacked_whole", "modular_inset"}:
        raise ValueError("plan must be 'stacked_whole' or 'modular_inset'")
    session_pkg = copy.deepcopy(pkg)
    base_dir = Path(base_dir) if base_dir else ROOT / "examples"

    if plan == "stacked_whole":
        chosen_order = "ORD-B"
        chosen = evaluate_order(session_pkg, chosen_order, base_dir=base_dir)
        revision_order = evaluate_order(session_pkg, "ORD-A", base_dir=base_dir)
        slot = find_by_id(session_pkg.get("materials", {}).get("whole_blank_slots", []), "SLOT-WHOLE-01")
        slot_after = None
        if chosen["status"] == "ready" and slot is not None:
            slot["used_by"] = chosen_order
            slot_after = dict(slot)
        return {
            "selected_plan": plan,
            "decision": "选择乙的同尺寸双层获准叠合，用唯一整坯时段一次定形；至少乙取得实际坯件。",
            "chosen_order": chosen_order,
            "chosen_result": chosen,
            "revision_analysis_order": "ORD-A",
            "revision_result": revision_order,
            "whole_slot_after": slot_after,
            "artifacts": {
                "ORD-B": "output/order-b-whole-blank.html",
                "ORD-A-diagnostic/revision": "output/order-a-revision-plan.html",
            },
        }

    chosen_order = "ORD-A"
    chosen = evaluate_order(session_pkg, chosen_order, base_dir=base_dir)
    b_preview = evaluate_order(session_pkg, "ORD-B", base_dir=base_dir)
    slot = find_by_id(session_pkg.get("materials", {}).get("whole_blank_slots", []), "SLOT-WHOLE-01")
    return {
        "selected_plan": plan,
        "decision": "选择甲的独立可复刻嵌片工艺：只重做批准修订的局部纹样块，交付保留更换能力的嵌层；不占用整坯时段。",
        "chosen_order": chosen_order,
        "chosen_result": chosen,
        "alternative_order": "ORD-B",
        "alternative_preview": b_preview,
        "whole_slot_after": dict(slot) if slot else None,
        "artifacts": {
            "ORD-A": "output/order-a-inset-replaceable.html",
            "ORD-B-not-run": "output/order-b-whole-blank.html",
        },
    }


# ---------------------------------------------------------------------------
# New-customer intake entry
# ---------------------------------------------------------------------------

def _intake_geometry(payload: Dict[str, Any]) -> Dict[str, Any]:
    grid = payload.get("grid", {"cols": 6, "rows": 6, "cell_mm": 10})
    layers: List[Dict[str, Any]] = []
    for index, raw_layer in enumerate(payload.get("layers", [])):
        features: List[Dict[str, Any]] = []
        if raw_layer.get("features"):
            for feature in raw_layer["features"]:
                item = dict(feature)
                item.setdefault("id", f"{raw_layer.get('layer_id', 'L')}-F{len(features) + 1}")
                features.append(item)
        else:
            rect = raw_layer.get("rect") or [0, 0, grid.get("cols", 6), grid.get("rows", 6)]
            features.append({
                "id": raw_layer.get("body_feature_id", f"{raw_layer.get('layer_id', 'L')}-BODY"),
                "type": "body",
                "rect": rect,
                "material": True,
                "locked_outer": bool(raw_layer.get("locked_outer", False)),
            })
        if raw_layer.get("notch_rect"):
            features.append({
                "id": raw_layer.get("notch_feature_id", f"{raw_layer.get('layer_id', 'L')}-NOTCH"),
                "type": "notch",
                "rect": raw_layer["notch_rect"],
                "material": False,
            })
        layers.append({
            "layer_id": raw_layer.get("layer_id", f"L{index + 1}"),
            "drawing_id": raw_layer.get("drawing_id", f"D-INTAKE-{index + 1}"),
            "drawing_name": raw_layer.get("name", raw_layer.get("layer_id", f"层{index + 1}")),
            "version": raw_layer.get("version", "intake"),
            "author": raw_layer.get("author", payload.get("customer", "新客户")),
            "role": raw_layer.get("role", "layer"),
            "transform": raw_layer.get("transform", [0, 0]),
            "thickness_mm": float(raw_layer.get("thickness_mm", 0) or 0),
            "features": features,
        })
    return {"grid": grid, "base_datum_id": payload.get("base_datum_id", "DATUM-INTAKE"), "layers": layers}


def validate_intake(payload: Dict[str, Any]) -> Dict[str, Any]:
    checks: List[Dict[str, Any]] = []
    required = ["intake_id", "customer", "grid", "layers"]
    for key in required:
        if not payload.get(key):
            add_check(checks, "INTAKE_FIELD_MISSING", "error", f"办理入口缺少字段：{key}", field=key)

    grid = payload.get("grid") or {}
    try:
        cols = int(grid.get("cols", 0)); rows = int(grid.get("rows", 0)); cell_mm = float(grid.get("cell_mm", 0))
        if cols <= 0 or rows <= 0 or cell_mm <= 0:
            raise ValueError
        add_check(checks, "INTAKE_GRID_OK", "info", f"格网 {cols}×{rows}，格距 {cell_mm:g}mm")
    except (TypeError, ValueError):
        add_check(checks, "INTAKE_GRID_INVALID", "error", "网格列数、行数和格距必须为正数", grid=grid)
        cols, rows, cell_mm = 0, 0, 10.0

    layers = payload.get("layers") or []
    layer_ids = [l.get("layer_id") for l in layers]
    if len(layer_ids) != len(set(layer_ids)):
        add_check(checks, "INTAKE_LAYER_ID_DUPLICATE", "error", "层位置 ID 必须唯一", layer_ids=layer_ids)
    if not layers:
        add_check(checks, "INTAKE_LAYERS_EMPTY", "error", "至少录入一组层位置")

    geometry = _intake_geometry(payload)
    volume, layer_counts = geometry_volume_mm3(geometry, cell_mm) if cols and rows else (0.0, [])

    required_thickness = float(payload.get("required_blank_thickness_mm") or
                               sum(float(l.get("thickness_mm") or 0) for l in layers))
    tool = payload.get("tool") or payload.get("mold_head") or (payload.get("tools") or [{}])[0]
    if isinstance(tool, dict):
        rated = float(tool.get("rated_blank_thickness_mm") or tool.get("thickness_mm") or 0)
        if rated < required_thickness:
            add_check(checks, "INTAKE_TOOL_THICKNESS_INSUFFICIENT", "error",
                      f"录入模头额定坯厚 {rated:g}mm 低于约定 {required_thickness:g}mm",
                      tool_id=tool.get("id"), rated=rated, required=required_thickness)
        else:
            add_check(checks, "INTAKE_TOOL_OK", "info",
                      f"工具 {tool.get('id', '未命名')} 满足坯厚 {required_thickness:g}mm", tool=tool)
    else:
        add_check(checks, "INTAKE_TOOL_MISSING", "error", "必须录入可用模头/工具及其额定坯厚")

    material = payload.get("material") or payload.get("clay") or (payload.get("materials") or [{}])[0]
    available = float((material or {}).get("available_volume_mm3") or 0)
    if material and available < volume:
        add_check(checks, "INTAKE_MATERIAL_INSUFFICIENT", "error",
                  f"录入坯料体积不足：需要 {volume:.1f}mm³，可用 {available:.1f}mm³")
    elif material:
        add_check(checks, "INTAKE_MATERIAL_OK", "info",
                  f"坯料可覆盖估算耗料 {volume:.1f}mm³", material_id=material.get("id"))

    for alignment in payload.get("alignment", []):
        expected = alignment.get("expected_rect")
        actual = alignment.get("actual_rect")
        by_id = {l["layer_id"]: l for l in geometry["layers"]}
        if alignment.get("surface_layer"):
            sf = _find_feature(by_id.get(alignment["surface_layer"], {}),
                               alignment.get("surface_feature"),
                               alignment.get("surface_type", "notch"))
            if actual is None and sf:
                actual = sf.get("rect")
        if expected is None and alignment.get("reference_layer"):
            rf = _find_feature(by_id.get(alignment["reference_layer"], {}),
                               alignment.get("reference_feature"),
                               alignment.get("reference_type", "flange"))
            if rf:
                expected = rf.get("rect")
        ok = bool(expected and actual and rect_cells(expected) == rect_cells(actual))
        add_check(checks, "INTAKE_ALIGNMENT_OK" if ok else "INTAKE_ALIGNMENT_MISMATCH",
                  "info" if ok else "error",
                  "录入对齐要求通过" if ok else f"录入的层位置未对齐：期望 {expected}，实际 {actual}",
                  expected_rect=expected, actual_rect=actual)

    accepted = not any(c["severity"] == "error" for c in checks)
    receipt = {
        "receipt_id": f"RCV-{payload.get('intake_id', 'NEW')}",
        "intake_id": payload.get("intake_id"),
        "customer": payload.get("customer"),
        "accepted": accepted,
        "received_at": payload.get("submitted_at") or None,
        "checks": checks,
        "geometry": geometry,
        "layer_material": layer_counts,
        "material_usage_mm3": volume,
        "material_usage_cm3": round(volume / 1000.0, 3),
        "required_blank_thickness_mm": required_thickness,
        "tool": tool,
        "material": material,
        "reworkable_regions": payload.get("reworkable_regions", []),
        "entry_point": "clay_mold intake / web intake form",
    }
    return receipt
