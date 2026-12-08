"""Versioned closing-data archive with active/cold storage states."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from .domain import Direction, MarketCloseVersion
from .errors import ColdStorageUnavailable, VerificationError
from .security import KeyRing, Signer, sign_full_record, verify_full_record


@dataclass
class MarketBatch:
    batch_id: str
    description: str
    state: str = "active"  # active | cold


class MarketArchive:
    """Stores signed closing versions and simulated physical file bytes."""

    def __init__(self, key_ring: KeyRing) -> None:
        self.key_ring = key_ring
        self.batches: dict[str, MarketBatch] = {}
        self.versions: dict[str, MarketCloseVersion] = {}
        self.active_files: dict[str, bytes] = {}
        self.cold_files: dict[str, bytes] = {}

    def add_batch(self, batch_id: str, description: str = "") -> MarketBatch:
        if batch_id in self.batches:
            raise ValueError(f"Market batch already exists: {batch_id}")
        batch = MarketBatch(batch_id=batch_id, description=description)
        self.batches[batch_id] = batch
        return batch

    def add_close(
        self,
        *,
        version_id: str,
        beat: int,
        price: int | str | Fraction,
        published_on,
        edition: int,
        batch_id: str,
        file_content: bytes | str,
        signer: Signer,
        file_name: str | None = None,
    ) -> MarketCloseVersion:
        from fractions import Fraction

        if batch_id not in self.batches:
            raise KeyError(f"Unknown market batch: {batch_id}")
        if version_id in self.versions:
            raise ValueError(f"Market version already exists: {version_id}")
        if isinstance(price, Fraction):
            rational_price = price
        elif isinstance(price, str):
            rational_price = Fraction(price)
        else:
            rational_price = Fraction(price)
        raw = file_content.encode("utf-8") if isinstance(file_content, str) else bytes(file_content)
        content_hash = hashlib.sha256(raw).hexdigest()
        version = MarketCloseVersion(
            version_id=version_id,
            beat=beat,
            price=rational_price,
            published_on=published_on,
            edition=edition,
            batch_id=batch_id,
            file_name=file_name or f"{version_id}.close.json",
            content_sha256=content_hash,
        )
        version = sign_full_record(version, signer)
        self.versions[version_id] = version
        self.active_files[version_id] = raw
        return version

    def get_version(self, version_id: str) -> MarketCloseVersion:
        try:
            return self.versions[version_id]
        except KeyError as exc:
            raise KeyError(f"Unknown market close version: {version_id}") from exc

    def verify_version(self, version: MarketCloseVersion) -> None:
        verify_full_record(version, self.key_ring)
        if version.version_id in self.active_files:
            raw = self.active_files[version.version_id]
            if hashlib.sha256(raw).hexdigest() != version.content_sha256:
                raise VerificationError(f"Market file content hash mismatch for {version.version_id}")

    def read_file(self, version_id: str) -> bytes:
        version = self.get_version(version_id)
        if version_id in self.active_files:
            return self.active_files[version_id]
        batch = self.batches[version.batch_id]
        if batch.state == "cold" or version_id in self.cold_files:
            raise ColdStorageUnavailable(
                f"Market batch {version.batch_id} is in cold storage; retrieve it before replaying "
                f"{version_id} from the original closing file"
            )
        raise ColdStorageUnavailable(f"Original market file is unavailable: {version_id}")

    def move_batch_to_cold(self, batch_id: str) -> None:
        batch = self.batches.get(batch_id)
        if batch is None:
            raise KeyError(f"Unknown market batch: {batch_id}")
        for version_id, version in self.versions.items():
            if version.batch_id == batch_id and version_id in self.active_files:
                self.cold_files[version_id] = self.active_files.pop(version_id)
        batch.state = "cold"

    def retrieve_batch(self, batch_id: str) -> None:
        batch = self.batches.get(batch_id)
        if batch is None:
            raise KeyError(f"Unknown market batch: {batch_id}")
        for version_id, version in self.versions.items():
            if version.batch_id == batch_id and version_id in self.cold_files:
                self.active_files[version_id] = self.cold_files.pop(version_id)
        batch.state = "active"

    @staticmethod
    def direction_between(
        previous: MarketCloseVersion, current: MarketCloseVersion
    ) -> Direction:
        return Direction.from_prices(previous.price, current.price)

    def direction_for_beat(self, current_version_id: str, previous_version_id: str) -> Direction:
        return self.direction_between(
            self.get_version(previous_version_id), self.get_version(current_version_id)
        )
