"""Canonical serialization and content hashing for audit vouchers.

Every artifact that is sealed or archived is reduced to canonical bytes:
sorted object keys, compact separators, non-ASCII preserved.  Decimal values
are encoded as their exact string form so money math never touches floats.
"""
from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from typing import Any


def canonical_default(obj: Any) -> Any:
    if isinstance(obj, Decimal):
        return format(obj, "f")
    if isinstance(obj, (set, tuple)):
        return list(obj)
    if isinstance(obj, bytes):
        return obj.hex()
    raise TypeError(f"cannot canonicalize {type(obj)!r}")


def canonical_bytes(obj: Any) -> bytes:
    return json.dumps(
        obj,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=canonical_default,
        allow_nan=False,
    ).encode("utf-8")


def canonical_json(obj: Any) -> str:
    return canonical_bytes(obj).decode("utf-8")


def sha256_hex(data: bytes | str) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def content_hash(obj: Any) -> str:
    """SHA-256 over the canonical form of an object."""
    return sha256_hex(canonical_bytes(obj))


def pretty_json(obj: Any) -> str:
    return json.dumps(obj, indent=2, ensure_ascii=False, default=canonical_default, allow_nan=False)
