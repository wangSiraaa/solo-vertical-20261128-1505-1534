"""Import signed treasury daily manifests with appropriation-key dedup."""
from __future__ import annotations

from typing import Any

from .rational import Q, jsonable
from .signing import verify_signature
from .world import World


class ManifestError(ValueError):
    pass


def import_manifest(world: World, manifest: dict[str, Any], key: bytes | str) -> dict[str, Any]:
    if not verify_signature(manifest, key):
        raise ManifestError(f"invalid signature for manifest {manifest.get('manifest_id')}")

    manifest_id = manifest["manifest_id"]
    report_date = manifest["report_date"]
    batch = {
        "manifest_id": manifest_id,
        "report_date": report_date,
        "cabinet_id": manifest["cabinet_id"],
        "verified_signature": True,
        "receipt_count": len(manifest.get("receipts", [])),
        "new_receipts": 0,
        "duplicate_receipts": 0,
        "duplicate_appropriation_deliveries": 0,
        "arrivals_posted": 0,
        "returns_posted": 0,
        "in_transit_records": 0,
        "stale_transit_after_arrival": 0,
        "conflicts": [],
    }

    for raw_receipt in manifest.get("receipts", []):
        receipt = jsonable(raw_receipt)
        rid = receipt["receipt_id"]
        apr_id = receipt["appropriation_id"]
        call_id = receipt["call_id"]
        member_id = receipt["member_id"]
        amount = Q(receipt["amount"])
        status = receipt["status"]

        if rid in world.receipt_records:
            batch["duplicate_receipts"] += 1
            continue

        call = world.calls.get(call_id)
        if call is None:
            raise ManifestError(f"receipt {rid} references unknown call {call_id}")
        if call["member_id"] != member_id:
            raise ManifestError(f"receipt {rid} member does not match call {call_id}")

        existing_apr = world.appropriations.get(apr_id)
        if existing_apr is not None and Q(existing_apr["amount"]) != amount:
            batch["conflicts"].append({
                "appropriation_id": apr_id,
                "reason": "amount_mismatch",
                "existing": str(existing_apr["amount"]),
                "incoming": str(amount),
            })
            raise ManifestError(f"amount conflict for appropriation {apr_id}")

        duplicate_delivery = False
        if existing_apr is not None and existing_apr["status"] == "arrived" and status == "arrived":
            duplicate_delivery = True
            batch["duplicate_appropriation_deliveries"] += 1

        if status == "returned":
            if existing_apr is None:
                apr = {
                    "appropriation_id": apr_id,
                    "cabinet_id": receipt.get("cabinet_id"),
                    "member_id": member_id,
                    "call_id": call_id,
                    "event_id": receipt.get("event_id", call["event_id"]),
                    "amount": amount,
                    "status": "returned",
                    "created_at": receipt.get("receipt_time"),
                    "returned_at": receipt.get("receipt_time"),
                    "return_reason": receipt.get("return_reason"),
                    "source_manifest_id": manifest_id,
                    "source_receipt_id": rid,
                }
                world.appropriations[apr_id] = apr
                call["appropriation_ids"].append(apr_id)
            else:
                apr = existing_apr
                apr["status"] = "returned"
                apr["returned_at"] = receipt.get("receipt_time")
                apr["return_reason"] = receipt.get("return_reason")
                apr["source_manifest_id"] = manifest_id

            return_date = receipt.get("return_date") or receipt.get("report_date") or report_date
            world.return_events.append({
                "return_event_id": f"RET-{rid}",
                "receipt_id": rid,
                "appropriation_id": apr_id,
                "call_id": call_id,
                "event_id": call["event_id"],
                "member_id": member_id,
                "amount": amount,
                "return_date": return_date,
                "return_time": receipt.get("receipt_time"),
                "reason": receipt.get("return_reason", "payment_returned"),
                "manifest_id": manifest_id,
            })
            world.receipt_records[rid] = receipt
            batch["new_receipts"] += 1
            batch["returns_posted"] += 1
            world.recompute_call_totals(call_id)
            continue

        if existing_apr is None:
            apr = {
                "appropriation_id": apr_id,
                "cabinet_id": receipt.get("cabinet_id"),
                "member_id": member_id,
                "call_id": call_id,
                "event_id": receipt.get("event_id", call["event_id"]),
                "amount": amount,
                "status": status,
                "created_at": receipt.get("receipt_time"),
                "arrived_at": receipt.get("receipt_time") if status == "arrived" else None,
                "source_manifest_id": manifest_id,
                "source_receipt_id": rid,
            }
            world.appropriations[apr_id] = apr
            call["appropriation_ids"].append(apr_id)
            if status == "in_transit":
                batch["in_transit_records"] += 1
        else:
            apr = existing_apr
            if status == "arrived" and apr["status"] == "in_transit":
                apr["status"] = "arrived"
                apr["arrived_at"] = receipt.get("receipt_time")
                apr["source_manifest_id"] = manifest_id
                batch["arrivals_posted"] += 1
            elif status == "in_transit" and apr["status"] == "arrived":
                batch["stale_transit_after_arrival"] += 1
            elif status == "arrived" and apr["status"] == "arrived":
                pass

        world.receipt_records[rid] = receipt
        batch["new_receipts"] += 1

        if status == "arrived" and not duplicate_delivery:
            arrival_date = receipt.get("arrival_date") or report_date
            world.arrival_events.append({
                "arrival_event_id": f"ARR-{rid}",
                "receipt_id": rid,
                "appropriation_id": apr_id,
                "call_id": call_id,
                "event_id": call["event_id"],
                "member_id": member_id,
                "amount": amount,
                "arrival_date": arrival_date,
                "arrival_time": receipt.get("receipt_time"),
                "manifest_id": manifest_id,
            })
            if existing_apr is None:
                batch["arrivals_posted"] += 1

        world.recompute_call_totals(call_id)

    world.manifests[manifest_id] = manifest
    world.import_batches.append(batch)
    world.log("manifest_imported", f"Imported {manifest_id}", **batch)
    return batch
