"""学徒工坊练习链领料账 —— 本机命令行柜面入口。

用法示例：
  python -m workshop.cli init
  python -m workshop.cli issue --material BOARD --deadline 2026-12-31T18:00:00+08:00 --name 林一
  python -m workshop.cli redeem --station B --cred tickets/MK-....cred.json --box-id BOX-B-BOARD-01
  python -m workshop.cli receipt query --slip SLIP-B-20261204-0001
  python -m workshop.cli reconcile
所有命令只读写 WORKSHOP_HOME（默认 ./workshop_data，演示用 demo_workspace）。
"""
from __future__ import annotations

import argparse
import json
import sys
import traceback
from pathlib import Path
from typing import Any

from . import inventory as inv
from . import ledger as L
from . import selfcheck as SC
from .chain import Chain
from .util import STATION_NAMES, Home, WorkshopError


def _home(args: argparse.Namespace) -> Home:
    return Home.resolve(getattr(args, "home", None))


def _emit(result: dict[str, Any], args: argparse.Namespace, human: str) -> int:
    if getattr(args, "json", False):
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(human)
    return 0


def _ok(line: str) -> str:
    return f"✅ {line}"


def _info(line: str) -> str:
    return f"· {line}"


# ---------------------------------------------------------------------------
# 各命令的人类可读输出
# ---------------------------------------------------------------------------

def cmd_init(args: argparse.Namespace) -> int:
    home = _home(args)
    period = None
    if args.period_id:
        period = {
            "id": args.period_id,
            "label": args.period_label or args.period_id,
            "start": args.period_start or "2026-12-01T00:00:00+08:00",
            "end": args.period_end or "2026-12-31T23:59:59+08:00",
        }
    res = L.init_home(home, period=period)
    return _emit(
        res,
        args,
        "\n".join(
            [
                _ok(f"账套已初始化：{res['home']}"),
                _info(f"链簿高度 {res['height']}（GENESIS 已写入）"),
                _info(f"本地签认密钥：{', '.join(res['keys'])}（仅本机练习用）"),
                _info("下一步：slot ensure / box add 布置柜位料盒；issue 签发匿名券"),
            ]
        ),
    )


def cmd_roster_add(args: argparse.Namespace) -> int:
    res = L.roster_add(_home(args), args.name)
    return _emit(res, args, _ok(f"本地发行名单已登记（仅 private/，不上链）：{args.name}"))


def cmd_roster_list(args: argparse.Namespace) -> int:
    entries = L.roster_list(_home(args))
    if not entries:
        print("（本地名单为空）")
        return 0
    lines = [f"本地发行名单（保密，禁止导出/上链）共 {len(entries)} 条："]
    for e in entries:
        lines.append(
            f"  - {e.get('name')}  marker={e.get('marker') or '（仅登记姓名）'}  "
            f"料类={e.get('material') or '-'}  签发高度={e.get('issued_height') or '-'}"
        )
    return _emit({"entries": entries}, args, "\n".join(lines))


def cmd_roster_prepare(args: argparse.Namespace) -> int:
    res = L.roster_prepare(
        _home(args), Path(args.names_file), material=args.material, deadline=args.deadline,
        bind_station=args.bind_station, offline=args.offline,
    )
    lines = [_ok(f"已按本地名单制备 {len(res)} 份演练材料：")]
    for r in res:
        lines.append(_info(f"{r['name']} → {r['marker']}  本地包 {r['pack']}"))
    return _emit({"prepared": res}, args, "\n".join(lines))


def cmd_issue(args: argparse.Namespace) -> int:
    res = L.issue_credential(
        _home(args), material=args.material, deadline=args.deadline, name=args.name,
        bind_station=args.bind_station, offline=args.offline,
    )
    c = res["credential"]
    lines = [
        _ok(f"协会签发簿已生成资格（ISSUE 高度 #{res['issue_height']}）"),
        _info(f"MARKER 本期一次性标记 : {res['marker']}"),
        _info(f"料类                 : {c['material']} {c['material_name']}"),
        _info(f"截止                 : {c['deadline']}"),
        _info(f"期次                 : {c['period']} {c['period_label']}"),
        _info(f"绑定站点             : {c['bind_station'] or '通用（两站可核兑）'}"
              + ("（离线专用券）" if c["offline"] else "")),
        _info(f"凭据文件             : {res['cred_file']}"),
        _info(f"本地名单登记姓名     : {args.name or '（未登记，纯匿名制备）'}"),
    ]
    return _emit(res, args, "\n".join(lines))


