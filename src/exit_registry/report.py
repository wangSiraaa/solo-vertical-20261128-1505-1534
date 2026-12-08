"""Human-readable and machine-readable handover artifacts."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=False) + "\n", encoding="utf-8")


def md_table(headers: List[str], rows: Iterable[List[Any]]) -> str:
    out = ["| " + " | ".join(headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in rows:
        cells = []
        for value in row:
            text = "" if value is None else str(value)
            text = text.replace("|", "\\|").replace("\n", " ")
            cells.append(text)
        out.append("| " + " | ".join(cells) + " |")
    return "\n".join(out)


def _detail_rows(plan_dict: Mapping[str, Any]) -> List[List[Any]]:
    rows = []
    for row in plan_dict.get("detail_rows", []):
        rows.append([
            row["effective_day"],
            row["sequence"],
            row["case_id"],
            row["validator_id"],
            row["node_id"],
            row["chain_order"],
            row["allocated_units"],
            row["remaining_after"],
            row["day_end_effective_weight"],
        ])
    return rows


def _margin_rows(report_dict: Mapping[str, Any]) -> List[List[Any]]:
    rows = []
    for check in report_dict.get("checks", []):
        remaining = check["remaining_healthy"]
        rows.append([
            "服务组" if check["scope_type"] == "service_group" else "电源支路",
            check["scope_id"],
            check["scope_name"],
            check["required"],
            ", ".join(remaining) or "（无）",
            len(remaining),
            check["margin"],
            "达标" if check["ok"] else "不达标",
        ])
    return rows


def _card_rows(cards: Iterable[Mapping[str, Any]]) -> List[List[Any]]:
    rows = []
    for card in cards:
        fault = card.get("active_fault")
        rows.append([
            card.get("card_no"),
            card.get("asset_no"),
            card.get("name"),
            card.get("state"),
            card.get("duty_status"),
            fault.get("reason") if fault else "—",
        ])
    return rows


def render_exit_details(report: Mapping[str, Any]) -> str:
    q = report["queue_scenarios"]
    lines = [
        "# 退出明细（按生效日交付运营方）",
        "",
        "排队唯一顺序：本地确认链坐标 `(批号, 高度, 交易位置)` 升序。每日配额独立、不结转；",
        "某笔当日只分到一部分时，余数保留在队首并于下一生效日继续。",
        "",
        "## 1. 首日配额 5：甲 2 + 乙 3",
        "",
        q["baseline_quota5"]["conclusion"],
        "",
        md_table(
            ["生效日", "序号", "退出案", "验证人", "机器", "链坐标", "本次份额", "剩余", "日末有效权重"],
            _detail_rows(q["baseline_quota5"]["plan"]),
        ),
        "",
        "## 2. 确认链把首日配额改为 4",
        "",
        q["chain_adjusted_quota4"]["conclusion"],
        "",
        md_table(
            ["生效日", "序号", "退出案", "验证人", "机器", "链坐标", "本次份额", "剩余", "日末有效权重"],
            _detail_rows(q["chain_adjusted_quota4"]["plan"]),
        ),
        "",
        "## 3. 夹在两笔申请之间的权重登记重放",
        "",
        "```json",
        json.dumps(q["weight_replay"]["checks"], ensure_ascii=False, indent=2),
        "```",
        "",
        "## 4. 最终两组共用热备夜班的跨日明细",
        "",
        report["final_two_group_shared_spare_night"]["handover"]["successor_note"],
        "",
        md_table(
            ["生效日", "序号", "退出案", "验证人", "机器", "链坐标", "本次份额", "剩余", "日末有效权重"],
            _detail_rows(report["final_two_group_shared_spare_night"]["exit_plan"]),
        ),
        "",
    ]
    return "\n".join(lines)


def render_recycling_order(report: Mapping[str, Any]) -> str:
    final = report["final_two_group_shared_spare_night"]
    opt = final["committed_optimal_batch"]
    optimization = final["candidate_optimization"]
    lines = [
        "# 最优腾柜回收单（两组共用热备夜班）",
        "",
        f"夜班：`{opt['night']}`；办理策略：`{opt['strategy']}`；登记状态版本：`v{opt['version']}`。",
        "",
        f"**可兑现最大回收价：{opt['total_price']}**；本批拆机资产：`{', '.join(opt['selected_node_ids'])}`。",
        "",
        "## 回收/搬运顺序（同价按资产号排序）",
        "",
        md_table(
            ["顺序", "资产号", "卡号", "回收价"],
            [[item["order"], item["asset_no"], item["card_no"], item["recycling_price"]]
             for item in optimization["recycling_order"]],
        ),
        "",
        "## 办理后全组与支路健康余量",
        "",
        md_table(
            ["类型", "编号", "名称", "要求保留", "余健康节点", "剩余台数", "超额余量", "结论"],
            _margin_rows(final["final_constraint_report"]),
        ),
        "",
        "## 明确不纳入本批的高价/在架机器",
        "",
        md_table(["机器", "报价", "不办原因"], [[x["asset_no"], x["price"], x["reason"]] for x in final["excluded_or_retained"]]),
        "",
        "## 登记拆机后按卡号查看仍在值守的机器",
        "",
        md_table(
            ["卡号", "资产号", "名称", "机架状态", "值守状态", "故障"],
            _card_rows(final["cards_after_removal"]),
        ),
        "",
        "H（`CARD-H003`）同时出现在 G1 与 G2 清单中，并分别作为两组达标后的健康热备计数；",
        "同一台合格健康机可以同时计入两组，不需要拆成两份物理机。",
        "",
    ]
    return "\n".join(lines)


def _trace_table(events: List[Mapping[str, Any]]) -> str:
    rows = []
    for event in events:
        detail = {k: v for k, v in event.items() if k not in {"seq", "stage"}}
        rows.append([event.get("seq"), event.get("stage"), json.dumps(detail, ensure_ascii=False, default=str)])
    return md_table(["#", "阶段", "细节"], rows)


def render_main_report(report: Mapping[str, Any]) -> str:
    basic_p = report["basic_success"]["protected"]
    basic_l = report["basic_success"]["late_confirm"]
    q4 = report["quota_four_first_night_blocked"]
    fault_p = report["afternoon_fault_returns_order"]["protected"]
    fault_l = report["afternoon_fault_returns_order"]["late_confirm"]
    conc_p = report["concurrency_experiment"]["protected_waits_for_first_commit"]
    conc_l = report["concurrency_experiment"]["late_confirm_second_goes_first"]
    final = report["final_two_group_shared_spare_night"]

    lines: List[str] = [
        "# 组网课堂退出登记簿运行报告",
        "",
        "本程序仅使用 Python 标准库；队列顺序只认本地确认链坐标 `(批号, 高度, 交易位置)`。",
        "两条并发路线均已实现并运行：`protected`（原机架记录短期保护）与 `late-confirm`（临办重算整批并登记版本）。",
        "",
        "## 一、哪台能在今晚真正拆下机架",
        "",
        md_table(
            ["场景", "链上配额结果", "机架冗余/故障", "今晚结论"],
            [
                ["配额5 + 真实健康热备 H，只拆乙", "甲2、乙3均于首日生效", "拆 B 后 H 同时计入 G1/G2，并满足 G1/BR-1", "**乙机 AST-B002 可办，两路均成功**"],
                ["首日配额据确认链改为4", "甲2后乙仅2，余1次日生效", "首晚无需进入拆机登记", "**乙首晚不可拆，余数留队首**"],
                ["照旧5，但 H 下午实报故障", "乙已全退", "H 故障后 G1/BR-1 健康余量0", "**退回乙机拆机单，两路均重算拒绝**"],
                ["两组共用 H 的最优夜班", "A2/B3 首日，C1/E1 次日", "A/B/C 拆除后 H 同时满足 G1/G2，D 满足 BR-2", "**最优批 A+B+C，总价390，已登记拆机**"],
            ],
        ),
        "",
        "## 二、普通班：两条路线都办妥乙机",
        "",
        "### 保护路线",
        "",
        f"批次 `{basic_p['batch']['batch_id']}` 已提交，状态版本 `v{basic_p['batch']['version']}`；"
        f"锁定保护集合：`{basic_p['reservation']['locked_node_ids']}`。",
        "",
        md_table(["卡号", "资产号", "名称", "状态", "值守状态", "故障"], _card_rows(basic_p["cards_after"])),
        "",
        "本批提交时的全组/支路余量：",
        "",
        md_table(
            ["类型", "编号", "名称", "要求保留", "余健康节点", "剩余台数", "超额余量", "结论"],
            _margin_rows(basic_p["constraint_report"]),
        ),
        "",
        _trace_table(basic_p["trace"]),
        "",
        "### 临办确认路线",
        "",
        f"批次 `{basic_l['batch']['batch_id']}` 在同一次登记中重算并提交，状态版本 `v{basic_l['batch']['version']}`。",
        "",
        md_table(["卡号", "资产号", "名称", "状态", "值守状态", "故障"], _card_rows(basic_l["cards_after"])),
        "",
        "临办重算后的全组/支路余量：",
        "",
        md_table(
            ["类型", "编号", "名称", "要求保留", "余健康节点", "剩余台数", "超额余量", "结论"],
            _margin_rows(basic_l["constraint_report"]),
        ),
        "",
        _trace_table(basic_l["trace"]),
        "",
        "## 三、配额4：首晚不可拆",
        "",
        f"- 乙首日分到后剩余：`{q4['b_remaining_after_day1']}`；最后生效日：`{q4['b_last_effective_day']}`。",
        f"- 首晚链上全退：`{q4['complete_on_first_night']}`；队首：`{q4['day1_queue_head']}`。",
        f"- 优化/受理拦截：`{q4['optimization_rejection']['error'] if q4.get('optimization_rejection') else '—'}`。",
        "",
        "## 四、热备下午故障：实际故障后两路重算",
        "",
        "### 保护路线",
        "",
        f"故障：`{fault_p['fault']['fault_id']}` on `{fault_p['fault']['node_id']}` at `{fault_p['fault']['reported_at']}`。",
        f"结果：`{'成功' if fault_p['ok'] else '退回'}`；`{fault_p['outcome'].get('error', '')}`",
        "",
        _trace_table(fault_p["trace"]),
        "",
        md_table(["卡号", "资产号", "名称", "状态", "值守状态", "故障"], _card_rows(fault_p["cards_after"])),
        "",
        "### 临办确认路线",
        "",
        f"结果：`{'成功' if fault_l['ok'] else '退回'}`；`{fault_l['outcome'].get('error', '')}`",
        "",
        _trace_table(fault_l["trace"]),
        "",
        "## 五、第二批拆“已全退且担任热备”的 H：并发顺序差异",
        "",
        "### 路线A：先在原机架记录做短期并发保护",
        "",
        f"真实线程等待观测：`{conc_p['threaded_wait_observed']}`。第一案 `P1-B` 先实办并释放保护；"
        "第二批 `P2-H` 等待后按新余量重算，结果为挂起。",
        "",
        f"第二批结果：`{conc_p['second_batch'].get('error', '已办理')}`",
        "",
        _trace_table(conc_p["trace"]),
        "",
        md_table(["卡号", "资产号", "名称", "状态", "值守状态", "故障"], _card_rows(conc_p["cards_after"])),
        "",
        "### 路线B：形成清单时不保护，临办重算",
        "",
        "第二批 `P2-H` 先办；当时 B 仍在架且健康，可计入拆 H 后的组余量。第一案 `P1-B` 临办重算时 H 已下架，因而挂起。",
        "",
        f"第二批：`{'已办' if conc_l['second_batch'].get('ok') else conc_l['second_batch'].get('error')}`；"
        f"第一案：`{'已办' if conc_l['first_batch'].get('ok') else '挂起/拒绝'}`。",
        "",
        _trace_table(conc_l["trace"]),
        "",
        md_table(["卡号", "资产号", "名称", "状态", "值守状态", "故障"], _card_rows(conc_l["cards_after"])),
        "",
        "## 六、最终交接",
        "",
        "详见同目录 `接班人交接单.md`、`退出明细.md` 与 `最优回收单.md`；机器可读全量结果见 `classroom-report.json`。",
        "",
        final["handover"]["successor_note"],
        "",
    ]
    return "\n".join(lines)


def render_handover(report: Mapping[str, Any]) -> str:
    final = report["final_two_group_shared_spare_night"]
    opt = final["committed_optimal_batch"]
    optimization = final["candidate_optimization"]
    return "\n".join([
        "# 接班人交接单（两组共用热备夜班）",
        "",
        "本单交接重开夜班的**按生效日退出明细**与**已登记、可兑现的最优回收单**；",
        "配额改为4、下午故障、并发两路等历史试验见 `课堂退出登记簿报告.md`。",
        "",
        "## 一、交给运营方的退出明细",
        "",
        "排队唯一顺序为确认链坐标 `(批号, 高度, 交易位置)`；每日配额独立，部分占用当日配额后余数保留队首。",
        "",
        md_table(
            ["生效日", "序号", "退出案", "验证人", "机器", "链坐标", "本次份额", "剩余", "日末有效权重"],
            _detail_rows(final["exit_plan"]),
        ),
        "",
        "**日切结论**：2026-12-02 配额5完成甲2、乙3，乙最后一份当日生效；2026-12-03 配额5完成丙1、戊1。",
        "最后一份生效前，对应整台验证机仍在值守；链上部分退出只减少生效日末的有效权重。",
        "",
        "## 二、能兑现的最优回收单",
        "",
        f"- 夜班：`{opt['night']}`",
        f"- 办理策略：`{opt['strategy']}`",
        f"- 登记状态版本：`v{opt['version']}`",
        f"- 最优批次：`{', '.join(opt['selected_node_ids'])}`",
        f"- 最大回收价合计：**{opt['total_price']}**",
        "",
        "回收/搬运顺序（同价按资产号排序）：",
        "",
        md_table(
            ["顺序", "资产号", "卡号", "回收价"],
            [[item["order"], item["asset_no"], item["card_no"], item["recycling_price"]]
             for item in optimization["recycling_order"]],
        ),
        "",
        "办理后全组与电源支路余量：",
        "",
        md_table(
            ["类型", "编号", "名称", "要求保留", "余健康节点", "剩余台数", "超额余量", "结论"],
            _margin_rows(final["final_constraint_report"]),
        ),
        "",
        "不纳入本批的机器：",
        "",
        md_table(
            ["机器", "报价", "原因"],
            [[x["asset_no"], x["price"], x["reason"]] for x in final["excluded_or_retained"]],
        ),
        "",
        "拆机登记后按卡号查询的机架状态：",
        "",
        md_table(
            ["卡号", "资产号", "名称", "机架状态", "值守状态", "故障"],
            _card_rows(final["cards_after_removal"]),
        ),
        "",
        "交接要点：`CARD-H003`（AST-H003）是 G1、G2 共用健康热备，已同时计入两组余量并继续留架；",
        "`CARD-D005` 维持 BR-2 余量；`CARD-E007` 虽报价最高，但因独占 G3/BR-3 热备而不能在本批拆除。",
        "",
    ])


def write_all_outputs(report: Dict[str, Any], outdir: str | Path) -> Dict[str, Path]:
    out = Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    paths = {
        "json": out / "classroom-report.json",
        "main_markdown": out / "课堂退出登记簿报告.md",
        "exit_details": out / "退出明细.md",
        "recycling_order": out / "最优回收单.md",
        "handover": out / "接班人交接单.md",
        "concurrency": out / "concurrency-trace.json",
        "final_plan": out / "final-exit-plan.json",
    }
    write_json(paths["json"], report)
    paths["main_markdown"].write_text(render_main_report(report), encoding="utf-8")
    paths["exit_details"].write_text(render_exit_details(report), encoding="utf-8")
    paths["recycling_order"].write_text(render_recycling_order(report), encoding="utf-8")
    paths["handover"].write_text(render_handover(report), encoding="utf-8")
    write_json(
        paths["concurrency"],
        report["concurrency_experiment"],
    )
    write_json(
        paths["final_plan"],
        {
            "exit_plan": report["final_two_group_shared_spare_night"]["exit_plan"],
            "recycling": report["final_two_group_shared_spare_night"]["committed_optimal_batch"],
        },
    )
    return paths
