"""Path resolution and JSON loading for the exercise fixtures."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

PKG_DIR = Path(__file__).resolve().parent
ROOT_DIR = PKG_DIR.parent
DEFAULT_DATA_DIR = ROOT_DIR / "data"
DEFAULT_OUT_DIR = ROOT_DIR / "out"


def load_json(path: str | Path) -> Any:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def dump_json(path: str | Path, obj: Any) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    return path


class DataBundle:
    """All read-only inputs of one exercise round."""

    def __init__(self, data_dir: str | Path = DEFAULT_DATA_DIR):
        self.dir = Path(data_dir)
        self.round = load_json(self.dir / "round.json")
        self.items = load_json(self.dir / "items.json")
        self.proposals = load_json(self.dir / "proposals.json")
        self.ballots = load_json(self.dir / "ballots.json")["ballots"]
        self.payees = load_json(self.dir / "payees.json")
        self.work_records = load_json(self.dir / "work_records.json")["work_records"]
        self.requests = load_json(self.dir / "requests.json")["requests"]
        self.late_alternative = load_json(self.dir / "late_alternative.json")
        keys = load_json(self.dir / "keys.json")
        self.ballot_key = keys["ballot_hmac_key"]
        self.cabinet_key = keys["cabinet_hmac_key"]

    def item(self, item_code: str) -> dict[str, Any]:
        for it in self.items:
            if it["item_code"] == item_code:
                return it
        raise KeyError(f"unknown work item {item_code}")

    def payee(self, payee_no: str) -> dict[str, Any]:
        for p in self.payees:
            if p["payee_no"] == payee_no:
                return p
        raise KeyError(f"unknown payee {payee_no}")

    def work_record(self, record_id: str) -> dict[str, Any]:
        for w in self.work_records:
            if w["work_record_id"] == record_id:
                return w
        raise KeyError(f"unknown work record {record_id}")

    def request(self, request_id: str) -> dict[str, Any]:
        for r in self.requests:
            if r["request_id"] == request_id:
                return r
        raise KeyError(f"unknown payment request {request_id}")
