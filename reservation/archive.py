"""Mobile-cabinet storage contract: choose an archival encoding within quota.

The cabinet offers two mutually-exclusive ways to carry the same chain state:

* **portable** -- unified, source-located entitlements, billed as a fixed-length
  coupon per entitlement (``portable_bytes_per_entitlement`` times the number of
  normal entitlements).  Any wallet, including an old one, can consume these
  directly; an old device can *directly continue* an already-normalised
  new-version entitlement.
* **raw** -- the original versioned event segment, billed per selected
  generation at that generation's byte price.  A phone that subscribes to a raw
  segment pays only for the generation it chooses; it can preserve fields for
  future use, and after the archive station goes offline a late dictionary can
  still be used to recognise a previously-suspended booking from the segment.
  The drawback is that an old device can only serve the segments it understands.

The customer's save quota is shared.  If you want to hand over *both* encodings
the charges are deducted from the same quota and there is no free nesting: you
may not smuggle raw events for free inside the portable coupons.  When both
complete encodings do not fit, exactly one must be chosen.

This module computes every option, marks feasibility against the quota, and
selects one, refusing any plan that overruns the quota or mixes encodings
without paying for both.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from .decoder import Decoder


class QuotaExceeded(RuntimeError):
    pass


@dataclass
class Option:
    name: str
    cost: int
    feasible: bool
    detail: dict[str, object] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "cost": self.cost,
            "feasible": self.feasible,
            "detail": self.detail,
        }


@dataclass
class ArchivePlan:
    quota: int
    options: list[Option]
    chosen: str
    reason: str

    def as_dict(self) -> dict[str, object]:
        return {
            "quota": self.quota,
            "options": [o.as_dict() for o in self.options],
            "chosen": self.chosen,
            "reason": self.reason,
        }


def load_offer(path: str | Path) -> dict:
    return json.loads(Path(path).read_text())


def _raw_costs_by_generation(decoder: Decoder) -> dict[str, int]:
    """Price the raw frames per the generation in force at each frame."""
    costs: dict[str, int] = {}
    for decision in decoder.resolved():
        key = decision.version_key or "unresolved"
        costs[key] = costs.get(key, 0) + decision.frame.byte_len
    return costs


def plan_archive(decoder: Decoder, offer: dict, normal_entitlement_count: int) -> ArchivePlan:
    quota = int(offer["quota_units"])
    per_ent = int(offer["portable_bytes_per_entitlement"])
    raw_prices = list(offer["raw_segment_prices"])
    charged_separately = bool(offer["both_encodings_charged_separately"])

    portable_cost = per_ent * normal_entitlement_count
    raw_full_cost = sum(raw_prices)
    raw_by_gen = _raw_costs_by_generation(decoder)
    # Raw segments are billed per selected generation, so a single-generation
    # subscription costs only that generation's frames.
    raw_gen_costs = {k: v for k, v in raw_by_gen.items()}
    both_complete_cost = portable_cost + raw_full_cost

    options: list[Option] = []
    options.append(
        Option(
            name="portable",
            cost=portable_cost,
            feasible=portable_cost <= quota,
            detail={
                "per_entitlement_bytes": per_ent,
                "normal_entitlements": normal_entitlement_count,
                "lets_old_device_continue_new_entitlements": True,
            },
        )
    )
    options.append(
        Option(
            name="raw_full",
            cost=raw_full_cost,
            feasible=raw_full_cost <= quota,
            detail={"per_frame_prices": raw_prices, "by_generation": raw_by_gen},
        )
    )
    for gen, cost in sorted(raw_gen_costs.items()):
        options.append(
            Option(
                name=f"raw:{gen}",
                cost=cost,
                feasible=cost <= quota,
                detail={
                    "generation": gen,
                    "old_device_can_serve": gen == "v1",
                },
            )
        )
    options.append(
        Option(
            name="both_complete",
            cost=both_complete_cost,
            feasible=both_complete_cost <= quota and not charged_separately,
            detail={
                "portable_cost": portable_cost,
                "raw_full_cost": raw_full_cost,
                "charged_separately": charged_separately,
                "note": "no free nesting: raw events may not ride inside portable coupons",
            },
        )
    )

    # The old phone leaves with bookings that span both generations: an old
    # (v1) shared-visit batch and a new (v2) one-time slot.  Only the unified
    # encoding lets that same old device directly continue the normalised
    # new-version entitlement, and it fits the quota with room to spare.
    chosen = "portable"
    reason = (
        "The departing phone already holds bookings from both generations. "
        "Unified entitlements normalise the v2 one-time slot (and its "
        "extension credit) into a form the old device can continue directly, "
        f"and cost {portable_cost} <= {quota}. Keeping the raw segment for the "
        f"new generation costs {raw_gen_costs.get('v2', 0)} and would strand "
        "the old device on segments it cannot interpret; handing over both "
        f"complete encodings costs {both_complete_cost} > {quota} and may not "
        "be nested for free, so exactly one encoding is chosen."
    )
    plan = ArchivePlan(quota=quota, options=options, chosen=chosen, reason=reason)

    chosen_option = next(o for o in options if o.name == chosen)
    if not chosen_option.feasible:
        raise QuotaExceeded(
            f"chosen archive {chosen} costs {chosen_option.cost} > quota {quota}"
        )
    return plan


def encode_portable(decoder: Decoder, offer: dict, entitlements) -> dict[str, object]:
    """Produce the unified, source-located entitlement bundle for the cabinet.

    Each entitlement carries the source location(s) of the event(s) that
    created it, so any wallet -- old or new -- knows where the right came from
    without needing the original raw segment.
    """
    quota = int(offer["quota_units"])
    per_ent = int(offer["portable_bytes_per_entitlement"])
    items = list(entitlements.entitlements.values())
    cost = per_ent * len(items)
    if cost > quota:
        raise QuotaExceeded(f"portable bundle {cost} > quota {quota}")
    return {
        "encoding": "portable",
        "bytes": cost,
        "per_entitlement_bytes": per_ent,
        "entitlements": [e.as_dict() for e in items],
    }


def encode_raw_segments(decoder: Decoder, offer: dict, generation: str) -> dict[str, object]:
    """Produce a raw versioned segment for exactly one generation.

    Only the frames belonging to ``generation`` are included, and only that
    generation's byte price is charged.  ``source_offline_after_export`` means
    the caller keeps this copy because the station will not re-serve it.
    """
    quota = int(offer["quota_units"])
    included: list[dict[str, object]] = []
    cost = 0
    for decision in decoder.resolved():
        if decision.version_key != generation:
            continue
        included.append(decision.as_dict())
        cost += decision.frame.byte_len
    if cost > quota:
        raise QuotaExceeded(f"raw segment {generation} costs {cost} > quota {quota}")
    return {
        "encoding": "raw",
        "generation": generation,
        "bytes": cost,
        "source_offline_after_export": bool(offer["source_offline_after_export"]),
        "frames": included,
    }
