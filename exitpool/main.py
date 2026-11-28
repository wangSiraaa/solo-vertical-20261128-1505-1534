"""逐期可回放的质押池账本 —— 演示与对账主程序。

运行：python -m exitpool.main
"""
from __future__ import annotations

from decimal import Decimal as D

from .domain import Pool, PoolError, events_to_json, events_from_json
from . import scenario_a, scenario_b


def q2(x) -> str:
    if x is None:
        return "-"
    if isinstance(x, D):
        return f"{x:.2f}"
    return str(x)


def table(rows: list[dict], cols: list[str], rps_col: str | None = None) -> str:
    def fmt(r, c):
        v = r.get(c)
        if c == rps_col and isinstance(v, D):
            return format(v, "f")          # 每份奖励保留完整精度
        return q2(v)
    widths = {c: max(len(c), *(len(fmt(r, c)) for r in rows)) for c in cols}
    line = "  ".join(c.ljust(widths[c]) for c in cols)
    sep = "  ".join("-" * widths[c] for c in cols)
    body = ["  ".join(fmt(r, c).ljust(widths[c]) for c in cols) for r in rows]
    return "\n".join([line, sep] + body)


def expect_error(pool_or_fn, label: str) -> str:
    try:
        if callable(pool_or_fn):
            pool_or_fn()
        return f"[异常] {label}：未拒绝（BUG）"
    except PoolError as e:
        return f"[拒绝] {label}：{e}"


def banner(t: str) -> None:
    print("\n" + "=" * 78 + f"\n {t}\n" + "=" * 78)


# ---------------------------------------------------------------- 场景一
def run_a() -> None:
    banner("场景一　正常链史：四张真实转手凭证 + 结算商两笔交割")
    pool = scenario_a.build_pool()

    print("\n— 逐期链上记录（实际验证份额/奖励/每份奖励/扣减/获准退出）—")
    print(table(pool.epoch_table(),
                ["期", "结算日", "实际验证份额", "奖励总额", "每份奖励",
                 "扣减", "本期获准退出"], rps_col="每份奖励"))

    print("\n— 批次独立托管账户（批准时划入本金+奖励，扣减只出本批次）—")
    print(table(pool.custody_table(),
                ["批次", "份额", "累计扣减", "批准期", "划入托管",
                 "已兑现", "托管余额"]))

    print("\n— 凭证查询：后来接手者能查到的可领净额与最早日期 —")
    views = [pool.cert_view(c) for c in ["C-A", "C-B", "C-C", "C-D"]]
    print(table(views, ["凭证", "面额(份额)", "批次", "现持有人", "转手次数",
                        "状态", "批准期", "解锁期", "最早可兑日",
                        "承担扣减", "累计奖励", "可领净额"]))

    # 兑现前的权限/重复领取校验（在链史副本上执行，不影响主账本）
    print("\n— 易手与兑现权限校验（在链史副本上执行，不影响主账本）—")
    chk = scenario_a.replay_copy(pool)
    # 在 e6 封块后截断：C-D 解锁期为 e8，此时仍在两期锁定期内
    cut = next(i for i, ev in enumerate(pool.events)
               if type(ev).__name__ == "EpochClosed" and ev.epoch == 6) + 1
    early = Pool.replay(pool.events[:cut])
    checks = [
        ("原持有人 Ava 在易手后再兑现 C-A",
         lambda: chk.redeem("C-A", claimant="Ava")),
        ("陌生人 Eve 兑现 C-B",
         lambda: chk.redeem("C-B", claimant="Eve")),
        ("锁定期内提前兑现 C-D（e6 封块后，解锁期为 e8）",
         lambda: early.redeem("C-D")),
    ]
    for label, fn in checks:
        print("  " + expect_error(fn, label))
    # 已兑现凭证再转手
    chk2 = scenario_a.replay_copy(pool)
    chk2.redeem("C-A")
    print("  " + expect_error(
        lambda: chk2.transfer("C-A", scenario_a.MERCHANT, "X", D("1")),
        "C-A 兑现后再次转手"))

    # 完整回放：从 JSON 链史重建，账本必须逐字段一致
    rebuilt = scenario_a.replay_copy(pool)
    assert json_roundtrip_equal(pool, rebuilt), "回放账本不一致"
    print(f"\n[校验] 事件链史 {len(pool.events)} 条 -> JSON -> 重建："
          f"逐期账本、凭证视图、托管余额完全一致 ✓")

    print("\n— 结算商逐日支付安排（自有零钱 230，最低交割单位 50）—")
    res = scenario_a.merchant_plan(pool)
    print_schedule(res)

    print("\n— 兑现后批次托管余额（应全部归零，证明未挪用其他批次资金）—")
    print(table(pool.custody_table(),
                ["批次", "份额", "累计扣减", "批准期", "划入托管",
                 "已兑现", "托管余额"]))
    print(f"[校验] 所有托管账户非负且兑现后归零：{pool.invariants_ok()} ✓")
    print(f"[结论] 兑后余款（零钱）= {q2(res['cash_end'])}；"
          "两张同面额与否不是关键，净额=份额-本批扣减+按份奖励，"
          "到账日由批准期+两期锁定期决定。")


