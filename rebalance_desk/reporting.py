"""Render the generated JSON report as a readable Markdown audit report."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

SIDE_CN = {"BUY": "买入", "SELL": "卖出"}
INSTRUMENT_CN = {
    "CI_ENERGY": "曜石能源指数",
    "CI_GRAIN": "穹谷谷物指数",
    "NT_SHORT": "北辰短期票券",
    "NT_LONG": "北辰两年票券",
    "CI_BOUND": "界河谷物指数",
    "CI_ANCHOR": "灯塔金属指数",
    "NT_BOUND": "岸线票券",
    "NT_ANCHOR": "礁湾票券",
}
LINE_CN = {
    "LINE_CI_ENERGY": "曜石能源",
    "LINE_CI_GRAIN": "穹谷谷物",
    "LINE_NT_SHORT": "北辰短票",
    "LINE_NT_LONG": "北辰长票",
    "LINE_CI_BOUND": "界河指数",
    "LINE_CI_ANCHOR": "灯塔金属",
    "LINE_NT_BOUND": "岸线票券",
    "LINE_NT_ANCHOR": "礁湾票券",
    "LINE_CASH": "现金",
}


def money(value: Any) -> str:
    return f"{Decimal(str(value)):,.2f}"


def pp(value: Any, digits: int = 2) -> str:
    quantum = Decimal(10) ** (-digits)
    return f"{(Decimal(str(value)) * Decimal('100')).quantize(quantum)}pp"


def pct(value: Any, digits: int = 2) -> str:
    quantum = Decimal(10) ** (-digits)
    return f"{(Decimal(str(value)) * Decimal('100')).quantize(quantum)}%"


def positions_text(positions: dict[str, int]) -> str:
    parts = [
        f"{INSTRUMENT_CN.get(instrument_id, instrument_id)} {units:,}份"
        for instrument_id, units in positions.items()
        if units
    ]
    return "、".join(parts) or "无持仓"


def short_reason(reason: str, limit: int = 118) -> str:
    text = reason.replace("|", "/").replace("\n", " ")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def deviation_cell(tick: dict[str, Any], line_id: str) -> str:
    for dev in tick["snapshot"]["deviations"]:
        if dev["line_id"] == line_id:
            mark = "**越带**" if dev["breached"] else "带内"
            return f"{pp(dev['deviation'])}（{mark}）"
    return "—"


def fill_rows(fills: list[dict[str, Any]]) -> list[str]:
    rows = [
        "| 成交ID | 时间 | 组合 | 方向 | 工具 | 手数 | 份数 | 成交价 | 成交额 | 费用 | 成交后现金影响 |",
        "|---|---|---|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for fill in fills:
        portfolio = fill.get("portfolio_id", "")
        scenario = fill.get("scenario", "")
        rows.append(
            "| {fill_id} | {ts} | {portfolio} | {side} | {inst} | {lots} | {units} | {price} | {gross} | {fee} | {cash} |".format(
                fill_id=fill["fill_id"],
                ts=fill["timestamp"][11:16],
                portfolio=portfolio or scenario,
                side=SIDE_CN.get(fill["side"], fill["side"]),
                inst=INSTRUMENT_CN.get(fill["instrument_id"], fill["instrument_id"]),
                lots=fill["lots"],
                units=fill["units"],
                price=money(fill["execution_price"]),
                gross=money(fill["gross"]),
                fee=money(fill["fee"]),
                cash=money(fill["cash_delta"]),
            )
        )
    return rows


def tick_table(alpha: dict[str, Any], line_ids: list[str]) -> list[str]:
    header = [
        "| 节拍 | 时间 | 目标版本 | 关键偏离 | 决策 | 计划腿 |",
        "|---|---|---|---|---|---|",
    ]
    for tick in alpha["ticks"]:
        devs = "<br>".join(
            f"{LINE_CN.get(line_id, line_id)} {deviation_cell(tick, line_id)}"
            for line_id in line_ids
        )
        decision = tick["decision"]
        legs = decision["plan"]["legs"]
        leg_text = (
            "<br>".join(
                f"{SIDE_CN.get(leg['side'], leg['side'])} "
                f"{INSTRUMENT_CN.get(leg['instrument_id'], leg['instrument_id'])} "
                f"{leg['desired_lots']}手"
                for leg in legs
            )
            or "无"
        )
        header.append(
            f"| {tick['tick']} | {tick['timestamp'][11:16]} | "
            f"{tick['snapshot']['target_version']} | {devs} | "
            f"{decision['action']} | {leg_text} |"
        )
    return header


def experiment_table(exp: dict[str, Any]) -> list[str]:
    rows = [
        "| 分支 | 目标版本/改动 | 建议腿 | 实际动作 | 真实纸面成交 | 期末关键未调偏离 | 班内额度耗用 |",
        "|---|---|---|---|---|---|---:|",
    ]
    for name, branch in exp["branches"].items():
        legs = branch["decision"]["plan"]["legs"]
        leg_text = "<br>".join(
            f"{SIDE_CN.get(l['side'], l['side'])} "
            f"{INSTRUMENT_CN.get(l['instrument_id'], l['instrument_id'])} "
            f"{l['desired_lots']}手"
            for l in legs
        ) or "无可行腿"
        fills = branch["fills"]
        fill_text = "<br>".join(
            f"{SIDE_CN.get(f['side'], f['side'])} "
            f"{INSTRUMENT_CN.get(f['instrument_id'], f['instrument_id'])} "
            f"{f['lots']}手@{money(f['execution_price'])}"
            for f in fills
        ) or "无成交"
        residual = []
        for dev in branch["closing_deviations"]:
            if dev["breached"] and dev["line_id"] != "LINE_CASH":
                residual.append(
                    f"{LINE_CN.get(dev['line_id'], dev['line_id'])} "
                    f"{pp(dev['deviation'])}"
                )
        residual_text = "<br>".join(residual) or "风险线均在带内"
        rows.append(
            f"| {name} | {branch['target_version']}<br>{short_reason(branch['target_note'], 70)} "
            f"| {leg_text} | {branch['decision']['action']} | {fill_text} | "
            f"{residual_text} | {money(branch['turnover_used'])} / {money(branch['turnover_cap'])} |"
        )
    return rows


def boundary_table(boundary: dict[str, Any]) -> list[str]:
    rows = [
        "| 节拍 | 时间 | CI_BOUND 偏离 | NT_BOUND 偏离 | 决策与成交 |",
        "|---|---|---|---|---|",
    ]
    for tick in boundary["ticks"]:
        ci = deviation_cell(tick, "LINE_CI_BOUND")
        nt = deviation_cell(tick, "LINE_NT_BOUND")
        decision = tick["decision"]
        exec_result = decision.get("execution")
        if exec_result and exec_result["fills"]:
            fills = "<br>".join(
                f"{SIDE_CN.get(f['side'], f['side'])} {f['lots']}手 "
                f"@{money(f['execution_price'])}，成交额 {money(f['gross'])}"
                for f in exec_result["fills"]
            )
        else:
            fills = "无成交：" + short_reason(decision["reason"], 80)
        rows.append(
            f"| {tick['tick']} | {tick['timestamp'][11:16]} | {ci} | {nt} | "
            f"{decision['action']}<br>{fills} |"
        )
    return rows


def episode_table(boundary: dict[str, Any]) -> list[str]:
    rows = [
        "| Episode | 风险线 | 首向 | 起始快照 | 终态 | 关闭原因 |",
        "|---|---|---|---|---|---|",
    ]
    for ep in boundary["episodes"]:
        rows.append(
            f"| {ep['episode_id']} | {LINE_CN.get(ep['line_id'], ep['line_id'])} | "
            f"{SIDE_CN.get(ep['first_direction'], ep['first_direction'])} | "
            f"{ep['started_snapshot_id']} | {ep['state']} | "
            f"{short_reason(ep['close_reason'] or '仍在记录中', 90)} |"
        )
    return rows


def render_markdown(report: dict[str, Any]) -> str:
    alpha = report["alpha_main"]
    flow = report["cashflow_separation_demo"]
    exp = report["target_depth_experiments"]
    boundary = report["boundary_jitter"]
    bt = boundary["breach_timeline"]

    alpha_fill_rows = fill_rows(
        [dict(f, scenario=alpha["portfolio_id"]) for f in alpha["fills"]]
    )
    boundary_fill_rows = fill_rows(
        [dict(f, scenario=boundary["portfolio_id"]) for f in boundary["real_fills"]]
    )

    lines: list[str] = []
    lines.append("# 纸面组合：比例只超出一点，这次真的需要换仓吗？")
    lines.append("")
    mode_cn = "完全本地合成数据" if report["operating_mode"] == "fully_local_synthetic_data" else report["operating_mode"]
    lines.append(f"生成日期：{report['generated_for_date']}　运行方式：{mode_cn}　"
                 f"交付路线：**{report['selected_rebalance_route']}**")
    lines.append("")
    lines.append("## 1. 结论")
    lines.append("")
    lines.append(report["core_answer"])
    lines.append("")
    lines.append("- **Alpha T1（09:35）只越过 0.25pp 风险带约 0.03pp**：NT_LONG 偏离约 "
                 "+0.2797pp，但一手约 10,147 元，卖出一手会从 +0.28pp 过度修正到约 -0.73pp；"
                 "规划器枚举整手组合后判定没有改善，因此**不换仓**，快照和原因保留。")
    lines.append("- **Alpha T2（09:40）偏离扩大到 ±0.80pp**：可行组合是先卖 1 手 NT_LONG、"
                 "再买 1 手 NT_SHORT；两笔成交后两条风险线分别约为 +0.160pp / -0.240pp，均回到带内。")
    lines.append("- **目标换版实验**：把 NT_LONG 目标从 20% 正式改为 25%（现金残差 10%→5%）后，"
                 "同一 T2 可见数据下 NT_LONG 反转为低配，应换腿从“卖 NT_LONG”变为“买 NT_LONG”。")
    lines.append("- **深度实验**：恢复 v1 后把 NT_LONG 卖出方向报价数量降为 0，卖出腿被阻断；"
                 "只剩买入 NT_SHORT 1 手，期末 NT_LONG 仍约 +0.80pp，作为未调偏离保留。")
    lines.append("- **Boundary 场景**：T1 首次真突破但卖出方向无足量整手（bid depth=0）；"
                 "T2 反向突破且额度只够一笔买入，旧触发被标记 SUPERSEDED；T3 复入带内后 episode 收口。"
                 f"市场偏离持续 **{bt['market_deviation_duration_minutes']} 分钟**"
                 f"（{bt['first_breach_snapshot']}→{bt['reentry_snapshot']}），"
                 f"本班真实成交 {len(boundary['real_fills'])} 笔，"
                 f"换手额度耗用 **{money(boundary['session_turnover_used'])} / "
                 f"{money(boundary['session_turnover_cap'])}**。")
    lines.append("")

    lines.append("## 2. Alpha 教学组合：微小越带不硬交易，足量偏离才执行两腿")
    lines.append("")
    lines.append("组合包含两个虚构商品指数、两张虚构票券和现金残差；每手 100 份，最低 1 手，"
                 "费率为成交额 0.02%，单班 gross 换手上限 25,000 元（买卖两边成交额合计）。")
    lines.append("")
    lines.extend(tick_table(alpha, ["LINE_NT_SHORT", "LINE_NT_LONG", "LINE_CASH"]))
    lines.append("")
    lines.append("### 2.1 Alpha 真实纸面成交（两笔，顺序为先卖后买）")
    lines.append("")
    lines.extend(alpha_fill_rows)
    lines.append("")
    lines.append(f"Alpha 本班额度：已用 **{money(alpha['session_turnover_used'])}**，"
                 f"上限 {money(alpha['session_turnover_cap'])}，"
                 f"剩余 {money(alpha['session_turnover_remaining'])}。"
                 f"期末现金 {money(alpha['closing_cash'])}；"
                 f"期末份数：{positions_text(alpha['closing_positions_units'])}。")
    alpha_timeline = alpha.get("breach_timeline", {})
    if alpha_timeline:
        lines.append("")
        lines.append(
            f"- Alpha v1 偏离持续时间：首次越带 {alpha_timeline['first_breach_at'][11:16]} "
            f"（{alpha_timeline['first_breach_snapshot']}）→ 复入 "
            f"{alpha_timeline['reentry_at'][11:16]}（{alpha_timeline['reentry_snapshot']}），"
            f"历时 **{alpha_timeline['market_deviation_duration_minutes']} 分钟**；"
            f"首笔真实成交后 {alpha_timeline['duration_after_first_real_fill_minutes']} 分钟得到 T3 复入确认。"
        )
    lines.append("")
    audit = alpha["target_version_audit"]
    lines.append("### 2.2 不可回写快照与目标换版审计")
    lines.append("")
    lines.append(f"- 旧快照 `{audit['old_snapshot_t1']['snapshot_id']}` 在 "
                 f"{audit['old_snapshot_t1']['taken_at']} 生成，实际使用目标 "
                 f"`{audit['old_snapshot_t1']['target_version_used']}`，"
                 f"NT_LONG 目标权重 {pct(audit['old_snapshot_t1']['nt_long_target_weight'])}。")
    lines.append(f"- 旧快照 `{audit['old_snapshot_t2']['snapshot_id']}` 仍能查到同一 v1 目标和获知时点；"
                 f"其 data_as_of={audit['old_snapshot_t2']['data_as_of']}。")
    lines.append(f"- 09:50 的 `{audit['later_snapshot_t4']['snapshot_id']}` 使用换版目标 "
                 f"`{audit['later_snapshot_t4']['target_version_used']}`，"
                 f"NT_LONG 目标变为 {pct(audit['later_snapshot_t4']['nt_long_target_weight'])}；"
                 "旧快照没有被回写。T4 时本班剩余额度 5,000 元，不足一手 NT_LONG，因此只记录阻断。")
    lines.append("")

    lines.append("## 3. 现金流与涨跌严格分开")
    lines.append("")
    lines.append("专门构造一段含新预算和中间追加仓的区间：期初 NAV 1,000,000.00；"
                 "09:00 外部现金预算 +80,000；09:02 外部追加 NT_SHORT 1,000 份（按 99.00 计 99,000）；"
                 "09:05 价格更新。台账桥如下：")
    lines.append("")
    lines.append("| 桥接项目 | 金额（CNY） |")
    lines.append("|---|---:|")
    lines.append(f"| 期初 NAV | {money(flow['start_nav'])} |")
    lines.append(f"| 期末 NAV | {money(flow['end_nav'])} |")
    lines.append(f"| NAV 总变化（若误把所有变化当收益） | {money(flow['nav_change'])} |")
    lines.append(f"| 外部现金流入（新预算） | {money(flow['external_cash_flow'])} |")
    lines.append(f"| 外部追加仓位价值（中间追加仓） | {money(flow['external_position_value'])} |")
    lines.append(f"| 费用 | -{money(flow['fees'])} |")
    lines.append(f"| 买卖价差/可成交价格短差 | -{money(flow['execution_shortfall'])} |")
    lines.append(f"| **正确的价格涨跌 P&L** | **{money(flow['market_price_pnl'])}** |")
    lines.append(f"| 恒等式残差 | {money(flow['reconciliation_residual'])} |")
    lines.append("")
    lines.append(f"正确价格收益率约为期初 NAV 的 {pct(flow['correct_price_return_fraction_on_start_nav'])}；"
                 "NAV 增加 189,500 中 179,000 是外部投入，不能记成组合收益。")
    lines.append("")

    lines.append("## 4. 正式目标改动与报价深度对照实验")
    lines.append("")
    lines.extend(experiment_table(exp))
    lines.append("")
    lines.append(exp["comparison"]["interpretation"])
    lines.append("")
    lines.append("**对照分支收盘仓与未调值明细：**")
    lines.append("")
    for name, branch in exp["branches"].items():
        residual = [
            f"{LINE_CN.get(dev['line_id'], dev['line_id'])} {pp(dev['deviation'])}"
            for dev in branch["closing_deviations"]
            if dev["breached"] and dev["line_id"] != "LINE_CASH"
        ]
        lines.append(
            f"- `{name}`：收盘现金 {money(branch['closing_cash'])}，"
            f"收盘持仓 {positions_text(branch['closing_positions_units'])}；"
            f"未调越带偏离：{('；'.join(residual) if residual else '无（可交易风险线均在带内）')}；"
            f"额度耗用 {money(branch['turnover_used'])} / {money(branch['turnover_cap'])}。"
        )
    lines.append("")

    lines.append("## 5. Boundary 抖动组合：选择越带触发路线")
    lines.append("")
    lines.append(boundary["route_decision"])
    lines.append("")
    lines.extend(boundary_table(boundary))
    lines.append("")
    lines.append("### 5.1 Episode 状态收口")
    lines.append("")
    lines.extend(episode_table(boundary))
    lines.append("")
    lines.append("**第一次触发却尚未办成的处理**：T1 快照确实越过 CI_BOUND 上沿 "
                 f"（偏离 {pp(boundary['ticks'][1]['snapshot']['deviations'][0]['deviation'])}，"
                 "带 ±0.70pp），但卖出方向 `bid_depth_lots=0`。系统不把“有报价”当成“有足量整手”，"
                 "创建 `OPEN_BLOCKED` episode，记录无整手可成交原因，换手额度仍为 0。")
    lines.append("")
    lines.append("**反向目标到来**：T2 价格使同一 CI_BOUND 变为下沿突破 "
                 f"（{pp(boundary['ticks'][2]['snapshot']['deviations'][0]['deviation'])}）。"
                 "控制器先把 T1 的卖出 episode 置为 `SUPERSEDED`，明确旧方向不得用新一拍可见数据执行；"
                 "再按 T2 快照和 ask 深度规划。10,000 元班额度只允许 1 手（成交额 9,704.00），"
                 "因此真实买入 1 手 CI_BOUND。")
    lines.append("")
    lines.append("**刚复入区间的收口**：T3 新价格快照中 CI_BOUND 偏离回到带内，"
                 "控制器将当前 episode 置为 `CLOSED_IN_BAND`，取消任何残余整手意向；"
                 "不会因为 T1/T2 的历史触发而在复入后补单。")
    lines.append("")
    lines.append("### 5.2 Boundary 真实成交")
    lines.append("")
    lines.extend(boundary_fill_rows)
    lines.append("")
    timeline = boundary["breach_timeline"]
    lines.append(
        f"- 偏离持续时间：首次越带 {timeline['first_breach_at'][11:16]}，"
        f"复入快照 {timeline['reentry_at'][11:16]}，"
        f"连续越带快照 {', '.join(timeline['outside_snapshot_ids'])}，"
        f"历时 **{timeline['market_deviation_duration_minutes']} 分钟**。"
    )
    lines.append(
        f"- 真实成交后到确认复入的时间：{timeline['duration_after_real_fill_minutes']} 分钟。"
    )
    lines.append(
        f"- 当前班额度：gross 已用 **{money(boundary['session_turnover_used'])}**，"
        f"上限 {money(boundary['session_turnover_cap'])}，"
        f"剩余 {money(boundary['session_turnover_remaining'])}；"
        "额度口径为买卖两边成交额合计。"
    )
    lines.append(f"- 期末持仓：{positions_text(boundary['closing_positions_units'])}，"
                 f"期末现金 {money(boundary['closing_cash'])}。")
    lines.append("")

    lines.append("## 6. 可复现产物与替换数据/目标")
    lines.append("")
    lines.append("```bash")
    lines.append("python -m rebalance_desk.cli run --out reports")
    lines.append("python -m unittest rebalance_desk.tests.test_desk -v")
    lines.append("```")
    lines.append("")
    lines.append("- `reports/desk_report.json`：全部快照、决策、成交、episode、桥接和实验的机器可读结果。")
    lines.append("- `reports/snapshots.jsonl`：不可回写快照审计记录（含目标版本、目标 payload、获知时点）。")
    lines.append("- `reports/fills.jsonl`：主组合真实成交与对照分支纸面成交，均带 scenario 标签。")
    lines.append("- `reports/decisions.jsonl`：每拍规划、约束检查和执行结果。")
    lines.append("- `reports/ledger_events.jsonl`：现金、外部流、成交和费用事件。")
    lines.append("- 替换 `scenarios.py` 中的 quote/target 构造或新增场景函数，即可换行情和风险目标；"
                 "引擎只依赖本地确定性数据，不访问网络。")
    lines.append("")
    return "\n".join(lines)
