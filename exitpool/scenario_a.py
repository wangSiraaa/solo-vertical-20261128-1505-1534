"""场景一：正常链史（路线一，凭证绑定退出批次）。

链上角色：Ava/Ben/Chen/Dan 四名质押人；凭证经做市商/经纪商真实转手后
由结算商 SettlementCo 收进。批次 B-D 在排队期被扣减（批准前扣减）。
"""
from __future__ import annotations

from decimal import Decimal as D

from .domain import Pool, epoch_date, events_to_json, events_from_json
from .settlement import Delivery, build_schedule

UNIT = D("50")
MERCHANT = "SettlementCo"


def build_pool() -> Pool:
    p = Pool()
    p.open([("Ava", D("3000")), ("Ben", D("2500")),
            ("Chen", D("2500")), ("Dan", D("2000"))])

    # epoch 1：三人发出退出请求，各生成绑定批次的凭证
    p.request_exit("Ava", D("1200"), "R-A", "B-A", "C-A")
    p.request_exit("Ben", D("1000"), "R-B", "B-B", "C-B")
    p.request_exit("Chen", D("800"), "R-C", "B-C", "C-C")
    p.close_epoch(D("200"), approve=["B-A"])                    # rps 0.02

    # epoch 2：C-A 第一次易手；B-B 获准
    p.transfer("C-A", "Ava", "MarketMaker", D("1230"))
    p.close_epoch(D("220"), approve=["B-B"])                    # active 8800, rps 0.025

    # epoch 3：C-B 易手给经纪商
    p.transfer("C-B", "Ben", "Broker", D("1015"))
    p.close_epoch(D("234"))                                     # active 7800, rps 0.03

    # epoch 4：C-A 再易手给结算商；C-C 易手给结算商；B-C 获准
    p.transfer("C-A", "MarketMaker", MERCHANT, D("1235"))
    p.transfer("C-C", "Chen", MERCHANT, D("810"))
    p.close_epoch(D("273"), approve=["B-C"])                    # rps 0.035

    # epoch 5：Dan 请求退出；C-B 经经纪商易手给结算商；B-D 排队期被扣 18
    p.request_exit("Dan", D("600"), "R-D", "B-D", "C-D")
    p.transfer("C-B", "Broker", MERCHANT, D("1020"))
    p.close_epoch(D("280"),
                  slashes=[("B-D", D("18"), "排队期验证罚没")])  # rps 0.04

    # epoch 6：C-D 易手给结算商；B-D 获准（本金按扣减后托管）
    p.transfer("C-D", "Dan", MERCHANT, D("605"))
    p.close_epoch(D("315"), approve=["B-D"])                    # rps 0.045

    # epoch 7：无退出，纯分奖
    p.close_epoch(D("320"))                                     # active 6400, rps 0.05
    return p


def merchant_plan(pool: Pool) -> dict:
    deliveries = [
        Delivery("交割单一#O1", D("2000"), epoch_date(5), "下周第一笔"),
        Delivery("交割单二#O2", D("1300"), epoch_date(7), "下周第二笔"),
    ]
    return build_schedule(
        pool,
        cert_ids=["C-A", "C-B", "C-C", "C-D"],
        deliveries=deliveries,
        own_cash=D("230"),
        min_unit=UNIT,
        horizon=epoch_date(10),
    )


def replay_copy(pool: Pool) -> Pool:
    """从事件链史完整重建一个等价池。"""
    return Pool.replay(events_from_json(events_to_json(pool.events)))
