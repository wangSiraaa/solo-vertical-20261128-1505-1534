"""领料账业务层：协会签发/撤销、柜员柜面交料、离线续办、恢复联账对账。

信任边界（本机练习）：
- chain/blocks.jsonl 是只追加的“签发簿/链簿”，记录 ISSUE/REVOKE/RESTORE/REDEEM/BACKORDER；
- stations/<站>/ 是站点自己的柜账：回条、离线 journal、待联账登记、柜门事件；
- private/roster_map.json 是唯一允许出现姓名的地方，只用于本地制备演练材料；
- 导出与链上数据经过隐私扫描，不得含姓名或跨期统一识别号。
"""
from __future__ import annotations

import json
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

from . import inventory as inv
from .chain import Chain, marker_phase
from .credentials import (
    build_credential,
    load_credential_file,
    next_print_sn,
    render_printed_ticket,
    verify_credential,
)
from .util import (
    ACTOR_FOR_STATION,
    STATION_NAMES,
    Home,
    WorkshopError,
    append_jsonl,
    atomic_write_json,
    atomic_write_text,
    gen_id,
    now_dt,
    now_iso,
    parse_iso,
    read_json,
    read_jsonl,
    today_str,
    verify_signature,
)

DEFAULT_PERIOD = {
    "id": "P202612",
    "label": "2026年12月申领期",
    "start": "2026-12-01T00:00:00+08:00",
    "end": "2026-12-31T23:59:59+08:00",
}


# ---------------------------------------------------------------------------
# 初始化与基础读写
# ---------------------------------------------------------------------------

def init_home(
    home: Home,
    *,
    period: dict[str, str] | None = None,
    force: bool = False,
) -> dict[str, Any]:
    if force and home.root.exists():
        # 演示/自测需要干净账套时由调用方先删目录；这里不做隐式删除。
        pass
    home.ensure_dirs()
    for actor in ("association", "station_A", "station_B", "keeper"):
        Chain(home).ensure_key(actor)
    inv.load_catalog(home)
    if not home.inventory_file.exists():
        inv.save_inventory(home, {"slots": []})
    if not home.network_file.exists():
        atomic_write_json(home.network_file, {"A": "online", "B": "online"})
    if not home.counters_file.exists():
        atomic_write_json(home.counters_file, {})
    chain = Chain(home)
    if not chain.blocks():
        chain.append(
            "GENESIS",
            "association",
            {
                "period": period or dict(DEFAULT_PERIOD),
                "catalog_version": 1,
                "principle": "anonymous_period_marker_only; no names; no cross-period id",
            },
            ts=(period or DEFAULT_PERIOD)["start"],
        )
    result = {"home": str(home.root), "height": chain.verify().height, "keys": sorted(p.name for p in home.keys_dir.glob("*.key"))}
    return result


def active_period(home: Home) -> dict[str, str]:
    blocks = read_jsonl(home.chain_blocks)
    for b in blocks:
        if b.get("type") == "GENESIS":
            return b["payload"]["period"]
    raise WorkshopError("E_NOT_INIT", "账套尚未 init（缺少 GENESIS 期次）")


def load_network(home: Home) -> dict[str, str]:
    return read_json(home.network_file, default={"A": "online", "B": "online"})


def save_network(home: Home, net: dict[str, str]) -> None:
    atomic_write_json(home.network_file, net)


def set_link(home: Home, station: str, state: str) -> dict[str, Any]:
    if station not in STATION_NAMES:
        raise WorkshopError("E_BAD_STATION", f"未知站点 {station}（只支持 A/B）")
    if state not in ("online", "offline"):
        raise WorkshopError("E_BAD_LINK_STATE", "链路状态只能是 online/offline")
    net = load_network(home)
    net[station] = state
    save_network(home, net)
    snapshot_height = None
    if state == "offline":
        # 断网前把当前签发簿快照交给站点（离线核验的依据）。
        blocks = Chain(home).blocks()
        from .util import write_jsonl

        write_jsonl(home.station_snapshot(station), blocks)
        snapshot_height = len(blocks)
    return {"station": station, "station_name": STATION_NAMES[station], "link": state, "snapshot_height": snapshot_height}


def take_snapshot(home: Home, station: str) -> dict[str, Any]:
    blocks = Chain(home).blocks()
    from .util import write_jsonl

    write_jsonl(home.station_snapshot(station), blocks)
    return {"station": station, "snapshot_height": len(blocks)}


# ---------------------------------------------------------------------------
# 本地发行名单（仅 private/，绝不入链/导出）
# ---------------------------------------------------------------------------

def _roster_entries(home: Home) -> list[dict[str, Any]]:
    return read_json(home.roster_map, default=[])


def roster_add(home: Home, name: str) -> dict[str, Any]:
    entries = _roster_entries(home)
    if any(e.get("name") == name and e.get("marker") is None for e in entries):
        return {"name": name, "duplicate": True}
    entry = {"name": name, "marker": None, "material": None, "cred_file": None, "added_ts": now_iso()}
    entries.append(entry)
    atomic_write_json(home.roster_map, entries)
    return entry


def roster_list(home: Home) -> list[dict[str, Any]]:
    return _roster_entries(home)


def roster_names(home: Home) -> list[str]:
    return [e.get("name", "") for e in _roster_entries(home) if e.get("name")]


def roster_prepare(
    home: Home,
    names_file: Path,
    *,
    material: str,
    deadline: str,
    bind_station: str | None = None,
    offline: bool = False,
) -> list[dict[str, Any]]:
    """用本地发行名单批量制备演练材料（名字只写进 private 名单与 drill_pack 本地文件）。"""
    names = [ln.strip() for ln in Path(names_file).read_text(encoding="utf-8").splitlines() if ln.strip()]
    if not names:
        raise WorkshopError("E_EMPTY_ROSTER", f"名单文件 {names_file} 没有名字")
    results = []
    for idx, name in enumerate(names, 1):
        issued = issue_credential(
            home,
            material=material,
            deadline=deadline,
            name=name,
            bind_station=bind_station,
            offline=offline,
        )
        pack_path = home.drill_pack_dir / f"{idx:02d}-{name}.cred.json"
        atomic_write_json(pack_path, issued["credential"])
        results.append({"name": name, "marker": issued["marker"], "pack": str(pack_path)})
    return results


