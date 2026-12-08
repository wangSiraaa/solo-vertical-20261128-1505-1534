"""Independent member treasury cabinet.

The clearing house never sees this object's cash balance, locks, or payment
schedule in the real architecture.  The drill keeps it separate so partial
payments and prior locks on other cases are observable only through documents.
"""
from __future__ import annotations

import copy
from typing import Any

from .rational import Q
from .signing import sign_document


class CabinetOfflineError(RuntimeError):
    pass


class TreasuryCabinet:
    def __init__(self, cabinet_id: str, member_id: str, display_name: str,
                 key: bytes | str, cash_on_hand: Any = 0):
        self.cabinet_id = cabinet_id
        self.member_id = member_id
        self.display_name = display_name
        self.key = key if isinstance(key, bytes) else key.encode("utf-8")
        self.cash_on_hand = Q(cash_on_hand)
        self.locks: list[dict[str, Any]] = []
        self.appropriations: dict[str, dict[str, Any]] = {}
        self.receipts: list[dict[str, Any]] = []
        self.online = True
        self._apr_date_seq: dict[str, int] = {}
        self._lock_seq = 0

    def active_lock_total(self) -> Any:
        return sum((Q(l["amount"]) for l in self.locks if l["status"] == "locked"), Q(0))

    def available_cash(self) -> Any:
        """Cash not already encumbered by a prior lock to another case."""
        return self.cash_on_hand - self.active_lock_total()

    def add_cash(self, amount: Any, date: str, reason: str,
                 document_id: str | None = None) -> dict[str, Any]:
        amount_q = Q(amount)
        if amount_q < 0:
            raise ValueError("cash addition cannot be negative")
        self.cash_on_hand += amount_q
        record = {
            "document_id": document_id or f"CASH-IN-{self.member_id}-{len(self.receipts) + 1:03d}",
            "cabinet_id": self.cabinet_id,
            "member_id": self.member_id,
            "date": date,
            "amount": amount_q,
            "reason": reason,
            "cash_after": self.cash_on_hand,
        }
        return record

    def add_other_case_lock(self, amount: Any, case_id: str, lock_time: str,
                            lock_id: str | None = None) -> dict[str, Any]:
        self._lock_seq += 1
        lock = {
            "lock_id": lock_id or f"LOCK-OTHER-{self.member_id}-{self._lock_seq:03d}",
            "cabinet_id": self.cabinet_id,
            "member_id": self.member_id,
            "case_id": case_id,
            "amount": Q(amount),
            "created_at": lock_time,
            "status": "locked",
            "reason": "cash previously earmarked for another case",
        }
        self.locks.append(lock)
        return lock

    def settle_lock(self, lock_id: str, paid_at: str) -> dict[str, Any]:
        lock = next(l for l in self.locks if l["lock_id"] == lock_id)
        if lock["status"] != "locked":
            raise ValueError(f"lock already settled: {lock_id}")
        amount = Q(lock["amount"])
        if self.cash_on_hand < amount:
            raise ValueError("insufficient cabinet cash to settle other-case lock")
        self.cash_on_hand -= amount
        lock["status"] = "settled"
        lock["settled_at"] = paid_at
        return lock

    def _committed_for_call(self, call_id: str) -> Any:
        return sum(
            (Q(a["amount"]) for a in self.appropriations.values()
             if a["call_id"] == call_id and a["status"] in ("in_transit", "arrived")),
            Q(0),
        )

    def pay_due_calls(self, calls: list[dict[str, Any]], payment_date: str,
                      payment_time: str, confirm_same_day: bool = True,
                      amount_override: Any = None) -> list[dict[str, Any]]:
        """Pay this member's due calls in due order, with permitted partials."""
        mine = [c for c in calls if c["member_id"] == self.member_id]
        mine.sort(key=lambda c: (str(c["due_at"]), str(c["event_id"]), c["call_id"]))
        created = []
        for call in mine:
            committed = self._committed_for_call(call["call_id"])
            remaining = Q(call["amount"]) - committed
            if remaining <= 0:
                continue
            available = self.available_cash()
            pay_amount = min(remaining, available)
            if amount_override is not None and len(created) == 0:
                pay_amount = min(remaining, Q(amount_override), available)
            if pay_amount <= 0:
                continue

            self._apr_date_seq[payment_date] = self._apr_date_seq.get(payment_date, 0) + 1
            apr_seq = self._apr_date_seq[payment_date]
            apr_id = f"APR-{payment_date.replace('-', '')}-{self.member_id}-{apr_seq:03d}"
            self.cash_on_hand -= pay_amount
            apr = {
                "appropriation_id": apr_id,
                "cabinet_id": self.cabinet_id,
                "member_id": self.member_id,
                "call_id": call["call_id"],
                "event_id": call["event_id"],
                "amount": pay_amount,
                "created_at": payment_time,
                "payment_date": payment_date,
                "status": "in_transit",
                "order_sequence": len(created) + 1,
            }
            self.appropriations[apr_id] = apr

            if confirm_same_day:
                apr["status"] = "arrived"
                apr["arrived_at"] = payment_time
                receipt = {
                    "receipt_id": f"RCP-{apr_id}",
                    "appropriation_id": apr_id,
                    "cabinet_id": self.cabinet_id,
                    "member_id": self.member_id,
                    "call_id": call["call_id"],
                    "event_id": call["event_id"],
                    "amount": pay_amount,
                    "status": "arrived",
                    "receipt_time": payment_time,
                    "arrival_date": payment_date,
                    "report_date": payment_date,
                    "source": "treasury_local_receipt",
                }
            else:
                receipt = {
                    "receipt_id": f"RCP-{apr_id}-TR",
                    "appropriation_id": apr_id,
                    "cabinet_id": self.cabinet_id,
                    "member_id": self.member_id,
                    "call_id": call["call_id"],
                    "event_id": call["event_id"],
                    "amount": pay_amount,
                    "status": "in_transit",
                    "receipt_time": payment_time,
                    "arrival_date": None,
                    "report_date": payment_date,
                    "source": "treasury_in_transit_advice",
                }
            self.receipts.append(receipt)
            created.append(apr)
        return created

    def confirm_arrival(self, appropriation_id: str, arrived_at: str,
                        arrival_date: str) -> dict[str, Any]:
        apr = self.appropriations[appropriation_id]
        if apr["status"] == "arrived":
            return apr
        apr["status"] = "arrived"
        apr["arrived_at"] = arrived_at
        receipt = {
            "receipt_id": f"RCP-{appropriation_id}-AR",
            "appropriation_id": appropriation_id,
            "cabinet_id": self.cabinet_id,
            "member_id": self.member_id,
            "call_id": apr["call_id"],
            "event_id": apr["event_id"],
            "amount": Q(apr["amount"]),
            "status": "arrived",
            "receipt_time": arrived_at,
            "arrival_date": arrival_date,
            "report_date": arrival_date,
            "source": "final_arrival_receipt",
        }
        self.receipts.append(receipt)
        return receipt

    def return_appropriation(self, appropriation_id: str, returned_at: str,
                             return_date: str, reason: str = "payment_returned") -> dict[str, Any]:
        """Record a returned/bounced appropriation and restore cabinet cash."""
        apr = self.appropriations[appropriation_id]
        if apr["status"] == "returned":
            raise ValueError(f"appropriation already returned: {appropriation_id}")
        previous_status = apr["status"]
        amount = Q(apr["amount"])
        apr["status"] = "returned"
        apr["previous_status"] = previous_status
        apr["returned_at"] = returned_at
        apr["return_reason"] = reason
        # The returned funds are again available in the independent cabinet.
        self.cash_on_hand += amount
        receipt = {
            "receipt_id": f"RCP-{appropriation_id}-RT",
            "appropriation_id": appropriation_id,
            "cabinet_id": self.cabinet_id,
            "member_id": self.member_id,
            "call_id": apr["call_id"],
            "event_id": apr["event_id"],
            "amount": amount,
            "status": "returned",
            "receipt_time": returned_at,
            "return_date": return_date,
            "report_date": return_date,
            "previous_status": previous_status,
            "return_reason": reason,
            "source": "treasury_return_receipt",
        }
        self.receipts.append(receipt)
        return receipt

    def live_receipt_response(self, cycle_id: str, report_date: str,
                              cutoff: str) -> dict[str, Any]:
        """Alternative request/response route; unavailable while cabinet is cut off."""
        if not self.online:
            raise CabinetOfflineError(
                f"{self.cabinet_id} cannot answer receipt request at close; "
                "a previously delivered signed daily manifest remains usable"
            )
        return self.build_manifest(cycle_id, report_date, cutoff)

    def build_manifest(self, cycle_id: str, report_date: str, cutoff: str,
                        manifest_id: str | None = None) -> dict[str, Any]:
        day_receipts = [
            copy.deepcopy(r) for r in self.receipts if r.get("report_date") == report_date
        ]
        manifest = {
            "document_type": "treasury_daily_signed_manifest",
            "manifest_id": manifest_id or f"MF-{self.cabinet_id}-{report_date.replace('-', '')}",
            "cycle_id": cycle_id,
            "cabinet_id": self.cabinet_id,
            "member_id": self.member_id,
            "report_date": report_date,
            "receipt_cutoff": cutoff,
            "signer_software": f"{self.cabinet_id}-LOCAL-SIGNER",
            "receipts": day_receipts,
            "manifest_note": "Contains confirmed arrivals and in-transit receipts bounded by cutoff.",
        }
        return sign_document(manifest, self.key, manifest["signer_software"],
                             key_id=self.cabinet_id)