def cmd_print_ticket(args: argparse.Namespace) -> int:
    res = L.print_ticket(_home(args), args.cred, args.station)
    return _emit(
        res,
        args,
        "\n".join([
            _ok(f"已打印柜面票（印出串号 {res['print_sn']}）"),
            _info(f"同一 MARKER {res['marker']} 无论印多少次，兑销只认 MARKER"),
            _info(f"票面文件：{res['ticket_file']}"),
        ]),
    )


def cmd_revoke(args: argparse.Namespace) -> int:
    res = L.revoke_marker(_home(args), args.marker, reason=args.reason)
    return _emit(
        res,
        args,
        "\n".join([
            _ok(f"已在链簿有效高度 #{res['revoke_height']} 撤销 {res['marker']}"),
            _info(f"撤销时刻 {res['ts']}；撤销前已交料记录数：{res['preserved_redemptions']}（保留不删）"),
            _info("此后任何站点核验该标记都会被 E_REVOKED 拒绝，库存不变也不交"),
        ]),
    )


def cmd_restore(args: argparse.Namespace) -> int:
    res = L.restore_marker(_home(args), args.marker, reason=args.reason)
    return _emit(
        res,
        args,
        "\n".join([
            _ok(f"已恢复发券证据（RESTORE 高度 #{res['restore_height']}）：{res['marker']} 重新可查证"),
            _info("注意：恢复只恢复资格有效性；若站点当班库存为 0，仍须走欠料登记"),
        ]),
    )


def cmd_link(args: argparse.Namespace) -> int:
    home = _home(args)
    if args.link_action == "status":
        net = L.load_network(home)
        lines = ["链路状态（模拟柜面到联账服务的连接）："]
        for s in ("A", "B"):
            snap = home.station_snapshot(s)
            snap_h = "-"
            if snap.exists():
                snap_h = str(len([l for l in snap.read_text(encoding='utf-8').splitlines() if l.strip()]))
            lines.append(_info(f"{STATION_NAMES[s]}（{s}）: {net.get(s)}  快照高度={snap_h}"))
        return _emit({"network": net}, args, "\n".join(lines))
    res = L.set_link(home, args.station, args.state)
    return _emit(
        res,
        args,
        _ok(f"{res['station_name']} 链路切换为 {res['link']}"
            + (f"，已封存签发簿快照高度 #{res['snapshot_height']}" if res["snapshot_height"] is not None else "")),
    )


def cmd_snapshot(args: argparse.Namespace) -> int:
    res = L.take_snapshot(_home(args), args.station)
    return _emit(res, args, _ok(f"{STATION_NAMES[args.station]} 签发簿快照已更新到高度 #{res['snapshot_height']}"))


def cmd_slot_ensure(args: argparse.Namespace) -> int:
    res = inv.ensure_slot(
        _home(args), station=args.station, material=args.material, slot_id=args.slot_id,
        date_str=args.date, open_=not args.closed,
    )
    return _emit(res, args, _ok(f"柜位 {res['slot_id']}（{STATION_NAMES[res['station']]} / {res['material']} / {res['date']}）已建立，开放={res['open']}"))


def cmd_slot_open_close(args: argparse.Namespace) -> int:
    res = inv.set_slot_open(_home(args), args.slot_id, args.slot_action == "open")
    return _emit(res, args, _ok(f"柜位 {res['slot_id']} 当天{'开放' if res['open'] else '关闭'}"))


def cmd_box_add(args: argparse.Namespace) -> int:
    res = inv.add_box(_home(args), args.slot_id, args.box_id)
    return _emit(res, args, _ok(f"料盒 {res['box_id']} 已上架到 {args.slot_id}，状态 READY"))