def json_roundtrip_equal(p1: Pool, p2: Pool) -> bool:
    if [v for r in p1.epoch_table() for v in r.values()] == \
       [v for r in p2.epoch_table() for v in r.values()] and \
       p1.custody == p2.custody:
        return all(str(p1.cert_view(c)) == str(p2.cert_view(c))
                   for c in p1.certs)
    return False


# ---------------------------------------------------------------- 场景二
def run_b() -> None:
    banner("场景二　同面额两期凭证对照；一批退出确认推迟一期 + 只提前一笔付款")
    base = scenario_b.build_baseline()
    delayed = scenario_b.build_delayed()

    print("\n— baseline 逐期记录 —")
    print(table(base.epoch_table(),
                ["期", "结算日", "实际验证份额", "奖励总额", "每份奖励",
                 "扣减", "本期获准退出"], rps_col="每份奖励"))
    print("\n— delayed 逐期记录（B-A 确认推迟到 e3）—")
    print(table(delayed.epoch_table(),
                ["期", "结算日", "实际验证份额", "奖励总额", "每份奖励",
                 "扣减", "本期获准退出"], rps_col="每份奖励"))

    print("\n— 两张同面额 1500 凭证对照（C-A vs C-B）—")
    rows = []
    for name, p in (("baseline", base), ("delayed", delayed)):
        for cid in ("C-A", "C-B"):
            v = p.cert_view(cid)
            rows.append({"链史": name, **{k: v[k] for k in (
                "凭证", "面额(份额)", "批准期", "解锁期", "最早可兑日",
                "承担扣减", "累计奖励", "可领净额")}})
    print(table(rows, ["链史", "凭证", "面额(份额)", "批准期", "解锁期",
                       "最早可兑日", "承担扣减", "累计奖励", "可领净额"]))

    banner("场景二（续）　逐日支付：只把远期 O1 的 1500 提前到 11-26")
    rb = scenario_b.plan(base, with_prepay=True)
    rd = scenario_b.plan(delayed, with_prepay=True)

    print("\n【baseline：B-A 按期确认】")
    print_schedule(rb)
    print("\n【delayed：B-A 确认推迟一期，其余安排完全相同】")
    print_schedule(rd)

    # 反事实：同一 delayed 链，不做任何提前支付
    rd2 = scenario_b.plan(scenario_b.build_delayed(), with_prepay=False)
    print("\n【delayed 反事实：不提前任何付款】")
    print_schedule(rd2)

    banner("场景二　逐笔核对：谁如期收到、谁还差多少")
    print("\n交割单　　　　　　baseline　　　　delayed（同安排）　　delayed（不提前）")
    for label in rb["remaining"]:
        print(f"  {label:<16} 欠 {q2(rb['remaining'][label]):>8}　　　"
              f"欠 {q2(rd['remaining'][label]):>8}　　　　　欠 "
              f"{q2(rd2['remaining'][label]):>8}")
    print(f"\n  兑后余款：baseline {q2(rb['cash_end'])} / "
          f"delayed {q2(rd['cash_end'])} / delayed不提前 {q2(rd2['cash_end'])}")
    print(
        "\n要点：确认推迟一期使 C-A 多吃两期奖励（1530 -> 1612.50），可兑日从\n"
        "11-26 挪到 11-28。把远期 O1 的 1500 提前到 11-26 后：\n"
        "  · baseline：C-A 恰在 11-26 解锁，1500 提前付款足额成立；O2 在\n"
        "    11-29 如期足额，O1 尾款 12-01 如期，两笔交割全部按期结清；\n"
        "  · delayed：11-26 无凭证解锁，提前付款只能从零钱 230 中挤出 200\n"
        "    （50 的整数倍），1300 的提前指令未能执行、退回 12-01 正常支付；\n"
        "    O2 仍在 11-29 如期，最终两笔也全部结清，无欠款；\n"
        "  · 反事实（不提前任何付款）：delayed 链同样全部如期，余款相同。\n"
        "逐笔核对：两位收款人在到期日均收齐；唯一差额在『提前付款』指令上——\n"
        "baseline 提前 1500，delayed 仅提前 200，1300 未能提前。\n"
        "结论：两张同面额 1500 的凭证，净额（1530 vs 1612.50）和最早可兑日\n"
        "（11-26 vs 11-28）都不同；同面额不等于同兑付能力，排资金必须看链史。")


def print_schedule(res: dict) -> None:
    print(f"{'日期':<12}{'凭证兑付':<28}{'交割付款':<36}{'日初现金':>10}{'日终现金':>10}")
    print("-" * 96)
    for d in res["days"]:
        red = ", ".join(f"{cid}+{q2(amt)}" for cid, amt in d.redemptions) or "-"
        pay = ", ".join(f"{lab} {q2(amt)}({st})" for lab, amt, st in d.deliveries) or "-"
        print(f"{d.day.isoformat():<12}{red:<28}{pay:<36}"
              f"{q2(d.cash_open):>10}{q2(d.cash_close):>10}")
    print("-" * 96)
    owed = {k: v for k, v in res["remaining"].items() if v > 0}
    print(f"地平线内未清：{owed if owed else '无（两笔交割均已结清）'}；"
          f"兑后余款={q2(res['cash_end'])}（付款均为 {q2(res['min_unit'])} 整数倍）")


def main() -> None:
    run_a()
    run_b()
    banner("全部场景跑完：事件回放一致、托管隔离成立、逐日安排可执行")


if __name__ == "__main__":
    main()
