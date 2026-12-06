"""端到端情景编排：把题目中的每一段叙述落成可执行、可断言的办理过程。

包含：
- 情形一/二/三：基线两份相容 -> 真实交餐；第一份用途改成儿童餐 -> 整单待补；
  恢复原券据但只剩一个老人餐位 -> 仍待补；
- 防重复换 / 防重复交 / 隐私视图与来源核验；
- 路线二（签整券走旧式整刷机）及其后两桌需求拆开时回到分份记录再换；
- 最终验收班次：第一张老人桌两路都可行 -> 真实交餐；
  混合老人/儿童份额各有合法需求、仅一台可拆券设备（额度 1 单）->
  第一张混合券换发后真实交餐，第二张混合券因设备额度用尽而待补；
- 一百张旧券批量转换与公益店受理清单（标题问题的直接回答）。
"""

from __future__ import annotations

import copy
import json
import os
from typing import Any

from .conversion import ConversionWindow
from .engine import (
    REASON_DEVICE_CAPACITY,
    REASON_SEAT_SHORTFALL,
    REASON_PURPOSE_MISMATCH,
    ShiftRunner,
    run_split_batch,
    run_whole_batch,
)
from .model import (
    Disposition,
    ExchangeConfirmation,
    EquipmentKind,
    OldVoucherUsedError,
    TableOrder,
    VoucherError,
)
from .reporting import render_transcript, write_json
from .shop import CharityShop, SplitDevice

CLOCK = "2026-12-02T12:00:00+08:00"
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(HERE, "data")
OUTPUT_DIR = os.path.join(HERE, "output")


# ---------------------------------------------------------------- 工具
def _window(prefix: str, donations: list[dict[str, Any]],
            old_vouchers: list[dict[str, Any]],
            clock: str = CLOCK, ledger_path: str | None = None) -> ConversionWindow:
    win = ConversionWindow(new_no_prefix=prefix, clock=clock, ledger_path=ledger_path)
    for d in donations:
        win.register_donation_dict(d)
    for o in old_vouchers:
        win.register_old_voucher_dict(o)
    return win


def _pair(win: ConversionWindow, conf_id: str, old_specs: list[dict[str, Any]],
          holder: str, at: str = CLOCK) -> Any:
    conf = ExchangeConfirmation(
        confirmation_id=conf_id,
        old_nos=tuple(o["old_no"] for o in old_specs),
        holder_id=holder, confirmed_at=at)
    return win.convert(conf)


def _names(shop: CharityShop, win: ConversionWindow) -> tuple[dict[str, str], dict[str, str]]:
    return shop.banquet_names(), {d.donation_id: d.name for d in win.donations.values()}


