"""Canonical serialization and keyed signature helpers.

The implementation uses HMAC-SHA256 so the package has no third-party
dependency.  Every signed record is canonicalized with sorted keys and no
insignificant whitespace; tampering with any field changes its digest.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import asdict, dataclass, is_dataclass, replace
from datetime import date, datetime
from enum import Enum
from fractions import Fraction
from typing import Any

from .errors import SignatureError, VerificationError

GENESIS_HASH = hashlib.sha256(b"paper-strategy-review/genesis-v1").hexdigest()
SIGNATURE_ALG = "HMAC-SHA256"


def json_safe(value: Any) -> Any:
    if isinstance(value, Fraction):
        # Fraction(9, 4) -> "9/4"; integral values remain "2".
        return f"{value.numerator}/{value.denominator}" if value.denominator != 1 else str(value.numerator)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Signature):
        return value.to_dict()
    if is_dataclass(value):
        return asdict(value)
    if isinstance(value, bytes):
        return value.hex()
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def canonical_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=json_safe,
    ).encode("utf-8")


def canonical_hash(value: Any) -> str:
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def hmac_digest(secret: bytes, data: bytes) -> str:
    return hmac.new(secret, data, hashlib.sha256).hexdigest()


def hmac_check(secret: bytes, data: bytes, expected: str) -> bool:
    return hmac.compare_digest(hmac_digest(secret, data), expected)


@dataclass(frozen=True)
class Signature:
    """A compact keyed signature envelope."""

    alg: str
    key_id: str
    value: str

    def to_dict(self) -> dict[str, str]:
        return {"alg": self.alg, "key_id": self.key_id, "value": self.value}

    def __repr__(self) -> str:
        return f"Signature({self.alg!r}, {self.key_id!r}, {self.value[:12]}...)"


UNSIGNED = Signature("UNSIGNED", "none", "")


class Signer:
    """Signs bytes, canonical objects, or an already-computed digest."""

    def __init__(self, key_id: str, secret: str | bytes) -> None:
        self.key_id = key_id
        self.secret = secret.encode("utf-8") if isinstance(secret, str) else bytes(secret)

    def sign_bytes(self, data: bytes) -> Signature:
        return Signature(SIGNATURE_ALG, self.key_id, hmac_digest(self.secret, data))

    def sign_digest(self, digest_hex: str) -> Signature:
        return self.sign_bytes(digest_hex.encode("ascii"))

    def sign_object(self, value: Any) -> Signature:
        return self.sign_bytes(canonical_bytes(value))


class KeyRing:
    """A small verification key ring keyed by signer identity."""

    def __init__(self, keys: dict[str, str | bytes] | None = None) -> None:
        self.keys: dict[str, bytes] = {}
        for key_id, secret in (keys or {}).items():
            self.add_key(key_id, secret)

    def add_key(self, key_id: str, secret: str | bytes) -> None:
        self.keys[key_id] = secret.encode("utf-8") if isinstance(secret, str) else bytes(secret)

    def add_signer(self, signer: Signer) -> Signer:
        self.add_key(signer.key_id, signer.secret)
        return signer

    def verify_bytes(self, key_id: str, data: bytes, signature: Signature) -> None:
        if signature.alg != SIGNATURE_ALG:
            raise SignatureError(f"Unsupported signature algorithm: {signature.alg!r}")
        if signature.key_id != key_id:
            raise SignatureError(
                f"Signature key {signature.key_id!r} does not match expected key {key_id!r}"
            )
        secret = self.keys.get(key_id)
        if secret is None:
            raise VerificationError(f"Unknown verification key: {key_id!r}")
        if not hmac_check(secret, data, signature.value):
            raise SignatureError(f"Signature verification failed for key {key_id!r}")

    def verify_digest(self, digest_hex: str, signature: Signature) -> None:
        self.verify_bytes(signature.key_id, digest_hex.encode("ascii"), signature)

    def verify_object(self, value: Any, signature: Signature) -> None:
        self.verify_bytes(signature.key_id, canonical_bytes(value), signature)


def record_content_hash(obj: Any, hash_field: str, signature_field: str = "signature") -> str:
    """Hash a dataclass record without its stored hash and signature."""

    data = asdict(obj)
    data.pop(hash_field, None)
    data.pop(signature_field, None)
    return canonical_hash(data)


def sign_hash_field(obj: Any, hash_field: str, signer: Signer, signature_field: str = "signature") -> Any:
    """Set a content-hash field and sign that hash.

    The caller's dataclass must contain ``hash_field`` and ``signature_field``.
    """

    digest = record_content_hash(obj, hash_field, signature_field)
    signature = signer.sign_digest(digest)
    return replace(obj, **{hash_field: digest, signature_field: signature})


def verify_hash_field(obj: Any, hash_field: str, key_ring: KeyRing, signature_field: str = "signature") -> None:
    stored_hash = getattr(obj, hash_field)
    expected_hash = record_content_hash(obj, hash_field, signature_field)
    if stored_hash != expected_hash:
        raise VerificationError(
            f"{type(obj).__name__} {getattr(obj, 'id', getattr(obj, hash_field, '?'))} "
            f"hash mismatch: stored {stored_hash[:16]}... recomputed {expected_hash[:16]}..."
        )
    signature = getattr(obj, signature_field)
    key_ring.verify_digest(expected_hash, signature)


def sign_full_record(obj: Any, signer: Signer, signature_field: str = "signature") -> Any:
    """Sign the canonical record including all non-signature fields."""

    data = asdict(obj)
    data.pop(signature_field, None)
    digest = canonical_hash(data)
    signature = signer.sign_digest(digest)
    return replace(obj, **{signature_field: signature})


def verify_full_record(obj: Any, key_ring: KeyRing, signature_field: str = "signature") -> None:
    data = asdict(obj)
    data.pop(signature_field, None)
    digest = canonical_hash(data)
    signature = getattr(obj, signature_field)
    key_ring.verify_digest(digest, signature)
