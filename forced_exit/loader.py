"""从 data/ 目录加载批准压力表、具名仓簿、付款单、更正台账与托管柜记录。

批准数据保持只读；更正与复核覆盖在运行时叠加，绝不回写批准文件。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from .model import (
    Correction,
    Combo,
    Credential,
    CustodianProfile,
    Obligation,
    Pledge,
    Portfolio,
    Position,
    Receipt,
    ReceiptState,
    Side,
)

DEFAULT_DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def _load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


@dataclass
class Workspace:
    data_dir: Path
    price_table: dict[str, Any]
    book_raw: dict[str, Any]
    obligations_raw: list[dict[str, Any]]
    corrections_raw: list[dict[str, Any]]
    custodians_raw: list[dict[str, Any]]
    scenarios_raw: list[dict[str, Any]]
    review_path: Path

    # 解析后的索引
    price_rows: dict[str, dict[str, Any]] = field(default_factory=dict)
    positions: dict[str, Position] = field(default_factory=dict)       # leg_id -> Position
    customer_positions: dict[str, list[Position]] = field(default_factory=dict)
    combos: dict[str, Combo] = field(default_factory=dict)             # combo_id -> Combo
    customer_combos: dict[str, list[Combo]] = field(default_factory=dict)
    portfolios: dict[str, Portfolio] = field(default_factory=dict)
    obligations: dict[str, Obligation] = field(default_factory=dict)
    corrections: dict[str, Correction] = field(default_factory=dict)
    custodians: dict[str, CustodianProfile] = field(default_factory=dict)
    scenarios: dict[str, dict[str, Any]] = field(default_factory=dict)

    def customer_ids(self) -> list[str]:
        return list(self.customer_positions.keys())

    def scenario_ids(self) -> list[str]:
        return list(self.scenarios.keys())

    def get_scenario(self, scenario_id: str) -> dict[str, Any]:
        if scenario_id not in self.scenarios:
            raise KeyError(f"未知场景 {scenario_id}；可用：{', '.join(self.scenarios)}")
        return self.scenarios[scenario_id]


def _parse_receipt(raw: dict[str, Any]) -> Receipt:
    return Receipt(
        receipt_id=raw["receipt_id"],
        leg_id=raw["leg_id"],
        cell=int(raw["cell"]),
        amount=float(raw["amount"]),
        state=ReceiptState(raw.get("state", "CONFIRMED")),
        receipt_no=raw.get("receipt_no"),
        expected_receipt_no=raw.get("expected_receipt_no"),
        note=raw.get("note", ""),
    )


def load_workspace(data_dir: str | Path | None = None) -> Workspace:
    d = Path(data_dir) if data_dir else DEFAULT_DATA_DIR
    price_table = _load_json(d / "pressure_prices.json")
    book_raw = _load_json(d / "positions.json")
    obligations_doc = _load_json(d / "obligations.json")
    corrections_doc = _load_json(d / "corrections.json")
    custodians_doc = _load_json(d / "custodians.json")
    scenarios_doc = _load_json(d / "scenarios.json")

    ws = Workspace(
        data_dir=d,
        price_table=price_table,
        book_raw=book_raw,
        obligations_raw=obligations_doc["obligations"],
        corrections_raw=corrections_doc["corrections"],
        custodians_raw=custodians_doc["custodians"],
        scenarios_raw=scenarios_doc["scenarios"],
        review_path=d / "review_overrides.json",
    )

    for row in price_table["rows"]:
        ws.price_rows[row["instrument"]] = row

    for cust in book_raw["customers"]:
        cid = cust["customer_id"]
        ws.customer_positions[cid] = []
        for p in cust["positions"]:
            pos = Position(
                leg_id=p["leg_id"],
                customer_id=cid,
                instrument=p["instrument"],
                name=p.get("name", p["leg_id"]),
                quantity=float(p["quantity"]),
                side=Side(p.get("side", "LONG")),
            )
            ws.positions[pos.leg_id] = pos
            ws.customer_positions[cid].append(pos)
        for pf in cust.get("portfolios", []):
            ws.portfolios[pf["portfolio_id"]] = Portfolio(
                portfolio_id=pf["portfolio_id"],
                title=pf.get("title", pf["portfolio_id"]),
                leg_ids=list(pf["leg_ids"]),
                offsetting=bool(pf.get("offsetting", True)),
            )
        for c in cust.get("combos", []):
            combo = Combo(
                combo_id=c["combo_id"],
                customer_id=cid,
                contract_id=c["contract_id"],
                title=c.get("title", c["combo_id"]),
                splittable=bool(c.get("splittable", False)),
                leg_ids=list(c["leg_ids"]),
                source="BOOK",
            )
            ws.combos[combo.combo_id] = combo
            ws.customer_combos.setdefault(cid, []).append(combo)

    for o in ws.obligations_raw:
        ws.obligations[o["obligation_id"]] = Obligation(
            obligation_id=o["obligation_id"],
            customer_id=o["customer_id"],
            title=o.get("title", o["obligation_id"]),
            amount=float(o["amount"]),
            due_cell=int(o["due_cell"]),
            deferrable=bool(o.get("deferrable", False)),
            source=o.get("source", "approved-payment-order"),
        )

    for c in ws.corrections_raw:
        ws.corrections[c["correction_id"]] = Correction(
            correction_id=c["correction_id"],
            kind=c["kind"],
            value=float(c["value"]),
            old_value=(float(c["old_value"]) if c.get("old_value") is not None else None),
            source_file=c.get("source_file", ""),
            source_title=c.get("source_title", ""),
            recorded_at=c.get("recorded_at", ""),
            authority=c.get("authority", "SOURCE_FILE"),
            reason=c.get("reason", ""),
            target_instrument=c.get("target_instrument"),
            target_id=c.get("target_id"),
            field=c.get("field", "net_unit"),
        )

    for cdoc in ws.custodians_raw:
        creds = {
            c["leg_id"]: Credential(
                leg_id=c["leg_id"],
                account_ref=c.get("account_ref", ""),
                available=bool(c.get("available", True)),
                note=c.get("note", ""),
            )
            for c in cdoc.get("credentials", [])
        }
        pledges = [
            Pledge(
                pledge_id=p["pledge_id"],
                leg_id=p["leg_id"],
                pledgee=p.get("pledgee", ""),
                since=p.get("since", ""),
                releasable=bool(p.get("releasable", False)),
                source=p.get("source", "CUSTODIAN"),
                recorded_by=p.get("recorded_by", ""),
                note=p.get("note", ""),
            )
            for p in cdoc.get("pledges", [])
        ]
        receipts = [_parse_receipt(r) for r in cdoc.get("receipts", [])]
        ws.custodians[cdoc["custodian_id"]] = CustodianProfile(
            custodian_id=cdoc["custodian_id"],
            name=cdoc.get("name", cdoc["custodian_id"]),
            desk_note=cdoc.get("desk_note", ""),
            credentials=creds,
            pledges=pledges,
            receipts=receipts,
        )

    for s in scenarios_doc["scenarios"]:
        ws.scenarios[s["id"]] = s

    return ws