# ------------------------------------------------- 叙述情形一/二/三
def run_narrative_variants(out_dir: str) -> dict[str, Any]:
    sections: list[dict[str, Any]] = []
    checks: list[dict[str, Any]] = []

    # ---- 情形一：一份老人量 + 一份通用量，老桌两个餐位 -> 拿两份 ----
    win1 = _window(
        "NV-NAR",
        [{"donation_id": "D-ELDER", "name": "敬老餐专项捐助", "scope": "ELDER"},
         {"donation_id": "D-ALL", "name": "社区通用餐捐助", "scope": "ALL"}],
        [{"old_no": "OLD-E1", "holder_id": "H-WANG", "donation_id": "D-ELDER"},
         {"old_no": "OLD-G1", "holder_id": "H-WANG", "donation_id": "D-ALL"}],
        ledger_path=os.path.join(out_dir, "conversion_narrative.json"))
    nv1 = _pair(win1, "C-NAR-01",
                [{"old_no": "OLD-E1"}, {"old_no": "OLD-G1"}], "H-WANG")
    receipt_a_initial = win1.holder_receipt(
        nv1.new_no, {"ELDER": "老人餐", "ALL": "所有会场"})
    shop1 = CharityShop(shop_id="GY-NAR-A", clock=CLOCK,
                        ledger_path=os.path.join(out_dir, "shop_narrative_a.json"))
    shop1.register_banquet("ELDER", "老人餐", 2, custom=False)
    shop1.register_credential(nv1)
    runner1 = ShiftRunner(shop1)
    order_a = TableOrder("T-NAR-A", "ELDER", 2, nv1.new_no,
                         EquipmentKind.WHOLE_READER.value, "老桌两个餐位")
    res_a = runner1.run_order(order_a)
    checks.append({"name": "情形一：老人桌2份全部真实交餐",
                   "ok": res_a.disposition == Disposition.SERVED.value and len(res_a.claims) == 2,
                   "detail": [c.to_dict() for c in res_a.claims]})

    # 防重复交：同一凭据再次整刷必须被拒
    double_serve_error = None
    try:
        shop1.settle_whole(nv1.new_no, "ELDER", "T-NAR-A-DUP")
    except VoucherError as exc:
        double_serve_error = f"{type(exc).__name__}: {exc}"
    checks.append({"name": "已领取簿去重：同一新券第二次交餐被拒",
                   "ok": double_serve_error is not None, "detail": double_serve_error})
    # 餐位不可复用：老人餐位已用尽
    seat_reuse_error = None
    try:
        shop1.settle_whole(nv1.new_no, "ELDER", "T-NAR-A-REUSE")
    except VoucherError as exc:
        seat_reuse_error = f"{type(exc).__name__}: {exc}"
    checks.append({"name": "已发餐位不重复使用：再下单无餐位/无份可交",
                   "ok": seat_reuse_error is not None, "detail": seat_reuse_error})

    # 旧号不可重复换：同确认号重放 + 新确认号复用旧号
    replay_error = None
    try:
        win1.convert(ExchangeConfirmation(
            "C-NAR-01", ("OLD-E1", "OLD-G1"), "H-WANG", CLOCK))
    except VoucherError as exc:
        replay_error = f"{type(exc).__name__}: {exc}"
    reuse_old_error = None
    try:
        win1.convert(ExchangeConfirmation(
            "C-NAR-02", ("OLD-E1", "OLD-G1"), "H-WANG", CLOCK))
    except OldVoucherUsedError as exc:
        reuse_old_error = f"{type(exc).__name__}: {exc}"
    checks.append({"name": "兑换确认重放被拒", "ok": replay_error is not None,
                   "detail": replay_error})
    checks.append({"name": "旧号用过不可重复换（OLD-E1/OLD-G1）",
                   "ok": reuse_old_error is not None and "已用过" in reuse_old_error,
                   "detail": reuse_old_error})

    # 隐私视图 vs 店员核验
    names1 = shop1.banquet_names()
    holder_view = win1.holder_receipt(nv1.new_no, names1)
    clerk_trace = win1.clerk_trace(nv1.new_no, names1)
    holder_leaks = any(token in json.dumps(holder_view, ensure_ascii=False)
                       for token in ("D-ELDER", "D-ALL", "OLD-E1", "OLD-G1", "捐款编号", "来源旧号"))
    checks.append({"name": "领券人视图不含他人捐款详情/来源编号",
                   "ok": not holder_leaks, "detail": holder_view})
    checks.append({"name": "店员可验用途并查来源编号",
                   "ok": clerk_trace["来源链（店员可查）"][0]["来源旧号"] == "OLD-E1"
                         and clerk_trace["来源链（店员可查）"][0]["捐款编号"] == "D-ELDER",
                   "detail": clerk_trace})

    sections.append({
        "title": "情形一 · 正确兑换：一份老人量 + 一份通用量，老桌两餐位拿两份",
        "paragraphs": [
            "转换窗口收到 OLD-E1（持有人 H-WANG，捐款 D-ELDER 批准仅限老人餐）与 "
            "OLD-G1（同持有人，捐款 D-ALL 批准面向所有会场）及确认 C-NAR-01，"
            "按“两份旧餐量 -> 一张面值两份新券”签发 NV-NAR-0001。",
            "新券两个分份的用途快照为 ELDER 与 ALL；整券共同适用宴席为 {ELDER}，"
            "因此老桌（老人餐，2 个餐位）用旧式整刷机签整券即可交两份。",
        ],
        "tables": [{
            "caption": "已领取簿（真实交餐 2 份，餐位扣减后 ELDER 剩余 0）",
            "headers": ["领取记录", "宴席", "桌单", "凭据/分份", "来源旧号", "捐款编号", "用途"],
            "rows": [[c.claim_id, c.banquet_name, c.order_id,
                      f"{c.credential_no}/{c.lot_id.split('#')[-1]}",
                      c.source_old_no, c.donation_id, c.scope] for c in res_a.claims],
        }],
        "blocks": [
            {"heading": "领券人凭条（办理前；无捐赠来源细节）", "data": receipt_a_initial},
            {"heading": "店员核验视图（交餐后；用途 + 来源编号）", "data": clerk_trace},
        ],
    })

    # ---- 情形二：只把第一份真实捐赠用途换成儿童餐 -> 老桌只符合一份，整单待补 ----
    win2 = _window(
        "NV-NARB",
        [{"donation_id": "D-CHILD", "name": "儿童营养捐助（新用途）", "scope": "CHILDREN"},
         {"donation_id": "D-ALL", "name": "社区通用餐捐助", "scope": "ALL"}],
        [{"old_no": "OLD-E1", "holder_id": "H-WANG", "donation_id": "D-CHILD",
          "note": "第一份真实捐赠用途更正为儿童餐"},
         {"old_no": "OLD-G1", "holder_id": "H-WANG", "donation_id": "D-ALL"}],
        ledger_path=os.path.join(out_dir, "conversion_narrative_b.json"))
    nv2 = _pair(win2, "C-NAR-B",
                [{"old_no": "OLD-E1"}, {"old_no": "OLD-G1"}], "H-WANG")
    shop2 = CharityShop(shop_id="GY-NAR-B", clock=CLOCK,
                        ledger_path=os.path.join(out_dir, "shop_narrative_b.json"))
    shop2.register_banquet("ELDER", "老人餐", 2, custom=False)
    shop2.register_banquet("CHILDREN", "儿童餐", 4, custom=True)  # 自定义宴席输入登记
    shop2.register_credential(nv2)
    order_b = TableOrder("T-NAR-B", "ELDER", 2, nv2.new_no,
                         EquipmentKind.WHOLE_READER.value, "老桌仍要两份老人餐")
    res_b = ShiftRunner(shop2).run_order(order_b)
    ev_b = res_b.evaluation
    checks.append({"name": "情形二：第一份改为儿童餐后老人桌整单待补",
                   "ok": res_b.disposition == Disposition.PENDING.value
                         and res_b.pending is not None
                         and res_b.pending.reason == REASON_PURPOSE_MISMATCH,
                   "detail": {"result": res_b.to_dict(), "evaluation": ev_b.to_dict()}})
    sections.append({
        "title": "情形二 · 第一份真实用途换成儿童餐：老桌只符合一份，原两份整单待补",
        "paragraphs": [
            "同样的券结构，仅把第一份的捐款批准范围改为 D-CHILD（自定义宴席 CHILDREN 儿童餐）。"
            "受限用途跟随真实餐量：NV-NARB-0001 的 P1 只能用于儿童餐，P2（ALL）可用于老人餐。",
            f"老人桌 2 份整单在整刷机上评估：相容分份仅 "
            f"{'、'.join(ev_b.compatible_lot_ids)}（1/2），"
            f"整券不可签（原因码 {ev_b.whole_reason}）。按题目“原两份整单待补”，"
            f"登记待补 {res_b.pending.pending_id}：{res_b.pending.reason_text}；"
            "本店未扣餐位、未写领取记录。",
        ],
        "tables": [{
            "caption": "两种路径可行性评估",
            "headers": ["路径", "可行", "原因码", "说明"],
            "rows": [
                ["整券/旧式整刷机", ev_b.whole_feasible, ev_b.whole_reason,
                 "P1=CHILDREN 不能用于 ELDER"],
                ["分份柜台（本桌单）", ev_b.split_feasible, ev_b.split_reason,
                 "老人餐相容份只有 P2 一份，不足 2"],
            ],
        }],
        "blocks": [{"heading": "待补记录", "data": res_b.pending.to_dict()}],
    })

    # ---- 情形三：恢复原券据，但店里只剩一个老人餐位 -> 仍不能交出两份 ----
    win3 = _window(
        "NV-NARC",
        [{"donation_id": "D-ELDER", "name": "敬老餐专项捐助", "scope": "ELDER"},
         {"donation_id": "D-ALL", "name": "社区通用餐捐助", "scope": "ALL"}],
        [{"old_no": "OLD-E1", "holder_id": "H-WANG", "donation_id": "D-ELDER",
          "note": "恢复原券据：第一份用途回到老人餐"},
         {"old_no": "OLD-G1", "holder_id": "H-WANG", "donation_id": "D-ALL"}],
        ledger_path=os.path.join(out_dir, "conversion_narrative_c.json"))
    nv3 = _pair(win3, "C-NAR-C",
                [{"old_no": "OLD-E1"}, {"old_no": "OLD-G1"}], "H-WANG")
    shop3 = CharityShop(shop_id="GY-NAR-C", clock=CLOCK,
                        ledger_path=os.path.join(out_dir, "shop_narrative_c.json"))
    shop3.register_banquet("ELDER", "老人餐", 1, custom=False)  # 只剩一个老人餐位
    shop3.register_credential(nv3)
    order_c = TableOrder("T-NAR-C", "ELDER", 2, nv3.new_no,
                         EquipmentKind.WHOLE_READER.value, "券据已恢复但餐位只剩1")
    res_c = ShiftRunner(shop3).run_order(order_c)
    checks.append({"name": "情形三：用途恢复但老人餐位仅1 -> 仍待补",
                   "ok": res_c.disposition == Disposition.PENDING.value
                         and res_c.pending.reason == REASON_SEAT_SHORTFALL
                         and len(shop3.claims) == 0
                         and shop3.remaining_seats("ELDER") == 1,
                   "detail": res_c.to_dict()})
    sections.append({
        "title": "情形三 · 恢复原券据但只剩一个老人餐位：仍不能交出两份",
        "paragraphs": [
            "把第一份用途恢复为 ELDER 后，两个分份对老人桌都相容（整券共同适用 {ELDER}），"
            "但公益店 ELDER 剩余可交餐位只有 1。用途合规只是第一道约束，餐位是第二道独立约束。",
            f"评估原因码 {res_c.pending.reason}：{res_c.pending.reason_text}。"
            "整单登记待补，领取簿为空、餐位保持 1，绝不超发。",
        ],
        "blocks": [{"heading": "待补记录", "data": res_c.pending.to_dict()}],
    })

    return {"sections": sections, "checks": checks}


