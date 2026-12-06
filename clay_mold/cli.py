"""Command-line entry point and optional local intake server."""

from __future__ import annotations

import argparse
import json
import mimetypes
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List
from urllib.parse import urlparse

from .core import (
    ROOT,
    dump_json,
    load_json,
    material_desk,
    run_session_plan,
    validate_intake,
    verify_package,
    evaluate_order,
)
from .render import write_artifact

DEFAULT_PACKAGE = ROOT / "examples" / "package.json"
DEFAULT_OUTPUT = ROOT / "output"
WEB_INTAKE = ROOT / "web" / "intake.html"


def _print_checks(result: Dict[str, Any], limit: int | None = None) -> None:
    checks = result.get("checks", [])
    if limit:
        checks = checks[:limit]
    for check in checks:
        print(f"  [{check['severity'].upper():7}] {check['code']}: {check['message']}")


def cmd_audit(args: argparse.Namespace) -> int:
    package_path = Path(args.package)
    pkg = load_json(package_path)
    report = verify_package(pkg, package_path.parent)
    if args.json:
        dump_json(args.json, report)
        print(f"审计报告已写入 {args.json}")
    print(f"包: {report.get('package_id')} {report.get('title')}")
    print(f"指纹/链全部正确: {report['fingerprints_ok']}；完整可核: {report['complete']}")
    for drawing in report["drawings"]:
        print(f"  - {drawing['drawing_id']} {drawing.get('name')}@{drawing.get('version')}: "
              f"summary={drawing['summary_ok']} original={drawing['original_ok']} received={drawing['received']}")
    errors = [c for c in report["checks"] if c["severity"] == "error"]
    print(f"检查项 {len(report['checks'])}，错误 {len(errors)}")
    _print_checks({"checks": report["checks"]})
    return 0


def cmd_desk(args: argparse.Namespace) -> int:
    package_path = Path(args.package)
    pkg = load_json(package_path)
    desk = material_desk(pkg, package_path.parent)
    if args.json:
        dump_json(args.json, desk)
        print(f"材料台视图已写入 {args.json}")
    print(f"共同基准: {[d.get('id') for d in desk['common_datums']]}")
    print("可用层:")
    for layer in desk["usable_layers"]:
        print(f"  - {layer['build_id']} {layer['layer_id']} {layer['drawing_id']} "
              f"{layer['drawing_name']}@{layer['version']} usable={layer['usable']} "
              f"{';'.join(layer['blocking_reasons'])}")
    print("可另制/重加工区域:")
    for region in desk["reworkable_regions"]:
        print(f"  - [{region['source']}] {region.get('build_id')} {region['drawing_id']} "
              f"{region['block_id']} rect={region.get('rect')}")
    print(f"锁定旧成品: {[o['id'] for o in desk['protected_old_finished']]}")
    print(f"整坯时段: {[(s['id'], s.get('used_by')) for s in desk['whole_blank_slots']]}")
    return 0


def cmd_produce(args: argparse.Namespace) -> int:
    package_path = Path(args.package)
    pkg = load_json(package_path)
    overrides: Dict[str, str] = {}
    if args.top:
        overrides["surface_drawing_id"] = args.top
    if args.head:
        overrides["mold_head_id"] = args.head
    if args.clay:
        overrides["clay_batch_id"] = args.clay

    result = evaluate_order(pkg, args.order, overrides=overrides, base_dir=package_path.parent)
    outdir = Path(args.outdir) if args.outdir else Path.cwd() / "output"
    outdir.mkdir(parents=True, exist_ok=True)
    tag = args.basename or args.order.lower()
    if overrides:
        tag += "-" + "-".join(f"{k}={v}" for k, v in overrides.items()).replace("surface_drawing_id=", "top=").replace("mold_head_id=", "head=").replace("clay_batch_id=", "clay=")
    report_path = dump_json(outdir / f"{tag}.report.json", result)
    print(f"订单 {args.order} 状态: {result['status']}；报告: {report_path}")
    _print_checks(result)
    if result["status"] == "ready":
        paths = write_artifact(result, outdir, tag,
                               f"格形陶模坯件 · {result.get('order_id')} · {result.get('build_name')}",
                               "所有指纹、基准、对齐、材料和模头闸门均通过")
        print("已产出本地坯件:")
        for kind, path in paths.items():
            print(f"  {kind}: {path}")
        return 0
    paths = write_artifact(result, outdir, f"{tag}.blocked",
                           f"暂不能加工诊断 · {args.order}",
                           "以下阻断项解释了为什么真实来源的替换件或工具仍不能出件")
    print("已写入阻断诊断（不是可交付坯件）:")
    for kind, path in paths.items():
        print(f"  {kind}: {path}")
    return 3