# ---------------------------------------------------------------------------
# 协会签发 / 撤销 / 恢复
# ---------------------------------------------------------------------------

def issue_credential(
    home: Home,
    *,
    material: str,
    deadline: str,
    name: str | None = None,
    bind_station: str | None = None,
    offline: bool = False,
) -> dict[str, Any]:
    period = active_period(home)
    if material not in inv.load_catalog(home)["materials"]:
        raise WorkshopError("E_UNKNOWN_MATERIAL", f"料类 {material} 不在料目表")
    # 截止时间必须可解析且在期次内/之后都行，但必须晚于当前演练时钟。
    try:
        dl = parse_iso(deadline)
    except Exception as exc:
        raise WorkshopError("E_BAD_DEADLINE", f"截止时间格式无法解析：{deadline}") from exc
    if dl <= now_dt():
        raise WorkshopError("E_DEADLINE_PASSED", "截止时间早于当前演练时间，不能签发")
    if offline and not bind_station:
        raise WorkshopError("E_OFFLINE_NEEDS_BIND", "离线券必须预先绑定领用站（--bind-station A/B）")
    if bind_station is not None and bind_station not in STATION_NAMES:
        raise WorkshopError("E_BAD_STATION", f"绑定站点只能是 A/B，收到 {bind_station}")

    period_num = period["id"].lstrip("P")
    marker = gen_id(f"MK-{period_num}", 4)
    # 极小概率碰撞时重试。
    chain = Chain(home)
    if marker in chain.fold_markers():
        marker = gen_id(f"MK-{period_num}", 4)

    material_name = inv.material_name(home, material)
    cred = build_credential(
        home=home,
        marker=marker,
        period_id=period["id"],
        period_label=period["label"],
        material=material,
        material_name=material_name,
        deadline=deadline,
        bind_station=bind_station,
        offline=offline,
    )
    block = chain.append("ISSUE", "association", {"credential": cred})
    cred_path = home.tickets_dir / f"{marker}.cred.json"
    atomic_write_json(cred_path, cred)

    entries = _roster_entries(home)
    if name:
        entries.append(
            {
                "name": name,
                "marker": marker,
                "material": material,
                "cred_file": str(cred_path),
                "bind_station": bind_station,
                "offline": offline,
                "issued_height": block["height"],
                "issued_ts": block["ts"],
            }
        )
        atomic_write_json(home.roster_map, entries)
    return {
        "marker": marker,
        "credential": cred,
        "cred_file": str(cred_path),
        "issue_height": block["height"],
        "issue_hash": block["hash"],
        "name_registered": bool(name),
    }


def _marker_state_or_raise(home: Home, marker: str) -> dict[str, Any]:
    st = Chain(home).fold_markers().get(marker)
    if st is None:
        raise WorkshopError("E_NO_MARKER", f"签发簿中查无标记 {marker}")
    return st


def revoke_marker(home: Home, marker: str, reason: str = "演练撤销") -> dict[str, Any]:
    st = _marker_state_or_raise(home, marker)
    block = Chain(home).append(
        "REVOKE",
        "association",
        {
            "marker": marker,
            "reason": reason,
            "effective_height": None,  # 区块自身高度即“有效高度”，见 block.height
            "had_redemption_before_revoke": bool(st["redemptions"]),
        },
    )
    return {"marker": marker, "revoke_height": block["height"], "ts": block["ts"], "preserved_redemptions": len(st["redemptions"])}


def restore_marker(home: Home, marker: str, reason: str = "恢复发券证据") -> dict[str, Any]:
    st = _marker_state_or_raise(home, marker)
    if not st["revoked"]:
        raise WorkshopError("E_NOT_REVOKED", f"标记 {marker} 当前并非撤销状态，无需恢复")
    block = Chain(home).append("RESTORE", "association", {"marker": marker, "reason": reason})
    return {"marker": marker, "restore_height": block["height"], "ts": block["ts"]}


def print_ticket(home: Home, cred_path: str, station: str) -> dict[str, Any]:
    if station not in STATION_NAMES:
        raise WorkshopError("E_BAD_STATION", f"打印站点只能是 A/B，收到 {station}")
    cred = load_credential_file(cred_path)
    verify_credential(home, cred)
    date_str = today_str()
    sn = next_print_sn(home, station, date_str)
    path = render_printed_ticket(home, cred, station=station, print_sn=sn, date_str=date_str)
    return {"print_sn": sn, "marker": cred["marker"], "ticket_file": str(path)}


# ---------------------------------------------------------------------------
# 回条 / 计数器 / 站点状态
# ---------------------------------------------------------------------------

def _next_seq(home: Home, key: str) -> int:
    counters = read_json(home.counters_file, default={})
    seq = int(counters.get(key, 0)) + 1
    counters[key] = seq
    atomic_write_json(home.counters_file, counters)
    return seq


def _slip_no(home: Home, station: str) -> str:
    d = today_str().replace("-", "")
    return f"SLIP-{station}-{d}-{_next_seq(home, f'slip_seq_{station}_{today_str()}'):04d}"


def _bo_no(home: Home, station: str) -> str:
    d = today_str().replace("-", "")
    return f"BO-{station}-{d}-{_next_seq(home, f'bo_seq_{station}_{today_str()}'):04d}"


def _station_state(home: Home, station: str) -> dict[str, Any]:
    return read_json(home.station_state(station), default={"seen_requests": {}})


def _save_station_state(home: Home, station: str, state: dict[str, Any]) -> None:
    atomic_write_json(home.station_state(station), state)


def _find_receipt(home: Home, slip_no: str) -> dict[str, Any] | None:
    for station in ("A", "B"):
        for rec in read_jsonl(home.station_receipts(station)):
            if rec.get("slip_no") == slip_no:
                return rec
    return None


