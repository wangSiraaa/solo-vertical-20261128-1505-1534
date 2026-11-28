"""Outcome algebra for a show market with exactly two binary conditions.

The show has two binary conditions ``A`` and ``B``.  A fully-resolved *outcome*
(an "atom") is the pair ``(a, b)`` with ``a, b in {0, 1}``.  There are four
atoms, forming the universe of the market.

A *right* (a token / a position) is simply a set of atoms: the outcomes its
holder is entitled to.  Two tokens are "the same right" exactly when their atom
sets are equal, which is what :func:`right_id` canonicalises.  Because a set is
order-free, splitting by ``A`` then ``B`` and splitting by ``B`` then ``A``
land on the same leaves, so the same right is recognised however it was built.
"""

from __future__ import annotations

Atom = tuple  # (a, b)

ATOMS = ((0, 0), (0, 1), (1, 0), (1, 1))
UNIVERSE = frozenset(ATOMS)
CONDITIONS = ("A", "B")
_COND_INDEX = {"A": 0, "B": 1}


def cond_value(atom: Atom, cond: str) -> int:
    """Return the value of ``cond`` ("A" or "B") in ``atom``."""
    return atom[_COND_INDEX[cond]]


def project(atoms, cond: str, value: int) -> frozenset:
    """The subset of ``atoms`` on which ``cond == value``.

    Splitting by a condition is exactly this projection; applying projections
    for ``A`` then ``B`` (or the other way round) commutes, which is why the
    resulting leaves are the same set of rights.
    """
    return frozenset(a for a in atoms if cond_value(a, cond) == value)


def as_atoms(atoms) -> frozenset:
    """Normalise an iterable of atoms to a non-empty frozenset."""
    s = frozenset(atoms)
    if not s:
        raise ValueError("a right must cover at least one outcome")
    if not s <= UNIVERSE:
        raise ValueError(f"atoms outside the universe: {sorted(s - UNIVERSE)}")
    return s


def right_id(atoms) -> str:
    """Stable, order-independent name for a result set.

    ``{(1, 0), (1, 1)}`` -> ``"A1B0|A1B1"``.  Two positions with the same
    :func:`right_id` are the *same right*.
    """
    s = as_atoms(atoms)
    return "|".join(f"A{a}B{b}" for a, b in sorted(s))


def is_complete_partition(parts, parent) -> bool:
    """True iff ``parts`` are pairwise-disjoint and cover ``parent`` exactly."""
    parent = frozenset(parent)
    seen = set()
    for p in parts:
        ps = frozenset(p)
        if not ps:
            return False
        if not ps <= parent:
            return False
        if seen & ps:  # overlap between two partitions
            return False
        seen |= ps
    return seen == parent


def partitions_by_condition(atoms, cond: str):
    """The (up to) two non-empty halves of ``atoms`` split on ``cond``."""
    parts = [project(atoms, cond, v) for v in (0, 1)]
    return [p for p in parts if p]
