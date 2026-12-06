"""Facade wiring intake, market archive, both evidence routes and seats."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from fractions import Fraction

from .allocation import ReviewBoard, issue_seat_decision_receipt, seal_allocation_manifest
from .capital import SignedPrefixBuilder, verify_signed_prefix
from .domain import (
    Allocation,
    AllocationManifest,
    BeatAllocationResult,
    CapitalSnapshot,
    CompleteEvidenceBundle,
    EvidenceRoute,
    PrefixVerification,
    ReviewCase,
    SeatDecisionReceipt,
    SeatSpec,
    SignedCapitalPrefix,
)
from .errors import AllocationSealedError, VerificationError
from .evidence import ProofDesk
from .market import MarketArchive
from .predictions import PredictionLedger
from .queries import ResearchQueryDesk
from .security import GENESIS_HASH, KeyRing, Signer


@dataclass
class RouteRun:
    route: EvidenceRoute
    board: ReviewBoard
    beat_results: list[BeatAllocationResult] = field(default_factory=list)
    signed_prefixes: dict[str, SignedCapitalPrefix] = field(default_factory=dict)
    prefix_verifications: dict[str, PrefixVerification] = field(default_factory=dict)
    bundles: dict[str, CompleteEvidenceBundle] = field(default_factory=dict)
    bundle_replays: dict[str, object] = field(default_factory=dict)
    decision_receipts: dict[int, SeatDecisionReceipt] = field(default_factory=dict)

    @property
    def cases(self) -> list[ReviewCase]:
        return self.board.cases


class PaperReviewSystem:
    """One review session with immutable pre-opening allocation manifest."""

    def __init__(self, session_id: str = "PAPER-REVIEW-SESSION") -> None:
        self.session_id = session_id
        self.key_ring = KeyRing()
        self.chair_signer = self.key_ring.add_signer(Signer("review-chair", "chair-secret"))
        self.proof_signer = self.key_ring.add_signer(Signer("proof-desk", "proof-secret"))
        self.research_signer = self.key_ring.add_signer(Signer("research-desk", "research-secret"))
        self.market_signer = self.key_ring.add_signer(Signer("market-publisher", "market-secret"))

        self.archive = MarketArchive(self.key_ring)
        self.ledger = PredictionLedger(self.research_signer)
        self.proof = ProofDesk(self.proof_signer, self.key_ring, self.archive, self.ledger)
        self.query_desk = ResearchQueryDesk(self.key_ring, self.ledger)

        self.manifest: AllocationManifest | None = None
        self.signed_board: ReviewBoard | None = None
        self.package_board: ReviewBoard | None = None

    def open_session(
        self,
        allocations: list[Allocation],
        seats: list[SeatSpec],
        issued_before_open: datetime,
    ) -> AllocationManifest:
        if self.manifest is not None:
            raise AllocationSealedError("Session has already been opened and allocations sealed")
        self.manifest = seal_allocation_manifest(
            session_id=self.session_id,
            allocations=allocations,
            seats=seats,
            issued_before_open=issued_before_open,
            chair_signer=self.chair_signer,
        )
        self.signed_board = ReviewBoard(self.manifest)
        self.package_board = ReviewBoard(self.manifest)
        return self.manifest

    def attempt_reallocate(self, *_args, **_kwargs) -> None:
        """Explicitly reject post-opening allocation changes."""

        raise AllocationSealedError(
            "Allocations were sealed before opening; a later alpha, window or duty officer "
            "cannot modify an old review case"
        )

    @property
    def trial_ids(self) -> list[str]:
        if self.manifest is None:
            raise RuntimeError("Session is not open")
        return [item.trial_id for item in self.manifest.allocations]

    def reveal_beat(
        self,
        beat: int,
        revealed_at: datetime,
        market_published_at: datetime | None = None,
        trial_ids: list[str] | None = None,
    ):
        self.ledger.set_beat_timing(
            beat, revealed_at=revealed_at, market_published_at=market_published_at
        )
        return self.ledger.settle_beat(beat, trial_ids or self.trial_ids)

    def _signed_at(self, beat: int) -> datetime:
        return self.ledger.reveal_at[beat] + timedelta(minutes=5)

    def _ordered_allocations(self) -> list[Allocation]:
        assert self.manifest is not None
        return sorted(self.manifest.allocations, key=lambda item: item.registration_no)

    def run_signed_route(self, through_beat: int, market_series: dict[int, str]) -> RouteRun:
        assert self.manifest is not None and self.signed_board is not None
        builders = {
            allocation.trial_id: SignedPrefixBuilder(allocation, self.proof_signer)
            for allocation in self.manifest.allocations
        }
        run = RouteRun(route=EvidenceRoute.SIGNED_RECEIPT_PREFIX, board=self.signed_board)

        for beat in range(1, through_beat + 1):
            issued_at = self._signed_at(beat)
            snapshots: list[CapitalSnapshot] = []
            for allocation in self._ordered_allocations():
                classification = self.ledger.get_classification(allocation.trial_id, beat)
                receipt = builders[allocation.trial_id].process_beat(
                    beat, classification, self.archive, market_series, issued_at
                )
                snapshots.append(
                    CapitalSnapshot(
                        trial_id=allocation.trial_id,
                        beat=beat,
                        capital=receipt.capital_after,
                        first_cross_beat=builders[allocation.trial_id].first_cross_beat,
                        evidence_ref=receipt.receipt_hash,
                    )
                )
            # The proof desk's ordered prefix is re-verified before the review
            # seat finalizes this beat's occupancy.
            for allocation in self._ordered_allocations():
                provisional_prefix = builders[allocation.trial_id].finalize()
                provisional_check = verify_signed_prefix(
                    provisional_prefix, self.key_ring, allocation.threshold
                )
                if not provisional_check.ok:
                    raise VerificationError(
                        "Signed prefix failed before beat allocation: "
                        + "; ".join(provisional_check.errors)
                    )
            result = self.signed_board.allocate_beat(
                beat, snapshots, route=EvidenceRoute.SIGNED_RECEIPT_PREFIX, assigned_at=issued_at
            )
            run.beat_results.append(result)
            run.decision_receipts[beat] = issue_seat_decision_receipt(
                session_id=self.session_id,
                result=result,
                manifest_hash=self.manifest.manifest_hash,
                decided_at=issued_at,
                chair_signer=self.chair_signer,
            )

        for allocation in self.manifest.allocations:
            prefix = builders[allocation.trial_id].finalize()
            run.signed_prefixes[allocation.trial_id] = prefix
            self.query_desk.register_prefix(prefix)
            run.prefix_verifications[allocation.trial_id] = verify_signed_prefix(
                prefix, self.key_ring, threshold=allocation.threshold
            )
        return run

    def run_package_route(self, through_beat: int, market_series: dict[int, str]) -> RouteRun:
        assert self.manifest is not None and self.package_board is not None
        packages_by_trial: dict[str, list] = {
            allocation.trial_id: [] for allocation in self.manifest.allocations
        }
        old_hash = {allocation.trial_id: GENESIS_HASH for allocation in self.manifest.allocations}
        old_capital = {allocation.trial_id: Fraction(1) for allocation in self.manifest.allocations}
        first_cross = {
            allocation.trial_id: (0 if Fraction(1) >= allocation.threshold else None)
            for allocation in self.manifest.allocations
        }

        run = RouteRun(route=EvidenceRoute.COMPLETE_PACKAGE, board=self.package_board)

        for beat in range(1, through_beat + 1):
            built_at = self._signed_at(beat)
            snapshots: list[CapitalSnapshot] = []
            for allocation in self._ordered_allocations():
                trial_id = allocation.trial_id
                classification = self.ledger.get_classification(trial_id, beat)
                package = self.proof.build_beat_package(
                    trial_id=trial_id,
                    beat=beat,
                    classification=classification,
                    market_series=market_series,
                    old_prefix_hash=old_hash[trial_id],
                    old_capital=old_capital[trial_id],
                    built_at=built_at,
                )
                packages_by_trial[trial_id].append(package)

                # Review-seat replay of the current beat and old prefix before
                # this beat's seat assignment is finalized.
                provisional_bundle = self.proof.seal_bundle(
                    bundle_id=f"REPLAY-{self.session_id}-{trial_id}-B{beat}",
                    trial_id=trial_id,
                    packages=packages_by_trial[trial_id],
                )
                provisional_replay = self.proof.verify_bundle(
                    provisional_bundle,
                    require_raw_market=True,
                    role="review_seat",
                )
                if not provisional_replay.ok:
                    raise VerificationError(
                        "Complete package replay failed before beat allocation: "
                        + "; ".join(provisional_replay.errors)
                    )

                threshold = allocation.threshold
                previous_capital = old_capital[trial_id]
                if (
                    first_cross[trial_id] is None
                    and previous_capital < threshold <= package.capital_after
                ):
                    first_cross[trial_id] = beat

                old_hash[trial_id] = package.package_hash
                old_capital[trial_id] = package.capital_after
                snapshots.append(
                    CapitalSnapshot(
                        trial_id=trial_id,
                        beat=beat,
                        capital=package.capital_after,
                        first_cross_beat=first_cross[trial_id],
                        evidence_ref=package.package_hash,
                    )
                )

            result = self.package_board.allocate_beat(
                beat,
                snapshots,
                route=EvidenceRoute.COMPLETE_PACKAGE,
                assigned_at=built_at,
            )
            run.beat_results.append(result)
            run.decision_receipts[beat] = issue_seat_decision_receipt(
                session_id=self.session_id,
                result=result,
                manifest_hash=self.manifest.manifest_hash,
                decided_at=built_at,
                chair_signer=self.chair_signer,
            )

        for allocation in self.manifest.allocations:
            trial_id = allocation.trial_id
            bundle = self.proof.seal_bundle(
                bundle_id=f"BUNDLE-{self.session_id}-{trial_id}",
                trial_id=trial_id,
                packages=packages_by_trial[trial_id],
            )
            run.bundles[trial_id] = bundle
            run.bundle_replays[trial_id] = self.proof.verify_bundle(
                bundle, require_raw_market=True, role="review_seat"
            )
        return run