# ------------------------------------------------- 路线二：整券与再换
def run_route_whole_demo(out_dir: str) -> dict[str, Any]:
    sections: list[dict[str, Any]] = []
    checks: list[dict[str, Any]] = []

    # 2a. 两份共同适用老人宴 -> 签整券，旧式整刷机直接交餐
    win = _window(
        "NV-RW",
        [{"donation_id": "D-ELDER", "name": "敬老餐专项捐助", "scope": "ELDER"},
         {"donation_id": "D-ALL", "name": "社区通用餐捐助", "scope": "ALL"}],
        [{"old_no": "OLD-R1", "holder_id": "H-LI", "donation_id": "D-ELDER"},
         {"old_no": "OLD-R2", "holder_id": "H-LI", "donation_id": "D-ALL"}],
        ledger_path=os.path.join(out_dir, "conversion_route_w.json"))
    nv = _pair(win, "C-RW-01", [{"old_no": "OLD-R1"}, {"old_no": "OLD-R2"}], "H-LI")
    shop = CharityShop(shop_id="GY-RW", clock=CLOCK,
                       ledger_path=os.path.join(out_dir, "shop_route_w.json"))
    shop.register_banquet("ELDER", "老人餐", 4, custom=False)
    shop.register_credential(nv)
    res = ShiftRunner(shop).run_order(TableOrder(
        "T-RW-1", "ELDER", 2, nv.new_no, EquipmentKind.WHOLE_READER.value))
    checks.append({"name": "路线二：共同适用宴席签整券 -> 旧式整刷机交2份",
                   "ok": res.disposition == Disposition.SERVED.value and len(res.claims) == 2,
                   "detail": res.to_dict()})
    sections.append({
        "title": "路线二（备选办理过程）· 两份共同适用同一宴席时签整券直接交餐",
        "paragraphs": [
            "NV-RW-0001 = [ELDER 受限份, ALL 通用份]，共同适用宴席为 ELDER。"
            "店员在旧式整刷机上签整券，设备一次性核验两个来源并扣 2 个老人餐位，"
            "已领取簿同时保留两条来源编号。",
        ],
        "tables": [{
            "caption": "整券交餐记录",
            "headers": ["记录", "宴席", "来源旧号", "捐款编号", "用途"],
            "rows": [[c.claim_id, c.banquet_name, c.source_old_no, c.donation_id, c.scope]
                     for c in res.claims],
        }],
    })

    # 2b. 后来两桌需求拆开 -> 回到可验证的分份记录再换（换发子券分别交两宴）
    win2 = _window(
        "NV-RW2",
        [{"donation_id": "D-ELDER", "name": "敬老餐专项捐助", "scope": "ELDER"},
         {"donation_id": "D-ALL", "name": "社区通用餐捐助", "scope": "ALL"}],
        [{"old_no": "OLD-S1", "holder_id": "H-ZHOU", "donation_id": "D-ELDER"},
         {"old_no": "OLD-S2", "holder_id": "H-ZHOU", "donation_id": "D-ALL"}],
        ledger_path=os.path.join(out_dir, "conversion_route_w2.json"))
    nv2 = _pair(win2, "C-RW2-01", [{"old_no": "OLD-S1"}, {"old_no": "OLD-S2"}], "H-ZHOU")
    shop2 = CharityShop(shop_id="GY-RW2", clock=CLOCK,
                        ledger_path=os.path.join(out_dir, "shop_route_w2.json"))
    shop2.register_banquet("ELDER", "老人餐", 4, custom=False)
    shop2.register_banquet("CHILDREN", "儿童餐", 4, custom=True)
    shop2.register_device(SplitDevice("SPLIT-W2", "分店可拆券设备", 1))
    shop2.register_credential(nv2)

    ris = shop2.reissue_split(nv2.new_no, "SPLIT-W2")
    child_elder = next(c for c in ris if c.lots[0].scope == "ELDER")
    child_all = next(c for c in ris if c.lots[0].scope == "ALL")
    r_e = ShiftRunner(shop2).run_order(TableOrder(
        "T-RW-E", "ELDER", 1, child_elder.new_no, EquipmentKind.WHOLE_READER.value,
        "拆开后的老人桌"))
    r_c = ShiftRunner(shop2).run_order(TableOrder(
        "T-RW-C", "CHILDREN", 1, child_all.new_no, EquipmentKind.WHOLE_READER.value,
        "拆开后的儿童桌（通用份可面向所有会场）"))
    ok_split = (r_e.disposition == Disposition.SERVED.value
                and r_c.disposition == Disposition.SERVED.value
                and shop2.remaining_seats("ELDER") == 3
                and shop2.remaining_seats("CHILDREN") == 3)
    checks.append({"name": "路线二后续：两桌拆开 -> 回分份记录换发，分别真实交餐",
                   "ok": ok_split,
                   "detail": {"reissue": shop2.reissues[-1].to_dict(),
                              "elder": r_e.to_dict(), "children": r_c.to_dict()}})
    sections.append({
        "title": "路线二后续 · 两桌需求拆开：回到可验证分份记录再换",
        "paragraphs": [
            "同一类券原本可整券签老人宴；班次中需求拆成老人桌 1 份与儿童桌 1 份。"
            "店员不凭记忆，而是回到转换时留存的分份来源记录，经可拆券设备把母券换发为 "
            f"{child_elder.new_no}（ELDER 来源 OLD-S1/D-ELDER）与 "
            f"{child_all.new_no}（ALL 来源 OLD-S2/D-ALL）。",
            "两张单份换发券分别在老人桌、儿童桌的旧式整刷机上交餐：受限老人份只去老人宴，"
            "通用份依“面向所有会场”批准可去儿童宴。母券状态置 reissued，lot_id 不变，重复办理会被已领取簿拦截。",
        ],
        "tables": [{
            "caption": "拆开后两桌交餐",
            "headers": ["桌单", "宴席", "换发券", "来源旧号", "捐款编号", "结果"],
            "rows": [
                [r_e.order_id, "老人餐", child_elder.new_no,
                 r_e.claims[0].source_old_no, r_e.claims[0].donation_id, r_e.disposition],
                [r_c.order_id, "儿童餐", child_all.new_no,
                 r_c.claims[0].source_old_no, r_c.claims[0].donation_id, r_c.disposition],
            ],
        }],
        "blocks": [{"heading": "换发记录", "data": shop2.reissues[-1].to_dict()}],
    })
    return {"sections": sections, "checks": checks}


