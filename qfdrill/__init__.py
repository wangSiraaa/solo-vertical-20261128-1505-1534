"""离线公共物品筹资演练：二次方配捐 × 金库 × 巡回放映车队。

所有金额以微单位整数结算（1 货币单位 = 1_000_000 micro），全程可复算。
"""

from .units import UM, fmt, to_micro
from .qf import (
    Ledger,
    Donation,
    Allocation,
    Budget,
    allocate,
    compute_budgets,
    project_demand,
)
from .fleet import Venue, Itinerary, schedule
from .treasury import Treasury, TreasuryResult
from .scenario import run, build_venues, build_ledger, POOL, CUTOFF, RESERVE_CAP

__all__ = [
    "UM", "fmt", "to_micro",
    "Ledger", "Donation", "Allocation", "Budget",
    "allocate", "compute_budgets", "project_demand",
    "Venue", "Itinerary", "schedule",
    "Treasury", "TreasuryResult",
    "run", "build_venues", "build_ledger", "POOL", "CUTOFF", "RESERVE_CAP",
]
