"""演练报告：把 QF、金库、车队三块的账逐段摊开，便于人工复算。

报告章节对应题面要求：
  1. 捐助与净额合并（拆捐不变性）
  2. QF 需求、配捐与尾差复算
  3. 两项目争同一桶钱（配捐再分配）
  4. 截止前撤去末笔（撤捐期内）
  5. 金库两条路线：截止后足额 vs 早签订场 + 有限准备金（含缺口）
  6. 车队行程、片盘争夺、恢复拨款只延长一段车程
  7. 全部断言汇总
"""

from __future__ import annotations

from .fleet import Venue
from .qf import compute_budgets, project_demand
from .scenario import (
    CUTOFF,
    POOL,
    RESERVE_CAP,
    T_EARLY,
    build_ledger,
    build_ledger_unsplit,
    build_venues,
    run,
)
from .units import fmt

RULE = "─" * 72


def _h(title: str) -> str:
    return f"\n{RULE}\n{title}\n{RULE}"


# --------------------------------------------------------------------------
# 1. 捐助与净额合并
# --------------------------------------------------------------------------

def section_ledger(revoked: bool) -> str:
    out = [_h("① 捐助账本与净额合并（同一成员×项目 = 净捐总额）")]
    ledger = build_ledger(revoked)
    out.append(f"撤捐期结束于 t={CUTOFF}；本段取 {'撤捐后' if revoked else '撤捐前'} 的最终净额。\n")
    out.append("逐笔捐助：")
    for d in ledger.entries():
        state = ""
        if d.revoked_at is not None:
            state = f"  [t={d.revoked_at} 已撤销]"
        out.append(
            f"  #{d.seq}  t={d.time}  {d.member}→{d.project}  {fmt(d.micro)}{state}"
        )
    nets = ledger.netted()
    out.append("\n按 (成员×项目) 合并后的净捐：")
    for p in sorted(nets):
        parts = "，".join(f"{m}={fmt(v)}" for m, v in sorted(nets[p].items()))
        out.append(f"  {p}: {parts}   合计 {fmt(sum(nets[p].values()))}")
    return "\n".join(out)


def section_split_invariance() -> str:
    out = [_h("② 拆捐不变性：d 的 0.6 + 0.4 与单笔 1.0 等价")]
    split, _ = compute_budgets(build_ledger(False), POOL, as_of=CUTOFF)
    single, _ = compute_budgets(build_ledger_unsplit(), POOL, as_of=CUTOFF)
    for p in sorted(split):
        same = split[p].total == single[p].total
        out.append(
            f"  {p}: 拆捐净额 {fmt(split[p].net)} / 单笔 {fmt(single[p].net)}；"
            f"拆捐预算 {fmt(split[p].total)} / 单笔 {fmt(single[p].total)}  "
            f"{'一致' if same else '不一致！'}"
        )
    return "\n".join(out)


# --------------------------------------------------------------------------
# 2. QF 需求、配捐与尾差
# --------------------------------------------------------------------------

def section_qf_allocation(revoked: bool) -> str:
    out = [_h("③ QF 需求、配捐与最小货币单位尾差复算")]
    final, alloc = compute_budgets(build_ledger(revoked), POOL, as_of=CUTOFF)
    nets = build_ledger(revoked).netted()
    out.append("逐项：D = (Σ√c)^2 − Σc，再用最大余数法分池。\n")
    for p in sorted(alloc.demands):
        contribs = list(nets[p].values())
        d = project_demand(contribs)
        out.append(
            f"  {p}: 净捐 {fmt(sum(contribs))}  需求 D={fmt(d)} = "
            f"({ ' + '.join(f'√{fmt(c)}' for c in contribs) })^2 − {fmt(sum(contribs))}"
        )
    out.append("")
    out.append(alloc.render())
    return "\n".join(out)


def section_pool_contention() -> str:
    out = [_h("④ 两项目争同一桶钱：撤捐把配捐重新分给对手")]
    kept, ak = compute_budgets(build_ledger(False), POOL, as_of=CUTOFF)
    rev, ar = compute_budgets(build_ledger(True), POOL, as_of=CUTOFF)
    out.append("同一 10.000000 配捐池，仅改 d 对 W 的净捐（1.0 → 0.6）：\n")
    out.append(f"  {'项目':<4}{'撤前配捐':>12}{'撤后配捐':>12}{'变化':>12}")
    for p in sorted(kept):
        d = ar.awards[p] - ak.awards[p]
        sign = "+" if d >= 0 else ""
        out.append(f"  {p:<4}{fmt(ak.awards[p]):>12}{fmt(ar.awards[p]):>12}{sign + fmt(d):>12}")
    out.append(
        f"\n  W 的配捐被抽走，S、O 分到更多——这就是“两项目争同一桶钱”。"
        f"\n  池子总量恒为 {fmt(POOL)}，此消彼长。"
    )
    return "\n".join(out)


