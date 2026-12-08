"""Content addressing and (simulated) signing helpers.

Everything on the "chain" is addressed by the digest of its canonical
payload.  Canonical JSON keeps addresses independent of key order and
whitespace.  Page bytes (content fragments) are addressed by the digest of
the raw bytes, so a re-encoded page is a *different* object even when its
visible title and signature look the same.
"""
from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any


def canonical_json(obj: Any) -> str:
    """Deterministic JSON: sorted keys, no whitespace, unicode preserved."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _prefixed(hexdigest: str) -> str:
    return "sha256:" + hexdigest


def bytes_digest(data: bytes) -> str:
    """Address a content fragment by the digest of its actual bytes."""
    if isinstance(data, (bytearray, memoryview)):
        data = bytes(data)
    if not isinstance(data, bytes):
        raise TypeError("bytes_digest expects bytes")
    return _prefixed(hashlib.sha256(data).hexdigest())


def digest_of_obj(obj: Any) -> str:
    """Address a structured chain object by the digest of its canonical payload."""
    return bytes_digest(canonical_json(obj).encode("utf-8"))


def normalize_digest(value: str) -> str:
    """Accept ``sha256:<hex>`` or bare hex; return the prefixed form."""
    if not isinstance(value, str):
        raise TypeError("digest must be a string")
    v = value.strip()
    if v.startswith("sha256:"):
        hexpart = v[len("sha256:"):]
    else:
        hexpart = v
    hexpart = hexpart.lower()
    if len(hexpart) != 64 or any(c not in "0123456789abcdef" for c in hexpart):
        raise ValueError(f"not a sha256 digest: {value!r}")
    return "sha256:" + hexpart


def short_digest(value: str, keep: int = 12) -> str:
    norm = normalize_digest(value)
    return norm[7:7 + keep]


def verify_bytes(data: bytes, expected: str) -> bool:
    """True iff ``data`` hashes to ``expected`` (accepting either spelling)."""
    try:
        return bytes_digest(data) == normalize_digest(expected)
    except ValueError:
        return False


# --------------------------------------------------------------------------
# Signatures
# --------------------------------------------------------------------------
# This exercise is deliberately dependency free.  A keyed MAC stands in for
# an asymmetric signature: the issuer holds the signing key, while the
# verification key handed to galleries is the same shared value (treated as
# public material for the purposes of the exercise).  The important property
# exercised here is that a *signed* migration table cannot be silently
# rewritten, and that a portable evidence bundle can be re-verified offline.


def _key_bytes(key: str | bytes) -> bytes:
    if isinstance(key, bytes):
        return key
    return key.encode("utf-8")


def sign(key: str | bytes, payload: Any) -> str:
    mac = hmac.new(_key_bytes(key), canonical_json(payload).encode("utf-8"),
                   hashlib.sha256)
    return "hmac-sha256:" + mac.hexdigest()


def verify_signature(key: str | bytes, payload: Any, signature: str) -> bool:
    if not isinstance(signature, str) or not signature.startswith("hmac-sha256:"):
        return False
    expected = sign(key, payload)
    return hmac.compare_digest(expected, signature)