def cmd_session(args: argparse.Namespace) -> int:
    package_path = Path(args.package)
    pkg = load_json(package_path)
    report = run_session_plan(pkg, args.plan, base_dir=package_path.parent)
    outdir = Path(args.outdir) if args.outdir else DEFAULT_OUTPUT
    outdir.mkdir(parents=True, exist_ok=True)
    report_path = dump_json(outdir / f"session-{args.plan}.json", report)
    print(report["decision"])
    print(f"完整调度报告: {report_path}")

    if args.plan == "stacked_whole":
        chosen = report["chosen_result"]
        print(f"乙订单 {report['chosen_order']}: {chosen['status']}")
        _print_checks(chosen)
        if chosen["status"] == "ready":
            paths = write_artifact(chosen, outdir, "order-b-whole-blank",
                                   "乙单 · 同尺寸双层获准叠成 · 整坯一次定形",
                                   "唯一整坯时段 SLOT-WHOLE-01 已由 ORD-B 使用；外缘锁定")
            print("乙实际坯件:")
            for path in paths.values():
                print(f"  {path}")
        revision = report["revision_result"]
        write_artifact(revision, outdir, "order-a-revision-plan",
                       "甲单 · 作者批准局部纹样修订后的重加工分析",
                       f"重加工块：{', '.join(revision['rework']['changed_block_ids'])}；"
                       "未改块仍可复用")
        print(f"甲修订重加工块: {revision['rework']['changed_block_ids']}")
        print(f"甲未改可复用块: {revision['rework']['reusable_block_ids']}")
        print(f"整坯时段剩余/占用: {report['whole_slot_after']}")
        return 0 if chosen["status"] == "ready" else 3

    chosen = report["chosen_result"]
    print(f"甲订单 {report['chosen_order']}: {chosen['status']}")
    _print_checks(chosen)
    if chosen["status"] == "ready":
        paths = write_artifact(chosen, outdir, "order-a-inset-replaceable",
                                "甲单 · 可复刻独立嵌层（保留更换能力）",
                                "仅重加工作者批准的局部纹样块；底坯与未改嵌片部分继续使用")
        print("甲实际坯件/嵌层:")
        for path in paths.values():
            print(f"  {path}")
    print(f"整坯时段保持空闲: {report['whole_slot_after']}")
    return 0 if chosen["status"] == "ready" else 3


def cmd_intake(args: argparse.Namespace) -> int:
    payload = load_json(args.input)
    receipt = validate_intake(payload)
    outdir = Path(args.outdir) if args.outdir else DEFAULT_OUTPUT / "intake"
    outdir.mkdir(parents=True, exist_ok=True)
    receipt_path = dump_json(outdir / f"{payload.get('intake_id', 'new-customer')}.receipt.json", receipt)
    print(f"办理入口受理 {payload.get('intake_id')} / {payload.get('customer')}: accepted={receipt['accepted']}")
    _print_checks(receipt)
    print(f"受理记录: {receipt_path}")
    if receipt["accepted"]:
        paths = write_artifact(receipt, outdir, f"intake-{payload.get('intake_id', 'new-customer')}",
                               f"新客户层位办理单 · {payload.get('customer')}",
                               "录入的另一组层位置与工具已通过本地校验")
        for path in paths.values():
            print(f"  {path}")
        return 0
    return 3


def _collect(artifacts: List[Path], paths: Dict[str, Path]) -> Dict[str, Path]:
    artifacts.extend(paths.values())
    return paths


def _write_demo_index(outdir: Path, artifacts: List[Path]) -> Path:
    links = "\n".join(
        f'<li><a href="{path.relative_to(outdir).as_posix()}">{path.relative_to(outdir).as_posix()}</a></li>'
        for path in artifacts if path.suffix == ".html" and path.exists()
    )
    index = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>陶模分层 exercise 2186 · 输出索引</title>