# ------------------------------------------------- 最终验收班次
DEFAULT_ACCEPTANCE_CONFIG: dict[str, Any] = {
    "clock": CLOCK,
    "shop": {"shop_id": "GY-ACCEPT-01", "name": "验收公益店"},
    "banquets": [
        {"code": "ELDER", "name": "老人餐", "seats": 6, "custom": False},
        {"code": "CHILDREN", "name": "儿童餐", "seats": 4, "custom": True},
    ],
    "devices": [
        {"device_id": "SPLIT-01", "name": "班次唯一可拆券设备", "reissue_capacity": 1},
    ],
    "donations": [
        {"donation_id": "D-ELDER", "name": "敬老餐专项捐助", "scope": "ELDER"},
        {"donation_id": "D-ALL", "name": "社区通用餐捐助", "scope": "ALL"},
        {"donation_id": "D-CHILD-2026", "name": "2026新登记儿童营养捐款编号", "scope": "CHILDREN"},
    ],
    "vouchers": [
        {"key": "ACC-1", "holder": "H-ACC-1", "confirmation_id": "CF-ACC-1",
         "old": [{"old_no": "OLD-A1", "donation": "D-ELDER"},
                 {"old_no": "OLD-A2", "donation": "D-ALL"}]},
        {"key": "ACC-2", "holder": "H-ACC-2", "confirmation_id": "CF-ACC-2",
         "old": [{"old_no": "OLD-B1", "donation": "D-CHILD-2026"},
                 {"old_no": "OLD-B2", "donation": "D-ELDER"}]},
        {"key": "ACC-3", "holder": "H-ACC-3", "confirmation_id": "CF-ACC-3",
         "old": [{"old_no": "OLD-C1", "donation": "D-CHILD-2026"},
                 {"old_no": "OLD-C2", "donation": "D-ELDER"}]},
    ],
    "steps": [
        {"kind": "whole_order", "order_id": "T-ACC-E1", "banquet": "ELDER",
         "portions": 2, "voucher": "ACC-1", "equipment": "whole_reader",
         "note": "第一张老人桌整单；两路都有足够相容份量"},
        {"kind": "mixed_reissue", "voucher": "ACC-2", "device": "SPLIT-01",
         "tables": [
             {"order_id": "T-ACC-E2", "banquet": "ELDER", "portions": 1, "want_scope": "ELDER"},
             {"order_id": "T-ACC-C1", "banquet": "CHILDREN", "portions": 1, "want_scope": "CHILDREN"},
         ],
         "note": "已混合的老人/儿童份额，各有合法需求；使用唯一可拆券设备换发"},
        {"kind": "mixed_reissue", "voucher": "ACC-3", "device": "SPLIT-01",
         "tables": [
             {"order_id": "T-ACC-E3", "banquet": "ELDER", "portions": 1, "want_scope": "ELDER"},
             {"order_id": "T-ACC-C2", "banquet": "CHILDREN", "portions": 1, "want_scope": "CHILDREN"},
         ],
         "note": "第二张混合券同样需要拆券，但本班唯一设备额度已用尽 -> 待补"},
    ],
}


