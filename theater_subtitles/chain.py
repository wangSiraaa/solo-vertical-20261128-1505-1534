"""Local registry chain of signed distribution manifests.

Only the *manifest* the distribution unit has signed ever goes on chain.  The
chain does not contain subtitle text, and it does not replace the real
timetable: it is a claim that the index must later check against the actual
sample film.

Signatures here are HMAC-SHA256 with per-signer keys held in a local keyring.
This models a private, single-venue chain; it is not a substitute for a real
public-key signature scheme in production.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import threading
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Iterable, Mapping, Optional, Union

from .frames import FrameRange, rate_from_str, rate_to_str, to_rate


def canonical_bytes(payload) -> bytes:
    return json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


@dataclass(frozen=True)
class ManifestSegment:
    """One claim inside a signed manifest.

    ``source_id`` frames ``src`` appear at target ``target`` at ``rate``.
    ``source_fingerprint`` binds the claim to the exact original material.
    """

    source_id: str
    src: FrameRange
    target: FrameRange
    source_fingerprint: str
    rate: Union[int, str, Fraction] = 1

    def __post_init__(self) -> None:
        normalized = to_rate(self.rate)
        object.__setattr__(self, "rate", normalized)
        expected = self.src.length * normalized
        if expected.denominator != 1 or int(expected) != self.target.length:
            raise ValueError(
                f"segment {self.source_id} lengths disagree: "
                f"src {self.src} x{rate_to_str(normalized)} != target {self.target}"
            )

    def to_dict(self) -> dict:
        return {
            "source_id": self.source_id,
            "src": self.src.to_dict(),
            "target": self.target.to_dict(),
            "source_fingerprint": self.source_fingerprint,
            "rate": rate_to_str(self.rate),
        }

    @classmethod
    def from_dict(cls, data: Mapping) -> "ManifestSegment":
        return cls(
            source_id=str(data["source_id"]),
            src=FrameRange.from_dict(data["src"]),
            target=FrameRange.from_dict(data["target"]),
            source_fingerprint=str(data["source_fingerprint"]),
            rate=rate_from_str(data.get("rate", "1")),
        )


@dataclass(frozen=True)
class Manifest:
    """A distribution unit's signed acknowledgement of a target version.

    A manifest may cover only *part* of the original material (partial
    timeline changes).  It never implies that unlisted original frames are
    present, and it never claims continuity between two listed segments.
    """

    manifest_id: str
    target_version: str
    reel_fingerprints: Mapping[str, str]
    segments: tuple[ManifestSegment, ...] = ()
    signer: str = ""
    notes: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "reel_fingerprints", dict(self.reel_fingerprints))
        object.__setattr__(self, "segments", tuple(self.segments))
        object.__setattr__(self, "notes", dict(self.notes))
        if not self.manifest_id:
            raise ValueError("manifest_id must not be empty")
        if not self.target_version:
            raise ValueError("target_version must not be empty")

    def to_dict(self) -> dict:
        return {
            "manifest_id": self.manifest_id,
            "target_version": self.target_version,
            "reel_fingerprints": dict(sorted(self.reel_fingerprints.items())),
            "segments": [segment.to_dict() for segment in self.segments],
            "signer": self.signer,
            "notes": dict(sorted(self.notes.items())),
        }

    @classmethod
    def from_dict(cls, data: Mapping) -> "Manifest":
        return cls(
            manifest_id=str(data["manifest_id"]),
            target_version=str(data["target_version"]),
            reel_fingerprints=dict(data["reel_fingerprints"]),
            segments=tuple(
                ManifestSegment.from_dict(segment) for segment in data["segments"]
            ),
            signer=str(data.get("signer", "")),
            notes=dict(data.get("notes", {})),
        )

    @classmethod
    def from_timetable(
        cls,
        timetable,
        *,
        manifest_id: str,
        target_version: str,
        signer: str,
        sources: Optional[Iterable[str]] = None,
        notes: Optional[Mapping[str, str]] = None,
    ) -> "Manifest":
        """Convenience: a full manifest generated from a real timetable.

        ``sources`` restricts the manifest to those reels, producing a partial
        manifest for the given target version.
        """

        allowed = set(sources) if sources is not None else None
        segments: list[ManifestSegment] = []
        cursor = 0
        fingerprints = timetable.reel_fingerprints()
        for entry in timetable.composition:
            target = FrameRange(cursor, cursor + entry.target_length)
            cursor = target.end
            if allowed is not None and entry.source_id not in allowed:
                continue
            segments.append(
                ManifestSegment(
                    source_id=entry.source_id,
                    src=entry.src,
                    target=target,
                    rate=entry.rate,
                    source_fingerprint=fingerprints[entry.source_id],
                )
            )
        used = {
            source_id: fingerprints[source_id]
            for source_id in timetable.used_source_ids
            if allowed is None or source_id in allowed
        }
        return cls(
            manifest_id=manifest_id,
            target_version=target_version,
            reel_fingerprints=used,
            segments=tuple(segments),
            signer=signer,
            notes=notes or {},
        )


@dataclass(frozen=True)
class Block:
    height: int
    prev_hash: str
    manifest: Manifest
    signature: str
    block_hash: str

    def to_dict(self) -> dict:
        return {
            "height": self.height,
            "prev_hash": self.prev_hash,
            "manifest": self.manifest.to_dict(),
            "signature": self.signature,
            "block_hash": self.block_hash,
        }


def _sign(secret: bytes, payload: Mapping) -> str:
    return hmac.new(secret, canonical_bytes(payload), hashlib.sha256).hexdigest()


def _block_hash(height: int, prev_hash: str, manifest_dict: Mapping, signature: str) -> str:
    body = {
        "height": height,
        "prev_hash": prev_hash,
        "manifest": manifest_dict,
        "signature": signature,
    }
    return hashlib.sha256(canonical_bytes(body)).hexdigest()


class ChainError(Exception):
    pass


class ManifestChain:
    """Append-only, hash-linked chain of signed manifests."""

    GENESIS = "0" * 64

    def __init__(self, keyring: Mapping[str, bytes]):
        self._keyring = {name: bytes(key) for name, key in keyring.items()}
        self._blocks: list[Block] = []
        self._lock = threading.RLock()

    # -- writing ---------------------------------------------------------

    def append(self, manifest: Manifest, *, signer: str) -> Block:
        with self._lock:
            secret = self._keyring.get(signer)
            if secret is None:
                raise ChainError(f"unknown signer {signer!r}; cannot sign manifest")
            if manifest.signer and manifest.signer != signer:
                raise ChainError(
                    f"manifest claims signer {manifest.signer!r} but is being "
                    f"appended by {signer!r}"
                )
            signed_manifest = manifest if manifest.signer else Manifest(
                manifest_id=manifest.manifest_id,
                target_version=manifest.target_version,
                reel_fingerprints=manifest.reel_fingerprints,
                segments=manifest.segments,
                signer=signer,
                notes=manifest.notes,
            )
            manifest_dict = signed_manifest.to_dict()
            signature = _sign(secret, manifest_dict)
            prev_hash = self._blocks[-1].block_hash if self._blocks else self.GENESIS
            height = len(self._blocks)
            block_hash = _block_hash(height, prev_hash, manifest_dict, signature)
            block = Block(
                height=height,
                prev_hash=prev_hash,
                manifest=signed_manifest,
                signature=signature,
                block_hash=block_hash,
            )
            # Validate before committing so a corrupt append cannot poison.
            self._validate_block(block, prev_hash)
            self._blocks.append(block)
            return block

    # -- reading ---------------------------------------------------------

    @property
    def blocks(self) -> tuple[Block, ...]:
        with self._lock:
            return tuple(self._blocks)

    @property
    def head_hash(self) -> str:
        with self._lock:
            return self._blocks[-1].block_hash if self._blocks else self.GENESIS

    def get(self, manifest_id: str) -> Optional[Manifest]:
        with self._lock:
            for block in self._blocks:
                if block.manifest.manifest_id == manifest_id:
                    return block.manifest
        return None

    def versions(self) -> tuple[str, ...]:
        """Distinct target versions in chain order."""

        with self._lock:
            seen: list[str] = []
            for block in self._blocks:
                version = block.manifest.target_version
                if version not in seen:
                    seen.append(version)
            return tuple(seen)

    def manifests_for_version(self, target_version: str) -> tuple[Manifest, ...]:
        with self._lock:
            return tuple(
                block.manifest
                for block in self._blocks
                if block.manifest.target_version == target_version
            )

    def latest_manifest(self, target_version: Optional[str] = None) -> Optional[Manifest]:
        with self._lock:
            for block in reversed(self._blocks):
                if target_version is None or block.manifest.target_version == target_version:
                    return block.manifest
        return None

    # -- verification ----------------------------------------------------

    def verify_integrity(self) -> None:
        """Re-derive every hash and signature; raise ``ChainError`` on tamper."""

        with self._lock:
            prev_hash = self.GENESIS
            for expected_height, block in enumerate(self._blocks):
                if block.height != expected_height:
                    raise ChainError(
                        f"block at position {expected_height} has height {block.height}"
                    )
                if block.prev_hash != prev_hash:
                    raise ChainError(
                        f"block {block.height} prev_hash does not link to previous block"
                    )
                self._validate_block(block, prev_hash)
                prev_hash = block.block_hash

    def _validate_block(self, block: Block, prev_hash: str) -> None:
        secret = self._keyring.get(block.manifest.signer)
        if secret is None:
            raise ChainError(
                f"block {block.height} signed by unknown signer "
                f"{block.manifest.signer!r}"
            )
        expected_sig = _sign(secret, block.manifest.to_dict())
        if not hmac.compare_digest(expected_sig, block.signature):
            raise ChainError(f"block {block.height} has an invalid signature")
        expected_hash = _block_hash(
            block.height, prev_hash, block.manifest.to_dict(), block.signature
        )
        if not hmac.compare_digest(expected_hash, block.block_hash):
            raise ChainError(f"block {block.height} has an invalid hash")
