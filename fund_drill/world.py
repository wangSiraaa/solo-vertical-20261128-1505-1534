"""In-memory clearing-house cycle state and event registration."""
from __future__ import annotations

from typing import Any

from .allocation import allocate_calls, waterfall
from .rational import Q
from .signing import sign_document


class World:
    def __init__(self, cycle_id: str, clearing_key: bytes | str = b"clearing-drill-key"):
        self.cycle_id = cycle_id
        self.clearing_key = clearing_key
        self.members: dict[str, dict[str, Any]] = {}
        self.house_special_balance = Q(0)
        self.events: list[dict[str, Any]] = []
        self.calls: dict[str, dict[str, Any]] = {}
        self.appropriations: dict[str, dict[str, Any]] = {}
        self.receipt_records: dict[str, dict[str, Any]] = {}
        self.manifests: dict[str, dict[str, Any]] = {}
        self.arrival_events: list[dict[str, Any]] = []
        self.return_events: list[dict[str, Any]] = []
        self.import_batches: list[dict[str, Any]] = []
        self.statements: list[dict[str, Any]] = []
        self.prepay_topups: list[dict[str, Any]] = []
        self.audit_log: list[dict[str, Any]] = []
        self._event_seq = 0
        self._call_seq = 0

    def log(self, kind: str, message: str, **details: Any) -> None:
        self.audit_log.append({"kind": kind, "message": message, "details": details})

    def add_member(self, member_id: str, display_name: str, weight: Any,
                   cap_total: Any, prepay_balance: Any) -> dict[str, Any]:
        if member_id in self.members:
            raise ValueError(f"member already exists: {member_id}")
        member = {
            "member_id": member_id,
            "display_name": display_name,
            "weight": Q(weight),
            "cap_total": Q(cap_total),
            "cap_used": Q(0),
            "prepay_initial": Q(prepay_balance),
            "prepay_balance": Q(prepay_balance),
        }
        self.members[member_id] = member
        return member

    def add_prepay_topup(self, member_id: str, amount: Any, date: str,
                         source: str, document_id: str | None = None) -> dict[str, Any]:
        member = self.members[member_id]
        amount_q = Q(amount)
        if amount_q < 0:
            raise ValueError("top-up cannot be negative")
        member["prepay_balance"] += amount_q
        record = {
            "document_id": document_id or f"TOPUP-{len(self.prepay_topups) + 1:03d}",
            "cycle_id": self.cycle_id,
            "member_id": member_id,
            "amount": amount_q,
            "date": date,
            "source": source,
            "prepay_balance_after": member["prepay_balance"],
        }
        self.prepay_topups.append(record)
        self.log("prepay_topup", f"{member_id} prepaid layer topped up", **record)
        return record

    def register_event(self, spec: dict[str, Any]) -> dict[str, Any]:
        self._event_seq += 1
        event_seq = self._event_seq
        event_id = spec.get("event_id") or f"EVT-{event_seq:03d}"
        if any(e["event_id"] == event_id for e in self.events):
            raise ValueError(f"duplicate event id: {event_id}")

        survivor_ids = list(spec["survivor_ids"])
        missing = [mid for mid in survivor_ids if mid not in self.members]
        if missing:
            raise ValueError(f"unknown survivor members: {missing}")

        house_registered = Q(spec["house_fund_amount"])
        house_available = min(house_registered, self.house_special_balance)
        prepay_accounts = [
            {"member_id": mid, "balance": self.members[mid]["prepay_balance"]}
            for mid in survivor_ids
        ]

        allocation = waterfall(
            spec["confirmed_loss"],
            spec["defaulter_margin_amount"],
            house_available,
            prepay_accounts,
        )

        # Persist the real prepaid-balance deduction before assessment.
        for share in allocation["prepay_layer"]["shares"]:
            mid = share["member_id"]
            self.members[mid]["prepay_balance"] = share["balance_after"]

        self.house_special_balance -= allocation["clearing_house_special_fund"]["applied"]

        candidates = []
        cap_snapshot = {}
        for mid in survivor_ids:
            m = self.members[mid]
            cap_remaining = m["cap_total"] - m["cap_used"]
            cap_snapshot[mid] = cap_remaining
            candidates.append({
                "member_id": mid,
                "weight": m["weight"],
                "cap_remaining": cap_remaining,
            })

        assessment = allocate_calls(allocation["assessment_gap"], candidates)

        call_ids: list[str] = []
        for order in assessment["orders"]:
            self._call_seq += 1
            mid = order["member_id"]
            call_id = f"CALL-{event_seq:03d}-{mid}"
            amount = order["allocated_amount"]
            call = {
                "call_id": call_id,
                "cycle_id": self.cycle_id,
                "event_id": event_id,
                "member_id": mid,
                "amount": amount,
                "issued_at": spec["occurred_at"],
                "due_at": spec.get("due_at", spec["occurred_at"]),
                "status": "issued",
                "paid_confirmed": Q(0),
                "in_transit": Q(0),
                "appropriation_ids": [],
                "cap_remaining_before": order["cap_remaining_before"],
                "cap_remaining_after_issue": order["cap_remaining_after"],
                "allocation_order": order,
            }
            self.calls[call_id] = call
            self.members[mid]["cap_used"] += amount
            call_ids.append(call_id)

        event_doc = {
            "document_type": "default_event_allocation",
            "cycle_id": self.cycle_id,
            "event_id": event_id,
            "event_sequence": event_seq,
            "name": spec.get("name", event_id),
            "occurred_at": spec["occurred_at"],
            "due_at": spec.get("due_at", spec["occurred_at"]),
            "defaulter_id": spec["defaulter_id"],
            "survivor_ids": survivor_ids,
            "registration": {
                "confirmed_loss": Q(spec["confirmed_loss"]),
                "defaulter_margin_registered": Q(spec["defaulter_margin_amount"]),
                "clearing_house_special_registered": house_registered,
                "clearing_house_special_available_before": self.house_special_balance
                + allocation["clearing_house_special_fund"]["applied"],
            },
            "allocation": allocation,
            "assessment": assessment,
            "issued_call_ids": call_ids,
            "cap_state_after": {
                mid: {
                    "cap_total": self.members[mid]["cap_total"],
                    "cap_used": self.members[mid]["cap_used"],
                    "cap_remaining": self.members[mid]["cap_total"]
                    - self.members[mid]["cap_used"],
                    "prepay_balance": self.members[mid]["prepay_balance"],
                }
                for mid in self.members
            },
            "notes": spec.get("notes", ""),
        }
        signed = sign_document(event_doc, self.clearing_key, "CLEARING-HOUSE-LOCAL",
                               key_id="clearing-drill-hmac")
        self.events.append(signed)
        self.log("event_registered", f"Registered {event_id} and issued {len(call_ids)} calls",
                 event_id=event_id, call_ids=call_ids,
                 unissued_shortfall=assessment["unissued_shortfall"])
        return signed

    def calls_for_member(self, member_id: str) -> list[dict[str, Any]]:
        return [c for c in self.calls.values() if c["member_id"] == member_id]

    def recompute_call_totals(self, call_id: str) -> None:
        call = self.calls[call_id]
        aprs = [a for a in self.appropriations.values() if a["call_id"] == call_id]
        call["paid_confirmed"] = sum(
            (Q(a["amount"]) for a in aprs if a["status"] == "arrived"), Q(0)
        )
        call["in_transit"] = sum(
            (Q(a["amount"]) for a in aprs if a["status"] == "in_transit"), Q(0)
        )
        if call["paid_confirmed"] >= call["amount"]:
            call["status"] = "paid"
        elif call["paid_confirmed"] > 0 or call["in_transit"] > 0:
            call["status"] = "partial"
        else:
            call["status"] = "issued"