<style>
body{{font-family:"Noto Sans CJK SC","Microsoft YaHei",sans-serif;background:#f6f1e8;color:#2b2118;margin:0;padding:32px;line-height:1.7}}
.card{{max-width:900px;margin:0 auto 20px;background:#fffdf8;border:1px solid #e2d3bd;border-radius:16px;padding:24px;box-shadow:0 2px 12px rgba(80,50,20,.08)}}
h1{{margin-top:0;color:#3f2410}} code{{background:#f3e7d3;padding:2px 6px;border-radius:5px}}
li{{margin:8px 0}} a{{color:#92400e;font-weight:700}}
</style></head><body>
<section class="card">
<h1>陶模分层交付与开窑调度 · 运行结果</h1>
<p>核心结论：指纹全对不等于跨版本可替换。唯一通过全部对外复刻闸门的定版分层构建是
<code>BUILD-NORMAL-LEGAL</code>；窑前选择 <code>stacked_whole</code>，由乙使用唯一整坯时段并取得实际坯件。</p>
<ul>{links}</ul>
<p>重新运行：<code>python -m clay_mold demo</code>；新客户入口：<code>python -m clay_mold serve</code> 后打开
<code>http://127.0.0.1:8765/</code>，或直接打开 <code>web/intake.html</code> 导出 JSON。</p>
</section></body></html>
"""
    path = outdir / "index.html"
    path.write_text(index, encoding="utf-8")
    return path


def cmd_demo(args: argparse.Namespace) -> int:
    package_path = Path(args.package) if args.package else DEFAULT_PACKAGE
    if not package_path.exists():
        print(f"未找到样包 {package_path}；请先运行 python scripts/build_demo_package.py", file=sys.stderr)
        return 1
    pkg = load_json(package_path)
    pkg_dir = package_path.parent
    outdir = Path(args.outdir) if args.outdir else DEFAULT_OUTPUT
    outdir.mkdir(parents=True, exist_ok=True)
    artifacts: List[Path] = []

    audit = verify_package(pkg, pkg_dir)
    dump_json(outdir / "audit-report.json", audit)
    desk = material_desk(pkg, pkg_dir)
    dump_json(outdir / "material-desk.json", desk)
    print(f"[1/7] 审计/材料台：fingerprints_ok={audit['fingerprints_ok']} complete={audit['complete']}；"
          f"可用层 {sum(1 for x in desk['usable_layers'] if x['usable'])}/"
          f"{len(desk['usable_layers'])}，可另制区域 {len(desk['reworkable_regions'])}")

    normal = evaluate_order(pkg, "ORD-NORMAL", base_dir=pkg_dir)
    dump_json(outdir / "normal-legal.report.json", normal)
    _collect(artifacts, write_artifact(normal, outdir, "grid-blank-normal",
                                    "普通单 · 法定面层与两格凸缘对准",
                                    "坐标原点修正后，面层缺口落在底层两格宽凸缘上"))
    print(f"[2/7] 法定普通单：{normal['status']}，耗料 {normal['material_usage_cm3']} cm³")

    swap = evaluate_order(pkg, "ORD-NORMAL", overrides={"surface_drawing_id": "D-TOP-ALT"}, base_dir=pkg_dir)
    dump_json(outdir / "normal-swap-alt.report.json", swap)
    _collect(artifacts, write_artifact(swap, outdir, "normal-swap-alt-blocked",
                                    "替换真实另一版面层 · 阻断诊断",
                                    "指纹真实但版本/登记/原点对齐/叠接授权不通过"))
    swap_codes = [c["code"] for c in swap["checks"] if c["severity"] == "error"]
    print(f"[3/7] 同名另一版替换：{swap['status']} codes={swap_codes}")

    thin = evaluate_order(pkg, "ORD-NORMAL", overrides={"mold_head_id": "HEAD-THIN-8"}, base_dir=pkg_dir)
    dump_json(outdir / "normal-thin-head.report.json", thin)
    _collect(artifacts, write_artifact(thin, outdir, "normal-thin-head-blocked",
                                    "材料齐但薄模头达不到约定坯厚 · 阻断诊断",
                                    "坯料检查通过；模头额定 8mm < 约定 12mm"))
    thin_codes = [c["code"] for c in thin["checks"] if c["severity"] == "error"]
    print(f"[4/7] 薄模头替换：{thin['status']} codes={thin_codes}")

    missing = evaluate_order(pkg, "ORD-MISSING", base_dir=pkg_dir)
    dump_json(outdir / "order-missing-independent.report.json", missing)
    print(f"[5/7] 独立原图未到订单 ORD-MISSING：{missing['status']}")

    whole_session = run_session_plan(pkg, "stacked_whole", base_dir=pkg_dir)
    dump_json(outdir / "session-stacked-whole.json", whole_session)
    b_result = whole_session["chosen_result"]
    a_revision = whole_session["revision_result"]
    _collect(artifacts, write_artifact(b_result, outdir, "order-b-whole-blank",
                                    "乙单 · 两层同尺寸获准叠成 · 整坯一次定形",
                                    "SLOT-WHOLE-01 已由 ORD-B 使用，产出可本地打开的格形坯件"))
    _collect(artifacts, write_artifact(a_revision, outdir, "order-a-revision-plan",
                                    "甲单 · 修订后块级重加工与复用分析",
                                    "作者批准 BLK-A-PATTERN 局部纹样；其余块继续可用"))
    print(f"[6/7] 窑前选择 stacked_whole：B={b_result['status']}，"
          f"A重加工={a_revision['rework']['changed_block_ids']}，"
          f"slot={whole_session['whole_slot_after'].get('used_by')}")

    modular_session = run_session_plan(pkg, "modular_inset", base_dir=pkg_dir)
    dump_json(outdir / "session-modular-inset.json", modular_session)
    a_result = modular_session["chosen_result"]
    _collect(artifacts, write_artifact(a_result, outdir, "order-a-inset-replaceable",
                                    "甲单 · 可更换独立嵌层工艺（备选分支）",
                                    "只重做修订局部块，保留更换能力，不占用整坯时段"))
    print(f"[7/7] 备选 modular_inset：A={a_result['status']}，"
          f"增量耗料 {a_result['rework']['incremental_clay_mm3']} mm³")

    intake_path = ROOT / "examples" / "new-customer.json"
    if intake_path.exists():
        receipt = validate_intake(load_json(intake_path))
        intake_dir = outdir / "intake"
        dump_json(intake_dir / "new-customer.receipt.json", receipt)
        if receipt["accepted"]:
            _collect(artifacts, write_artifact(receipt, intake_dir, "intake-new-customer",
                                            "新客户另一组层位置与工具 · 办理单",
                                            "入口表单/CLI 录入并校验通过"))
        print(f"新客户入口样例受理 accepted={receipt['accepted']}")

    index = _write_demo_index(outdir, artifacts)
    print(f"输出索引: {index}")
    print("DEMO_OK")
    return 0


def make_handler(package_path: Path, outdir: Path):
    class IntakeHandler(BaseHTTPRequestHandler):
        def _send_json(self, payload: Dict[str, Any], status: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path
            if path in {"/", "/intake", "/intake.html"}:
                if not WEB_INTAKE.exists():
                    self._send_json({"error": "intake.html missing"}, 404)
                    return
                body = WEB_INTAKE.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if path == "/health":
                self._send_json({"ok": True, "service": "clay-mold-intake"})
                return
            if path == "/api/report":
                report_path = outdir / "session-stacked-whole.json"
                if report_path.exists():
                    self._send_json(load_json(report_path))
                else:
                    self._send_json({"ok": True, "report": None})
                return
            if path.startswith("/artifacts/"):
                rel = path[len("/artifacts/"):]
                file_path = (outdir / rel).resolve()
                out_root = outdir.resolve()
                if not str(file_path).startswith(str(out_root) + "/") or not file_path.is_file():
                    self._send_json({"error": "artifact not found"}, 404)
                    return
                body = file_path.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", mimetypes.guess_type(str(file_path))[0] or "application/octet-stream")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self._send_json({"error": "not found", "path": path}, 404)

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if parsed.path != "/api/intake":
                self._send_json({"error": "not found"}, 404)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                receipt = validate_intake(payload)
                intake_dir = outdir / "intake"
                intake_dir.mkdir(parents=True, exist_ok=True)
                intake_id = str(payload.get("intake_id", "new-customer"))
                receipt_path = dump_json(intake_dir / f"{intake_id}.receipt.json", receipt)
                artifact = None
                artifact_url = None
                if receipt["accepted"]:
                    paths = write_artifact(receipt, intake_dir, f"intake-{intake_id}",
                                           f"新客户办理单 · {payload.get('customer')}",
                                           "网页入口录入的层位置和工具")
                    artifact = {k: str(v) for k, v in paths.items()}
                    html_path = Path(paths["html"]).resolve()
                    try:
                        artifact_url = "/artifacts/" + html_path.relative_to(outdir.resolve()).as_posix()
                    except ValueError:
                        artifact_url = None
                self._send_json({"ok": True, "receipt": receipt, "receipt_path": str(receipt_path),
                                 "artifact": artifact, "artifact_url": artifact_url},
                                200 if receipt["accepted"] else 422)
            except Exception as exc:  # pragma: no cover - defensive HTTP boundary
                self._send_json({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, 400)

        def log_message(self, fmt: str, *args: Any) -> None:
            sys.stderr.write(f"[clay-mold-server] {fmt % args}\n")

    return IntakeHandler


def cmd_serve(args: argparse.Namespace) -> int:
    package_path = Path(args.package) if args.package else DEFAULT_PACKAGE
    outdir = Path(args.outdir) if args.outdir else DEFAULT_OUTPUT
    outdir.mkdir(parents=True, exist_ok=True)
    handler = make_handler(package_path, outdir)
    server = ThreadingHTTPServer((args.host, args.port), handler)
    print(f"陶模办理入口已启动: http://{args.host}:{args.port}/")
    print(f"静态表单: {WEB_INTAKE}")
    print("按 Ctrl+C 停止。")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")
    finally:
        server.server_close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="clay_mold", description="陶模分层核验、出件、调度与新客户办理入口")
    parser.add_argument("--package", default=str(DEFAULT_PACKAGE), help="样包 JSON 路径")
    sub = parser.add_subparsers(dest="command", required=True)

    p_audit = sub.add_parser("audit", help="核验模拟链、指纹和原图实收")
    p_audit.add_argument("--package", default=str(DEFAULT_PACKAGE))
    p_audit.add_argument("--json", help="把审计报告写入 JSON")
    p_audit.set_defaults(func=cmd_audit)

    p_desk = sub.add_parser("desk", help="输出材料台视图：可用层、共同基准、可另制区域")
    p_desk.add_argument("--package", default=str(DEFAULT_PACKAGE))
    p_desk.add_argument("--json", help="把材料台视图写入 JSON")
    p_desk.set_defaults(func=cmd_desk)

    p_produce = sub.add_parser("produce", help="评估并产出一个订单的格形坯件")
    p_produce.add_argument("order")
    p_produce.add_argument("--package", default=str(DEFAULT_PACKAGE))
    p_produce.add_argument("--top", help="替换面层 drawing_id（用于另一版诊断）")
    p_produce.add_argument("--head", help="替换模头 id")
    p_produce.add_argument("--clay", help="替换坯料批次 id")
    p_produce.add_argument("--outdir")
    p_produce.add_argument("--basename")
    p_produce.set_defaults(func=cmd_produce)

    p_session = sub.add_parser("session", help="执行窑前二选一工艺")
    p_session.add_argument("plan", choices=["stacked_whole", "modular_inset"])
    p_session.add_argument("--package", default=str(DEFAULT_PACKAGE))
    p_session.add_argument("--outdir")
    p_session.set_defaults(func=cmd_session)

    p_intake = sub.add_parser("intake", help="录入并校验新客户层位置和工具")
    p_intake.add_argument("--input", required=True)
    p_intake.add_argument("--outdir")
    p_intake.set_defaults(func=cmd_intake)

    p_demo = sub.add_parser("demo", help="运行题面全部场景并生成输出")
    p_demo.add_argument("--package", default=str(DEFAULT_PACKAGE))
    p_demo.add_argument("--outdir")
    p_demo.set_defaults(func=cmd_demo)

    p_serve = sub.add_parser("serve", help="启动本地办理入口网页/API")
    p_serve.add_argument("--package", default=str(DEFAULT_PACKAGE))
    p_serve.add_argument("--outdir")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8765)
    p_serve.set_defaults(func=cmd_serve)
    return parser


def main(argv: List[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