# --------------------------------------------------------------------------
# 3. 撤捐与可负担场次
# --------------------------------------------------------------------------

def section_revocation_effect() -> str:
    out = [_h("⑤ 截止前撤去末笔：净捐下降，可能少一个可负担的场")]
    # 用“最终会撤销”的那本账做 t=5 快照，验证时点语义：
    # 撤销发生在 t=6，故 t=5 快照仍包含 d 的完整 1.0，不被将来撤销回溯污染。
    ledger = build_ledger(True)
    prov, _ = compute_budgets(ledger, POOL, as_of=T_EARLY)
    final, _ = compute_budgets(ledger, POOL, as_of=CUTOFF)
    venues = {v.project: v for v in build_venues()}
    out.append(f"t={T_EARLY} 撤捐前临时预算（快照，不受 t=6 撤销回溯污染）：")
    for p in sorted(prov):
        aff = "可负担" if prov[p].total >= venues[p].cost else "不足"
        out.append(f"  {p}: {fmt(prov[p].total)}  vs 场租 {fmt(venues[p].cost)}  → {aff}")
    out.append(f"\n撤捐后（t=6 撤销 d→W 的末笔 0.4）最终预算：")
    for p in sorted(final):
        aff = "可负担" if final[p].total >= venues[p].cost else "不足（少一场）"
        out.append(f"  {p}: {fmt(final[p].total)}  vs 场租 {fmt(venues[p].cost)}  → {aff}")
    out.append(
        f"\n 注意 t={T_EARLY} 与 t={CUTOFF} 用的是**同一本账**：撤销到 t=6 才生效，"
        f"所以 t={T_EARLY} 快照里 d 仍是净捐 1.0（W 预算 {fmt(prov['W'].total)}），"
        f"\n 只有到截止才降为 0.6。W 的净捐 6.0 → 5.6，预算跌破场租 9.2——"
        "保守路线（A）下这条线路就少一个可负担的场。"
        "\n 这一切都在账上：撤销记在 t=6，最终净额、需求、配捐逐项可复算。"
    )
    return "\n".join(out)


# --------------------------------------------------------------------------
# 4. 金库两条路线
# --------------------------------------------------------------------------

def section_treasury() -> str:
    out = [_h("⑥ 金库两条路线")]
    out.append("【路线 A】等撤捐期结束，一次签出足额拨款（保守，无缺口）")
    for rev in (False, True):
        r = run(revoked=rev, rail="A", label="A")
        tag = "撤捐后" if rev else "撤捐前"
        out.append(f"\n  · {tag}：")
        out.append(_indent(r.treasury.render(), "    "))
        out.append(f"    → 车队行程：{r.itinerary.served}；"
                   f"同夜片盘 {_night_reels(r)}")

    out.append("\n【路线 B】撤捐期内借有上限周转准备金，早签不可撤订场款，承担缺口")
    for rev, cap in ((False, RESERVE_CAP), (True, RESERVE_CAP)):
        r = run(revoked=rev, rail="B", reserve_cap=cap, label="B")
        tag = "撤捐后" if rev else "撤捐前"
        out.append(f"\n  · {tag}（准备金上限 {fmt(cap)}）：")
        out.append(_indent(r.treasury.render(), "    "))
        out.append(f"    → 车队行程：{r.itinerary.served}；"
                   f"同夜片盘 {_night_reels(r)}")

    out.append("\n【路线 B · 准备金上限扫描】撤捐后，W 出现缺口，看准备金多少时早订仍兑现：")
    for cap in (600_000, 352_664, 352_665, 300_000):
        r = run(revoked=True, rail="B", reserve_cap=cap, label="B")
        ok = r.treasury.honored.get("W")
        out.append(
            f"  cap={fmt(cap):>9} → W 签出 {fmt(r.signed['W']):>9}，"
            f"缺口 {fmt(r.treasury.gap.get('W', 0)):>9}，"
            f"早订{'兑现' if ok else '作废'}，"
            f"行程 {r.itinerary.served}"
            + ("" if ok else f"（订场款 {fmt(r.treasury.sunk.get('W', 0))} 沉没）")
        )
    out.append(
        "\n  注：W 的缺口 = 场租 9.2 − 最终预算 8.847336 = 0.352664。"
        "\n  准备金恰好够（≥0.352664）则早订兑现；差一微单位即作废——边界可复算。"
    )
    return "\n".join(out)


def section_early_basis() -> str:
    out = [_h("⑦ 早订只在有依据时兑现")]
    from .scenario import basis_counterfactual
    venues = build_venues()
    ledger = build_ledger(False)
    from .treasury import Treasury
    tr = Treasury(POOL)
    deposits = {v.project: v.deposit for v in venues}
    signed, prov, notes = tr.sign_early_deposits(ledger, venues, deposits, at=T_EARLY)
    out.append(f"t={T_EARLY}，金库用临时账本核对订场款是否有依据：")
    for n in notes:
        out.append("  · " + n)
    out.append("\n对照：" + basis_counterfactual())
    return "\n".join(out)


