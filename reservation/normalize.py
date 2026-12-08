"""Normalise decided events into source-located entitlement movements.

Different contract generations mean different things.  The old generation
(models 1 in ``v1``) hands out a *shared batch* of visits that may freely move
between valid days.  The new generation splits a one-time slot (``single``) from
a pool of deferral credits (``extensions``); a type-2 event tops a holder up
with extra deferral credits good up to a stated new expiry.

Normalising means producing one ``Entitlement`` per holder that a wallet can
consume directly, while every entitlement remembers the ``SourceLoc`` of the
event(s) that created it.  This is what lets an old device "directly continue"
serving an already-normalised new-version entitlement.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Optional

from .model import (
    CONSUMES_CREDIT,
    Entitlement,
    EventDecision,
    ExtensionGrant,
    RESOLVED,
    SourceLoc,
    WITHIN_EXPIRY,
)


@dataclass
class Normalised:
    entitlements: dict[int, Entitlement]
    grants: list[ExtensionGrant]
    sources: dict[int, list[SourceLoc]] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        return {
            "entitlements": [e.as_dict() for e in self.entitlements.values()],
            "grants": [g.as_dict() for g in self.grants],
        }


def _base_entitlement(decision: EventDecision) -> Optional[Entitlement]:
    """Turn one resolved base event into a fresh entitlement."""
    f = decision.fields
    if f is None:
        return None
    version = decision.version_key
    owner = f["owner"]
    if version == "v1" and "shared_visits" in f:
        expires = f["expires"]
        return Entitlement(
            owner=owner,
            visits=f["shared_visits"],
            valid_through=expires,
            extended_expiry=expires,
            reschedule_credits=0,
            reschedule_mode=WITHIN_EXPIRY,
            sources=[decision.frame.loc],
        )
    if version == "v2" and "single" in f:
        expires = f["expires"]
        return Entitlement(
            owner=owner,
            visits=f["single"],
            valid_through=expires,
            extended_expiry=expires,
            reschedule_credits=f.get("extensions", 0),
            reschedule_mode=CONSUMES_CREDIT,
            sources=[decision.frame.loc],
        )
    return None


def _grant(decision: EventDecision) -> Optional[ExtensionGrant]:
    f = decision.fields
    if f is None or decision.version_key != "v2" or "count" not in f:
        return None
    return ExtensionGrant(
        owner=f["owner"],
        count=f["count"],
        new_expiry=f["new_expiry"],
        source=decision.frame.loc,
    )


def normalise(decisions: Iterable[EventDecision]) -> Normalised:
    """Fold all resolved decisions into normalised entitlements + grants.

    Unresolved decisions are simply ignored here; they may later be folded in
    by re-running ``normalise`` once a late dictionary resolves them.
    """
    ents: dict[int, Entitlement] = {}
    grants: list[ExtensionGrant] = []
    sources: dict[int, list[SourceLoc]] = {}

    for decision in decisions:
        if decision.status != RESOLVED:
            continue
        base = _base_entitlement(decision)
        if base is not None:
            existing = ents.get(base.owner)
            if existing is None:
                ents[base.owner] = base
            else:
                # Merge multiple base events for the same holder.  The stricter
                # (credit-consuming) mode wins, expiries take the maximum, and
                # every source location is retained.
                existing.visits += base.visits
                existing.valid_through = max(
                    existing.valid_through, base.valid_through
                )
                existing.extended_expiry = max(
                    existing.extended_expiry, base.extended_expiry
                )
                existing.reschedule_credits += base.reschedule_credits
                if base.reschedule_mode == CONSUMES_CREDIT:
                    existing.reschedule_mode = CONSUMES_CREDIT
                existing.sources.extend(base.sources)
            sources.setdefault(base.owner, []).extend(base.sources)
            continue
        g = _grant(decision)
        if g is not None:
            grants.append(g)

    # Apply grants to their holder's entitlement.
    for g in grants:
        ent = ents.get(g.owner)
        if ent is None:
            # A grant without a base entitlement still records its reach.
            ents[g.owner] = Entitlement(
                owner=g.owner,
                visits=0,
                valid_through=g.new_expiry,
                extended_expiry=g.new_expiry,
                reschedule_credits=g.count,
                reschedule_mode=CONSUMES_CREDIT,
                sources=[g.source],
                credit_sources=[g.source] * g.count,
            )
            sources.setdefault(g.owner, []).append(g.source)
            continue
        ent.reschedule_credits += g.count
        ent.extended_expiry = max(ent.extended_expiry, g.new_expiry)
        ent.sources.append(g.source)
        ent.credit_sources.extend([g.source] * g.count)

    return Normalised(entitlements=ents, grants=grants, sources=sources)
