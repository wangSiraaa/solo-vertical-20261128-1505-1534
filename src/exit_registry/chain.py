"""Local confirmation-chain primitives.

The queue order is deliberately derived only from the confirmation tuple
``(batch_no, height, tx_index)``.  Submission time, asset number and call order
in a test harness must not influence the queue.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple


@dataclass(frozen=True, order=True)
class ChainCoord:
    """A confirmation coordinate: batch number, block height and tx position."""

    batch_no: int
    height: int
    tx_index: int

    def tuple(self) -> Tuple[int, int, int]:
        return (self.batch_no, self.height, self.tx_index)

    def label(self) -> str:
        return f"B{self.batch_no}/H{self.height}/T{self.tx_index}"

    @classmethod
    def parse(cls, value: str) -> "ChainCoord":
        parts = value.replace("B", "").replace("H", "/H").replace("T", "/T").split("/")
        if len(parts) != 3:
            raise ValueError(f"invalid chain coordinate: {value!r}")
        return cls(int(parts[0]), int(parts[1]), int(parts[2]))


@dataclass
class ChainEvent:
    coord: ChainCoord
    kind: str
    payload: Dict[str, Any] = field(default_factory=dict)
    event_id: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "event_id": self.event_id,
            "coord": self.coord.tuple(),
            "coord_label": self.coord.label(),
            "kind": self.kind,
            "payload": self.payload,
        }


@dataclass
class ReplayedChain:
    events: List[ChainEvent]
    weights: Dict[str, int]
    quotas: Dict[str, int]
    exits: List[ChainEvent]
    weight_at_exit: Dict[Tuple[int, int, int], Optional[int]] = field(default_factory=dict)

    def weight_of(self, validator_id: str) -> Optional[int]:
        return self.weights.get(validator_id)

    def weight_at_exit_event(self, event: ChainEvent) -> Optional[int]:
        return self.weight_at_exit.get(event.coord.tuple())


class ConfirmationChain:
    """Append-only local chain with deterministic coordinate ordering."""

    def __init__(self, events: Optional[List[ChainEvent]] = None) -> None:
        self._events: List[ChainEvent] = list(events or [])
        seen = {event.coord.tuple() for event in self._events}
        if len(seen) != len(self._events):
            raise ValueError("chain coordinates must be unique")

    def add(self, event: ChainEvent) -> None:
        key = event.coord.tuple()
        if any(e.coord.tuple() == key for e in self._events):
            raise ValueError(f"duplicate chain coordinate {event.coord.label()}")
        self._events.append(event)

    def ordered(self) -> List[ChainEvent]:
        return sorted(self._events, key=lambda e: e.coord)

    def replay(self) -> ReplayedChain:
        """Replay weight and quota registrations in chain-coordinate order."""
        weights: Dict[str, int] = {}
        quotas: Dict[str, int] = {}
        exits: List[ChainEvent] = []
        weight_at_exit: Dict[Tuple[int, int, int], int] = {}

        for event in self.ordered():
            if event.kind == "weight_registered":
                validator_id = str(event.payload["validator_id"])
                weights[validator_id] = int(event.payload["weight"])
            elif event.kind in {"quota_set", "quota_changed"}:
                day = str(event.payload["date"])
                quotas[day] = int(event.payload["quota"])
            elif event.kind == "exit_submitted":
                validator_id = str(event.payload["validator_id"])
                # Capture the integer weight visible at this chain point.  A
                # later registration must not be projected onto this acceptance.
                current_weight = weights.get(validator_id)
                weight_at_exit[event.coord.tuple()] = (
                    None if current_weight is None else int(current_weight)
                )
                exits.append(event)

        return ReplayedChain(
            events=self.ordered(),
            weights=weights,
            quotas=quotas,
            exits=sorted(exits, key=lambda e: e.coord),
            weight_at_exit=weight_at_exit,
        )

    def to_dicts(self) -> List[Dict[str, Any]]:
        return [event.to_dict() for event in self.ordered()]