def cmd_stock_set(args: argparse.Namespace) -> int:
    res = inv.set_duty_ready_count(
        _home(args), station=args.station, material=args.material, date_str=args.date,
        ready_count=args.ready_count,
    )
    return _emit(
        res,
        args,
        "\n".join([
            _ok(f"库管调整 {STATION_NAMES[args.station]} {args.material} 当班库存 READY={res['ready_count']}"),
            _info(f"退回/撤出的料盒：{', '.join(res['withdrawn']) if res['withdrawn'] else '无'}（已 TAKEN 的交接记录不动）"),
        ]),
    )


def cmd_cabinet_status(args: argparse.Namespace) -> int:
    rows = inv.cabinet_status(_home(args), args.station)
    lines = ["柜位与料盒实况（站点自管柜账）："]
    for s in rows:
        flag = "开放" if s["open"] else "关闭"
        lines.append(f"  [{s['station']}] {s['slot_id']} {s['material']} {s['date']} {flag}")
        for b in s["boxes"]:
            extra = f" 回条={b.get('taken_receipt')}" if b.get("taken_receipt") else ""
            lines.append(f"      - {b['box_id']}  {b['status']}{extra}")
    return _emit({"slots": rows}, args, "\n".join(lines) if rows else "（还没有柜位，请先 slot ensure / box add）")


def cmd_redeem(args: argparse.Namespace) -> int:
    res = L.redeem(
        _home(args), station=args.station, cred_path=args.cred, box_id=args.box_id,
        request_id=args.request_id, print_sn=args.print_sn,
    )
    r = res["receipt"]
    lines = [_ok(res["message"])]
    if res.get("idempotent_replay"):
        lines.append(_info("幂等命中：未产生新交料、未划新盒"))
    lines += [
        _info(f"柜面领料号 {r['slip_no']}"),
        _info(f"MARKER {r['marker']}  料盒 {r['box_id']}  模式 {r['mode']}"),
    ]
    if res.get("chain_height"):
        lines.append(_info(f"已上链 REDEEM 高度 #{res['chain_height']}"))
    else:
        lines.append(_info(f"离线事件 {res.get('offline_event_id')} 待 sync 上传；回条文件 {res.get('receipt_file')}"))
    lines.append(_info(f"回条文本：{res.get('receipt_file')}"))
    return _emit(res, args, "\n".join(lines))


def cmd_backorder(args: argparse.Namespace) -> int:
    res = L.register_backorder(_home(args), station=args.station, cred_path=args.cred)
    b = res["backorder"]
    return _emit(
        res,
        args,
        "\n".join([
            _ok(f"已登记可追欠料单 {b['backorder_no']}（状态 {b['status']}）"),
            _info(f"MARKER {b['marker']} 资格仍可查证，但本期尚未消耗；链上 BACKORDER 高度 #{b.get('chain_height')}"),
            _info(f"单据文件：{res['backorder_file']}；补盒后用同一凭据 redeem 即可串联交料"),
        ]),
    )


def cmd_defer(args: argparse.Namespace) -> int:
    res = L.defer_intake(_home(args), station=args.station, cred_path=args.cred, request_id=args.request_id)
    d = res["defer"]
    return _emit(
        res,
        args,
        "\n".join([
            _ok(res["message"]),
            _info(f"受理号 {d['defer_id']}；到柜时刻链路={d['link_at_intake']}；未划盒、未消耗标记"),
            _info("恢复联账后执行 sync，系统按链簿真实消耗自动收口"),
        ]),
    )


