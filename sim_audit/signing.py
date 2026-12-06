"""Independent seals for the two voucher issuers.

The tournament desk seals evaluation certificates (评比证); the appointment
committee seals its terms (任命条款) and decisions.  A seal is an HMAC-SHA256
key held by that issuer; the verification side only needs the issuer's key file.
Sealing is applied to the canonical payload bytes, so any tampering with the
evidence breaks both the content hash and the signature.
"""
from __future__ import annotations

import hmac
import os
import secrets
from dataclasses import dataclass
from typing import Any

from .canon import canonical_bytes, content_hash, sha256_hex

SEAL_FORMAT = "sim-audit-seal/hmac-sha256"
ENVELOPE_FORMAT = "sim-audit-voucher/1"


@dataclass(frozen=True)
class Seal:
    seal_id: str
    key: bytes

    def sign(self, payload_bytes: bytes) -> str:
        return hmac.new(self.key, payload_bytes, "sha256").hexdigest()

    def verify_signature(self, payload_bytes: bytes, signature: str) -> bool:
        expected = self.sign(payload_bytes)
        return hmac.compare_digest(expected, signature or "")


def generate_key_hex() -> str:
    return secrets.token_hex(32)


def save_seal_key(path: str, seal_id: str) -> Seal:
    key_hex = generate_key_hex()
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(f"{seal_id}\n{key_hex}\n")
    os.chmod(path, 0o600)
    return Seal(seal_id, bytes.fromhex(key_hex))


def load_seal_key(path: str) -> Seal:
    with open(path, "r", encoding="utf-8") as fh:
        lines = [ln.strip() for ln in fh if ln.strip()]
    seal_id, key_hex = lines[0], lines[1]
    return Seal(seal_id, bytes.fromhex(key_hex))


def ensure_seal_key(path: str, seal_id: str) -> Seal:
    if os.path.exists(path):
        return load_seal_key(path)
    return save_seal_key(path, seal_id)


def seal_envelope(payload: dict[str, Any], seal: Seal, *, issued_at: str | None = None) -> dict[str, Any]:
    """Wrap a payload in a signed, self-describing voucher envelope."""
    body = canonical_bytes(payload)
    envelope = {
        "format": ENVELOPE_FORMAT,
        "seal_format": SEAL_FORMAT,
        "seal_id": seal.seal_id,
        "payload": payload,
        "canonical_sha256": sha256_hex(body),
        "signature": seal.sign(body),
    }
    if issued_at is not None:
        envelope["issued_at"] = issued_at
    return envelope


def verify_envelope(envelope: dict[str, Any], seal: Seal) -> tuple[bool, str]:
    """Check content hash and HMAC signature against the given seal."""
    if envelope.get("format") != ENVELOPE_FORMAT:
        return False, f"unknown envelope format: {envelope.get('format')!r}"
    if envelope.get("seal_id") != seal.seal_id:
        return False, f"seal id mismatch: voucher={envelope.get('seal_id')!r} key={seal.seal_id!r}"
    payload = envelope.get("payload")
    if not isinstance(payload, dict):
        return False, "envelope has no object payload"
    body = canonical_bytes(payload)
    if sha256_hex(body) != envelope.get("canonical_sha256"):
        return False, "canonical content hash mismatch (payload altered)"
    if not seal.verify_signature(body, envelope.get("signature", "")):
        return False, "signature mismatch (payload altered or wrong seal)"
    return True, "ok"


def envelope_hash(envelope: dict[str, Any]) -> str:
    """Stable identifier of a sealed voucher (hash of its canonical envelope)."""
    return content_hash(envelope)
