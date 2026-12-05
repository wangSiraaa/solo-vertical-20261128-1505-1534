"""Canonical serialization, HMAC seals and hash-chain primitives.

The exercise is fully offline and uses fictional accounting units.  The
"合成链" (synthesis chain) is represented by an append-only hash-chained
event log so that every authorization, payment and import is reviewable
and tamper-evident.  Signatures/HMACs here are deterministic fictional
seals; the key material ships with the exercise data and is not a real
secret.
"""
from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any, Iterable


def canonical(obj: Any) -> str:
    """Deterministic JSON string used for hashing and signing."""
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_obj(obj: Any) -> str:
    return sha256_text(canonical(obj))


def hmac_hex(key: str, message: str) -> str:
    return hmac.new(key.encode("utf-8"), message.encode("utf-8"), hashlib.sha256).hexdigest()


def sign_payload(key: str, payload: Any) -> str:
    return hmac_hex(key, canonical(payload))


def verify_signature(key: str, payload: Any, signature: str) -> bool:
    if not signature:
        return False
    expected = sign_payload(key, payload)
    return hmac.compare_digest(expected, signature)


def chain_hash(prev_hash: str, event_without_hash: dict[str, Any]) -> str:
    return sha256_text(prev_hash + "|" + canonical(event_without_hash))


def verify_chain(events: Iterable[dict[str, Any]]) -> tuple[bool, str]:
    """Recompute the chain.  Each event carries ``prev_hash`` and ``hash``."""
    prev = "GENESIS"
    for i, ev in enumerate(events):
        # The chained body is exactly what append_event hashed: seq/at/type/payload.
        body = {k: v for k, v in ev.items() if k not in ("hash", "prev_hash")}
        if ev.get("prev_hash") != prev:
            return False, f"event #{i} ({ev.get('event_type')}) prev_hash mismatch"
        expect = chain_hash(prev, body)
        if not hmac.compare_digest(expect, ev.get("hash", "")):
            return False, f"event #{i} ({ev.get('event_type')}) hash mismatch"
        prev = ev["hash"]
    return True, "chain ok"
