"""File-backed store: working ballots, authorizations, vouchers, consumption
ledger and an append-only hash-chained event log.

A store directory is self-contained, so a later CLI process ("重开") can open
it and query by proposal number or receipt number.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .crypto import chain_hash, verify_chain
from .engine import now_iso


class Store:
    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.ballots_path = self.root / "ballots.json"
        self.records_path = self.root / "work_records.json"
        self.auths_path = self.root / "authorizations.json"
        self.vouchers_path = self.root / "vouchers.json"
        self.consumptions_path = self.root / "consumptions.json"
        self.audit_path = self.root / "audit_log.json"
        self.chain_path = self.root / "chain.jsonl"

    # ---- generic json state -------------------------------------------------
    def _read_list(self, path: Path) -> list[dict[str, Any]]:
        if not path.exists():
            return []
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)

    def _write_list(self, path: Path, rows: list[dict[str, Any]]) -> None:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(rows, fh, ensure_ascii=False, indent=2)
            fh.write("\n")

    @property
    def ballots(self) -> list[dict[str, Any]]:
        return self._read_list(self.ballots_path)

    @ballots.setter
    def ballots(self, value: list[dict[str, Any]]) -> None:
        self._write_list(self.ballots_path, value)

    @property
    def work_records(self) -> list[dict[str, Any]]:
        return self._read_list(self.records_path)

    @work_records.setter
    def work_records(self, value: list[dict[str, Any]]) -> None:
        self._write_list(self.records_path, value)

    @property
    def authorizations(self) -> list[dict[str, Any]]:
        return self._read_list(self.auths_path)

    @authorizations.setter
    def authorizations(self, value: list[dict[str, Any]]) -> None:
        self._write_list(self.auths_path, value)

    @property
    def vouchers(self) -> list[dict[str, Any]]:
        return self._read_list(self.vouchers_path)

    @vouchers.setter
    def vouchers(self, value: list[dict[str, Any]]) -> None:
        self._write_list(self.vouchers_path, value)

    @property
    def consumptions(self) -> list[dict[str, Any]]:
        return self._read_list(self.consumptions_path)

    @consumptions.setter
    def consumptions(self, value: list[dict[str, Any]]) -> None:
        self._write_list(self.consumptions_path, value)

    @property
    def audit(self) -> list[dict[str, Any]]:
        return self._read_list(self.audit_path)

    @audit.setter
    def audit(self, value: list[dict[str, Any]]) -> None:
        self._write_list(self.audit_path, value)

    # ---- chain --------------------------------------------------------------
    def chain_events(self) -> list[dict[str, Any]]:
        if not self.chain_path.exists():
            return []
        events = []
        with open(self.chain_path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    events.append(json.loads(line))
        return events

    def append_event(self, event_type: str, payload: dict[str, Any]) -> dict[str, Any]:
        events = self.chain_events()
        prev_hash = events[-1]["hash"] if events else "GENESIS"
        seq = len(events)
        body = {
            "seq": seq,
            "at": now_iso(),
            "event_type": event_type,
            "payload": payload,
        }
        event = dict(body)
        event["prev_hash"] = prev_hash
        event["hash"] = chain_hash(prev_hash, body)
        with open(self.chain_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(event, ensure_ascii=False) + "\n")
        return event

    def verify_chain(self) -> tuple[bool, str]:
        return verify_chain(self.chain_events())

    # ---- high level helpers -------------------------------------------------
    def seed_from_bundle(self, bundle) -> None:
        self.ballots = [dict(b) for b in bundle.ballots]
        self.work_records = [dict(w) for w in bundle.work_records]
        self.append_event("store_seeded", {"round_id": bundle.round["round_id"],
                                           "ballot_count": len(bundle.ballots)})

    def save_authorization(self, auth: dict[str, Any]) -> None:
        auths = self.authorizations
        auths = [a for a in auths if a["authorization_id"] != auth["authorization_id"]]
        auths.append(auth)
        self.authorizations = auths
        self.append_event(
            "authorization_issued",
            {"authorization_id": auth["authorization_id"],
             "proposal_id": auth["proposal_id"], "revision": auth["revision"],
             "support": auth["consent_basis"]["support_count"],
             "approved_total": auth["approved_total"]},
        )

    def get_authorization(self, proposal_id: str, revision: str | None = None) -> dict[str, Any] | None:
        matches = [
            a for a in self.authorizations
            if a["proposal_id"] == proposal_id and (revision is None or a["revision"] == revision)
        ]
        if not matches:
            return None
        # latest issued wins when revision omitted
        return sorted(matches, key=lambda a: a.get("issued_at", ""))[-1]

    def add_voucher(self, voucher: dict[str, Any], consumption: dict[str, Any]) -> None:
        vouchers = self.vouchers
        if any(v["voucher_no"] == voucher["voucher_no"] for v in vouchers):
            raise ValueError(f"duplicate voucher_no {voucher['voucher_no']}")
        vouchers.append(voucher)
        self.vouchers = vouchers
        cons = self.consumptions
        cons.append(consumption)
        self.consumptions = cons
        self.append_event(
            "voucher_issued",
            {"voucher_no": voucher["voucher_no"], "receipt_no": voucher["receipt_no"],
             "proposal_id": voucher["proposal_id"], "payee_no": voucher["payee_no"],
             "item_code": voucher["item_code"], "amount": voucher["amount"],
             "budget_consumption": consumption},
        )

    def record_audit(self, entry: dict[str, Any]) -> None:
        log = self.audit
        log.append({"at": now_iso(), **entry})
        self.audit = log
        self.append_event("payment_attempt", entry)

    # ---- queries ("重开后按提案号与收款号查询") ----------------------------
    def query_by_proposal(self, proposal_id: str) -> dict[str, Any]:
        auths = [a for a in self.authorizations if a["proposal_id"] == proposal_id]
        vouchers = [v for v in self.vouchers if v["proposal_id"] == proposal_id]
        consumptions = [c for c in self.consumptions if c["proposal_id"] == proposal_id]
        return {
            "query": {"by": "proposal_no", "value": proposal_id},
            "authorizations": auths,
            "vouchers": vouchers,
            "consumptions": consumptions,
            "total_paid": sum(v["amount"] for v in vouchers),
            "chain_head": (self.chain_events()[-1]["hash"] if self.chain_events() else None),
        }

    def query_by_receipt(self, receipt_no: str) -> dict[str, Any]:
        voucher = next(
            (v for v in self.vouchers if v.get("receipt_no") == receipt_no or v["voucher_no"] == receipt_no),
            None,
        )
        if voucher is None:
            return {"query": {"by": "receipt_no", "value": receipt_no}, "found": False}
        from .cabinet import verify_voucher

        ok, problems = verify_voucher(voucher, self._cabinet_key) if hasattr(self, "_cabinet_key") else (None, [])
        return {
            "query": {"by": "receipt_no", "value": receipt_no},
            "found": True,
            "voucher": voucher,
            "seal_verification": {"ok": ok, "problems": problems} if ok is not None else "key not attached",
        }

    def query_by_payee(self, payee_no: str) -> dict[str, Any]:
        vouchers = [v for v in self.vouchers if v["payee_no"] == payee_no]
        return {
            "query": {"by": "payee_no", "value": payee_no},
            "vouchers": vouchers,
            "total_paid": sum(v["amount"] for v in vouchers),
        }

    def attach_keys(self, cabinet_key: str) -> "Store":
        self._cabinet_key = cabinet_key
        return self