def render_receipt_text(rec: dict[str, Any], phase: str | None = None) -> str:
    lines = [
        "============================================================",
        " 学徒工坊 · 练习链领料柜 · 柜面回条（合成演练）",
        "------------------------------------------------------------",
        f" 柜面领料号 SLIP   : {rec['slip_no']}",
        f" 办理站点 STATION  : {rec.get('station_name', rec['station'])}（{rec['station']}）",
        f" 交接时间 TIME     : {rec['ts_handover']}",
        f" 料类 MATERIAL     : {rec.get('material')} {rec.get('material_name', '')}",
        f" 料盒编号 BOX      : {rec.get('box_id')}（柜位 {rec.get('slot_id')}）",
        f" 本期标记 MARKER   : {rec['marker']}",
        f" 来单请求号 REQ    : {rec.get('request_id')}",
        f" 办理模式 MODE     : {rec.get('mode')}",
    ]
    if rec.get("print_sn"):
        lines.append(f" 柜面串号 PRINT_SN: {rec['print_sn']}")
    if rec.get("chain_height"):
        lines.append(f" 链簿高度 HEIGHT   : #{rec['chain_height']}  hash={rec.get('chain_hash', '')[:16]}…")
    else:
        lines.append(" 链簿状态 CHAIN    : 本站离线已交料，事件在本地待联账上传")
    if phase:
        lines.append(f" 标记消耗状态      : {phase}")
    lines += [
        "------------------------------------------------------------",
        " 查询方式：workshop.cli receipt query --slip " + rec["slip_no"],
        " 隐私声明：本回条不含姓名、不含跨期统一识别号；MARKER 仅本期有效。",
        "============================================================",
    ]
    return "\n".join(lines) + "\n"


def _write_receipt_files(home: Home, rec: dict[str, Any], phase: str | None = None) -> Path:
    text = render_receipt_text(rec, phase)
    path = home.receipts_dir / f"{rec['slip_no']}.txt"
    atomic_write_text(path, text)
    return path


# ---------------------------------------------------------------------------
# 柜员核心动作：核验签发簿资格 → 登记一次交料 → 划盒 → 回条
# ---------------------------------------------------------------------------

def _verify_against_canonical_book(home: Home, cred: dict[str, Any]) -> dict[str, Any]:
    """在线/联账路径：凭据必须能在链簿 ISSUE 块中找到（签发簿实际生成）。"""
    chain = Chain(home)
    result = chain.verify()
    if not result.ok:
        raise WorkshopError("E_CHAIN_BROKEN", "链簿校验未通过，拒绝柜面业务：" + "；".join(result.errors[:3]))
    markers = chain.fold_markers()
    st = markers.get(cred["marker"])
    if st is None:
        raise WorkshopError("E_NOT_IN_BOOK", "签发簿中查无该标记：站点不能凭自报的有效票交料")
    issue_block = next(
        (b for b in chain.blocks() if b.get("type") == "ISSUE" and (b["payload"].get("credential") or {}).get("sig") == cred.get("sig")),
        None,
    )
    if issue_block is None:
        raise WorkshopError("E_ISSUE_NOT_FOUND", "链簿中找不到与凭据签认一致的 ISSUE 块")
    return st


def _verify_against_snapshot(home: Home, station: str, cred: dict[str, Any]) -> dict[str, Any]:
    """离线路径：只用断网前领到的签发簿快照 + 本站柜账，不读主链。"""
    snap_path = home.station_snapshot(station)
    if not snap_path.exists():
        raise WorkshopError(
            "E_NO_SNAPSHOT",
            f"{STATION_NAMES[station]} 没有断网前的签发簿快照，无法离线核验资格",
        )
    blocks = read_jsonl(snap_path)
    # 校验快照自身哈希链与签认。
    errors: list[str] = []
    for i, b in enumerate(blocks):
        body = {k: b[k] for k in ("height", "prev_hash", "ts", "type", "actor", "payload")}
        from .util import GENESIS_PREV_HASH, hash_canonical, verify_signature

        if hash_canonical(body) != b.get("hash"):
            errors.append(f"快照高度 {b.get('height')} 哈希不符")
        expected_prev = blocks[i - 1]["hash"] if i > 0 else GENESIS_PREV_HASH
        if b.get("prev_hash") != expected_prev:
            errors.append(f"快照高度 {b.get('height')} 断链")
        key_path = home.key_file(b.get("actor", ""))
        if key_path.exists() and not verify_signature(key_path.read_text().strip(), body, b.get("sig", "")):
            errors.append(f"快照高度 {b.get('height')} 签认无效")
    if errors:
        raise WorkshopError("E_SNAPSHOT_BROKEN", "离线签发簿快照不可信：" + "；".join(errors[:3]))
    issue_block = next(
        (b for b in blocks if b.get("type") == "ISSUE" and (b["payload"].get("credential") or {}).get("sig") == cred.get("sig")),
        None,
    )
    if issue_block is None:
        raise WorkshopError(
            "E_NOT_IN_SNAPSHOT",
            "断网前签发簿快照中没有这张券：离线站点只受理断网前已制备、且绑定本站的离线券",
        )
    # 折叠快照得到该标记在断网时刻的状态。
    from .chain import Chain as _Chain

    st = _Chain(home).fold_markers(blocks).get(cred["marker"])
    if st is None:
        raise WorkshopError("E_NOT_IN_SNAPSHOT", "快照折叠后查无该标记")
    return st


