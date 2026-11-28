"""Account-based ledger of conditional positions.

A *position* in an account is a quantity of a **right**, where a right is a set
of atoms (see :mod:`showmarket.outcomes`).  Positions are stored keyed by the
atom set itself, so the ledger never remembers *how* a right was reached:

* splitting ``A`` then ``B`` and splitting ``B`` then ``A`` produce the same
  four singleton leaves, hence the same rights;
* a right assembled from the same result set by any route is the *same right*
  and therefore fungible with it.

Operations
----------
``mint``    create a collateral covering the full universe (a producer stake).
``split``   split ``q`` of a right into its two halves along one condition.
``merge``   combine disjoint parts that together cover a parent back to it.
``transfer`` move ``q`` of a single right between accounts (partial transfer).

``merge`` rejects overlapping parts and parts that do not cover the parent
exactly, so an overlapping pair can never masquerade as a complete partition.
"""

from __future__ import annotations

from .outcomes import as_atoms, is_complete_partition, partitions_by_condition, right_id


class LedgerError(Exception):
    pass


class Ledger:
    def __init__(self) -> None:
        # account -> {frozenset(atoms): qty}
        self._holdings: dict[str, dict[frozenset, int]] = {}

    # -- helpers ----------------------------------------------------------
    def _book(self, account: str) -> dict[frozenset, int]:
        return self._holdings.setdefault(account, {})

    def _add(self, account: str, atoms, qty: int) -> None:
        if qty == 0:
            return
        key = as_atoms(atoms)
        book = self._book(account)
        book[key] = book.get(key, 0) + qty
        if book[key] == 0:
            del book[key]

    def _take(self, account: str, atoms, qty: int) -> None:
        key = as_atoms(atoms)
        book = self._book(account)
        have = book.get(key, 0)
        if have < qty:
            raise LedgerError(
                f"account {account!r} holds {have} of {right_id(key)}, needs {qty}"
            )
        self._add(account, key, -qty)

    # -- queries ----------------------------------------------------------
    def balance(self, account: str, atoms) -> int:
        return self._book(account).get(as_atoms(atoms), 0)

    def holdings(self, account: str) -> dict[str, int]:
        """Readable snapshot: ``{right_id: qty}`` holding positive balances."""
        return {
            right_id(k): v
            for k, v in sorted(self._book(account).items(), key=lambda kv: right_id(kv[0]))
            if v > 0
        }

    def positions(self, account: str) -> dict[frozenset, int]:
        return {k: v for k, v in self._book(account).items() if v > 0}

    def total_supply(self) -> dict[str, int]:
        """Net quantity of every distinct right across all accounts."""
        out: dict[frozenset, int] = {}
        for book in self._holdings.values():
            for k, v in book.items():
                out[k] = out.get(k, 0) + v
        return {right_id(k): v for k, v in sorted(out.items(), key=lambda kv: right_id(kv[0])) if v != 0}

    # -- operations -------------------------------------------------------
    def mint(self, account: str, qty: int = 1) -> None:
        """Create ``qty`` collateral units covering the whole universe."""
        if qty <= 0:
            raise LedgerError("mint quantity must be positive")
        from .outcomes import UNIVERSE

        self._add(account, UNIVERSE, qty)

    def split(self, account: str, atoms, cond: str, qty: int = 1) -> list[frozenset]:
        """Split ``qty`` of the right ``atoms`` along ``cond``.

        Returns the resulting parts.  Fails if ``cond`` is already fixed for
        that right (nothing to split).
        """
        if qty <= 0:
            raise LedgerError("split quantity must be positive")
        parent = as_atoms(atoms)
        parts = partitions_by_condition(parent, cond)
        if len(parts) < 2:
            raise LedgerError(
                f"condition {cond} is already determined on {right_id(parent)}"
            )
        self._take(account, parent, qty)
        for p in parts:
            self._add(account, p, qty)
        return parts

    def merge(self, account: str, parts, parent, qty: int = 1) -> frozenset:
        """Merge ``qty`` of each part back into ``parent``.

        ``parts`` must be a genuine complete partition of ``parent``: disjoint
        and exactly covering it.  Overlap or under/over-coverage is rejected.
        """
        if qty <= 0:
            raise LedgerError("merge quantity must be positive")
        parts = [as_atoms(p) for p in parts]
        parent = as_atoms(parent)
        if not is_complete_partition(parts, parent):
            raise LedgerError(
                f"parts are not a complete partition of {right_id(parent)}"
            )
        for p in parts:
            self._take(account, p, qty)
        self._add(account, parent, qty)
        return parent

    def transfer(self, src: str, dst: str, atoms, qty: int = 1) -> None:
        """Move ``qty`` of a single right from ``src`` to ``dst``."""
        if qty <= 0:
            raise LedgerError("transfer quantity must be positive")
        key = as_atoms(atoms)
        self._take(src, key, qty)
        self._add(dst, key, qty)