def load_acceptance_config(path: str | None = None) -> dict[str, Any]:
    path = path or os.path.join(DATA_DIR, "acceptance_shift.json")
    if path and os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return copy.deepcopy(DEFAULT_ACCEPTANCE_CONFIG)


def run_acceptance_shift(config: dict[str, Any] | None = None,
                         out_dir: str = OUTPUT_DIR) -> dict[str, Any]:
    cfg = config or load_acceptance_config()
    clock = cfg.get("clock", CLOCK)
    os.makedirs(out_dir, exist_ok=True)
    conv_path = os.path.join(out_dir, "conversion_acceptance.json")
    shop_path = os.path.join(out_dir, "shop_acceptance_ledger.json")

    win = ConversionWindow(new_no_prefix="NV-ACC", clock=clock, ledger_path=conv_path)
    for d in cfg["donations"]:
        win.register_donation_dict(d)
    shop_cfg = cfg.get("shop", {})
    shop = CharityShop(shop_id=shop_cfg.get("shop_id", "GY-ACCEPT-01"),
                       name=shop_cfg.get("name", "验收公益店"), clock=clock,
                       ledger_path=shop_path)
    for b in cfg["banquets"]:
        shop.register_banquet_dict(b)
    for d in cfg.get("devices", []):
        shop.register_device_dict(d)

    key_to_no: dict[str, str] = {}
    for spec in cfg["vouchers"]:
        for o in spec["old"]:
            win.register_old_voucher_dict({
                "old_no": o["old_no"], "holder_id": spec["holder"],
                "donation_id": o["donation"]})
        nv = _pair(win, spec["confirmation_id"], spec["old"], spec["holder"], at=clock)
        key_to_no[spec["key"]] = nv.new_no
        shop.register_credential(nv)

    # 办理前的领券人凭条（只含份数/适用宴席，不含捐赠来源）
    receipt_acc2_initial = win.holder_receipt(key_to_no["ACC-2"], shop.banquet_names())

    runner = ShiftRunner(shop)
    step_reports: list[dict[str, Any]] = []
    checks: list[dict[str, Any]] = []

    for step in cfg["steps"]:
        kind = step["kind"]
        if kind == "whole_order":
            no = key_to_no[step["voucher"]]
            order = TableOrder(step["order_id"], step["banquet"], step["portions"], no,
                               step.get("equipment", EquipmentKind.WHOLE_READER.value),
                               step.get("note", ""))
            ev = evaluate_safe(shop, order)
            result = runner.run_order(order)
            step_reports.append({
                "step": step["order_id"], "kind": kind, "note": step.get("note", ""),
                "voucher": no, "disposition": result.disposition,
                "both_routes_feasible": bool(
                    ev and ev.whole_feasible and ev.split_feasible),
                "evaluation": ev.to_dict() if ev else None,
                "result": result.to_dict(),
            })
            checks.append({
                "name": f"验收首单 {step['order_id']}：两路相容且真实交餐2份",
                "ok": result.disposition == Disposition.SERVED.value and len(result.claims) == 2
                      and (ev is not None and ev.whole_feasible and ev.split_feasible),
                "detail": result.to_dict(),
            })
            continue

        # mixed_reissue
        no = key_to_no[step["voucher"]]
        parent = shop.get_credential(no)
        # 换发前先对各桌单评估，证明整券路径不可行、分份相容
        pre_evals = []
        for t in step["tables"]:
            order = TableOrder(t["order_id"], t["banquet"], t["portions"], no,
                               EquipmentKind.WHOLE_READER.value)
            pre_evals.append(evaluate_safe(shop, order).to_dict())

        action: dict[str, Any] = {"step": step.get("note", ""), "kind": kind,
                                  "voucher": no, "pre_evaluations": pre_evals}
        try:
            children = shop.reissue_split(no, step["device"], at=clock)
            ris = shop.reissues[-1]
            action["reissue"] = ris.to_dict()
            table_results = []
            for t in step["tables"]:
                child = next(c for c in children
                             if c.lots[0].allows(t["banquet"])
                             and c.lots[0].scope == t.get("want_scope", c.lots[0].scope))
                child_order = TableOrder(t["order_id"], t["banquet"], t["portions"],
                                         child.new_no, EquipmentKind.WHOLE_READER.value,
                                         f"换发券 {child.new_no}")
                tr = runner.run_order(child_order)
                table_results.append({"table": t, "child_no": child.new_no,
                                     "result": tr.to_dict()})
            action["table_results"] = table_results
            action["disposition"] = Disposition.REISSUED.value + "→" + Disposition.SERVED.value
            step_reports.append(action)
            all_served = all(tr["result"]["disposition"] == Disposition.SERVED.value
                             for tr in table_results)
            checks.append({
                "name": f"混合券 {no}：唯一拆券设备换发后两桌各真实交餐",
                "ok": all_served and len(ris.child_nos) == 2,
                "detail": action,
            })
        except VoucherError as exc:
            # 设备额度用尽等：逐桌登记待补
            pendings = []
            for t in step["tables"]:
                rec = shop.record_pending(
                    t["order_id"], t["banquet"], t["portions"], no,
                    REASON_DEVICE_CAPACITY,
                    f"可拆券设备 {step['device']} 本班额度已用尽，混合券无法换发；"
                    "整券在不同宴席间无共同适用范围",
                    {"device": step["device"],
                     "device_state": shop.devices[step["device"]].to_dict(),
                     "pre_evaluations": pre_evals})
                pendings.append(rec.to_dict())
            action["error"] = f"{type(exc).__name__}: {exc}"
            action["pendings"] = pendings
            action["disposition"] = Disposition.PENDING.value
            step_reports.append(action)
            checks.append({
                "name": f"混合券 {no}：设备额度用尽 -> 两桌待补（不扣餐位）",
                "ok": "额度" in str(exc) and len(pendings) == 2
                      and all(p["status"] == Disposition.PENDING.value for p in pendings),
                "detail": action,
            })

    # 隐私/核验视图（取 ACC-2 母券与一张子券）
    trace_parent = win.clerk_trace(key_to_no["ACC-2"], shop.banquet_names())
    receipt_parent = win.holder_receipt(key_to_no["ACC-2"], shop.banquet_names())
    acc2_child = shop.credentials[f"{key_to_no['ACC-2']}-S1"]
    donation_names = {d.donation_id: d.name for d in win.donations.values()}
    trace_child = acc2_child.clerk_view(banquet_names=shop.banquet_names(),
                                        donation_names=donation_names)

    report = {
        "title": "最终验收班次：混合份额 + 唯一可拆券设备",
        "clock": clock,
        "config": cfg,
        "key_to_no": key_to_no,
        "steps": step_reports,
        "checks": checks,
        "ledger_report": shop.ledger_report(),
        "holder_receipt_acc2": receipt_parent,
        "holder_receipt_acc2_initial": receipt_acc2_initial,
        "clerk_trace_acc2": trace_parent,
        "clerk_trace_acc2_child": trace_child,
        "claims": [c.to_dict() for c in shop.claims],
        "pending": [p.to_dict() for p in shop.pending],
        "reissues": [r.to_dict() for r in shop.reissues],
        "conversion_ledger_path": conv_path,
        "shop_ledger_path": shop_path,
    }
    write_json(os.path.join(out_dir, "acceptance_report.json"), report)
    return report