def redeem(
    home: Home,
    *,
    station: str,
    cred_path: str,
    box_id: str | None = None,
    request_id: str | None = None,
    print_sn: str | None = None,
) -> dict[str, Any]:
    if station not in STATION_NAMES:
        raise WorkshopError("E_BAD_STATION", f"领料入口站点只能是 A/B，收到 {station}")
    cred = load_credential_file(cred_path)
    verify_credential(home, cred)  # 协会本地签认先过
    marker = cred["marker"]
    ts = now_iso()
    date_str = today_str()

    period = active_period(home)
    if cred.get("period") != period["id"]:
        raise WorkshopError(
            "E_PERIOD_MISMATCH",
            f"券期次 {cred.get('period')} 与当前申领期 {period['id']} 不一致（换期次请库管重建账套/期次）",
        )
    if parse_iso(cred["deadline"]) <= now_dt():
        raise WorkshopError("E_DEADLINE", f"该券已于 {cred['deadline']} 截止，柜面不予兑领")

    req_id = request_id or gen_id("REQ", 5)
    st_state = _station_state(home, station)
    # 1) 同一来单重输：幂等返回原回条，绝不再次交料。
    old_slip = st_state.get("seen_requests", {}).get(req_id)
    if old_slip:
        old_rec = _find_receipt(home, old_slip)
        if old_rec:
            return {"ok": True, "idempotent_replay": True, "receipt": old_rec, "message": "同一来单重复提交，返回原回条，未再交料"}

    net = load_network(home)
    offline = net.get(station) == "offline"

    if offline:
        return _redeem_offline(
            home, station=station, cred=cred, marker=marker, req_id=req_id,
            box_id=box_id, print_sn=print_sn, ts=ts, date_str=date_str,
            st_state=st_state,
        )
    return _redeem_online(
        home, station=station, cred=cred, marker=marker, req_id=req_id,
        box_id=box_id, print_sn=print_sn, ts=ts, date_str=date_str,
        st_state=st_state,
    )


def _common_prechecks(home, station, cred, marker, *, book_state, offline: bool) -> None:
    """撤销 / 已兑 / 站绑 三类硬拒绝（无论在线离线都先过）。"""
    if book_state.get("revoked"):
        ev = (book_state.get("revoke_events") or [{}])[-1]
        raise WorkshopError(
            "E_REVOKED",
            f"标记 {marker} 已在链簿有效高度 #{ev.get('height')} 被协会撤销（{ev.get('ts')}）；"
            "即使柜里有料也不得交料。撤销前已交料的记录仍保留在链簿与回条中。",
            details={"revoke_height": ev.get("height")},
        )
    if book_state.get("redemptions"):
        r = book_state["redemptions"][0]
        raise WorkshopError(
            "E_ALREADY_REDEEMED",
            f"标记 {marker} 本期已兑过：回条 {r.get('receipt_no')}（{r.get('station_name') or r.get('station')}，"
            f"链高度 #{r.get('height')}）。一张匿名券本期只能交一盒。",
            details={"receipt_no": r.get("receipt_no")},
        )
    bound = cred.get("bind_station")
    if bound and bound != station:
        raise WorkshopError(
            "E_BINDING_MISMATCH",
            f"这张券预先绑定 {STATION_NAMES.get(bound, bound)}，不是 {STATION_NAMES[station]} 的领料入口；"
            f"{STATION_NAMES[station]} 不得凭它交料。请回绑定站点办理，或在两站联账后由协会/库管走换站续办。",
            details={"bind_station": bound, "station": station},
        )


def _redeem_online(
    home: Home, *, station: str, cred: dict[str, Any], marker: str, req_id: str,
    box_id: str | None, print_sn: str | None, ts: str, date_str: str, st_state: dict[str, Any],
) -> dict[str, Any]:
    book_state = _verify_against_canonical_book(home, cred)
    _common_prechecks(home, station, cred, marker, book_state=book_state, offline=False)

    slot, box = inv.pick_ready_box(
        home, station=station, material=cred["material"], date_str=date_str, box_id=box_id
    )
    slip = _slip_no(home, station)
    rec = {
        "slip_no": slip,
        "station": station,
        "station_name": STATION_NAMES[station],
        "ts_handover": ts,
        "marker": marker,
        "period": cred["period"],
        "material": cred["material"],
        "material_name": cred.get("material_name", ""),
        "slot_id": slot["slot_id"],
        "box_id": box["box_id"],
        "request_id": req_id,
        "print_sn": print_sn,
        "mode": "ONLINE",
        "cred_sig": cred.get("sig"),
    }
    # 先划盒（实物交接），再上链登记；链块携带回条号与盒号。
    inv.dispense_box(
        home, station=station, slot=slot, box=box, receipt_no=slip, marker=marker, ts=ts
    )
    block = Chain(home).append(
        "REDEEM",
        ACTOR_FOR_STATION[station],
        {
            "marker": marker,
            "period": cred["period"],
            "material": cred["material"],
            "station": station,
            "station_name": STATION_NAMES[station],
            "receipt_no": slip,
            "request_id": req_id,
            "slot_id": slot["slot_id"],
            "box_id": box["box_id"],
            "ts_handover": ts,
            "source": "online",
            "print_sn": print_sn,
        },
        ts=ts,
    )
    rec["chain_height"] = block["height"]
    rec["chain_hash"] = block["hash"]
    append_jsonl(home.station_receipts(station), rec)
    receipt_path = _write_receipt_files(home, rec, phase="CONSUMED")
    st_state.setdefault("seen_requests", {})[req_id] = slip
    _save_station_state(home, station, st_state)
    return {
        "ok": True,
        "idempotent_replay": False,
        "mode": "online",
        "receipt": rec,
        "receipt_file": str(receipt_path),
        "chain_height": block["height"],
        "chain_hash": block["hash"],
        "box_event": "BOX_DISPENSED",
        "message": f"{STATION_NAMES[station]} 已从柜位 {slot['slot_id']} 实际划走 {box['box_id']}（{cred['material']}）",
    }


