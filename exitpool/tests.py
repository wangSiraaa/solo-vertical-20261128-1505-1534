"""断言测试：python -m exitpool.tests"""
from decimal import Decimal as D

from .domain import (Pool, PoolError, epoch_date,
                     events_to_json, events_from_json)
from . import scenario_a, scenario_b
from .settlement import Delivery, build_schedule


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)
    print(f"  ✓ {msg}")


def test_scenario_a() -> None:
    print("[场景一]")
    p = scenario_a.build_pool()

    # 逐期账本
    rows = {r["期"]: r for r in p.epoch_table()}
    check(rows[1]["实际验证份额"] == D("10000"), "e1 实际验证份额 10000")
    check(rows[5]["扣减"] == {"B-D": D("18")}, "e5 记录 B-D 排队期扣减 18")
    check(rows[7]["每份奖励"] == D("0.05"), "e7 每份奖励 0.05")

    # 凭证净额 = 份额 - 本批扣减 + 按份奖励
    v = {c: p.cert_view(c) for c in ("C-A", "C-B", "C-C", "C-D")}
    check(v["C-A"]["可领净额"] == D("1224.00"), "C-A 净额 1224（奖励 24）")
    check(v["C-D"]["可领净额"] == D("699.00"), "C-D 净额 699（600-18+117）")
    check(v["C-A"]["最早可兑日"] == "2026-11-26", "C-A 最早可兑日 11-26")
    check(v["C-D"]["最早可兑日"] == "2026-12-01", "C-D 最早可兑日 12-01")
    check(v["C-A"]["现持有人"] == "SettlementCo", "易手后持有人为结算商")

    # 权限
    chk = scenario_a.replay_copy(p)
    for label, fn in [
        ("原持有人易手后不可兑", lambda: chk.redeem("C-A", claimant="Ava")),
        ("陌生人不可兑", lambda: chk.redeem("C-B", claimant="Eve")),
    ]:
        try:
            fn()
            raise AssertionError(label)
        except PoolError:
            print(f"  ✓ {label}被拒绝")
    cut = next(i for i, ev in enumerate(p.events)
               if type(ev).__name__ == "EpochClosed" and ev.epoch == 6) + 1
    try:
        Pool.replay(p.events[:cut]).redeem("C-D")
        raise AssertionError("锁定期内不可兑")
    except PoolError:
        print("  ✓ 锁定期内兑现被拒绝")

    # 回放一致：replay 只重建状态、不复制事件列表
    r = Pool.replay(events_from_json(events_to_json(p.events)))
    check(all(str(p.cert_view(c)) == str(r.cert_view(c)) for c in p.certs),
          "JSON 链史回放后凭证视图一致")
    check(p.epoch_table() == r.epoch_table(),
          "回放后逐期账本一致")
    check(p.custody == r.custody and r.invariants_ok(),
          "回放后托管余额一致且非负")
    check(len(events_from_json(events_to_json(p.events))) == len(p.events),
          "JSON 往返保留全部 27 条事件")

    # 结算
    res = scenario_a.merchant_plan(p)
    check(all(x == 0 for x in res["remaining"].values()), "两笔交割全部结清")
    check(res["cash_end"] == D("682.00"), "兑后余款 682")
    for d in res["days"]:
        for _lab, amt, _st in d.deliveries:
            check(amt % scenario_a.UNIT == 0, "付款均为最低单位整数倍")
    check(all(v == 0 for v in p.custody.values()), "兑现后各批次托管归零")
    check(p.invariants_ok(), "全程托管账户非负（未挪用其他批次资金）")


def test_scenario_b() -> None:
    print("[场景二]")
    base, delayed = scenario_b.build_baseline(), scenario_b.build_delayed()

    # 同面额凭证在两条链上的差异
    ca_b, ca_d = base.cert_view("C-A"), delayed.cert_view("C-A")
    check(ca_b["面额(份额)"] == ca_d["面额(份额)"] == D("1500"),
          "C-A/C-B 面额同为 1500")
    check(ca_b["可领净额"] == D("1530.00") and ca_d["可领净额"] == D("1612.50"),
          "推迟确认使 C-A 净额 1530 -> 1612.50")
    check(ca_b["最早可兑日"] == "2026-11-26"
          and ca_d["最早可兑日"] == "2026-11-28",
          "可兑日 11-26 -> 11-28")

    # 两链每份奖励序列一致（差异只来自确认时点）
    seq = lambda p: [p.epochs[e].reward_per_share for e in sorted(p.epochs)[:7]]
    check(seq(base) == seq(delayed), "两链 rps 序列一致")

    rb, rd = scenario_b.plan(base, True), scenario_b.plan(delayed, True)
    check(all(x == 0 for x in rb["remaining"].values()),
          "baseline 两笔交割全部如期结清")
    check(all(x == 0 for x in rd["remaining"].values()),
          "delayed 两笔交割最终结清（无永久缺口）")

    def prepay_amounts(result) -> list:
        return [amt for d in result["days"]
                for _lab, amt, st in d.deliveries if "提前" in st]

    check(prepay_amounts(rb) == [D("1500")], "baseline 提前付款足额 1500")
    check(prepay_amounts(rd) == [D("200")], "delayed 提前付款被压到 200")

    # 反事实
    rd2 = scenario_b.plan(scenario_b.build_delayed(), False)
    check(all(x == 0 for x in rd2["remaining"].values()),
          "不提前时 delayed 链全部如期")
    check(rd2["cash_end"] == rd["cash_end"], "提前与否最终余款相同（338）")


def test_overdue_shortfall() -> None:
    """压力测试：近期交割单大于到期日可用资金 -> 明确的逾期欠款与补付。"""
    print("[压力测试：逾期缺口]")
    p = scenario_b.build_delayed()
    res = build_schedule(
        p,
        cert_ids=["C-A", "C-B", "C-C", "C-D"],
        deliveries=[Delivery("近期大单", D("5000"), epoch_date(7))],
        own_cash=D("230"), min_unit=D("50"), horizon=epoch_date(10))
    due_day = next(d for d in res["days"] if d.day == epoch_date(7))
    paid_due = sum(amt for _l, amt, st in due_day.deliveries if "如期" in st)
    check(paid_due == D("4700"), "到期日仅付 4700（受当日可用现金约束）")
    check(res["remaining"]["近期大单"] == 0, "到期日形成欠款 300")
    late_days = [(d.day, sum(amt for _l, amt, _st in d.deliveries
                             if "逾期" in _st))
                 for d in res["days"]
                 if any("逾期" in st for _l, _a, st in d.deliveries)]
    check(late_days == [(epoch_date(9), D("300"))],
          "12-01（逾期两天）补付 300 后结清")
    check(res["cash_end"] == D("838.00"), "余款 838 非负")


def main() -> None:
    test_scenario_a()
    test_scenario_b()
    test_overdue_shortfall()
    print("\n全部断言通过。")


if __name__ == "__main__":
    main()
