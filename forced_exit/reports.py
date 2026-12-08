"""把 RoundReport / CompareReport 渲染为中文 Markdown 报告。"""
from __future__ import annotations

from typing import Any, Union

from .engine import CompareReport, RoundReport


def fnum(x: Any) -> str:
    try:
        v = float(x)
        if abs(v - round(v)) < 1e-9:
            return str(int(round(v)))
        return f"{v:.2f}".rstrip("0").rstrip(".")
    except (TypeError, ValueError):
        return str(x)


def _table(headers: list[str], rows: list[list[Any]]) -> str:
    out = ["| " + " | ".join(headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in rows:
        out.append("| " + " | ".join(str(c).replace("\n", " ") for c in row) + " |")
    return "\n".join(out)


_BUCKET_TITLE = {
    "IMMEDIATE": "可立即平掉（本窗）",
    "NEXT_WINDOW": "等下一窗口/后续格",
    "LOCKED_COMBO": "按合同不能拆开的还券组合",
    "BLOCKED": "托管硬约束不可释放",
    "WAITING_RECEIPT": "回执未齐待确认",
}


def render_round_md(r: RoundReport) -> str:
    d = r.to_dict()
    lines: list[str] = []
    lines.append(f"# 强制退仓编排报告：{r.title}")
    lines.append("")
    lines.append(f"- 场景：`{r.scenario_id}`")
    lines.append(f"- 客户：{r.customer_name}（`{r.customer_id}`）")
    lines.append(f"- 托管结算柜：{r.custodian_name}（`{r.custodian_id}`）")
    lines.append(f"- 承诺方式：{'逐项承诺 ITEM（每腿后重算）' if r.mode == 'ITEM' else '整批预授权 BATCH（齐批核销释放）'}")
    lines.append(f"- 评估 horizon：第 0–{r.horizon_cell} 格；货币单位：元")
    if r.correction_ids:
        lines.append(f"- 应用来源更正：{', '.join(f'`{c}`' for c in r.correction_ids)}")
    if r.review_summary.get("price_overrides") or r.review_summary.get("pledge_records"):
        lines.append(
            f"- 复核员另录覆盖：价格 {len(r.review_summary['price_overrides'])} 条、质押 {len(r.review_summary['pledge_records'])} 条"
        )
    lines.append("")
    lines.append(f"> **结论：{r.headline}**")
    lines.append("")

    # 1. 价格快照
    lines.append("## 1. 同一场景估值快照（批准压力表 + 更正/复核留痕）")
    snap_rows = []
    source_label = {"APPROVED": "批准", "SOURCE_CORRECTION": "来源更正", "REVIEWER": "复核另录"}
    for q in d["snapshot"]:
        snap_rows.append([q["instrument"], q.get("note", ""), fnum(q["net_unit"]), source_label.get(q["source"], q["source"]), q["source_id"]])
    lines.append(_table(["标的", "说明", "单位净回款", "来源", "来源号"], snap_rows))
    lines.append("")
    lines.append("付款单（含负债更正留痕）：")
    obl_rows = []
    for o in d["obligations"]:
        amt = fnum(o["amount"])
        if o.get("corrected_from") is not None:
            amt += f"（批准原值 {fnum(o['corrected_from'])}，更正号 {o.get('correction_id')}）"
        obl_rows.append([o["obligation_id"], o["title"], amt, f"第{o['due_cell']}格", "不可延" if not o["deferrable"] else "可延"])
    lines.append(_table(["付款单", "事由", "金额", "截止", "可延性"], obl_rows))
    lines.append("")

    # 2. 分桶清单
    lines.append("## 2. 强制退出清单（分桶；组合在同一场景净额化）")
    req = d["valuation_request"]
    units_by_id = {u["unit_id"]: u for u in req["units"]}
    views = req["custody_views"]
    for bucket, title in _BUCKET_TITLE.items():
        ids = req["buckets"].get(bucket, [])
        if not ids:
            continue
        lines.append(f"### {title}（{len(ids)} 个单元）")
        rows = []
        for uid in ids:
            u = units_by_id[uid]
            v = views[uid]
            val = u.get("valuation") or {}
            leg_desc = ", ".join(
                f"{l['leg_id']}({l['side'][:1]}×{fnum(l['quantity'])}@{fnum(l['unit_net'])}→{fnum(l['signed_cash'])})"
                for l in val.get("legs", [])
            )
            rows.append([
                uid,
                "不可拆组合" if u["kind"] == "COMBO" else "单腿",
                u["title"],
                leg_desc,
                fnum(val.get("net_valued", 0)),
                fnum(v.get("window_realizable", 0)),
                ("第" + str(v["completable_cell"]) + "格") if v.get("completable_cell") is not None else "不可齐/缺失",
                v.get("blocked_reason") or ("缺腿：" + ",".join(v.get("missing_legs", [])) if v.get("missing_legs") else ""),
            ])
        lines.append(_table(
            ["单元", "类型", "名称", "腿估值（同快照带符号）", "组合净回款", "当窗真正可用", "可齐格", "托管核验/原因"],
            rows,
        ))
        lines.append("")
    lines.append(f"纯估值最小路线：`{req['valuation_plan']['route_id']}` → {', '.join(req['valuation_plan']['unit_ids']) or '空'}，"
                 f"估值覆盖 {fnum(req['valuation_plan']['valuation_cover'])} / 目标 {fnum(req['valuation_plan']['target_total'])}，"
                 f"动 {req['valuation_plan']['move_leg_count']} 条腿。")
    lines.append("")

    # 3. 路线择优
    lines.append("## 3. 路线枚举与择优（同一时点多个足额方案优先少动仓位）")
    eval_rows = []
    for row in d["route_evaluations"]:
        rt = row["route"]
        eval_rows.append([
            row.get("rank", ""),
            rt["route_id"],
            ", ".join(rt["unit_ids"]) or "（空）",
            fnum(row["valuation_cover"]),
            "是" if row["valuation_feasible"] else "否",
            "是" if row["all_paid"] else "否",
            fnum(row["total_paid"]),
            fnum(row["open_shortfall_amount"]),
            row["move_leg_count"],
            ";".join(f"{k}:{v}" for k, v in row["payment_status"].items()),
        ])
    lines.append(_table(
        ["排名", "路线", "单元", "估值覆盖", "估值足额", "托管付清", "实付", "未付缺口", "动腿数", "各单状态"],
        eval_rows,
    ))
    lines.append("")
    lines.append(f"**选定路线：`{d['chosen_route']['route_id']}`**，单元：{', '.join(d['chosen_route']['unit_ids']) or '（空）'}"
                 + (f"，批次 `{d['chosen_route']['batch_id']}`" if d["chosen_route"].get("batch_id") else "") + "。")
    lines.append("")

    # 4. 托管结算
    ex = d["execution"]
    lines.append("## 4. 托管结算柜：实到账、账页与冲减时间线")
    lines.append(f"- 目标合计 {fnum(ex['total_due'])}；实付合计 {fnum(ex['total_paid'])}；"
                 f"期末可用现金 {fnum(ex['ending_free_cash'])}；冻结/在途 {fnum(ex['ending_held_cash'])}；"
                 f"全部付清：{'是' if ex['all_paid'] else '否'}；未结缺口 {fnum(ex['open_shortfall_amount'])}。")
    lines.append("")
    tl_rows = [[t.get("cell"), t.get("phase"), t.get("detail", "")] for t in ex["timeline"]]
    lines.append(_table(["格", "阶段", "事件"], tl_rows))
    lines.append("")
    pay_rows = []
    for oid, p in ex["payments"].items():
        allocs = "; ".join(f"第{a['cell']}格 {fnum(a['amount'])}" for a in p["allocations"]) or "—"
        pay_rows.append([oid, fnum(p["amount_due"]), fnum(p["amount_paid"]), p["status"],
                         f"第{p['paid_cell']}格" if p.get("paid_cell") is not None else "—",
                         "是" if p.get("late") else "否", allocs, p.get("shortfall_id") or "—"])
    lines.append(_table(["付款单", "应付", "已付", "状态", "付清格", "逾期补付", "冲减明细", "缺口记录"], pay_rows))
    lines.append("")

    if ex["shortfalls"]:
        lines.append("### 欠款 / 待确认台账（按所选路线承诺记录，原单可回查）")
        sf_rows = []
        for s in ex["shortfalls"]:
            sf_rows.append([s["shortfall_id"], s["obligation_id"], s["kind"], s["status"],
                            f"第{s['opened_cell']}格",
                            f"第{s['expected_cure_cell']}格" if s.get("expected_cure_cell") is not None else "—",
                            fnum(s["amount"]), s["commitment"]])
        lines.append(_table(["记录号", "付款单", "类型", "状态", "开立格", "预计补付格", "金额", "路线承诺"], sf_rows))
        lines.append("")
    if ex["gaps"]:
        lines.append("### 到账回执缺口")
        gap_rows = [[g["gap_id"], g["leg_id"], g["unit_id"], f"第{g['expected_cell']}格", g["detail"]] for g in ex["gaps"]]
        lines.append(_table(["缺口号", "腿", "单元", "应有格", "说明"], gap_rows))
        lines.append("")

    # 5. 退出订单回查
    lines.append("## 5. 已退出仓位与原单回查")
    ord_rows = []
    for oid, o in ex["orders"].items():
        refs = "; ".join(f"{k}→{v}" for k, v in o["receipt_refs"].items()) or "—"
        ord_rows.append([o["order_id"], o["unit_id"], o["unit_kind"], o["status"],
                         f"第{o['written_off_cell']}格" if o.get("written_off_cell") is not None else "—",
                         o["mode"], refs])
    lines.append(_table(["退出单", "单元", "类型", "状态", "核销格", "承诺", "回执号"], ord_rows))
    trace = d["residual_trace"]["original_order_trace"]
    lines.append("")
    lines.append(f"回查索引：路线 `{trace['route_id']}`" + (f" / 批次 `{trace['batch_id']}`" if trace.get("batch_id") else "")
                 + f"；付款单 {', '.join(trace['obligation_ids'])}；回执号 {', '.join(trace['receipt_numbers']) or '—'}。")
    lines.append("")

    # 6. 剩余尾部
    lines.append("## 6. 留下的余头寸风险及保留原因")
    res_rows = []
    for res in d["residuals"]:
        res_rows.append([res["leg_id"], res["instrument"], f"{res['side']}×{fnum(res['quantity'])}",
                         fnum(res["pressure_unit_net"]), fnum(res["stressed_exposure"]),
                         res["reason_code"], res["reason"]])
    if res_rows:
        lines.append(_table(["腿", "标的", "持仓", "压力表单价", "压力敞口", "原因码", "保留原因"], res_rows))
    else:
        lines.append("无剩余头寸。")
    lines.append("")

    # 7. 说明
    lines.append("## 7. 编排说明与纪律")
    for e in r.explanations:
        lines.append(f"- {e}")
    lines.append("")
    return "\n".join(lines)


def render_compare_md(c: CompareReport) -> str:
    d = c.to_dict()
    lines: list[str] = []
    lines.append(f"# 托管行切换对比报告：{c.title}")
    lines.append("")
    lines.append(f"- 客户：{c.customer_id}")
    lines.append(f"> **核心回答：{c.answer}**")
    lines.append("")
    diff = d["diff"]
    lines.append("## 同模型前提（两次运行完全一致）")
    t = diff["same_pressure_table"]
    lines.append(_table(
        ["项", "值"],
        [["压力表", t["table_id"]], ["X 批准净回款", fnum(t["x_net_unit_approved"])],
         ["Y 批准净回款", fnum(t["y_net_unit_approved"])], ["更正", "无"], ["说明", t["note"]]],
    ))
    lines.append("")
    lines.append("## 清单变化对照")
    o, n = diff["old_custodian"], diff["new_custodian"]
    lines.append(_table(
        ["维度", f"旧柜 {o['custodian_id']}", f"新柜 {n['custodian_id']}"],
        [
            ["托管行名称", o["custodian_name"], n["custodian_name"]],
            ["纯估值最小清单", ", ".join(o["valuation_plan"]["unit_ids"]) or "空",
             ", ".join(n["valuation_plan"]["unit_ids"]) or "空"],
            ["实际选定路线", ", ".join(o["chosen_route"]["unit_ids"]) or "空",
             ", ".join(n["chosen_route"]["unit_ids"]) or "空"],
            ["是否付清", "是" if o["all_paid"] else "否", "是" if n["all_paid"] else "否"],
            ["实付金额", fnum(o["total_paid"]), fnum(n["total_paid"])],
            ["未结缺口", fnum(o["open_shortfall"]), fnum(n["open_shortfall"])],
            ["欠款记录", "; ".join(s["shortfall_id"] for s in o["arrears"]) or "无",
             "; ".join(s["shortfall_id"] for s in n["arrears"]) or "无"],
            ["保留尾部腿", ", ".join(o["residual_leg_ids"]), ", ".join(n["residual_leg_ids"])],
            ["尾部原因", json_dumps(o["residual_reasons"]), json_dumps(n["residual_reasons"])],
            ["X 当窗可实现", fnum(o["x_custody"]["window_realizable"]), fnum(n["x_custody"]["window_realizable"])],
            ["X 阻塞原因", o["x_custody"]["blocked_reason"] or "无", n["x_custody"]["blocked_reason"] or "无"],
            ["质押档案", "无", "; ".join(f"{p['pledge_id']}/{p['leg_id']}/{p['pledgee']}" for p in n["pledges"]) or "无"],
        ],
    ))
    lines.append("")
    chg = diff["list_change"]
    lines.append("**清单差异**：")
    lines.append(f"- 从可执行清单移除：{', '.join(chg['removed_from_executable_list']) or '无'}")
    lines.append(f"- 新加入可执行清单：{', '.join(chg['added_to_executable_list']) or '无'}")
    lines.append(f"- 新增质押尾部腿：{', '.join(chg['new_tail_legs']) or '无'}")
    lines.append(f"- 缺口变化：{fnum(chg['shortfall_change'])} 元")
    lines.append("")
    for cid, rep in c.runs.items():
        lines.append("\n---\n")
        lines.append(render_round_md(rep))
    return "\n".join(lines)


def json_dumps(obj: Any) -> str:
    import json
    return json.dumps(obj, ensure_ascii=False)


def render_markdown(obj: Union[RoundReport, CompareReport]) -> str:
    if isinstance(obj, CompareReport):
        return render_compare_md(obj)
    return render_round_md(obj)
