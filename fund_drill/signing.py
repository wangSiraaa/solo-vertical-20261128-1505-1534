"""Deterministic HMAC-SHA256 signatures for drill documents.

The drill is offline and uses per-software keys.  In a production deployment the
same canonical-byte step would be performed with an asymmetric signing key and
the corresponding public key.
"""
from __future__ import annotations

import copy
import hashlib
import hmac
import json
from typing import Any

from .rational import jsonable


def canonical_bytes(doc: dict[str, Any]) -> bytes:
    safe = jsonable(doc)
    return json.dumps(
        safe, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def sign_document(doc: dict[str, Any], key: bytes | str, signer: str,
                 key_id: str | None = None) -> dict[str, Any]:
    if isinstance(key, str):
        key = key.encode("utf-8")
    signed = copy.deepcopy(doc)
    unsigned_hash = hashlib.sha256(canonical_bytes(signed)).hexdigest()
    mac = hmac.new(key, canonical_bytes(signed), hashlib.sha256).hexdigest()
    signed["signature"] = {
        "alg": "HMAC-SHA256",
        "signer": signer,
        "key_id": key_id or signer,
        "canonical_sha256": unsigned_hash,
        "hmac_sha256": mac,
    }
    return signed


def verify_signature(doc: dict[str, Any], key: bytes | str) -> bool:
    sig = doc.get("signature")
    if not isinstance(sig, dict) or "hmac_sha256" not in sig:
        return False
    if isinstance(key, str):
        key = key.encode("utf-8")
    unsigned = {k: v for k, v in doc.items() if k != "signature"}
    expected = hmac.new(key, canonical_bytes(unsigned), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, str(sig["hmac_sha256"]))
