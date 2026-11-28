"""场景二：两张同面额、分属两期的凭证；把一批退出确认推迟一期。

构建两条链史：
  baseline  —— B-A 在 epoch 1 期末获准；
  delayed   —— 同一请求 B-A 的确认推迟到 epoch 3 期末，其余历史逐期对齐。
两条链的每份奖励序列保持一致（奖励总额随实际验证份额变化），
因此差异完全来自"确认推迟 -> 奖励多累一期、解锁晚一期"。
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal as D

from .domain import Pool, epoch_date, events_to_json, events_from_json
from .settlement import Delivery, build_schedule

UNIT = D("50")
MERCHANT = "SettlementCo"
# 两条链各期实际验证份额不同，但每份奖励序列刻意保持一致：
# baseline/delayed 的 rps 均为 0.02, 0.025, 0.03, 0.035, 0.04, 0.045, 0.05。


def _open_and_request(p: Pool) -> None:
    p.open([("Ava", D("4000")), ("Ben", D("3000")),
            ("Chen", D("2000")), ("Dan", D("1000"))])
    # epoch 1：两张同面额 1500 的退出请求，分属 B-A / B-B 两批
    p.request_exit("Ava", D("1500"), "R-A", "B-A", "C-A")
    p.request_exit("Ben", D("1500"), "R-B", "B-B", "C-B")
    p.close_epoch(D("200"), approve=["B-A"])                    # baseline 在 e1 确认

    # epoch 2：Chen 请求退出；两张同面额凭证第一次易手
    p.request_exit("Chen", D("1200"), "R-C", "B-C", "C-C")
    p.transfer("C-A", "Ava", "MarketMaker", D("1520"))
    p.transfer("C-B", "Ben", "Broker", D("1510"))
    p.close_epoch(D("212.5"), approve=["B-B"])                # 8500 份, rps 0.025

    # epoch 3：7000 份在场，rps 0.03
    p.close_epoch(D("210"))

    # epoch 4：凭证最终易手给结算商
    p.transfer("C-A", "MarketMaker", MERCHANT, D("1560"))
    p.transfer("C-B", "Broker", MERCHANT, D("1600"))
    p.transfer("C-C", "Chen", MERCHANT, D("1300"))
    p.close_epoch(D("245"), approve=["B-C"])                  # rps 0.035

    # epoch 5：Dan 请求退出，B-D 排队期被扣 12；5800 份，rps 0.04
    p.request_exit("Dan", D("1000"), "R-D", "B-D", "C-D")
    p.close_epoch(D("232"),
                  slashes=[("B-D", D("12"), "排队期验证罚没")])

    # epoch 6：C-D 易手给结算商；rps 0.045
    p.transfer("C-D", "Dan", MERCHANT, D("1100"))
    p.close_epoch(D("261"), approve=["B-D"])

    # epoch 7：4800 份纯分奖，rps 0.05
    p.close_epoch(D("240"))


def build_baseline() -> Pool:
    return _build(_open_and_request)


def build_delayed() -> Pool:
    """手工重放同一链史，但 B-A 的确认从 e1 推迟到 e3。"""
    p = Pool()
    p.open([("Ava", D("4000")), ("Ben", D("3000")),
            ("Chen", D("2000")), ("Dan", D("1000"))])
    p.request_exit("Ava", D("1500"), "R-A", "B-A", "C-A")
    p.request_exit("Ben", D("1500"), "R-B", "B-B", "C-B")
    # e1 不批准任何批次：B-A 确认被推迟
    p.close_epoch(D("200"))

    p.request_exit("Chen", D("1200"), "R-C", "B-C", "C-C")
    p.transfer("C-A", "Ava", "MarketMaker", D("1520"))
    p.transfer("C-B", "Ben", "Broker", D("1510"))
    # e2 仍有 10000 份在场，保持 rps=0.025
    p.close_epoch(D("250"))

    # e3 期末才确认 B-A（退出确认推迟一期）；10000 份在场，rps 保持 0.03
    p.close_epoch(D("300"), approve=["B-A"])

    p.transfer("C-A", "MarketMaker", MERCHANT, D("1560"))
    p.transfer("C-B", "Broker", MERCHANT, D("1600"))
    p.transfer("C-C", "Chen", MERCHANT, D("1300"))
    # e4：8500 份（B-A 离场，B-B/B-C 离场在封块时才生效），rps 0.035
    p.close_epoch(D("297.5"), approve=["B-B", "B-C"])

    p.request_exit("Dan", D("1000"), "R-D", "B-D", "C-D")
    # e5：5800 份，rps 0.04
    p.close_epoch(D("232"),
                  slashes=[("B-D", D("12"), "排队期验证罚没")])

    p.transfer("C-D", "Dan", MERCHANT, D("1100"))
    p.close_epoch(D("261"), approve=["B-D"])
    p.close_epoch(D("240"))
    return p


def _build(fn) -> Pool:
    p = Pool()
    fn(p)
    return p


def deliveries() -> list[Delivery]:
    return [
        Delivery("交割单一#O1(远期)", D("2500"), epoch_date(9), "下周后一笔"),
        Delivery("交割单二#O2(近期)", D("3000"), epoch_date(7), "下周前一笔"),
    ]


def plan(pool: Pool, with_prepay: bool) -> dict:
    # 只把远期 O1 的 1500 提前到 11-26（baseline 当天恰有 C-A 解锁资金）
    prepay = {"交割单一#O1(远期)": (epoch_date(4), D("1500"))} if with_prepay else None
    return build_schedule(
        pool,
        cert_ids=["C-A", "C-B", "C-C", "C-D"],
        deliveries=deliveries(),
        own_cash=D("230"),
        min_unit=UNIT,
        horizon=epoch_date(10),
        prepay=prepay,
    )


def replay_copy(pool: Pool) -> Pool:
    return Pool.replay(events_from_json(events_to_json(pool.events)))