def evaluate_safe(shop: CharityShop, order: TableOrder):
    from .engine import evaluate_order
    return evaluate_order(shop, order)


# ------------------------------------------------- 一百张旧券批量
def build_batch_window(envelope: dict[str, Any], prefix: str = "NV100",
                       clock: str = CLOCK, ledger_path: str | None = None
                       ) -> ConversionWindow:
    win = ConversionWindow(new_no_prefix=prefix, clock=clock, ledger_path=ledger_path)
    win.load_envelope(envelope)
    confs = [ExchangeConfirmation.from_dict(d)
             for d in envelope.get("exchange_confirmations", [])]
    win.convert_confirmations(confs)
    return win


def run_batch_100(envelope_path: str | None = None,
                  out_dir: str = OUTPUT_DIR) -> dict[str, Any]:
    envelope_path = envelope_path or os.path.join(DATA_DIR, "old_vouchers_100.json")
    with open(envelope_path, "r", encoding="utf-8") as f:
        envelope = json.load(f)
    os.makedirs(out_dir, exist_ok=True)
    clock = envelope.get("meta", {}).get("clock", CLOCK)

    # 路线一（选定完成的办理过程）：分份独立匹配
    win_s = build_batch_window(
        envelope, prefix="NV100", clock=clock,
        ledger_path=os.path.join(out_dir, "conversion_batch_100.json"))
    shop_s = CharityShop(shop_id="GY-BATCH-SPLIT", clock=clock,
                         ledger_path=os.path.join(out_dir, "shop_batch_split.json"))
    for b in envelope["banquets"]:
        shop_s.register_banquet_dict(b)
    split_items = run_split_batch(shop_s, list(win_s.new_vouchers.values()))

    # 路线二对照：签整券
    win_w = build_batch_window(envelope, prefix="NV100W", clock=clock)
    shop_w = CharityShop(shop_id="GY-BATCH-WHOLE", clock=clock,
                         ledger_path=os.path.join(out_dir, "shop_batch_whole.json"))
    for b in envelope["banquets"]:
        shop_w.register_banquet_dict(b)
    whole_items = run_whole_batch(shop_w, list(win_w.new_vouchers.values()))

    # 旧号防重检查
    anti_reuse: list[dict[str, Any]] = []
    first_conf = envelope["exchange_confirmations"][0]
    try:
        win_s.convert(ExchangeConfirmation.from_dict(first_conf))
        anti_reuse.append({"name": "首条确认记录重放", "ok": False, "detail": "未拒绝"})
    except VoucherError as exc:
        anti_reuse.append({"name": "首条确认记录重放被拒", "ok": True,
                           "detail": f"{type(exc).__name__}: {exc}"})
    old_pair = first_conf["old_nos"]
    try:
        win_s.convert(ExchangeConfirmation(
            "CF-REUSE-CHECK", tuple(old_pair), first_conf["holder_id"], clock))
        anti_reuse.append({"name": "旧号跨确认重复兑换", "ok": False, "detail": "未拒绝"})
    except OldVoucherUsedError as exc:
        anti_reuse.append({"name": f"旧号 {old_pair[0]}/{old_pair[1]} 重复兑换被拒",
                           "ok": True, "detail": str(exc)})

    def summarize(items):
        served = [i for i in items if i.disposition == Disposition.SERVED.value]
        pending = [i for i in items if i.disposition == Disposition.PENDING.value]
        return {
            "新券总数": len(items),
            "可收下并交餐": len(served),
            "待补/拒收": len(pending),
            "已交份数": sum(len(i.claims) for i in served),
            "待补券号": [i.new_no for i in pending],
            "待补原因分布": _count(i.pending.reason for i in pending if i.pending),
        }

    split_report = [i.to_dict() for i in split_items]
    whole_report = [i.to_dict() for i in whole_items]
    report = {
        "title": "一百张旧券换面额 · 公益店受理清单",
        "source_file": envelope_path,
        "clock": clock,
        "旧券总数": len(envelope["old_vouchers"]),
        "确认记录数": len(envelope["exchange_confirmations"]),
        "转换后新券数": len(win_s.new_vouchers),
        "已用旧号数": len(win_s.used_old_nos),
        "未用旧券数": len(win_s.unused_old_vouchers()),
        "donations": envelope["donations"],
        "banquets": envelope["banquets"],
        "split_route_summary": summarize(split_items),
        "whole_route_summary": summarize(whole_items),
        "anti_reuse_checks": anti_reuse,
        "split_items": split_report,
        "whole_items": whole_report,
        "shop_split_ledger": shop_s.ledger_report(),
        "shop_whole_ledger": shop_w.ledger_report(),
    }
    write_json(os.path.join(out_dir, "batch_report.json"), report)
    return report