def cmd_receipt_query(args: argparse.Namespace) -> int:
    res = L.receipt_query(_home(args), args.slip)
    if res.get("kind") == "backorder":
        b = res["backorder"]
        return _emit(res, args, "\n".join([
            _ok(f"欠料单 {b['backorder_no']}：{b['status']}"),
            _info(f"站点 {b['station']}  MARKER {b['marker']}  原因 {b['reason']}"),
            _info(f"创建 {b['created_ts']}"),
        ]))
    r = res["receipt"]
    st = res.get("marker_state") or {}
    lines = [
        "柜面回条查询结果：",
        f"  领料号 {r['slip_no']} | {r.get('station_name', r['station'])} | {r['ts_handover']} | 模式 {r['mode']}",
        f"  料类 {r.get('material')} | 料盒 {r.get('box_id')} | 柜位 {r.get('slot_id')}",
        f"  MARKER {r['marker']} → 链上阶段 {res.get('phase')}",
    ]
    for red in st.get("redemptions", []):
        lines.append(f"  链上兑销：高度 #{red['height']} {red.get('station_name') or red.get('station')} 回条 {red.get('receipt_no')} 盒 {red.get('box_id')} 来源 {red.get('source')}")
    for rev in st.get("revoke_events", []):
        lines.append(f"  撤销事件：高度 #{rev['height']} {rev['ts']} 原因：{rev.get('reason')}")
    for bo in st.get("backorders", []):
        lines.append(f"  欠料记录：{bo['backorder_no']} {bo['status']} @高度#{bo['height']}")
    return _emit(res, args, "\n".join(lines))


def cmd_sync(args: argparse.Namespace) -> int:
    res = L.sync_station(_home(args), args.station)
    lines = [_ok(f"{STATION_NAMES[args.station]} 联账同步完成：上传 {res['uploaded_count']} 条，幂等已传 {res['already_synced']} 条")]
    for u in res["uploaded"]:
        lines.append(_info(f"  上链 {u['marker']} 回条 {u['receipt_no']} → REDEEM 高度 #{u['height']}"))
    for cf in res["conflicts"]:
        lines.append(f"⚠️  冲突 {cf['marker']}：离线回条 {cf['offline_receipt']} 与链上 {cf['chain_receipt']}（{cf['chain_station']}）重复交料，已落 reports/conflicts.jsonl")
    if res["deferred_closed_elsewhere"] or res["deferred_still_open"]:
        lines.append(_info(f"待联账受理收口：他站已兑 {res['deferred_closed_elsewhere']}，仍可办理 {res['deferred_still_open']}"))
    lines.append(_info(f"站点快照已刷新到链头高度 #{res['snapshot_height']}"))
    return _emit(res, args, "\n".join(lines))


def cmd_reconcile(args: argparse.Namespace) -> int:
    out = L.reconcile(_home(args), period=args.period)
    rep = out["report"]
    s = rep["summary"]
    lines = [
        "本期标记兑销对账（每个 MARKER 本期到底兑了几回）",
        f"  期次 {s['period']} | 链高度 #{s['chain_height']} | 链校验 {'通过' if s['chain_ok'] else '失败'}",
        f"  签发标记 {s['markers_issued']} 个 | 实际交料 {s['boxes_handed']} 盒 | 欠料记录 {s['backorders_open_or_recorded']} 条 | 双花标记 {len(s['double_spend_markers'])} 个",
        "",
        f"  {'MARKER':<20}{'料类':<6}{'绑站':<5}{'阶段':<24}{'链兑':<4}{'物理':<4}{'欠料':<4}回条/说明",
    ]
    for r in rep["rows"]:
        bind = r["bind_station"] or "通用"
        slips = ",".join(x.get("receipt_no", "") for x in r["chain_redemptions"])
        if r["pending_offline_handover"]:
            slips += " 待传:" + ",".join(x["receipt"] for x in r["pending_offline_handover"])
        if r["conflict_events"]:
            slips += " 冲突:" + ",".join(x["receipt"] for x in r["conflict_events"])
        warn = " ⚠️双花" if r["double_spend"] else ""
        lines.append(
            f"  {r['marker']:<20}{r['material']:<6}{bind:<5}{r['phase']:<24}"
            f"{r['chain_redemption_count']:<6}{r['physical_handover_count']:<6}{r['backorder_count']:<6}{slips}{warn}"
        )
    lines.append("")
    lines.append(_info(f"完整报告：{out['report_file']}"))
    if s["conflict_report_file"]:
        lines.append(_info(f"冲突明细：{s['conflict_report_file']}"))
    return _emit(out, args, "\n".join(lines))