# --------------------------------------------------------------------------
# 5. 车队
# --------------------------------------------------------------------------

def _night_reels(r) -> str:
    parts = []
    for p in r.itinerary.served:
        v = next(v for v in r.venues if v.project == p)
        parts.append(f"{p}=N{r.itinerary.night_of[p]}({v.reel})")
    return "，".join(parts)


def section_fleet() -> str:
    out = [_h("⑧ 车队：片盘争夺与恢复拨款只延长一段车程")]
    a_rev = run(revoked=True, rail="A", label="A/rev")
    a_keep = run(revoked=False, rail="A", label="A/keep")
    out.append("【撤捐后（路线 A）】W 不再可负担，行程：")
    out.append(_indent(a_rev.itinerary.render(), "  "))
    out.append("\n【恢复拨款（路线 A）】W 重新可负担：")
    out.append(_indent(a_keep.itinerary.render(), "  "))
    out.append("\n对照两段行程：")
    rev_legs = a_rev.itinerary.legs
    keep_legs = a_keep.itinerary.legs
    out.append("  撤后：" + "；".join(f"{a}→{b} {km}km" for a, b, km in rev_legs))
    out.append("  恢复：" + "；".join(f"{a}→{b} {km}km" for a, b, km in keep_legs))
    shared = 0
    for a, b in zip(rev_legs, keep_legs):
        if a == b:
            shared += 1
        else:
            break
    extra = a_keep.itinerary.total_km - a_rev.itinerary.total_km
    out.append(
        f"  撤后合计 {a_rev.itinerary.total_km}km，恢复合计 {a_keep.itinerary.total_km}km"
        f"（净增 {extra}km）。"
    )
    out.append(
        f"  前 {shared} 段（车库→旧仓→南坡）逐米不变，N1 的 O、S 照旧。"
        f"恢复只是在既有线路尽头「续上一段去河西」（S→W 13km，再就近回库），"
        f"其余段原样——即“只延长一段车程”。"
        f"\n  关键：W 不能并进 N1 与 S 同夜连放（片盘甲冲突），"
        f"故它独占 N2；拨款恢复只多出这一段行程，而非在同一夜塞第二场。"
    )
    out.append(
        "\n【同一片盘，不能同夜连放两场】南坡 S 与河西 W 都需片盘甲："
        "\n  " + _night_reels(a_keep) +
        "\n  S、W 同在 N1 则片盘甲冲突，故 W 顺延到 N2；若把 W 换成片盘丙则："
    )
    v2 = [Venue(v.project, v.venue, v.cost, v.deposit,
                ("丙" if v.project == "W" else v.reel), v.loc, v.deadline_night)
          for v in a_keep.venues]
    from .fleet import schedule
    it2 = schedule(a_keep.signed, v2)
    out.append("  " + "，".join(f"{p}=N{it2.night_of[p]}" for p in it2.served) +
               "（片盘不再冲突，可同夜不同场）")
    return "\n".join(out)


# --------------------------------------------------------------------------
# 6. 断言汇总
# --------------------------------------------------------------------------

def section_checks() -> str:
    out = [_h("⑨ 可复算断言汇总")]
    all_ok = True
    for rail in ("A", "B"):
        for rev in (False, True):
            r = run(revoked=rev, rail=rail,
                    label=rail + ("/撤销" if rev else "/恢复"))
            npass = sum(c.passed for c in r.checks)
            all_ok &= npass == len(r.checks)
            out.append(f"\n[{r.label}]  {npass}/{len(r.checks)} 通过")
            for c in r.checks:
                out.append(c.render())
    out.append("\n" + ("全部断言通过 ✔" if all_ok else "存在失败断言 ✘"))
    return "\n".join(out)


def _indent(text: str, pad: str) -> str:
    return "\n".join(pad + line if line else line for line in text.splitlines())


def full_report() -> str:
    chunks = [
        "离线公共物品筹资演练 —— 二次方配捐 × 金库 × 巡回放映车队",
        f"配捐池 {fmt(POOL)}；撤捐期截止 t={CUTOFF}；准备金上限 {fmt(RESERVE_CAP)}",
        section_ledger(revoked=False),
        section_split_invariance(),
        section_qf_allocation(revoked=False),
        section_pool_contention(),
        section_revocation_effect(),
        section_treasury(),
        section_early_basis(),
        section_fleet(),
        section_checks(),
        f"\n{RULE}\n演练结束。所有金额单位：1 = 1_000_000 micro。\n{RULE}",
    ]
    return "\n".join(chunks)