def _count(values: Any) -> dict[str, int]:
    out: dict[str, int] = {}
    for v in values:
        out[v] = out.get(v, 0) + 1
    return out


# ------------------------------------------------- 总入口
def run_demo(out_dir: str = OUTPUT_DIR) -> dict[str, Any]:
    os.makedirs(out_dir, exist_ok=True)
    narrative = run_narrative_variants(out_dir)
    route_w = run_route_whole_demo(out_dir)
    acceptance = run_acceptance_shift(out_dir=out_dir)
    batch = run_batch_100(out_dir=out_dir)

    all_checks = (narrative["checks"] + route_w["checks"]
                  + acceptance["checks"] + batch["anti_reuse_checks"])
    passed = sum(1 for c in all_checks if c.get("ok"))

    rules = [
        "升级合约：每 2 份旧餐量（两张旧券）换 1 张面值 2 份的新券；同持有人可混用不同捐助人的份量。",
        "用途跟随真实餐量：每份 PortionLot 在兑换时快照捐款批准范围；ELDER 受限份只能老人餐，"
        "CHILDREN/自定义宴席受限份只能对应宴席，ALL 通用份可去所有会场。",
        "旧号用过不可重复换：转换窗口以 used_old_nos + 转换登记簿去重，确认记录不可重放。",
        "公益店独立掌握宴席种类、可交餐位与已领取簿；只接到转换凭据才上餐；餐位扣减后不重复使用，领取按 lot_id 去重。",
        "路线一（选定完成）：保留每份独立来源，可在可拆券柜台分宴交餐；遇整券设备先经唯一可拆券设备换发为单份券。",
        "路线二（对照实现）：两份有共同适用宴席时签整券走旧式整刷机；需求拆开时回到可验证分份记录再换。",
        "隐私边界：领券人视图只有份数与适用宴席；店员视图可验用途并查来源旧号/捐款编号。",
        "输入开放：捐款编号与宴席 code（含儿童餐、低糖餐等自定义宴席）均由 JSON 输入登记，无需改代码。",
    ]

    sections = narrative["sections"] + route_w["sections"]
    sections.append(_acceptance_section(acceptance))
    sections.append(_batch_section(batch))

    conclusions = [
        f"全部自动核验项 {passed}/{len(all_checks)} 通过。",
        "情形一（NV-NAR-0001=[老人,通用]，老桌2餐位）：真实交餐 2 份。",
        "情形二（首份用途改为儿童餐）：老人桌仅 1 份相容，原两份整单登记待补（PURPOSE_MISMATCH）。",
        "情形三（用途恢复但老人餐位仅剩1）：仍登记待补（SEAT_SHORTFALL），不超发。",
        f"验收班次：首单 {acceptance['key_to_no']['ACC-1']} 经整券路径真实交餐 2 份（两路均可行）；"
        f"混合券 {acceptance['key_to_no']['ACC-2']} 经 SPLIT-01 换发后老人/儿童各真实交餐 1 份；"
        f"混合券 {acceptance['key_to_no']['ACC-3']} 因唯一拆券设备额度（1单）用尽，两桌登记待补。",
        f"一百张旧券 -> {batch['转换后新券数']} 张两份新券，旧号全部用讫；"
        f"分份路线下公益店可完整收下 {batch['split_route_summary']['可收下并交餐']} 张，"
        f"整券路线下可签收 {batch['whole_route_summary']['可收下并交餐']} 张；明细见 output/batch_report.json。",
    ]

    report = {
        "title": "社区餐券换面额 · 转换窗口/公益店 全流程办理报告",
        "clock": CLOCK,
        "rules": rules,
        "sections": sections,
        "checks": all_checks,
        "checks_passed": passed,
        "checks_total": len(all_checks),
        "conclusions": conclusions,
        "acceptance_summary": {
            "key_to_no": acceptance["key_to_no"],
            "ledger_report": acceptance["ledger_report"],
            "dispositions": [s.get("disposition") for s in acceptance["steps"]],
        },
        "batch_summary": {
            "旧券": batch["旧券总数"], "新券": batch["转换后新券数"],
            "split": batch["split_route_summary"], "whole": batch["whole_route_summary"],
        },
    }
    write_json(os.path.join(out_dir, "demo_report.json"), report)
    transcript = render_transcript(report)
    with open(os.path.join(out_dir, "demo_transcript.md"), "w", encoding="utf-8") as f:
        f.write(transcript)
    return report