def cmd_chain(args: argparse.Namespace) -> int:
    home = _home(args)
    chain = Chain(home)
    if args.chain_action == "verify":
        v = chain.verify()
        if v.ok:
            print(_ok(f"链簿完整：{v.height} 个区块，哈希链与全部本地签认校验通过；head={v.head[:16]}…"))
            return 0
        print("❌ 链簿校验失败：")
        for e in v.errors:
            print("  - " + e)
        return 1
    if args.chain_action == "marker":
        res = L.chain_marker_timeline(home, args.marker)
        lines = [f"标记 {args.marker} 链簿时间线（当前阶段 {res['phase']}）："]
        for ev in res["timeline"]:
            p = ev["payload"]
            extra = ""
            if ev["type"] == "REDEEM":
                extra = f" station={p.get('station')} slip={p.get('receipt_no')} box={p.get('box_id')} source={p.get('source')}"
            elif ev["type"] in ("REVOKE", "RESTORE"):
                extra = f" reason={p.get('reason')}"
            elif ev["type"] == "BACKORDER":
                extra = f" bo={p.get('backorder_no')} status={p.get('status')}"
            elif ev["type"] == "ISSUE":
                c = p.get("credential", {})
                extra = f" material={c.get('material')} deadline={c.get('deadline')} bind={c.get('bind_station')}"
            lines.append(f"  #{ev['height']:<4} {ev['ts']} {ev['type']:<10} actor={ev['actor']}{extra}")
        return _emit(res, args, "\n".join(lines))
    if args.chain_action == "blocks":
        for b in chain.blocks():
            print(f"#{b['height']:<4} {b['ts']} {b['type']:<10} {b['actor']:<11} {b['hash'][:12]}")
        return 0
    return 2


def cmd_export(args: argparse.Namespace) -> int:
    home = _home(args)
    if args.chain:
        res = L.export_chain(home)
        return _emit(res, args, _ok(f"链簿匿名导出：{res['export_file']}（高度 {res['height']}，隐私扫描 0 泄漏）"))
    res = L.export_station(home, args.station)
    return _emit(
        res, args,
        _ok(f"{STATION_NAMES[args.station]} 站点导出：{res['export_file']}（隐私扫描 0 泄漏，无姓名/跨期号）"),
    )


def cmd_selfcheck(args: argparse.Namespace) -> int:
    res = SC.run_selfcheck()
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(f"内置自检账套：{res['home']}")
        for item in res["results"]:
            mark = "PASS" if item["ok"] else "FAIL"
            print(f"  [{mark}] {item['check']}" + ("" if item["ok"] else f"  → {item['detail']}"))
        print(f"\n自检结果：{res['passed']}/{res['total']} 通过" + ("" if res["ok"] else f"，失败 {len(res['failed'])} 项"))
    return 0 if res["ok"] else 1


def cmd_web(args: argparse.Namespace) -> int:
    from .web import serve

    serve(_home(args), host=args.host, port=args.port)
    return 0


