"""密码学原语：纯标准库 Ed25519 与规范化 JSON。

整个工程不依赖第三方库。Ed25519 遵循 RFC 8032 的曲线与编码；开发期已与
OpenSSL 的 Ed25519 做双向互验（本实现签 → OpenSSL 验、反之亦然），
``tests/test_crypto.py`` 固化了含标准向量与负例在内的核验。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

# --- Ed25519 曲线常数（RFC 8032 §5.1）---------------------------------------

p = 2**255 - 19
q = 2**252 + 27742317777372353535851937790883648493
d = (-121665 * pow(121666, p - 2, p)) % p
I = pow(2, (p - 1) // 4, p)
By = 4 * pow(5, p - 2, p) % p


def _H(m: bytes) -> bytes:
    return hashlib.sha512(m).digest()


def _expmod(b: int, e: int, m: int) -> int:
    return pow(b, e, m)


def _xrecover(y: int) -> int:
    xx = (y * y - 1) * pow(d * y * y + 1, p - 2, p)
    x = _expmod(xx, (p + 3) // 8, p)
    if (x * x - xx) % p != 0:
        x = (x * I) % p
    if x % 2 != 0:
        x = p - x
    return x


Bx = _xrecover(By)  # 选“x 坐标为偶数”的基点
B = (Bx, By)

def _edwards(P: tuple[int, int], Q: tuple[int, int]) -> tuple[int, int]:
    x1, y1 = P
    x2, y2 = Q
    dxy = d * x1 * x2 * y1 * y2
    x3 = ((x1 * y2 + x2 * y1) * pow(1 + dxy, p - 2, p)) % p
    y3 = ((y1 * y2 + x1 * x2) * pow(1 - dxy, p - 2, p)) % p
    return (x3, y3)


def _scalarmult(P: tuple[int, int], e: int) -> tuple[int, int]:
    if e == 0:
        return (0, 1)
    Q = _scalarmult(P, e // 2)
    Q = _edwards(Q, Q)
    if e & 1:
        Q = _edwards(Q, P)
    return Q


def _encodeint(y: int) -> bytes:
    return y.to_bytes(32, "little")


def _encodepoint(P: tuple[int, int]) -> bytes:
    x, y = P
    bits = y & ((1 << 255) - 1)
    bits |= (x & 1) << 255
    return bits.to_bytes(32, "little")


def _bit(h: bytes, i: int) -> int:
    return (h[i // 8] >> (i % 8)) & 1


def _hint(m: bytes) -> int:
    # 取 sha512 摘要的完整 512 位（8*64）。
    # 注：网上部分 Python 参考实现写成 range(2*len(h))（仅 128 位），那是缺陷；
    # 本实现的输出已与 OpenSSL 的 Ed25519 逐字节互验通过。
    h = _H(m)
    return sum(2**i * _bit(h, i) for i in range(8 * len(h)))


def _decodeint(s: bytes) -> int:
    return int.from_bytes(s, "little")


def _decodepoint(s: bytes) -> tuple[int, int]:
    y = int.from_bytes(s, "little") & ((1 << 255) - 1)
    x = _xrecover(y)
    if (x & 1) != (s[31] >> 7):
        x = p - x
    P = (x, y)
    if not _isoncurve(P):
        raise ValueError("点不在曲线上")
    return P


def _isoncurve(P: tuple[int, int]) -> bool:
    x, y = P
    return (-x * x + y * y - 1 - d * x * x * y * y) % p == 0


# --- 对外接口 ----------------------------------------------------------------


@dataclass(frozen=True)
class PublicKey:
    """Ed25519 公钥，同时充当签名者身份（链上地址）。"""

    raw: bytes

    @property
    def id(self) -> str:
        """短身份号：公钥 sha256 前 8 字节十六进制。"""
        return hashlib.sha256(self.raw).hexdigest()[:16]

    def verify(self, message: bytes, signature: bytes) -> bool:
        try:
            return verify_signature(self, message, signature)
        except Exception:
            return False

    def __str__(self) -> str:  # pragma: no cover - 仅便于日志
        return self.id


class SigningKey:
    """Ed25519 私钥，可由任意长度种子派生（RFC 8032 的 32 字节种子）。"""

    def __init__(self, seed: bytes):
        if not isinstance(seed, (bytes, bytearray)) or len(seed) == 0:
            raise ValueError("种子必须是非空字节串")
        h = _H(bytes(seed))
        # RFC 8032 私钥钳制：清最低 3 位、置第 254 位、清第 255 位
        a = 2**254 + sum(2**i * _bit(h, i) for i in range(3, 254))
        self._a = a
        self._prefix = h[32:]
        self.public_key = PublicKey(_encodepoint(_scalarmult(B, a)))

    @classmethod
    def generate(cls, seed: bytes) -> "SigningKey":
        return cls(seed)

    def sign(self, message: bytes) -> bytes:
        r = _hint(self._prefix + message)
        R = _scalarmult(B, r)
        S = (r + _hint(_encodepoint(R) + self.public_key.raw + message) * self._a) % q
        return _encodepoint(R) + _encodeint(S)

def verify_signature(public_key: PublicKey, message: bytes, signature: bytes) -> bool:
    if len(signature) != 64:
        return False
    try:
        R = _decodepoint(signature[:32])
        A = _decodepoint(public_key.raw)
    except ValueError:
        return False
    S = _decodeint(signature[32:])
    if S >= q:
        return False
    h = _hint(signature[:32] + public_key.raw + message)
    return _scalarmult(B, S) == _edwards(R, _scalarmult(A, h))


# --- 规范化编码 --------------------------------------------------------------


def canonical_json(obj: object) -> bytes:
    """确定性 JSON：键排序、紧凑分隔、不转义非 ASCII。

    链上所有需要签名/取哈希的结构都先过这里，保证任何分馆复演得到同一字节串。
    """
    return json.dumps(
        obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def digest(obj: object) -> str:
    return hashlib.sha256(canonical_json(obj)).hexdigest()
