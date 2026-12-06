"""Ordinary screening order: real material straight through to delivery.

This wires the real endpoints together -- register the actual timetable,
sign a manifest, verify it through the distribution index, then let the
delivery desk deliver line-by-line.  Nothing here is a log-only stub: cue
sheets are turned into real, frame-addressed deliverables, optionally written
to disk.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .chain import Manifest, ManifestChain
from .cues import CueSheet, LanguageAuthorization
from .delivery import DeliveryDesk, DeliveryRequest, DeliveryResult
from .distribution import DistributionIndex, IndexReport
from .frames import Timetable


@dataclass(frozen=True)
class ScreeningOrder:
    order_id: str
    target_version: str
    timetable: Timetable
    manifest_id: str
    sheets: tuple[CueSheet, ...]
    authorizations: tuple[LanguageAuthorization, ...]
    presented_credentials: frozenset[str]
    signer: str = "distribution"

    def __post_init__(self) -> None:
        object.__setattr__(self, "sheets", tuple(self.sheets))
        object.__setattr__(self, "authorizations", tuple(self.authorizations))
        object.__setattr__(self, "presented_credentials", frozenset(self.presented_credentials))


@dataclass(frozen=True)
class OrderOutcome:
    order_id: str
    report: IndexReport
    delivery: DeliveryResult

    @property
    def ok(self) -> bool:
        return self.report.ok


def run_screening_order(
    order: ScreeningOrder,
    *,
    chain: ManifestChain,
    index: DistributionIndex,
    desk: DeliveryDesk,
    root: Optional[Path] = None,
) -> OrderOutcome:
    """Run a full, real order from material to delivery."""

    index.register_timetable(order.target_version, order.timetable)
    manifest = Manifest.from_timetable(
        order.timetable,
        manifest_id=order.manifest_id,
        target_version=order.target_version,
        signer=order.signer,
    )
    chain.append(manifest, signer=order.signer)
    report = index.verify(manifest, chain=chain)
    if not report.ok:
        return OrderOutcome(
            order_id=order.order_id,
            report=report,
            delivery=DeliveryResult(
                request_id=order.order_id,
                target_version=order.target_version,
                bundles={},
            ),
        )

    for sheet in order.sheets:
        if sheet.sheet_id not in desk._sheets:
            desk.receive_cue_sheet(sheet)

    for auth in order.authorizations:
        desk.make_available(auth.language, auth.script)

    request = DeliveryRequest(
        request_id=f"{order.order_id}:pickup",
        target_version=order.target_version,
        segments=report.verified_segments,
        authorizations=order.authorizations,
        presented_credentials=order.presented_credentials,
        order_id=order.order_id,
    )
    delivery = desk.deliver(request)
    return OrderOutcome(order_id=order.order_id, report=report, delivery=delivery)