# ---------------------------------------------------------------------------
# 参数解析
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--home", help="账套目录（默认读 WORKSHOP_HOME 或 ./workshop_data）")
    common.add_argument("--json", action="store_true", help="输出机器可读 JSON")

    parser = argparse.ArgumentParser(prog="workshop.cli", description="学徒工坊 · 本机练习链领料账与柜面程序")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init", parents=[common], help="初始化本机账套与链簿 GENESIS")
    p.add_argument("--period-id", default="P202612")
    p.add_argument("--period-label", default="2026年12月申领期")
    p.add_argument("--period-start", default="2026-12-01T00:00:00+08:00")
    p.add_argument("--period-end", default="2026-12-31T23:59:59+08:00")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("roster", parents=[common], help="本地发行名单（姓名只存 private/）")
    rs = p.add_subparsers(dest="roster_action", required=True)
    pr = rs.add_parser("add", parents=[common]); pr.add_argument("--name", required=True); pr.set_defaults(func=cmd_roster_add)
    pr = rs.add_parser("list", parents=[common]); pr.set_defaults(func=cmd_roster_list)
    pr = rs.add_parser("prepare", parents=[common])
    pr.add_argument("--names-file", required=True)
    pr.add_argument("--material", required=True)
    pr.add_argument("--deadline", required=True)
    pr.add_argument("--bind-station", choices=["A", "B"], default=None)
    pr.add_argument("--offline", action="store_true")
    pr.set_defaults(func=cmd_roster_prepare)

    p = sub.add_parser("issue", parents=[common], help="协会按签发簿生成一张匿名工料券")
    p.add_argument("--material", required=True, choices=["BOARD", "ELEC"])
    p.add_argument("--deadline", required=True)
    p.add_argument("--name", default=None, help="仅写入本地 private 名单，不进链/票/导出")
    p.add_argument("--bind-station", choices=["A", "B"], default=None)
    p.add_argument("--offline", action="store_true")
    p.set_defaults(func=cmd_issue)

    p = sub.add_parser("print-ticket", parents=[common], help="把凭据打印成带独立柜面串号的票")
    p.add_argument("--cred", required=True)
    p.add_argument("--station", required=True, choices=["A", "B"])
    p.set_defaults(func=cmd_print_ticket)

    p = sub.add_parser("revoke", parents=[common], help="协会在链簿有效高度撤销标记")
    p.add_argument("--marker", required=True)
    p.add_argument("--reason", default="演练撤销")
    p.set_defaults(func=cmd_revoke)

    p = sub.add_parser("restore", parents=[common], help="恢复被撤销凭据的发券证据")
    p.add_argument("--marker", required=True)
    p.add_argument("--reason", default="恢复发券证据")
    p.set_defaults(func=cmd_restore)

    p = sub.add_parser("link", parents=[common], help="查看/切换站点联账状态（模拟断网）")
    ls = p.add_subparsers(dest="link_action", required=True)
    pl = ls.add_parser("status", parents=[common]); pl.set_defaults(func=cmd_link)
    pl = ls.add_parser("set", parents=[common])
    pl.add_argument("station", choices=["A", "B"])
    pl.add_argument("state", choices=["online", "offline"])
    pl.set_defaults(func=cmd_link)

    p = sub.add_parser("snapshot", parents=[common], help="为站点刷新签发簿快照")
    p.add_argument("--station", required=True, choices=["A", "B"])
    p.set_defaults(func=cmd_snapshot)

    p = sub.add_parser("slot", parents=[common], help="柜位开关/建立")
    ss = p.add_subparsers(dest="slot_action", required=True)
    ps = ss.add_parser("ensure", parents=[common])
    ps.add_argument("--station", required=True, choices=["A", "B"])
    ps.add_argument("--material", required=True, choices=["BOARD", "ELEC"])
    ps.add_argument("--slot-id", required=True)
    ps.add_argument("--date", required=True)
    ps.add_argument("--closed", action="store_true")
    ps.set_defaults(func=cmd_slot_ensure)
    ps = ss.add_parser("open", parents=[common]); ps.add_argument("--slot-id", required=True); ps.set_defaults(func=cmd_slot_open_close)
    ps = ss.add_parser("close", parents=[common]); ps.add_argument("--slot-id", required=True); ps.set_defaults(func=cmd_slot_open_close)

    p = sub.add_parser("box", parents=[common], help="料盒上架")
    bs = p.add_subparsers(dest="box_action", required=True)
    pb = bs.add_parser("add", parents=[common])
    pb.add_argument("--slot-id", required=True)
    pb.add_argument("--box-id", required=True)
    pb.set_defaults(func=cmd_box_add)

    p = sub.add_parser("stock", parents=[common], help="库管调整某站某类当天当班库存")
    stp = p.add_subparsers(dest="stock_action", required=True)
    ps = stp.add_parser("set", parents=[common])
    ps.add_argument("--station", required=True, choices=["A", "B"])
    ps.add_argument("--material", required=True, choices=["BOARD", "ELEC"])
    ps.add_argument("--date", required=True)
    ps.add_argument("--ready-count", type=int, required=True)
    ps.set_defaults(func=cmd_stock_set)

    p = sub.add_parser("cabinet", parents=[common], help="查看柜位/料盒实况")
    cs = p.add_subparsers(dest="cabinet_action", required=True)
    pc = cs.add_parser("status", parents=[common]); pc.add_argument("--station", choices=["A", "B"], default=None); pc.set_defaults(func=cmd_cabinet_status)

    p = sub.add_parser("redeem", parents=[common], help="柜员从站点入口核验资格并登记一次交料")
    p.add_argument("--station", required=True, choices=["A", "B"])
    p.add_argument("--cred", required=True)
    p.add_argument("--box-id", default=None)
    p.add_argument("--request-id", default=None, help="来单号；同号重输幂等返回原回条")
    p.add_argument("--print-sn", default=None)
    p.set_defaults(func=cmd_redeem)

    p = sub.add_parser("backorder", parents=[common], help="资格有效但无盒时登记可追欠料状态")
    p.add_argument("--station", required=True, choices=["A", "B"])
    p.add_argument("--cred", required=True)
    p.set_defaults(func=cmd_backorder)

    p = sub.add_parser("defer", parents=[common], help="断网站对通用票做待联账受理（不交料）")
    p.add_argument("--station", required=True, choices=["A", "B"])
    p.add_argument("--cred", required=True)
    p.add_argument("--request-id", default=None)
    p.set_defaults(func=cmd_defer)

    p = sub.add_parser("receipt", parents=[common], help="凭柜面领料号/欠料单号查询")
    rs = p.add_subparsers(dest="receipt_action", required=True)
    pr = rs.add_parser("query", parents=[common]); pr.add_argument("--slip", required=True); pr.set_defaults(func=cmd_receipt_query)

    p = sub.add_parser("sync", parents=[common], help="站点恢复联账后上传离线交料/收口受理单")
    p.add_argument("--station", required=True, choices=["A", "B"])
    p.set_defaults(func=cmd_sync)

    p = sub.add_parser("reconcile", parents=[common], help="按本期标记对账：每个标记兑了几回")
    p.add_argument("--period", default=None)
    p.set_defaults(func=cmd_reconcile)

    p = sub.add_parser("chain", parents=[common], help="链簿校验与标记时间线")
    cs2 = p.add_subparsers(dest="chain_action", required=True)
    pc = cs2.add_parser("verify", parents=[common]); pc.set_defaults(func=cmd_chain)
    pc = cs2.add_parser("blocks", parents=[common]); pc.set_defaults(func=cmd_chain)
    pc = cs2.add_parser("marker", parents=[common]); pc.add_argument("--marker", required=True); pc.set_defaults(func=cmd_chain)

    p = sub.add_parser("export", parents=[common], help="隐私安全导出（站点或链簿）")
    p.add_argument("--station", choices=["A", "B"], default=None)
    p.add_argument("--chain", action="store_true")
    p.set_defaults(func=cmd_export)

    p = sub.add_parser("selfcheck", parents=[common], help="在临时账套运行内置保证测试")
    p.set_defaults(func=cmd_selfcheck)

    p = sub.add_parser("web", parents=[common], help="启动本机柜面网页（127.0.0.1）")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    p.set_defaults(func=cmd_web)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except WorkshopError as exc:
        print(f"✗ 柜面拒绝 [{exc.code}] {exc.message}", file=sys.stderr)
        if getattr(args, "json", False):
            print(json.dumps({"ok": False, "code": exc.code, "message": exc.message, "details": exc.details}, ensure_ascii=False, indent=2), file=sys.stderr)
        return 3
    except KeyboardInterrupt:
        print("\n已中断。", file=sys.stderr)
        return 130
    except Exception as exc:  # noqa: BLE001 - CLI 边界统一兜底
        print(f"内部错误：{type(exc).__name__}: {exc}", file=sys.stderr)
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
