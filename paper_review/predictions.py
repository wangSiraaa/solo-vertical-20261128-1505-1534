"""Sealed prediction intake, arrival timing, and effective-version resolution."""

from __future__ import annotations

from datetime import datetime
from typing import Iterable

from .domain import (
    AnomalyRecord,
    BeatTiming,
    Classification,
    Direction,
    PredictionSeal,
    PredictionStatus,
)
from .errors import InvalidPredictionError
from .security import Signer, sign_hash_field


class PredictionLedger:
    """Immutable-ish intake ledger with explicit anomaly classification."""

    def __init__(self, research_signer: Signer | None = None) -> None:
        self.research_signer = research_signer
        self.seals: dict[str, PredictionSeal] = {}
        self.seals_by_trial_beat: dict[tuple[str, int], list[PredictionSeal]] = {}
        self.reveal_at: dict[int, datetime] = {}
        self.market_published_at: dict[int, datetime] = {}
        self.classifications: dict[tuple[str, int], Classification] = {}
        self.anomalies: list[AnomalyRecord] = []
        self._anomaly_seq = 0

    def set_beat_timing(
        self,
        beat: int,
        *,
        revealed_at: datetime,
        market_published_at: datetime | None = None,
    ) -> None:
        self.reveal_at[beat] = revealed_at
        self.market_published_at[beat] = market_published_at or revealed_at

    def submit(
        self,
        *,
        trial_id: str,
        beat: int,
        direction: Direction | str,
        strength: str | int | object,
        sealed_at: datetime,
        arrived_at: datetime | None = None,
        version: int | None = None,
        seal_id: str | None = None,
    ) -> PredictionSeal:
        from fractions import Fraction

        if isinstance(direction, str):
            direction = Direction(direction)
        if isinstance(strength, Fraction):
            rational_strength = strength
        elif isinstance(strength, str):
            rational_strength = Fraction(strength)
        else:
            rational_strength = Fraction(strength)  # type: ignore[arg-type]
        if not (Fraction(0) <= rational_strength <= Fraction(1)):
            raise InvalidPredictionError("Prediction strength b must be between 0 and 1")
        if beat < 1:
            raise InvalidPredictionError("Prediction beat must be positive")

        key = (trial_id, beat)
        existing = self.seals_by_trial_beat.setdefault(key, [])
        if version is None:
            version = len(existing) + 1
        arrived = arrived_at or sealed_at
        generated_id = seal_id or f"PRED-{trial_id}-B{beat:02d}-V{version:02d}"
        if generated_id in self.seals:
            raise ValueError(f"Prediction seal id already exists: {generated_id}")

        seal = PredictionSeal(
            seal_id=generated_id,
            trial_id=trial_id,
            beat=beat,
            direction=direction,
            strength=rational_strength,
            arrived_at=arrived,
            sealed_at=sealed_at,
            version=version,
        )
        if self.research_signer is not None:
            seal = sign_hash_field(seal, "payload_sha256", self.research_signer)
        self.seals[seal.seal_id] = seal
        existing.append(seal)
        existing.sort(key=lambda item: (item.sealed_at, item.version, item.seal_id))
        return seal

    def _add_anomaly(
        self,
        *,
        trial_id: str,
        beat: int,
        kind: PredictionStatus,
        seal_ids: Iterable[str],
        message: str,
        recorded_at: datetime,
    ) -> AnomalyRecord:
        self._anomaly_seq += 1
        record = AnomalyRecord(
            anomaly_id=f"ANOM-{self._anomaly_seq:04d}",
            trial_id=trial_id,
            beat=beat,
            kind=kind,
            seal_ids=tuple(seal_ids),
            message=message,
            recorded_at=recorded_at,
        )
        self.anomalies.append(record)
        return record

    def settle_beat(self, beat: int, trial_ids: Iterable[str]) -> list[Classification]:
        revealed_at = self.reveal_at.get(beat)
        if revealed_at is None:
            raise KeyError(f"Reveal time for beat {beat} has not been recorded")
        market_published_at = self.market_published_at.get(beat, revealed_at)
        results: list[Classification] = []

        for trial_id in trial_ids:
            seals = list(self.seals_by_trial_beat.get((trial_id, beat), []))
            on_time = tuple(s for s in seals if s.sealed_at <= revealed_at)
            late = tuple(s for s in seals if s.sealed_at > revealed_at)

            for seal in late:
                self._add_anomaly(
                    trial_id=trial_id,
                    beat=beat,
                    kind=PredictionStatus.LATE,
                    seal_ids=(seal.seal_id,),
                    message=(
                        f"Prediction {seal.seal_id} was sealed at {seal.sealed_at.isoformat()} "
                        f"after result reveal at {revealed_at.isoformat()}; excluded from scoring"
                    ),
                    recorded_at=revealed_at,
                )

            if not seals:
                status = PredictionStatus.MISSING
                effective = None
                ambiguous: tuple[PredictionSeal, ...] = ()
                reason = "No sealed prediction arrived for this beat"
            elif not on_time:
                status = PredictionStatus.LATE
                effective = None
                ambiguous = ()
                reason = "All prediction seals arrived after the result reveal"
            elif len(on_time) == 1:
                status = PredictionStatus.EFFECTIVE
                effective = on_time[0]
                ambiguous = ()
                reason = "Exactly one on-time sealed version"
            else:
                latest_time = max(s.sealed_at for s in on_time)
                at_latest = [s for s in on_time if s.sealed_at == latest_time]
                max_version = max(s.version for s in on_time)
                highest_version = [s for s in on_time if s.version == max_version]
                unique_latest = len(at_latest) == 1 and len(highest_version) == 1
                if unique_latest and at_latest[0].seal_id == highest_version[0].seal_id:
                    status = PredictionStatus.EFFECTIVE
                    effective = at_latest[0]
                    ambiguous = ()
                    reason = "Multiple seals form an unambiguous ordered version chain; latest version is effective"
                else:
                    status = PredictionStatus.DUPLICATE_AMBIGUOUS
                    effective = None
                    ambiguous = tuple(on_time)
                    reason = (
                        "Multiple on-time duplicate seals have no unique latest sealed version; "
                        "effective version cannot be determined"
                    )
                    self._add_anomaly(
                        trial_id=trial_id,
                        beat=beat,
                        kind=PredictionStatus.DUPLICATE_AMBIGUOUS,
                        seal_ids=tuple(s.seal_id for s in on_time),
                        message=reason,
                        recorded_at=revealed_at,
                    )

            arrival_times = [s.arrived_at for s in seals]
            sealed_times = [s.sealed_at for s in seals]
            timing = BeatTiming(
                beat=beat,
                market_published_at=market_published_at,
                result_revealed_at=revealed_at,
                prediction_arrived_at=min(arrival_times) if arrival_times else None,
                prediction_sealed_at=min(sealed_times) if sealed_times else None,
            )
            classification = Classification(
                trial_id=trial_id,
                beat=beat,
                status=status,
                effective=effective,
                on_time_seals=on_time,
                late_seals=late,
                ambiguous_seals=ambiguous,
                timing=timing,
                reason=reason,
            )
            self.classifications[(trial_id, beat)] = classification
            results.append(classification)
        return results

    def get_classification(self, trial_id: str, beat: int) -> Classification:
        return self.classifications[(trial_id, beat)]
