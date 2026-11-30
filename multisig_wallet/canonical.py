"""规范化编码与哈希。

所有需要签名、封存或复演的对象都先经过 :func:`canonical` 变成字节串，
保证两个独立工作站对同一逻辑对象算出完全一致的摘要——这是离线接力、
身份追查和余额复演的共同地基。
"""

from __future__ import annotations

import hashlib
import json
from typing import Any


def canonical(obj: Any) -> bytes:
    """把对象规范化为 UTF-8 字节串（键排序、无空白、无键序歧义）。"""
    return json.dumps(
        obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")


def digest(obj: Any) -> str:
    """对象的 SHA-256 十六进制摘要。"""
    return hashlib.sha256(canonical(obj)).hexdigest()


def short(h: str, n: int = 10) -> str:
    """摘要的短展示形式。"""
    return f"{h[:n]}…"