def _redeem_offline(
    home: Home, *, station: str, cred: dict[str, Any], marker: str, req_id: str,
    box_id: str | None, print_sn: str | None, ts: str, date_str: str, st_state: dict[str, Any],
) -> dict[str, Any]:
    # 离线站点只受理“断网前已制备 + 预先绑定本站 + 离线标志”的券。
    if not cred.get("offline") or cred.get("bind_station") != station:
        raise WorkshopError(
            "E_OFFLINE_GENERIC",
            f"{STATION_NAMES[station]} 当前断网：通用券无法核验他站是否已兑，不能直接交料。"
            "续办方式二选一：① 使用预先绑定本站的离线券（断网前已制备）；"
            "② 先做待联账受理（defer），或持票到仍能联账的站点办理。",
        )
    book_state = _verify_against_snapshot(home, station, cred)
    _common_prechecks(home, station, cred, marker, book_state=book_state, offline=True)

    # 本站本地 journal 再兜一次（同一标记在本站已离线交过）。
    for ev in read_jsonl(home.station_journal(station)):
        if ev.get("kind") == "LOCAL_REDEEM" and ev.get("marker") == marker:
            old = _find_receipt(home, ev["receipt_no"])
            if old:
                return {
                    "ok": True,
                    "idempotent_replay": True,
                    "mode": "offline_local",
                    "receipt": old,
                    "message": "该标记已在本站离线交料并登记，返回原离线回条，未再划盒",
                }

    slot, box = inv.pick_ready_box(
        home, station=station, material=cred["material"], date_str=date_str, box_id=box_id
    )
    slip = _slip_no(home, station)
    rec = {
        "slip_no": slip,
        "station": station,
        "station_name": STATION_NAMES[station],
        "ts_handover": ts,
        "marker": marker,
        "period": cred["period"],
        "material": cred["material"],
        "material_name": cred.get("material_name", ""),
        "slot_id": slot["slot_id"],
        "box_id": box["box_id"],
        "request_id": req_id,
        "print_sn": print_sn,
        "mode": "OFFLINE_LOCAL",
        "cred_sig": cred.get("sig"),
        "chain_height": None,
        "chain_hash": None,
    }
    inv.dispense_box(
        home, station=station, slot=slot, box=box, receipt_no=slip, marker=marker, ts=ts
    )
    event_id = gen_id(f"EVT-{station}", 5)
    event_body = {
        "event_id": event_id,
        "kind": "LOCAL_REDEEM",
        "station": station,
        "marker": marker,
        "period": cred["period"],
        "material": cred["material"],
        "receipt_no": slip,
        "request_id": req_id,
        "slot_id": slot["slot_id"],
        "box_id": box["box_id"],
        "ts_handover": ts,
        "print_sn": print_sn,
        "cred_sig": cred.get("sig"),
        "snapshot_height": book_state.get("issue_height"),
    }
    key = Chain(home).key_for(ACTOR_FOR_STATION[station])
    event = dict(event_body)
    event["sig"] = sign_body_local(key, event_body)
    append_jsonl(home.station_journal(station), event)
    append_jsonl(home.station_receipts(station), rec)
    receipt_path = _write_receipt_files(home, rec, phase="OFFLINE_PENDING_SYNC")
    st_state.setdefault("seen_requests", {})[req_id] = slip
    _save_station_state(home, station, st_state)
    return {
        "ok": True,
        "idempotent_replay": False,
        "mode": "offline",
        "receipt": rec,
        "receipt_file": str(receipt_path),
        "offline_event_id": event_id,
        "chain_height": None,
        "box_event": "BOX_DISPENSED_OFFLINE",
        "message": f"{STATION_NAMES[station]} 断网离线核兑成功：已从柜位 {slot['slot_id']} 划走 {box['box_id']}；"
        f"回条 {slip} 已出，交料事件 {event_id} 待恢复联账后上传",
    }


def sign_body_local(key_hex: str, body: dict[str, Any]) -> str:
    from .util import sign_body

    return sign_body(key_hex, body)


# ---------------------------------------------------------------------------
# 欠料登记 / 待联账受理
# ---------------------------------------------------------------------------

def register_backorder(home: Home, *, station: str, cred_path: str) -> dict[str, Any]:
    if station not in STATION_NAMES:
        raise WorkshopError("E_BAD_STATION", f"站点只能是 A/B，收到 {station}")
    cred = load_credential_file(cred_path)
    verify_credential(home, cred)
    period = active_period(home)
    if cred.get("period") != period["id"]:
        raise WorkshopError("E_PERIOD_MISMATCH", "券期次与当前申领期不一致")
    if parse_iso(cred["deadline"]) <= now_dt():
        raise WorkshopError("E_DEADLINE", "该券已截止")
    st = _verify_against_canonical_book(home, cred)
    if st.get("revoked"):
        raise WorkshopError("E_REVOKED", f"标记 {cred['marker']} 已撤销，不能登记欠料")
    if st.get("redemptions"):
        r = st["redemptions"][0]
        raise WorkshopError("E_ALREADY_REDEEMED", f"该标记已凭回条 {r.get('receipt_no')} 交料，无需欠料")
    bound = cred.get("bind_station")
    if bound and bound != station:
        raise WorkshopError("E_BINDING_MISMATCH", f"券绑定 {STATION_NAMES[bound]}，{STATION_NAMES[station]} 不能登记")

    # 同一标记已有未结欠料单则幂等返回。
    existing = next((b for b in st["backorders"] if b.get("status") == "WAIT_STOCK" and b.get("station") == station), None)
    if existing:
        return {"ok": True, "idempotent": True, "backorder_no": existing["backorder_no"], "message": "该标记已有可追欠料单"}

    # 若其实有盒，提示直接兑。
    try:
        slot, box = inv.pick_ready_box(
            home, station=station, material=cred["material"], date_str=today_str(), box_id=None
        )
        has_box = True
        box_hint = box["box_id"]
    except WorkshopError as exc:
        if exc.code in ("E_NO_BOX", "E_SLOT_CLOSED"):
            has_box = False
            box_hint = None
        else:
            raise
    if has_box:
        raise WorkshopError(
            "E_STOCK_AVAILABLE",
            f"{STATION_NAMES[station]} 现有可用料盒 {box_hint}，请直接走 redeem 交料，不要登记欠料",
        )

    bo_no = _bo_no(home, station)
    ts = now_iso()
    rec = {
        "backorder_no": bo_no,
        "station": station,
        "station_name": STATION_NAMES[station],
        "marker": cred["marker"],
        "period": cred["period"],
        "material": cred["material"],
        "material_name": cred.get("material_name", ""),
        "status": "WAIT_STOCK",
        "reason": "当班柜位无可用料盒（库管已把当班库存调为 0）",
        "created_ts": ts,
        "trace": [{"ts": ts, "by": f"station_{station}", "event": "BACKORDER_OPEN"}],
    }
    append_jsonl(home.station_dir(station) / "backorders.jsonl", rec)
    block = Chain(home).append(
        "BACKORDER",
        ACTOR_FOR_STATION[station],
        {
            "marker": cred["marker"],
            "period": cred["period"],
            "material": cred["material"],
            "station": station,
            "backorder_no": bo_no,
            "status": "WAIT_STOCK",
            "reason": rec["reason"],
            "ts": ts,
        },
        ts=ts,
    )
    rec["chain_height"] = block["height"]
    text = f"""============================================================
 学徒工坊 · 练习链领料柜 · 欠料登记单（可追状态）
------------------------------------------------------------
 欠料单号 BO         : {bo_no}
 站点                : {STATION_NAMES[station]}（{station}）
 本期标记 MARKER     : {cred['marker']}（资格仍可在链簿查证）
 料类                : {cred['material']} {cred.get('material_name','')}
 当前状态            : WAIT_STOCK 欠料待补（尚未交料，标记未消耗）
 链簿高度            : #{block['height']}
 后续                : 库管补盒/重开柜位后，凭同一凭据在本站 redeem 即可交料；
                      本单与最终回条通过同一 MARKER 串联，全程可追。
 隐私声明            : 无姓名、无跨期识别号。
============================================================
"""
    atomic_write_text(home.backorders_dir / f"{bo_no}.txt", text)
    return {"ok": True, "backorder": rec, "backorder_file": str(home.backorders_dir / f"{bo_no}.txt")}


