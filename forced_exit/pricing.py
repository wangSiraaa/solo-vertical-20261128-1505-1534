"""估值出清层。

核心纪律：一个估值请求只使用**同一张场景快照**（同一版压力表 + 同一组更正/复核覆盖），
组合内互相抵消的腿按带符号现金流净额化；严禁把每条腿分开取“最好净回款”后直接相加，
也严禁把不可拆组合拆成单腿推荐。
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Optional

from .loader import Workspace
from .model import Obligation, Position, PriceQuote
from .review import ReviewDesk


@dataclass
class LegValuation:
    leg_id: str
    instrument: str
    name: str
    quantity: float
    side: str
    unit_net: float
    signed_cash: float
    price_source: str
    price_source_id: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class UnitValuation:
    unit_id: str
    unit_kind: str            # SINGLE / COMBO
    title: str
    leg_ids: list[str]
    splittable: bool
    net_valued: float         # 同一场景下的组合净回款（带符号净额）
    legs: list[LegValuation] = field(default_factory=list)
    gross_abs_sum: float = 0.0   # 仅用于揭示“分开估值绝对值相加”的错误口径
    offsetting: bool = False
    netting_note: str = ""

    def to_dict(self) -> dict:
        d = asdict(self)
        return d


def build_snapshot(
    ws: Workspace,
    correction_ids: Optional[list[str]] = None,
    review: Optional[ReviewDesk] = None,
) -> dict[str, PriceQuote]:
    """构造本次估值唯一使用的价格快照。

    优先级：复核员另录 > 来源文件更正 > 批准压力表。每条报价带来源留痕。
    """
    correction_ids = correction_ids or []
    snapshot: dict[str, PriceQuote] = {}
    for instrument, row in ws.price_rows.items():
        snapshot[instrument] = PriceQuote(
            instrument=instrument,
            net_unit=float(row["net_unit"]),
            source="APPROVED",
            source_id=ws.price_table.get("table_id", "PP-APPROVED"),
            note=row.get("name", ""),
        )

    applied_price_corrections: list[str] = []
    for cid in correction_ids:
        corr = ws.corrections[cid]
        if corr.kind != "price":
            continue
        inst = corr.target_instrument or ""
        if inst in snapshot:
            old = snapshot[inst].net_unit
            snapshot[inst] = PriceQuote(
                instrument=inst,
                net_unit=corr.value,
                source="SOURCE_CORRECTION",
                source_id=corr.correction_id,
                note=f"{corr.source_title}；{corr.reason}（原值 {old:g}）",
            )
            applied_price_corrections.append(cid)

    if review is not None:
        for instrument, quote in review.price_quotes().items():
            if instrument in snapshot:
                snapshot[instrument] = quote

    return snapshot


def effective_obligations(
    ws: Workspace,
    customer_id: str,
    correction_ids: Optional[list[str]] = None,
) -> list[Obligation]:
    """应用来源文件对已批准负债数的更正（保留原值与更正号）。"""
    correction_ids = correction_ids or []
    result: list[Obligation] = []
    for obl in ws.obligations.values():
        if obl.customer_id != customer_id:
            continue
        ob = Obligation(**asdict(obl))
        for cid in correction_ids:
            corr = ws.corrections[cid]
            if corr.kind == "obligation" and corr.target_id == ob.obligation_id:
                ob.corrected_from = ob.amount
                ob.amount = corr.value
                ob.correction_id = corr.correction_id
                ob.source = f"source-correction:{corr.correction_id}"
        result.append(ob)
    result.sort(key=lambda o: (o.due_cell, 0 if not o.deferrable else 1, o.obligation_id))
    return result


def value_leg(pos: Position, snapshot: dict[str, PriceQuote]) -> LegValuation:
    quote = snapshot[pos.instrument]
    signed_cash = pos.side.sign * pos.quantity * quote.net_unit
    return LegValuation(
        leg_id=pos.leg_id,
        instrument=pos.instrument,
        name=pos.name,
        quantity=pos.quantity,
        side=pos.side.value,
        unit_net=quote.net_unit,
        signed_cash=round(signed_cash, 10),
        price_source=quote.source,
        price_source_id=quote.source_id,
    )


def value_unit(
    unit_id: str,
    unit_kind: str,
    title: str,
    leg_ids: list[str],
    positions: dict[str, Position],
    snapshot: dict[str, PriceQuote],
    splittable: bool = False,
) -> UnitValuation:
    legs = [value_leg(positions[lid], snapshot) for lid in leg_ids]
    net = round(sum(l.signed_cash for l in legs), 10)
    gross_abs = round(sum(abs(l.signed_cash) for l in legs), 10)
    signs = {1 if l.side == "LONG" else -1 for l in legs}
    offsetting = len(legs) > 1 and len(signs) > 1
    note = ""
    if offsetting:
        note = (
            f"同一快照内带符号净额化：{net:g}；"
            f"若把各腿分开取最好净回款再按绝对值相加会得到 {gross_abs:g}（错误口径，禁止用于覆盖判断）。"
        )
    elif unit_kind == "COMBO" and not splittable:
        note = f"合同不可拆组合，按整体一个估值单元出清，净回款 {net:g} 不得拆成单腿推荐。"
    return UnitValuation(
        unit_id=unit_id,
        unit_kind=unit_kind,
        title=title,
        leg_ids=list(leg_ids),
        splittable=splittable,
        net_valued=net,
        legs=legs,
        gross_abs_sum=gross_abs,
        offsetting=offsetting,
        netting_note=note,
    )


def snapshot_provenance(snapshot: dict[str, PriceQuote]) -> list[dict]:
    return [q.to_dict() for q in snapshot.values()]
