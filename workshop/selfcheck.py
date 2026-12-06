"""程序内置自检：在一次性临时账套里把关键保证全部跑一遍。

这不是演示剧情，而是可重复的断言套件：
- 合规票正常交料、回条可查；
- 同一来单重输幂等、同一标记二次兑销被链簿拒绝；
- 撤销票即使有库存也不交；撤销前交料记录保留；撤销后可恢复；
- 站绑离线券在断网站可交、在他站被拒；恢复联账后只上链一次；
- 通用票断网只做待联账受理，他站先兑后收口；
- 人为制造“两站都交了同一标记”的 journal 冲突，对账必须抓到双花；
- 导出/链文本不含本地名单姓名。
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from . import inventory as inv
from . import ledger as L
from .chain import Chain
from .util import Home, WorkshopError, append_jsonl, gen_id, read_jsonl, sign_body

DEADLINE = "2026-12-31T18:00:00+08:00"
SCENARIO_NOW = "2026-12-04T09:00:00+08:00"


class Checker:
    def __init__(self) -> None:
        self.results: list[tuple[str, bool, str]] = []

    def check(self, label: str, cond: bool, detail: str = "") -> None:
        self.results.append((label, bool(cond), detail or ("通过" if cond else "断言失败")))

    def expect_code(self, label: str, code: str, fn) -> None:
        try:
            fn()
        except WorkshopError as exc:
            self.check(label, exc.code == code, f"返回 {exc.code}（期望 {code}）：{exc.message}")
            return
        except Exception as exc:  # noqa: BLE001
            self.check(label, False, f"异常 {type(exc).__name__}: {exc}")
            return
        self.check(label, False, f"应当被拒绝（{code}）但操作成功")

    @property
    def passed(self) -> int:
        return sum(1 for _, ok, _ in self.results if ok)


def _events(home: Home, station: str) -> list[dict[str, Any]]:
    return read_jsonl(home.station_cabinet_log(station))


def _slot(home: Home, slot_id: str) -> dict[str, Any]:
    slot = inv.find_slot_by_id(inv.load_inventory(home), slot_id)
    assert slot is not None, slot_id
    return slot


def _box(home: Home, slot_id: str, box_id: str) -> dict[str, Any]:
    return next(b for b in _slot(home, slot_id)["boxes"] if b["box_id"] == box_id)


def run_selfcheck() -> dict[str, Any]:
    os.environ["WORKSHOP_NOW"] = SCENARIO_NOW
    c = Checker()
    tmp = Path(tempfile.mkdtemp(prefix="workshop_selfcheck_"))
    home = Home(tmp)

    L.init_home(home)
    inv.ensure_slot(home, station="B", material="BOARD", slot_id="SLOT-B-BOARD-T", date_str="2026-12-04")
    inv.add_box(home, "SLOT-B-BOARD-T", "BOX-T-B1")
    inv.add_box(home, "SLOT-B-BOARD-T", "BOX-T-B2")
    inv.ensure_slot(home, station="B", material="ELEC", slot_id="SLOT-B-ELEC-T", date_str="2026-12-04")
    inv.add_box(home, "SLOT-B-ELEC-T", "BOX-T-BE1")
    inv.add_box(home, "SLOT-B-ELEC-T", "BOX-T-BE2")
    inv.ensure_slot(home, station="A", material="ELEC", slot_id="SLOT-A-ELEC-T", date_str="2026-12-04")
    inv.add_box(home, "SLOT-A-ELEC-T", "BOX-T-A1")
    inv.add_box(home, "SLOT-A-ELEC-T", "BOX-T-A2")

    # 1) 正常兑料
    m1 = L.issue_credential(home, material="BOARD", deadline=DEADLINE, name="自测学徒甲")
    r1 = L.redeem(home, station="B", cred_path=m1["cred_file"], box_id="BOX-T-B1", request_id="REQ-T1")
    slip1 = r1["receipt"]["slip_no"]
    c.check("正常合规票在乙站划走板材盒并出回条", r1["ok"] and slip1.startswith("SLIP-B-"), slip1)
    box_b1 = _box(home, "SLOT-B-BOARD-T", "BOX-T-B1")
    c.check("料盒状态置 TAKEN 且绑定回条号", box_b1["status"] == "TAKEN" and box_b1.get("taken_receipt") == slip1)

    # 2) 同来单重输幂等
    r1b = L.redeem(home, station="B", cred_path=m1["cred_file"], box_id="BOX-T-B1", request_id="REQ-T1")
    dispensed_b = [e for e in _events(home, "B") if e.get("event") == "BOX_DISPENSED"]
    c.check(
        "同一来单重输只返回原回条、不二次划盒",
        r1b.get("idempotent_replay") and r1b["receipt"]["slip_no"] == slip1 and len(dispensed_b) == 1,
        f"dispensed_events={len(dispensed_b)}",
    )

    # 3) 同标记换新请求再兑 → 链簿拒绝
    c.expect_code(
        "同一标记第二次交料被 E_ALREADY_REDEEMED 拒绝", "E_ALREADY_REDEEMED",
        lambda: L.redeem(home, station="B", cred_path=m1["cred_file"], box_id="BOX-T-B2", request_id="REQ-T1B"),
    )

    # 4) 撤销未用券：有库存也不交
    m2 = L.issue_credential(home, material="BOARD", deadline=DEADLINE, name="自测学徒乙")
    L.revoke_marker(home, m2["marker"], reason="自检撤销")
    c.expect_code(
        "已撤销券即使柜中有盒也被 E_REVOKED 拒绝", "E_REVOKED",
        lambda: L.redeem(home, station="B", cred_path=m2["cred_file"], box_id="BOX-T-B2", request_id="REQ-T2"),
    )
    box_b2 = _box(home, "SLOT-B-BOARD-T", "BOX-T-B2")
    c.check("被拒后料盒仍为 READY（库存原样不动）", box_b2["status"] == "READY")

    # 5) 撤销已兑券：交料记录保留
    L.revoke_marker(home, m1["marker"], reason="交料后撤销（验证记录保留）")
    q1 = L.receipt_query(home, slip1)
    c.check(
        "撤销前已交料：回条查询仍在，阶段为 CONSUMED_THEN_REVOKED",
        q1["phase"] == "CONSUMED_THEN_REVOKED" and q1["receipt"]["box_id"] == "BOX-T-B1",
        q1.get("phase", ""),
    )

    # 6) 恢复发券证据后可继续兑
    L.restore_marker(home, m2["marker"], reason="自检恢复")
    r2 = L.redeem(home, station="B", cred_path=m2["cred_file"], box_id="BOX-T-B2", request_id="REQ-T2B")
    c.check("撤销恢复后同一资格可正常兑料", r2["ok"])

    # 7) 站绑离线券：A 断网可交，B 被绑站规则拒绝；同步只上链一次
    m3 = L.issue_credential(home, material="ELEC", deadline=DEADLINE, name="自测学徒丙", bind_station="A", offline=True)
    link = L.set_link(home, "A", "offline")
    c.check("A 断网时生成签发簿快照", bool(link["snapshot_height"]), str(link["snapshot_height"]))
    r3 = L.redeem(home, station="A", cred_path=m3["cred_file"], box_id="BOX-T-A1", request_id="REQ-T3")
    slip3 = r3["receipt"]["slip_no"]
    c.check("站绑离线券在断网甲站实际划盒并出离线回条", r3["ok"] and r3["mode"] == "offline" and slip3.startswith("SLIP-A-"), slip3)
    c.expect_code(
        "同一站绑券在乙站被 E_BINDING_MISMATCH 拒绝（链上仍显示未消耗也不放行）", "E_BINDING_MISMATCH",
        lambda: L.redeem(home, station="B", cred_path=m3["cred_file"], box_id="BOX-T-BE1", request_id="REQ-T3B"),
    )
    L.set_link(home, "A", "online")
    s3 = L.sync_station(home, "A")
    c.check("A 恢复联账后离线交料事件上传链簿 1 条", s3["uploaded_count"] == 1 and s3["conflict_count"] == 0, json.dumps(s3, ensure_ascii=False))
    s3b = L.sync_station(home, "A")
    c.check("重复同步幂等（不产生第二条 REDEEM）", s3b["uploaded_count"] == 0 and s3b["already_synced"] >= 1)
    row3 = next(r for r in L.reconcile(home)["report"]["rows"] if r["marker"] == m3["marker"])
    c.check("对账：站绑标记本期物理兑销恰为 1 回", row3["physical_handover_count"] == 1 and row3["chain_redemption_count"] == 1)

    # 8) 通用票断网受理 → 乙站先兑 → A 同步收口
    m4 = L.issue_credential(home, material="ELEC", deadline=DEADLINE, name="自测学徒丁")
    L.take_snapshot(home, "A")
    L.set_link(home, "A", "offline")
    d4 = L.defer_intake(home, station="A", cred_path=m4["cred_file"], request_id="REQ-T4-DEF")
    c.check("通用票在断网 A 只登记待联账、不划盒", d4["ok"])
    c.check("待联账受理没有触发任何新划盒（A 站仅 M3 一次）", len([e for e in _events(home, "A") if e.get("event") == "BOX_DISPENSED"]) == 1)
    r4 = L.redeem(home, station="B", cred_path=m4["cred_file"], box_id="BOX-T-BE1", request_id="REQ-T4")
    c.check("通用票在联账乙站真正交料", r4["ok"])
    L.set_link(home, "A", "online")
    s4 = L.sync_station(home, "A")
    c.check("A 同步把待联账单收口为 CLOSED_ELSEWHERE 且无冲突", s4["deferred_closed_elsewhere"] == 1 and s4["conflict_count"] == 0, json.dumps(s4, ensure_ascii=False))
    row4 = next(r for r in L.reconcile(home)["report"]["rows"] if r["marker"] == m4["marker"])
    c.check("对账：通用标记本期只在乙站兑 1 回", row4["physical_handover_count"] == 1)

    # 9) 人为双花：B 已链上兑 M5，A journal 里又有一份同标记离线交料
    m5 = L.issue_credential(home, material="ELEC", deadline=DEADLINE, name="自测学徒戊")
    r5 = L.redeem(home, station="B", cred_path=m5["cred_file"], box_id="BOX-T-BE2", request_id="REQ-T5")
    fake_slip_a = "SLIP-A-20261204-9999"
    inv.dispense_box(
        home, station="A", slot=_slot(home, "SLOT-A-ELEC-T"), box=_box(home, "SLOT-A-ELEC-T", "BOX-T-A2"),
        receipt_no=fake_slip_a, marker=m5["marker"], ts=SCENARIO_NOW,
    )
    append_jsonl(
        home.station_receipts("A"),
        {"slip_no": fake_slip_a, "station": "A", "station_name": "甲站", "ts_handover": SCENARIO_NOW,
         "marker": m5["marker"], "period": "P202612", "material": "ELEC", "material_name": "电工练习料盒",
         "slot_id": "SLOT-A-ELEC-T", "box_id": "BOX-T-A2", "request_id": "REQ-T5-A", "mode": "OFFLINE_LOCAL"},
    )
    ev_body = {"event_id": gen_id("EVT-A", 5), "kind": "LOCAL_REDEEM", "station": "A", "marker": m5["marker"],
               "period": "P202612", "material": "ELEC", "receipt_no": fake_slip_a, "request_id": "REQ-T5-A",
               "slot_id": "SLOT-A-ELEC-T", "box_id": "BOX-T-A2", "ts_handover": SCENARIO_NOW}
    ev = dict(ev_body)
    ev["sig"] = sign_body(Chain(home).key_for("station_A"), ev_body)
    append_jsonl(home.station_journal("A"), ev)
    s5 = L.sync_station(home, "A")
    c.check("双花 journal 同步被识别为 CONFLICT_DUP（链上不写第二条）", s5["conflict_count"] == 1 and s5["uploaded_count"] == 0, json.dumps(s5, ensure_ascii=False))
    row5 = next(r for r in L.reconcile(home)["report"]["rows"] if r["marker"] == m5["marker"])
    c.check("对账报告把该标记标为 double_spend 且物理交料 2 回", row5["double_spend"] and row5["physical_handover_count"] == 2, json.dumps({k: row5[k] for k in ("double_spend", "physical_handover_count", "conflict_events")}, ensure_ascii=False))
    chain_count_m5 = len(Chain(home).fold_markers()[m5["marker"]]["redemptions"])
    c.check("链簿对 M5 仍只有 1 条 REDEEM（冲突不入链）", chain_count_m5 == 1)

    # 10) 隐私导出
    ex_b = L.export_station(home, "B")
    ex_c = L.export_chain(home)
    blob_b = json.dumps(ex_b["export"], ensure_ascii=False)
    chain_text = Path(ex_c["export_file"]).read_text(encoding="utf-8")
    c.check("站点导出与链导出隐私扫描零泄漏", not ex_b["leaks"] and not ex_c["leaks"])
    c.check("导出文本中找不到本地名单姓名", "自测学徒甲" not in blob_b and "自测学徒甲" not in chain_text)
    c.check("姓名只存在于 private/roster_map（本地发行名单）", any(e.get("name") == "自测学徒甲" for e in L.roster_list(home)))

    # 11) 链完整性
    ver = Chain(home).verify()
    c.check("整条哈希链与签认校验通过", ver.ok, "; ".join(ver.errors[:3]))

    # 12) 名单批量制备（独立账套）
    home2 = Home(Path(tempfile.mkdtemp(prefix="workshop_selfcheck_roster_")))
    L.init_home(home2)
    names = home2.private_dir / "names.txt"
    names.write_text("名单学徒一\n名单学徒二\n", encoding="utf-8")
    prep = L.roster_prepare(home2, names, material="ELEC", deadline=DEADLINE)
    c.check("发行名单可批量制备演练材料（2 份本地包）", len(prep) == 2 and all(Path(p["pack"]).exists() for p in prep))
    ex2 = L.export_chain(home2)
    c.check("批量制备后链导出仍无姓名", "名单学徒一" not in Path(ex2["export_file"]).read_text(encoding="utf-8"))

    failed = [(label, detail) for label, ok, detail in c.results if not ok]
    return {
        "home": str(tmp),
        "passed": c.passed,
        "total": len(c.results),
        "ok": not failed,
        "failed": [{"check": label, "detail": detail} for label, detail in failed],
        "results": [{"check": label, "ok": ok, "detail": detail} for label, ok, detail in c.results],
    }
