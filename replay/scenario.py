"""Concrete fictional two-contract dataset and roll scenario.

Commodity "Zephyrium" (ticker ZP), two listed months that overlap during a
roll::

    ZP-NOV26  (near)  last trading day 2026-11-30, close cutoff 2026-11-27
    ZP-DEC26  (far)   last trading day 2026-12-31

Timeline (all 2026; business days; settlements struck at the close and acted
on after the close, so ``published_at == effective_date`` for first prints)::

    11-16 .. 11-20  pre-roll, only the near series is "the" series
    11-23           roll_start, but DEC26 settlement is NOT published today
                    -> researcher must DELAY the relabel
    11-24           both months quote -> splice near->far; offset +5.0
                    continuous = near = 416.0 (no level jump on the splice)
    11-25           DEC26 raw 411 -> 423 (+12 overnight)
                    continuous 416 -> 428 (+12 overnight, the chart jump)
                    cross-roll change vs 11-23 = +12 = threshold -> HIT
                    model emits a BUY DEC26 conditional order,
                    pinned to the version-1 DEC26 2026-11-25 settlement
    11-26           execution day: desk clamps 27 -> 25 lots, fills 25 @ 425.0
                    position: long 25 DEC26 @ 425.0 ; residual 2 (whole-lot)
    11-27           next-day mark-to-market

Splice arithmetic
-----------------
On the splice day the continuous level is *by construction* the near level
(offset = near_s - far_s), and afterwards it is ``far + offset``::

    offset          = 0 - (far_24 - near_24) = 0 - (411 - 416) = +5.0
    continuous_24   = far_24 + offset = 411 + 5 = 416.0  (== near_24)
    continuous_25   = far_25 + offset = 423 + 5 = 428.0  (+12 overnight)
    continuous_26   = far_26 + offset = 425 + 5 = 430.0
    continuous_27   = far_27 + offset = 423 + 5 = 428.0

The correction
--------------
DEC26's 2026-11-26 settlement is first published as **425.0 on 11-26**, then
corrected to **419.0** -- but the correction is only published on **11-27**
(version 2, original effective date).  Replaying the issued order as of its
original publication day (11-25) cannot see it; running 11-27 can.  The
corrected 11-26 print changes the *prior* mark used for the 11-27 variation
margin even though the 11-27 mark price itself (423.0) is unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Dict, List, Tuple

from .model import (
    OPEN_INTEREST,
    SETTLEMENT,
    BookLevel,
    ExpiryNotice,
    Observation,
    OrderBook,
)
from .published import PublishedData

D = Decimal

# -- contracts ------------------------------------------------------------
NEAR = "ZP-NOV26"
FAR = "ZP-DEC26"

# -- timeline -------------------------------------------------------------
PRE_ROLL_DAYS = [
    date(2026, 11, 16),
    date(2026, 11, 17),
    date(2026, 11, 18),
    date(2026, 11, 19),
    date(2026, 11, 20),
]
ROLL_START = date(2026, 11, 23)
SPLICE_DAY = date(2026, 11, 24)
TRIGGER_DAY = date(2026, 11, 25)
EXEC_DAY = date(2026, 11, 26)
NEXT_DAY = date(2026, 11, 27)
NEAR_LTD = date(2026, 11, 30)
TRADING_DAYS = PRE_ROLL_DAYS + [ROLL_START, SPLICE_DAY, TRIGGER_DAY, EXEC_DAY, NEXT_DAY, NEAR_LTD]

# -- settlements (effective_date -> value) --------------------------------
NEAR_SETTLE = {
    date(2026, 11, 16): D("410.0"),
    date(2026, 11, 17): D("410.5"),
    date(2026, 11, 18): D("411.0"),
    date(2026, 11, 19): D("410.0"),
    date(2026, 11, 20): D("412.0"),
    date(2026, 11, 23): D("416.0"),
    date(2026, 11, 24): D("416.0"),
    date(2026, 11, 25): D("417.0"),
    date(2026, 11, 26): D("418.0"),
    date(2026, 11, 27): D("417.5"),
    date(2026, 11, 30): D("419.0"),
}

FAR_SETTLE = {
    date(2026, 11, 16): D("405.0"),
    date(2026, 11, 17): D("405.5"),
    date(2026, 11, 18): D("406.0"),
    date(2026, 11, 19): D("405.0"),
    date(2026, 11, 20): D("407.0"),
    # 11-23: NOT published (only the near has a settlement) -> delayed relabel
    date(2026, 11, 24): D("411.0"),
    date(2026, 11, 25): D("423.0"),   # raw +12 overnight (411 -> 423)
    date(2026, 11, 26): D("425.0"),   # first print (corrected to 419.0 on 11-27)
    date(2026, 11, 27): D("423.0"),
    date(2026, 11, 30): D("424.0"),
}

# -- open interest (both sides liquid through the roll) -------------------
NEAR_OI = {
    date(2026, 11, 16): 1200, date(2026, 11, 17): 1120, date(2026, 11, 18): 1040,
    date(2026, 11, 19): 960, date(2026, 11, 20): 880, date(2026, 11, 23): 820,
    date(2026, 11, 24): 760, date(2026, 11, 25): 690, date(2026, 11, 26): 610,
    date(2026, 11, 27): 520, date(2026, 11, 30): 410,
}
FAR_OI = {
    date(2026, 11, 16): 500, date(2026, 11, 17): 560, date(2026, 11, 18): 640,
    date(2026, 11, 19): 710, date(2026, 11, 20): 790, date(2026, 11, 23): 860,
    date(2026, 11, 24): 980, date(2026, 11, 25): 1130, date(2026, 11, 26): 1290,
    date(2026, 11, 27): 1440, date(2026, 11, 30): 1610,
}

# -- desk / execution parameters -----------------------------------------
CONTRACT_SIZE = 50          # cash per price point per contract
MIN_LOT = 5                 # whole-lot restriction
LOT_STEP = 5
REQUESTED_CONTRACTS = 27    # -> clamps to 25 tradable, 2 dropped
PRICE_LIMIT = D("425.0")    # desk's marketable limit for the BUY

# -- researcher parameters -----------------------------------------------
THRESHOLD = D("12")         # cross-roll point-change threshold
WINDOW_START = ROLL_START

# -- correction -----------------------------------------------------------
CORRECTION_EFFECTIVE = date(2026, 11, 26)
CORRECTION_ORIGINAL_PUBLISHED = date(2026, 11, 26)
CORRECTION_PUBLISHED = date(2026, 11, 27)
CORRECTION_ORIGINAL = D("425.0")
CORRECTION_NEW = D("419.0")

EXPIRY_NOTICES = [
    ExpiryNotice(
        contract=NEAR,
        last_trading_day=NEAR_LTD,
        close_cutoff=date(2026, 11, 27),
    ),
    ExpiryNotice(
        contract=FAR,
        last_trading_day=date(2026, 12, 31),
        close_cutoff=date(2026, 12, 30),
    ),
]


def build_data(include_correction: bool = True) -> PublishedData:
    """Assemble the point-in-time store.

    Same-day publication is modelled as ``published_at == effective_date``.
    The correction, when included, keeps the 11-26 effective date but is
    published 11-27 at version 2.
    """
    obs: List[Observation] = []
    for eff, v in NEAR_SETTLE.items():
        obs.append(Observation(NEAR, SETTLEMENT, v, eff, eff, version=1))
    for eff, v in FAR_SETTLE.items():
        obs.append(Observation(FAR, SETTLEMENT, v, eff, eff, version=1))
    for eff, v in NEAR_OI.items():
        obs.append(Observation(NEAR, OPEN_INTEREST, D(v), eff, eff))
    for eff, v in FAR_OI.items():
        obs.append(Observation(FAR, OPEN_INTEREST, D(v), eff, eff))

    if include_correction:
        obs.append(
            Observation(
                FAR,
                SETTLEMENT,
                CORRECTION_NEW,
                CORRECTION_EFFECTIVE,
                CORRECTION_PUBLISHED,
                version=2,
                note="late settlement correction (published day+1)",
            )
        )
    return PublishedData(obs, EXPIRY_NOTICES)


def build_books() -> Dict[Tuple[str, date], OrderBook]:
    """Executable books.

    * The Path-A conditional order executes on 11-26's far book, whose best ask
      425.0 carries exactly 25 lots (enough for the whole-lot-clamped 25-lot
      order); the deeper 426.0 level sits beyond the desk's 425.0 limit.
    * The Path-B dual roll also trades on the transition days 11-24 and 11-25,
      so both legs have real two-way size there too ("both sides have
      volume" through the roll).
    """
    books: Dict[Tuple[str, date], OrderBook] = {}

    # ---- transition day 11-24: both months quoted, both sides have size ----
    books[(NEAR, SPLICE_DAY)] = OrderBook(
        contract=NEAR, trade_date=SPLICE_DAY,
        bids=[BookLevel(D("415.5"), 40), BookLevel(D("415.0"), 60)],
        asks=[BookLevel(D("416.5"), 35), BookLevel(D("417.0"), 55)],
    )
    books[(FAR, SPLICE_DAY)] = OrderBook(
        contract=FAR, trade_date=SPLICE_DAY,
        bids=[BookLevel(D("410.5"), 30), BookLevel(D("410.0"), 45)],
        asks=[BookLevel(D("411.5"), 40), BookLevel(D("412.0"), 60)],
    )

    # ---- transition day 11-25 (the +12 overnight jump) --------------------
    books[(NEAR, TRIGGER_DAY)] = OrderBook(
        contract=NEAR, trade_date=TRIGGER_DAY,
        bids=[BookLevel(D("416.5"), 30), BookLevel(D("416.0"), 50)],
        asks=[BookLevel(D("417.5"), 30), BookLevel(D("418.0"), 50)],
    )
    books[(FAR, TRIGGER_DAY)] = OrderBook(
        contract=FAR, trade_date=TRIGGER_DAY,
        bids=[BookLevel(D("422.5"), 30), BookLevel(D("422.0"), 50)],
        asks=[BookLevel(D("423.5"), 30), BookLevel(D("424.0"), 45)],
    )

    # ---- execution day 11-26 (both legs, Path A + Path B) -----------------
    books[(NEAR, EXEC_DAY)] = OrderBook(
        contract=NEAR, trade_date=EXEC_DAY,
        bids=[BookLevel(D("417.5"), 18), BookLevel(D("417.0"), 22)],
        asks=[BookLevel(D("418.5"), 15), BookLevel(D("419.0"), 20)],
    )
    books[(FAR, EXEC_DAY)] = OrderBook(
        contract=FAR, trade_date=EXEC_DAY,
        bids=[BookLevel(D("424.5"), 20), BookLevel(D("424.0"), 30)],
        asks=[BookLevel(D("425.0"), 25), BookLevel(D("426.0"), 10)],
    )
    return books


def reduced_far_book(one_less_lot: int = 1) -> OrderBook:
    """Original far 11-26 book with ``one_less_lot`` fewer contracts at best ask.

    The deeper 426.0 level is unchanged but sits beyond the 425.0 limit, so
    the missing lot cannot be replaced inside the limit -> the order becomes a
    partial fill with a liquidity residual.
    """
    return OrderBook(
        contract=FAR,
        trade_date=EXEC_DAY,
        bids=[BookLevel(D("424.5"), 20), BookLevel(D("424.0"), 30)],
        asks=[BookLevel(D("425.0"), 25 - one_less_lot), BookLevel(D("426.0"), 10)],
    )


@dataclass(frozen=True)
class Scenario:
    near: str = NEAR
    far: str = FAR
    roll_start: date = ROLL_START
    splice_day: date = SPLICE_DAY
    trigger_day: date = TRIGGER_DAY
    exec_day: date = EXEC_DAY
    next_day: date = NEXT_DAY
    threshold: Decimal = THRESHOLD
    window_start: date = WINDOW_START
    requested_contracts: int = REQUESTED_CONTRACTS
    contract_size: int = CONTRACT_SIZE
    min_lot: int = MIN_LOT
    lot_step: int = LOT_STEP
    price_limit: Decimal = PRICE_LIMIT
    correction_effective: date = CORRECTION_EFFECTIVE
    correction_published: date = CORRECTION_PUBLISHED
    trading_days: Tuple[date, ...] = tuple(TRADING_DAYS)


SCENARIO = Scenario()


# -- Path B: explicit dual-contract roll schedule -------------------------
# Carry 50 lots all-near before the roll, then step to all-far across the two
# transition days, trading BOTH legs on each step (sell near / buy far).
DUAL_START_NEAR_LOTS = 50
DUAL_START_FAR_LOTS = 0


def dual_schedule():
    """Explicit roll schedule for the dual-contract (Path B) demonstration."""
    from .dual import RollSchedule, ScheduleStep

    steps = (
        ScheduleStep(trade_date=SPLICE_DAY, near_lots=30, far_lots=20),
        ScheduleStep(trade_date=TRIGGER_DAY, near_lots=10, far_lots=40),
        ScheduleStep(trade_date=EXEC_DAY, near_lots=0, far_lots=50),
    )
    return RollSchedule(
        near=NEAR,
        far=FAR,
        start_near_lots=DUAL_START_NEAR_LOTS,
        start_far_lots=DUAL_START_FAR_LOTS,
        steps=steps,
    )
