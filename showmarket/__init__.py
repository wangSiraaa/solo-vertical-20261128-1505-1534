"""showmarket: a two-binary-condition show-preparation market.

Public surface
--------------
Outcome algebra : :mod:`showmarket.outcomes`
Event feed      : :mod:`showmarket.events`
Token ledger    : :mod:`showmarket.ledger`
Media + packages: :mod:`showmarket.media`
Film assembly   : :mod:`showmarket.render`
"""

from .outcomes import ATOMS, UNIVERSE, right_id
from .events import EventConflict, EventLog
from .ledger import Ledger, LedgerError
from .media import (
    MediaError,
    MediaLibrary,
    NotEntitled,
    Order,
    OrderError,
    PackageClosed,
    Playlist,
    deliver,
    make_order,
)

__all__ = [
    "ATOMS",
    "UNIVERSE",
    "right_id",
    "EventLog",
    "EventConflict",
    "Ledger",
    "LedgerError",
    "MediaLibrary",
    "MediaError",
    "Order",
    "OrderError",
    "PackageClosed",
    "NotEntitled",
    "Playlist",
    "make_order",
    "deliver",
]