def defer_intake(home: Home, *, station: str, cred_path: str, request_id: str | None = None) -> dict[str, Any]:
    """断网站点对通用票的“待联账受理”：只登记到柜，不划盒、不承诺交料。"""
    cred = load_credential_file(cred_path)
    verify_credential(home, cred)
    marker = cred["marker"]
    req_id = request_id or gen_id("REQ", 5)
    net = load_network(home)
    offline = net.get(station) == "offline"
    if offline:
        st = _verify_against_snapshot(home, station, cred)
    else:
        st = _verify_against_canonical_book(home, cred)
    if st.get("revoked"):
        raise WorkshopError("E_REVOKED", f"标记 {marker} 已撤销，不予受理")
    if st.get("redemptions"):
        r = st["redemptions"][0]
        raise WorkshopError("E_ALREADY_REDEEMED", f"该标记已在 {r.get('station_name')} 兑过（{r.get('receipt_no')}）")
    defer_id = gen_id("DEF", 5)
    rec = {
        "defer_id": defer_id,
        "station": station,
        "marker": marker,
        "request_id": req_id,
        "cred_sig": cred.get("sig"),
        "ts": now_iso(),
        "link_at_intake": "offline" if offline else "online",
        "status": "WAIT_LINK",
        "note": "缺联账：已登记到柜但未交料；恢复联账后按链簿真实消耗续办",
    }
    append_jsonl(home.station_deferred(station), rec)
    return {"ok": True, "defer": rec, "message": f"{STATION_NAMES[station]} 已做待联账受理 {defer_id}，未划盒"}


# ---------------------------------------------------------------------------
# 恢复联系后的上传与对账
# ---------------------------------------------------------------------------

def _sync_state(home: Home, station: str) -> dict[str, Any]:
    return read_json(home.sync_state_file(station), default={"events": {}, "deferred": {}})


def _save_sync_state(home: Home, station: str, state: dict[str, Any]) -> None:
    atomic_write_json(home.sync_state_file(station), state)


