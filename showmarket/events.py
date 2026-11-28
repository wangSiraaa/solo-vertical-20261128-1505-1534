"""Event feed for the show.

The show's *authoritative* event is a single final outcome (an atom): the
production group only publishes the terminal event of the question, not a
separate market resolution per condition.  The media pipeline, however, can be
driven by a feed of *decided conditions* that may arrive before the terminal
event (this is what lets a reservation package ship common material first).
Both live in one append-only :class:`EventLog`.
"""

from __future__ import annotations

from .outcomes import ATOMS, CONDITIONS, UNIVERSE, Atom, project


class EventConflict(Exception):
    """Raised when an event contradicts an already-decided condition."""


class EventLog:
    def __init__(self) -> None:
        self._decided: dict[str, int] = {}
        self._final: Atom | None = None

    # -- mutation ---------------------------------------------------------
    def decide(self, cond: str, value: int) -> None:
        """Record that ``cond`` has taken ``value`` (0 or 1)."""
        if cond not in CONDITIONS:
            raise ValueError(f"unknown condition {cond!r}")
        if value not in (0, 1):
            raise ValueError("condition value must be 0 or 1")
        if cond in self._decided and self._decided[cond] != value:
            raise EventConflict(
                f"{cond} already decided {self._decided[cond]}, cannot become {value}"
            )
        if self._final is not None and self._final[CONDITIONS.index(cond)] != value:
            raise EventConflict(
                f"final outcome {self._final} contradicts {cond}={value}"
            )
        self._decided[cond] = value

    def resolve(self, atom: Atom) -> None:
        """Publish the terminal event.  This decides both conditions."""
        atom = tuple(atom)
        if atom not in UNIVERSE:
            raise ValueError(f"not an outcome: {atom!r}")
        if self._final is not None and self._final != atom:
            raise EventConflict(f"already resolved to {self._final}, not {atom}")
        for cond, value in zip(CONDITIONS, atom):
            if cond in self._decided and self._decided[cond] != value:
                raise EventConflict(
                    f"final outcome {atom} contradicts {cond}={self._decided[cond]}"
                )
        self._final = atom
        self._decided = {c: v for c, v in zip(CONDITIONS, atom)}

    # -- queries ----------------------------------------------------------
    @property
    def decided(self) -> dict[str, int]:
        return dict(self._decided)

    @property
    def final(self) -> Atom | None:
        return self._final

    @property
    def settled(self) -> bool:
        return self._final is not None

    def possible(self) -> frozenset:
        """Outcomes still consistent with everything published so far."""
        out = frozenset(ATOMS)
        for cond, value in self._decided.items():
            out = project(out, cond, value)
        return out
