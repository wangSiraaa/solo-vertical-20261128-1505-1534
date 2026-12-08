"""Exit-registry classroom package.

A dependency-free implementation of chain-ordered exit allocation, rack
redundancy checking, price optimization and two concurrency strategies.
"""

from .chain import ChainCoord, ChainEvent, ConfirmationChain
from .exits import build_exit_plan
from .optimize import optimize_recycling
from .rack import RackLedger, RackRecord, evaluate_constraints

__version__ = "1.0.0"

__all__ = [
    "ChainCoord",
    "ChainEvent",
    "ConfirmationChain",
    "build_exit_plan",
    "optimize_recycling",
    "RackLedger",
    "RackRecord",
    "evaluate_constraints",
    "__version__",
]