def sync_station(home: Home, station: str) -> dict[str, Any]:
    if station not in STATION_NAMES:
        raise WorkshopError("E_BAD_STATION", f"站点只能是 A/B，收到 {station}")
    net = load_network(home)
    if net.get(station) != "online":
        raise WorkshopError("E_STILL_OFFLINE", f"{STATION_NAMES[station]} 仍标记为断线，先 link set {station} online 再同步")

    chain = Chain(home)
    verify = chain.verify()
    if not verify.ok:
        raise WorkshopError("E_CHAIN_BROKEN", "主链校验失败，拒绝同步：" + "；".join(verify.errors[:3]))
    markers = chain.fold_markers()
    ss = _sync_state(home, station)

    uploaded: list[dict[str, Any]] = []
    conflict: list[dict[str, Any]] = []
    already = 0
    bad_sig = 0
    station_key = chain.key_for(ACTOR_FOR_STATION[station])

    for ev in read_jsonl(home.station_journal(station)):
        if ev.get("kind") != "LOCAL_REDEEM":
            continue
        eid = ev["event_id"]
        prior = ss.get("events", {}).get(eid)
        if prior and prior.get("status") == "SYNCED":
            already += 1
            continue
        body = {k: v for k, v in ev.items() if k != "sig"}
        if not verify_signature(station_key, body, ev.get("sig", "")):
            bad_sig += 1
            continue
        marker = ev["marker"]
        mst = markers.get(marker)
        existing = list(mst["redemptions"]) if mst else []
        same_event = next((r for r in existing if r.get("offline_event_id") == eid), None)
        if same_event:
            ss.setdefault("events", {})[eid] = {
                "status": "SYNCED", "height": same_event["height"], "hash": None, "synced_at": now_iso()
            }
            already += 1
            continue
        if existing:
            # 同一 marker 已在链上被别的交料事件兑掉 → 离线那次是重复交料冲突，
            # 链上绝不写第二条 REDEEM；只落冲突报告，供库管追责/退盒。
            rec_conflict = {
                "kind": "DOUBLE_HANDOVER",
                "marker": marker,
                "offline_event_id": eid,
                "offline_receipt": ev.get("receipt_no"),
                "offline_box": ev.get("box_id"),
                "offline_ts": ev.get("ts_handover"),
                "chain_receipt": existing[0].get("receipt_no"),
                "chain_station": existing[0].get("station"),
                "chain_height": existing[0].get("height"),
                "detected_at": now_iso(),
            }
            append_jsonl(home.conflicts_file(), rec_conflict)
            ss.setdefault("events", {})[eid] = {"status": "CONFLICT_DUP", "detected_at": now_iso(), "conflict": rec_conflict}
            conflict.append(rec_conflict)
            continue
        block = chain.append(
            "REDEEM",
            ACTOR_FOR_STATION[station],
            {
                "marker": marker,
                "period": ev.get("period"),
                "material": ev.get("material"),
                "station": station,
                "station_name": STATION_NAMES[station],
                "receipt_no": ev["receipt_no"],
                "request_id": ev.get("request_id"),
                "slot_id": ev.get("slot_id"),
                "box_id": ev.get("box_id"),
                "ts_handover": ev["ts_handover"],
                "source": "OFFLINE_SYNC",
                "offline_event_id": eid,
                "print_sn": ev.get("print_sn"),
            },
            ts=now_iso(),
        )
        ss.setdefault("events", {})[eid] = {
            "status": "SYNCED", "height": block["height"], "hash": block["hash"], "synced_at": now_iso()
        }
        uploaded.append({"event_id": eid, "marker": marker, "receipt_no": ev["receipt_no"], "height": block["height"]})
        if mst is not None:
            mst["redemptions"].append({"height": block["height"], "receipt_no": ev["receipt_no"]})
        # 同步上链后刷新站点回条文本：把“待联账”回条升级为带链高度的已确认回条。
        rec = _find_receipt(home, ev["receipt_no"])
        if rec is not None:
            confirmed = dict(rec)
            confirmed["chain_height"] = block["height"]
            confirmed["chain_hash"] = block["hash"]
            _write_receipt_files(home, confirmed, phase="CONSUMED")

    # 待联账受理单：只做状态收口（它从未划盒）。
    deferred_closed = 0
    deferred_open = 0
    for d in read_jsonl(home.station_deferred(station)):
        did = d["defer_id"]
        prior_d = ss.get("deferred", {}).get(did)
        if prior_d:
            if prior_d.get("status") == "CLOSED_ELSEWHERE":
                deferred_closed += 1
            else:
                deferred_open += 1
            continue
        mst = markers.get(d["marker"])
        if mst and mst["redemptions"]:
            ss.setdefault("deferred", {})[did] = {
                "status": "CLOSED_ELSEWHERE",
                "reason": f"同一标记已由 {mst['redemptions'][0].get('station_name') or mst['redemptions'][0].get('station')} 兑销",
                "closed_at": now_iso(),
            }
            deferred_closed += 1
        else:
            ss.setdefault("deferred", {})[did] = {"status": "STILL_OPEN", "note": "链上仍未消耗，可在本站联账后直接 redeem"}
            deferred_open += 1

    _save_sync_state(home, station, ss)
    # 刷新站点签发簿快照到链头。
    from .util import write_jsonl

    write_jsonl(home.station_snapshot(station), chain.blocks())
    return {
        "station": station,
        "uploaded": uploaded,
        "uploaded_count": len(uploaded),
        "already_synced": already,
        "conflicts": conflict,
        "conflict_count": len(conflict),
        "bad_signature_events": bad_sig,
        "deferred_closed_elsewhere": deferred_closed,
        "deferred_still_open": deferred_open,
        "snapshot_height": chain.verify().height,
    }


# ---------------------------------------------------------------------------
# 对账报告：每个标记本期到底兑了几回
# ---------------------------------------------------------------------------

def reconcile(home: Home, period: str | None = None) -> dict[str, Any]:
    chain = Chain(home)
    verify = chain.verify()
    markers = chain.fold_markers()
    period = period or active_period(home)["id"]

    rows: list[dict[str, Any]] = []
    for marker, st in sorted(markers.items(), key=lambda kv: (kv[1].get("issue_height") or 0, kv[0])):
        if st.get("period") != period:
            continue
        pending: list[dict[str, Any]] = []
        conflict_events: list[dict[str, Any]] = []
        for station in ("A", "B"):
            ss = _sync_state(home, station)
            for ev in read_jsonl(home.station_journal(station)):
                if ev.get("kind") != "LOCAL_REDEEM" or ev.get("marker") != marker:
                    continue
                state = ss.get("events", {}).get(ev["event_id"], {})
                if state.get("status") == "CONFLICT_DUP":
                    conflict_events.append({"station": station, "receipt": ev.get("receipt_no"), "event": ev["event_id"]})
                elif state.get("status") != "SYNCED":
                    pending.append({"station": station, "receipt": ev.get("receipt_no"), "event": ev["event_id"]})
        chain_redeems = st["redemptions"]
        # 物理交料次数 = 链上已确认 + 离线待传（已划盒未上链）+ 冲突离线事件（疑似重复划盒）。
        physical = len(chain_redeems) + len(pending) + len(conflict_events)
        double_spend = len(chain_redeems) > 1 or bool(conflict_events) or physical > 1
        rows.append(
            {
                "marker": marker,
                "period": st.get("period"),
                "material": st.get("material"),
                "material_name": st.get("material_name"),
                "bind_station": st.get("bind_station"),
                "offline": st.get("offline"),
                "phase": marker_phase(st),
                "revoked": st.get("revoked"),
                "revoke_height": (st.get("revoke_events") or [{}])[-1].get("height") if st.get("revoke_events") else None,
                "issue_height": st.get("issue_height"),
                "chain_redemption_count": len(chain_redeems),
                "chain_redemptions": chain_redeems,
                "pending_offline_handover": pending,
                "conflict_events": conflict_events,
                "physical_handover_count": physical,
                "double_spend": double_spend,
                "backorder_count": len(st.get("backorders", [])),
                "backorders": st.get("backorders", []),
            }
        )

    total_markers = len(rows)
    total_handed = sum(r["physical_handover_count"] for r in rows)
    total_backorders = sum(r["backorder_count"] for r in rows)
    conflicts = [r for r in rows if r["double_spend"]]
    summary = {
        "period": period,
        "chain_height": verify.height,
        "chain_ok": verify.ok,
        "markers_issued": total_markers,
        "boxes_handed": total_handed,
        "backorders_open_or_recorded": total_backorders,
        "double_spend_markers": [r["marker"] for r in conflicts],
        "conflict_report_file": str(home.conflicts_file()) if home.conflicts_file().exists() else None,
    }
    report = {"generated_at": now_iso(), "summary": summary, "rows": rows}
    path = home.reports_dir / f"reconcile_{period}_{now_dt().strftime('%Y%m%dT%H%M%S')}.json"
    atomic_write_json(path, report)
    return {"report_file": str(path), "report": report}


