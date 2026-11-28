"""结算商逐日支付安排。

输入：
  * 收进的若干张真实转手凭证（转让链已在链上验证，持有人为结算商）；
  * 两笔不同期限的交割单（金额、到期日）；
  * 自有零钱（可用于凑最低交割单位、垫付或补差）；
  * 最低交割单位（交割付款必须是其整数倍，零钱余额不受此限）。
规则：
  * 每天先把当天解锁的凭证兑成现金，再安排付款；
  * 付款不得超过持有现金，并向下取整到最低交割单位；
  * 可指定把某一笔交割单的全部/部分款项提前到某日支付；
  * 到期付不清的部分记欠款，后续凭证解锁后继续还，并标注逾期天数。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from .domain import Pool, D, epoch_date

ZERO = Decimal("0")


@dataclass
class Delivery:
    label: str
    amount: D
    due: date
    note: str = ""


@dataclass
class DayPlan:
    day: date
    epoch: int
    redemptions: list          # (cert_id, amount)
    deliveries: list           # (label, paid, status)
    cash_open: D
    cash_close: D


def round_down(x: D, unit: D) -> D:
    """向下取到最低交割单位的整数倍。"""
    return (x / unit).to_integral_value(rounding="ROUND_FLOOR") * unit


def build_schedule(pool: Pool,
                   cert_ids: list[str],
                   deliveries: list[Delivery],
                   own_cash: D,
                   min_unit: D,
                   horizon: date,
                   prepay: dict[str, tuple[date, D]] | None = None) -> dict:
    """生成逐日安排。prepay: 交割单 label -> (提前支付日, 提前支付额)。"""
    prepay = prepay or {}
    cash = D(own_cash)

    redeemable: dict[date, list[str]] = {}
    cert_amount: dict[str, D] = {}
    for cid in cert_ids:
        view = pool.cert_view(cid)
        unlock = date.fromisoformat(view["最早可兑日"])
        redeemable.setdefault(unlock, []).append(cid)
        cert_amount[cid] = view["可领净额"]

    remaining = {d.label: D(d.amount) for d in deliveries}
    due_map = {d.label: d.due for d in deliveries}
    prepay_day: dict[date, list[str]] = {}
    for label, (dt, _amt) in prepay.items():
        prepay_day.setdefault(dt, []).append(label)

    start = min(list(redeemable) + [d.due for d in deliveries]
                + [dt for dt, _ in prepay.values()])
    days: list[DayPlan] = []
    day = start
    while day <= horizon:
        pool.advance_to(day)                   # 链上进度与日历对齐
        open_bal = cash
        reds, pays = [], []

        for cid in redeemable.get(day, []):                     # 1) 当日封块后兑凭证
            got = pool.redeem(cid)
            cash += got
            reds.append((cid, got))

        for label in prepay_day.get(day, []):                   # 2) 提前支付
            want = min(prepay[label][1], remaining[label])
            pay = min(want, round_down(cash, min_unit))
            cash -= pay
            remaining[label] -= pay
            if pay == 0:
                pays.append((label, pay,
                             f"提前付款无法执行（现金 {cash} 不足一个最低单位）"))
            else:
                pays.append((label, pay,
                             "提前付清" if remaining[label] == 0
                             else f"提前部分支付 {pay}"))

        for d in sorted(deliveries, key=lambda x: x.due):       # 3) 到期支付
            if d.due == day and remaining[d.label] > 0:
                pay = min(remaining[d.label], round_down(cash, min_unit))
                cash -= pay
                remaining[d.label] -= pay
                pays.append((d.label, pay,
                             "如期付清" if remaining[d.label] == 0
                             else "如期部分支付，形成欠款"))

        # 4) 逾期补付：到期后凭证陆续解锁，有钱就按整数倍补
        for d in sorted(deliveries, key=lambda x: x.due):
            if day > d.due and remaining[d.label] > 0 and round_down(cash, min_unit) > 0:
                pay = min(remaining[d.label], round_down(cash, min_unit))
                cash -= pay
                remaining[d.label] -= pay
                late = (day - d.due).days
                pays.append((d.label, pay,
                             f"逾期{late}天补付" + ("，已清" if remaining[d.label] == 0 else "")))

        days.append(DayPlan(day, pool.current_epoch, reds, pays, open_bal, cash))
        day = date.fromordinal(day.toordinal() + 1)

    return {
        "days": days,
        "remaining": remaining,
        "due_map": due_map,
        "cash_end": cash,
        "cert_amount": cert_amount,
        "min_unit": min_unit,
    }
