"""复核员另录通道：新价格与新质押记录。

复核记录是“另录”的覆盖层，带复核人、时间与备注；评估时优先级高于来源更正与批准值，
但批准压力表与托管柜原始记录永不被就地修改。
"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Optional

from .model import Pledge, PriceQuote

CST = timezone(timedelta(hours=8))


def now_cst_iso() -> str:
    return datetime.now(CST).strftime("%Y-%m-%dT%H:%M:%S+08:00")


@dataclass
class ReviewPriceRecord:
    override_id: str
    instrument: str
    net_unit: float
    reviewer: str
    note: str
    recorded_at: str

    def to_quote(self) -> PriceQuote:
        return PriceQuote(
            instrument=self.instrument,
            net_unit=self.net_unit,
            source="REVIEWER",
            source_id=self.override_id,
            note=f"复核员 {self.reviewer} 另录新价格：{self.note}",
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ReviewDesk:
    """复核工作台。path 为 None 时仅内存（测试用）。"""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else None
        self.price_overrides: list[ReviewPriceRecord] = []
        self.pledge_records: list[Pledge] = []
        if self.path and self.path.exists():
            self._load()

    def _load(self) -> None:
        doc = json.loads(self.path.read_text(encoding="utf-8"))
        for p in doc.get("price_overrides", []):
            self.price_overrides.append(ReviewPriceRecord(**p))
        for p in doc.get("pledge_records", []):
            self.pledge_records.append(Pledge(**p))

    def record_price(
        self,
        instrument: str,
        net_unit: float,
        reviewer: str = "复核员",
        note: str = "",
        recorded_at: Optional[str] = None,
    ) -> ReviewPriceRecord:
        rec = ReviewPriceRecord(
            override_id=f"RP-{uuid.uuid4().hex[:8]}",
            instrument=instrument,
            net_unit=float(net_unit),
            reviewer=reviewer,
            note=note or "复核另录新价格",
            recorded_at=recorded_at or now_cst_iso(),
        )
        self.price_overrides.append(rec)
        self._save()
        return rec

    def record_pledge(
        self,
        leg_id: str,
        pledgee: str,
        reviewer: str = "复核员",
        since: str = "",
        note: str = "",
        releasable: bool = False,
        recorded_by: Optional[str] = None,
    ) -> Pledge:
        pledge = Pledge(
            pledge_id=f"PL-REV-{uuid.uuid4().hex[:8]}",
            leg_id=leg_id,
            pledgee=pledgee,
            since=since or now_cst_iso()[:10],
            releasable=releasable,
            source="REVIEWER",
            recorded_by=recorded_by or reviewer,
            note=note or f"复核员 {reviewer} 另录质押记录",
        )
        self.pledge_records.append(pledge)
        self._save()
        return pledge

    def price_quotes(self) -> dict[str, PriceQuote]:
        return {r.instrument: r.to_quote() for r in self.price_overrides}

    def _save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        doc = {
            "note": "复核员另录的新价格与新质押记录；批准数据不被改写。",
            "price_overrides": [r.to_dict() for r in self.price_overrides],
            "pledge_records": [p.to_dict() for p in self.pledge_records],
        }
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def to_dict(self) -> dict[str, Any]:
        return {
            "price_overrides": [r.to_dict() for r in self.price_overrides],
            "pledge_records": [p.to_dict() for p in self.pledge_records],
        }