# ---------------------------------------------------------------------------
# 回条查询 / 链簿查询
# ---------------------------------------------------------------------------

def receipt_query(home: Home, slip_no: str) -> dict[str, Any]:
    rec = _find_receipt(home, slip_no)
    if rec is None:
        bo = next(
            (b for s in ("A", "B") for b in read_jsonl(home.station_dir(s) / "backorders.jsonl") if b.get("backorder_no") == slip_no),
            None,
        )
        if bo:
            return {"kind": "backorder", "backorder": bo}
        raise WorkshopError("E_NO_RECEIPT", f"柜面领料号 {slip_no} 查无回条或欠料单")
    markers = Chain(home).fold_markers()
    st = markers.get(rec["marker"])
    return {"kind": "receipt", "receipt": rec, "marker_state": st, "phase": marker_phase(st) if st else "UNKNOWN"}


def chain_marker_timeline(home: Home, marker: str) -> dict[str, Any]:
    chain = Chain(home)
    st = chain.fold_markers().get(marker)
    if st is None:
        raise WorkshopError("E_NO_MARKER", f"链簿中查无标记 {marker}")
    events = []
    for b in chain.blocks():
        p = b.get("payload") or {}
        target = None
        if b.get("type") == "ISSUE":
            target = (p.get("credential") or {}).get("marker")
        else:
            target = p.get("marker")
        if target == marker:
            events.append({"height": b["height"], "ts": b["ts"], "type": b["type"], "actor": b["actor"], "payload": p})
    return {"marker": marker, "phase": marker_phase(st), "state": st, "timeline": events, "verify": chain.verify().to_dict()}


# ---------------------------------------------------------------------------
# 隐私安全导出
# ---------------------------------------------------------------------------

FORBIDDEN_KEY_PARTS = ("name", "apprentice", "realname", "idcard", "id_code", "person", "identity")


def privacy_scan(obj: Any, forbidden_strings: list[str] | None = None) -> list[str]:
    leaks: list[str] = []

    def walk(x: Any, path: str) -> None:
        if isinstance(x, dict):
            for k, v in x.items():
                kl = str(k).lower()
                if any(part in kl for part in FORBIDDEN_KEY_PARTS) and kl not in ("material_name", "station_name"):
                    # material_name/station_name 是料类名/站点名，不是身份。
                    if "material" in kl or "station" in kl:
                        walk(v, f"{path}.{k}")
                        continue
                    leaks.append(f"疑似身份字段 {path}.{k}")
                walk(v, f"{path}.{k}")
        elif isinstance(x, list):
            for i, v in enumerate(x):
                walk(v, f"{path}[{i}]")
        elif isinstance(x, str):
            for s in forbidden_strings or []:
                if s and s in x:
                    leaks.append(f"本地名单姓名“{s}”泄漏到 {path}")

    walk(obj, "$")
    return leaks


def export_station(home: Home, station: str) -> dict[str, Any]:
    if station not in STATION_NAMES:
        raise WorkshopError("E_BAD_STATION", f"站点只能是 A/B，收到 {station}")
    names = roster_names(home)
    receipts = read_jsonl(home.station_receipts(station))
    backorders = read_jsonl(home.station_dir(station) / "backorders.jsonl")
    export = {
        "schema": "workshop.station_export.v1",
        "exported_at": now_iso(),
        "station": station,
        "station_name": STATION_NAMES[station],
        "privacy_notice": "匿名站点导出：仅含本期随机标记/回条号/料盒/时间；不含姓名或跨期统一识别号",
        "receipts": receipts,
        "backorders": backorders,
        "cabinet": inv.cabinet_status(home, station),
        "cabinet_events": read_jsonl(home.station_cabinet_log(station)),
    }
    leaks = privacy_scan(export, names)
    if leaks:
        raise WorkshopError("E_PRIVACY_LEAK", "导出隐私扫描未通过：" + "；".join(leaks[:5]))
    path = home.exports_dir / f"station_{station}_export_{now_dt().strftime('%Y%m%dT%H%M%S')}.json"
    atomic_write_json(path, export)
    return {"export_file": str(path), "export": export, "leaks": leaks}


def export_chain(home: Home) -> dict[str, Any]:
    chain = Chain(home)
    ver = chain.verify()
    if not ver.ok:
        raise WorkshopError("E_CHAIN_BROKEN", "链簿校验失败，拒绝导出")
    names = roster_names(home)
    blocks = chain.blocks()
    leaks = privacy_scan(blocks, names)
    if leaks:
        raise WorkshopError("E_PRIVACY_LEAK", "链导出隐私扫描未通过：" + "；".join(leaks[:5]))
    path = home.exports_dir / f"chain_export_{now_dt().strftime('%Y%m%dT%H%M%S')}.jsonl"
    from .util import write_jsonl

    write_jsonl(path, blocks)
    return {"export_file": str(path), "height": ver.height, "leaks": leaks}
