"""GF(256) arithmetic and a compact Cauchy Reed–Solomon erasure code.

Used by the storage-market teaching system to model a cross-volume
erasure-coding group (strategy B).  Pure stdlib, small sizes only.
"""
from __future__ import annotations

# x^8 + x^4 + x^3 + x^2 + 1  (0x11d), the usual AES-adjacent primitive poly.
_POLY = 0x11D
_EXP = [0] * 512
_LOG = [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= _POLY
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _EXP[_LOG[a] + _LOG[b]]


def gf_inv(a: int) -> int:
    if a == 0:
        raise ZeroDivisionError("inverse of 0 in GF(256)")
    return _EXP[255 - _LOG[a]]


def gf_div(a: int, b: int) -> int:
    if b == 0:
        raise ZeroDivisionError("division by 0 in GF(256)")
    if a == 0:
        return 0
    return _EXP[(_LOG[a] - _LOG[b]) % 255]


class SingularMatrix(ValueError):
    pass


def _mat_invert(mat: list[list[int]]) -> list[list[int]]:
    n = len(mat)
    aug = [row[:] + [1 if i == j else 0 for j in range(n)] for i, row in enumerate(mat)]
    for col in range(n):
        piv = next((r for r in range(col, n) if aug[r][col] != 0), None)
        if piv is None:
            raise SingularMatrix("matrix is singular")
        aug[col], aug[piv] = aug[piv], aug[col]
        inv_p = gf_inv(aug[col][col])
        aug[col] = [gf_mul(inv_p, v) for v in aug[col]]
        for r in range(n):
            if r != col and aug[r][col] != 0:
                f = aug[r][col]
                aug[r] = [aug[r][c] ^ gf_mul(f, aug[col][c]) for c in range(2 * n)]
    return [row[n:] for row in aug]


def _mat_vec(mat: list[list[int]], vec: list[int]) -> list[int]:
    out = []
    for row in mat:
        acc = 0
        for a, b in zip(row, vec):
            acc ^= gf_mul(a, b)
        out.append(acc)
    return out


def cauchy_parity_matrix(k: int, m: int) -> list[list[int]]:
    """m x k Cauchy matrix with C[i][j] = 1 / (x_i + y_j).

    x_i = i, y_j = m + j over GF(256); the two index ranges are disjoint so
    every x_i != y_j, which guarantees every square submatrix is invertible.
    """
    if k < 1 or m < 1 or k + m > 256:
        raise ValueError("require 1<=k, 1<=m, k+m<=256")
    return [[gf_inv(i ^ (m + j)) for j in range(k)] for i in range(m)]


class CauchyRS:
    """Systematic (k, m) Cauchy Reed–Solomon over byte strings of equal length.

    Shards 0..k-1 are the original data; k..k+m-1 are parity.
    Recovery needs any k of the k+m shards.
    """

    def __init__(self, k: int, m: int):
        self.k = k
        self.m = m
        self.n = k + m
        self.C = cauchy_parity_matrix(k, m)
        # full encoding matrix: n x k  (systematic top block + Cauchy bottom block)
        self.E = [[1 if i == j else 0 for j in range(k)] for i in range(k)] + self.C

    def encode(self, data: list[bytes]) -> list[bytes]:
        if len(data) != self.k:
            raise ValueError(f"need {self.k} data shards, got {len(data)}")
        length = len(data[0])
        if any(len(d) != length for d in data):
            raise ValueError("data shards must be equal length")
        shards = [bytes(d) for d in data]
        for i in range(self.m):
            out = bytearray(length)
            for j in range(self.k):
                coeff = self.C[i][j]
                if coeff == 0:
                    continue
                dj = data[j]
                for t in range(length):
                    out[t] ^= gf_mul(coeff, dj[t])
            shards.append(bytes(out))
        return shards

    def decode(self, available: dict[int, bytes]) -> list[bytes]:
        """Reconstruct the k data shards from any k available (index, shard)."""
        if len(available) < self.k:
            raise ValueError(f"need >= {self.k} shards, have {len(available)}")
        idx = sorted(available)[: self.k]
        sub = [self.E[i][:] for i in idx]
        inv = _mat_invert(sub)
        length = len(available[idx[0]])
        # data = inv @ available_shards  (column vector of byte-slices)
        data = [bytearray(length) for _ in range(self.k)]
        for row, sidx in enumerate(idx):
            shard = available[sidx]
            for j in range(self.k):
                coeff = inv[j][row]
                if coeff == 0:
                    continue
                for t in range(length):
                    data[j][t] ^= gf_mul(coeff, shard[t])
        return [bytes(d) for d in data]

    def reconstruct_all(self, available: dict[int, bytes]) -> list[bytes]:
        """Return all n shards (recomputing any missing ones)."""
        data = self.decode(available)
        return self.encode(data)