def _acceptance_section(acc: dict[str, Any]) -> dict[str, Any]:
    rows = []
    for s in acc["steps"]:
        if s["kind"] == "whole_order":
            r = s["result"]
            rows.append([s.get("order_id", s["step"]), s["voucher"], "整券/整刷机",
                         "两路可行" if s["both_routes_feasible"] else "—",
                         r["disposition"], len(r["claims"]), ""])
        else:
            if "reissue" in s:
                detail = "换发 " + ",".join(s["reissue"]["child_nos"])
                served = sum(1 for t in s["table_results"]
                             if t["result"]["disposition"] == Disposition.SERVED.value)
                rows.append([s["voucher"], s["voucher"], "可拆券设备换发+分宴交餐",
                             "—", f"{s['disposition']}（交餐{served}份）",
                             served, detail])
            else:
                rows.append([s["voucher"], s["voucher"], "需要换发但设备额度用尽",
                             "—", s["disposition"], 0, s.get("error", "")])
    return {
        "title": "最终验收班次 · 第一张老人桌 + 混合老人/儿童份额 + 仅一台可拆券设备",
        "paragraphs": [
            "输入 acceptance_shift.json 登记新捐款编号 D-CHILD-2026 与自定义宴席 CHILDREN（儿童餐，4 餐位）、"
            "ELDER（6 餐位），以及唯一设备 SPLIT-01（本班换发额度 1 单）。",
            "ACC-1=[ELDER 来源 OLD-A1/D-ELDER, ALL 来源 OLD-A2/D-ALL]：老人桌 T-ACC-E1 要 2 份；"
            "评估显示整券与分份两路均可行，按整券路径在旧式整刷机真实交餐 2 份。",
            "ACC-2=[CHILDREN 来源 OLD-B1/D-CHILD-2026, ELDER 来源 OLD-B2/D-ELDER]："
            "老人桌 T-ACC-E2 与儿童桌 T-ACC-C1 各有 1 份合法需求；两用途无共同宴席，"
            "经 SPLIT-01 换发为 NV-ACC-0002-S1/S2 后，分别在儿童宴、老人宴真实交餐各 1 份。",
            "ACC-3 同为混合券，第二张需要换发时 SPLIT-01 额度已被 ACC-2 用掉，"
            "整券又无共同适用宴席，T-ACC-E3/T-ACC-C2 各登记待补；餐位与领取簿不受影响。",
        ],
        "tables": [{
            "caption": "验收班次办理结果（真实交餐 / 换发 / 待补）",
            "headers": ["对象", "凭据", "办理路径", "两路相容", "结果", "交餐份数", "说明"],
            "rows": rows,
        }, {
            "caption": "验收班次已领取簿",
            "headers": ["领取记录", "宴席", "桌单", "换发/母券", "来源旧号", "捐款编号", "用途"],
            "rows": [[c["claim_id"], c["banquet_name"], c["order_id"], c["credential_no"],
                      c["source_old_no"], c["donation_id"], c["scope"]]
                     for c in acc["claims"]],
        }, {
            "caption": "验收班次待补簿",
            "headers": ["待补号", "桌单", "宴席", "凭据", "原因码", "说明"],
            "rows": [[p["pending_id"], p["order_id"], p["banquet_code"], p["credential_no"],
                      p["reason"], p["reason_text"]] for p in acc["pending"]],
        }],
        "blocks": [
            {"heading": "ACC-2 领券人凭条（办理前；仅份数与适用宴席，无捐赠来源）",
             "data": acc.get("holder_receipt_acc2_initial", acc["holder_receipt_acc2"])},
            {"heading": "ACC-2 店员来源核验（办理后母券视图）", "data": acc["clerk_trace_acc2"]},
            {"heading": "ACC-2-S1 换发子券店员核验", "data": acc["clerk_trace_acc2_child"]},
            {"heading": "店台账汇总", "data": acc["ledger_report"]},
        ],
    }


def _batch_section(batch: dict[str, Any]) -> dict[str, Any]:
    def rows_for(items, limit=60):
        rows = []
        for i in items[:limit]:
            if i["assignments"]:
                detail = "; ".join(
                    f"{a['lot_id']}->{a['banquet_code']}"
                    f"({a['source_old_no']}/{a['donation_id']})"
                    for a in i["assignments"])
            elif i["pending"]:
                detail = i["pending"]["reason_text"]
            else:
                detail = ""
            rows.append([i["new_no"], i["disposition"], i["route"], i["reason"], detail])
        return rows

    split_accepted = [i for i in batch["split_items"]
                     if i["disposition"] == Disposition.SERVED.value]
    split_pending = [i for i in batch["split_items"]
                     if i["disposition"] != Disposition.SERVED.value]
    return {
        "title": f"标题问题 · 一百张旧券换面额后公益店能收下哪几张（{batch['转换后新券数']} 张新券）",
        "paragraphs": [
            f"输入信封含 {batch['旧券总数']} 张旧券、{len(batch['donations'])} 笔捐款批准范围"
            f"（含新捐款编号 D-CHILD / D-DIA）与 {batch['确认记录数']} 条确认；"
            f"按同持有人两两配对签发 {batch['转换后新券数']} 张面值两份新券，"
            f"{batch['已用旧号数']} 个旧号全部标记用讫，无剩余未用旧券。",
            f"公益店班次宴席与餐位：" +
            "；".join(f"{b['name']}({b['code']}) {b['seats']} 位" for b in batch["banquets"]) + "。",
            f"选定的分份路线（路线一）逐份匹配用途与餐位、整券原子受理："
            f"可完整收下并真实交餐 {batch['split_route_summary']['可收下并交餐']} 张"
            f"（共 {batch['split_route_summary']['已交份数']} 份），"
            f"待补 {batch['split_route_summary']['待补/拒收']} 张"
            f"（原因分布 {batch['split_route_summary']['待补原因分布']}）。",
            f"对照的整券路线：可签收 {batch['whole_route_summary']['可收下并交餐']} 张，"
            f"待补 {batch['whole_route_summary']['待补/拒收']} 张；"
            "差异来自混合受限用途券在整券设备上无共同宴席，需换发后才能分宴。",
            "下表列出分份路线全部受理/待补券（完整 JSON 见 output/batch_report.json）。",
        ],
        "tables": [{
            "caption": f"分份路线受理清单（受理 {len(split_accepted)} / 待补 {len(split_pending)}）",
            "headers": ["新券号", "结果", "路径", "原因码", "分份去向与来源"],
            "rows": rows_for(batch["split_items"]),
        }],
        "blocks": [
            {"heading": "分份路线汇总", "data": batch["split_route_summary"]},
            {"heading": "整券路线汇总（对照）", "data": batch["whole_route_summary"]},
            {"heading": "旧号防重检查", "data": batch["anti_reuse_checks"]},
        ],
    }
