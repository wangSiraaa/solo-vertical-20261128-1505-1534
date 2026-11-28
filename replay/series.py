"""Researcher logic: the continuous ("spliced") series and the roll decision.

Path A -- *spread splice*.

The researcher may only use what was published by the moment they act.  Across
a roll the near and far months are stitched together with the cross-month
spread observed on the last day a *common* quote exists::

    continuous = price(primary) + offset

When the primary switches from near to far on splice date ``s`` we set

    offset_new = offset_old - (far_s - near_s)

so the continuous level does not jump.  If a day arrives on which a roll is due
but the two months have no common settlement (only one side published), the
relabel is *delayed* -- we keep the old primary and record the delay rather
than invent a spread.  This is the "accept delaying the relabel when a common
quote is missing" branch.

The decision compares the latest continuous level with a reference level fixed
at the start of a window that spans the roll; when the point change clears the
threshold the researcher emits a conditional order that names the concrete
month (the current primary) and pins the exact observation version that
triggered it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import List, Optional, Tuple

from .model import SETTLEMENT, ConditionalOrder, Observation, OrderLeg, Side
from .published import PublishedData

D = Decimal


@dataclass(frozen=True)
class SeriesPoint:
    effective_date: date
    value: Decimal          # continuous level
    raw: Decimal            # raw settlement of the primary contract
    primary: str            # contract whose raw price was used
    offset: Decimal         # splice offset added to raw
    rolled: bool            # True iff a roll happened on this date
    spread: Optional[Decimal]   # far-near spread used at roll / last known
    source: Observation     # the observation that supplied ``raw``
    note: str = ""


@dataclass(frozen=True)
class RollDecision:
    as_of: date
    near: str
    far: str
    primary: str
    latest: SeriesPoint
    reference: SeriesPoint
    change_points: Decimal
    threshold: Decimal
    hit: bool
    rolled: bool
    roll_date: Optional[date]
    delayed_dates: Tuple[date, ...]
    series: Tuple[SeriesPoint, ...]

    @property
    def month(self) -> str:
        return self.primary

    @property
    def observation(self) -> Observation:
        """The publication that pushed the series over the line (pins version)."""
        return self.latest.source

    @property
    def observation_version(self) -> int:
        return self.latest.source.version

    @property
    def direction(self) -> Side:
        return Side.BUY if self.change_points >= 0 else Side.SELL


def continuous_series(
    published: PublishedData,
    near: str,
    far: str,
    as_of: date,
    roll_start: date,
    series_start: Optional[date] = None,
    field: str = SETTLEMENT,
) -> Tuple[List[SeriesPoint], Tuple[date, ...], Optional[date]]:
    """Build the spliced continuous series visible as of ``as_of``.

    Returns ``(points, delayed_dates, roll_date)``.
    """
    dates = sorted(
        set(published.effective_dates(near, field, as_of))
        | set(published.effective_dates(far, field, as_of))
    )
    if series_start is not None:
        dates = [d for d in dates if d >= series_start]

    points: List[SeriesPoint] = []
    delayed: List[date] = []

    primary = near
    offset = D("0")
    last_spread: Optional[Decimal] = None
    rolled = False
    roll_date: Optional[date] = None

    for d in dates:
        near_obs = published.observation_on(near, field, d, as_of)
        far_obs = published.observation_on(far, field, d, as_of)
        near_v = None if near_obs is None else near_obs.value
        far_v = None if far_obs is None else far_obs.value

        want_roll = (not rolled) and d >= roll_start

        if want_roll:
            if near_v is not None and far_v is not None:
                spread = far_v - near_v
                offset = offset - spread           # far + offset_new == near + offset_old
                primary = far
                rolled = True
                roll_date = d
                last_spread = spread
                points.append(
                    SeriesPoint(
                        effective_date=d,
                        value=far_v + offset,
                        raw=far_v,
                        primary=far,
                        offset=offset,
                        rolled=True,
                        spread=spread,
                        source=far_obs,
                        note="rolled near->far",
                    )
                )
                continue
            # No common quote on a roll-eligible day -> delay the relabel.
            delayed.append(d)
            if near_v is not None and near_obs is not None:
                points.append(
                    SeriesPoint(
                        effective_date=d,
                        value=near_v + offset,
                        raw=near_v,
                        primary=near,
                        offset=offset,
                        rolled=False,
                        spread=last_spread,
                        source=near_obs,
                        note="relabel delayed: no common quote",
                    )
                )
            # If even near is missing we simply carry a gap.
            continue

        # Not a roll day: extend with whatever the current primary shows.
        cur_obs = near_obs if primary == near else far_obs
        cur_v = near_v if primary == near else far_v
        if cur_v is not None and cur_obs is not None:
            points.append(
                SeriesPoint(
                    effective_date=d,
                    value=cur_v + offset,
                    raw=cur_v,
                    primary=primary,
                    offset=offset,
                    rolled=False,
                    spread=last_spread,
                    source=cur_obs,
                )
            )
        # primary missing today -> gap in the series (no fabricated point).

    return points, tuple(delayed), roll_date


class Researcher:
    """Point-in-time researcher that emits roll decisions / conditional orders."""

    def __init__(
        self,
        near: str,
        far: str,
        roll_start: date,
        threshold: Decimal,
        window_start: Optional[date] = None,
        requested_contracts: int = 0,
        field: str = SETTLEMENT,
    ) -> None:
        if threshold <= 0:
            raise ValueError("threshold must be positive")
        self.near = near
        self.far = far
        self.roll_start = roll_start
        self.threshold = threshold
        self.window_start = window_start
        self.requested_contracts = requested_contracts
        self.field = field

    def decide(self, published: PublishedData, as_of: date) -> RollDecision:
        points, delayed, roll_date = continuous_series(
            published,
            self.near,
            self.far,
            as_of,
            roll_start=self.roll_start,
            series_start=self.window_start,
            field=self.field,
        )
        if not points:
            raise ValueError(f"no continuous points visible as of {as_of}")

        latest = points[-1]
        # Reference: the first point inside the window (or the first point).
        reference_index = 0
        if self.window_start is not None:
            for i, p in enumerate(points):
                if p.effective_date >= self.window_start:
                    reference_index = i
                    break
        reference = points[reference_index]
        change = latest.value - reference.value
        rolled = roll_date is not None
        hit = rolled and abs(change) >= self.threshold

        return RollDecision(
            as_of=as_of,
            near=self.near,
            far=self.far,
            primary=latest.primary,
            latest=latest,
            reference=reference,
            change_points=change,
            threshold=self.threshold,
            hit=hit,
            rolled=rolled,
            roll_date=roll_date,
            delayed_dates=delayed,
            series=tuple(points),
        )

    def make_order(
        self,
        decision: RollDecision,
        order_id: str,
        requested_contracts: Optional[int] = None,
        side: Optional[Side] = None,
    ) -> ConditionalOrder:
        """Turn a threshold crossing into the desk-facing conditional order."""
        if not decision.hit:
            raise ValueError("cannot issue an order: threshold not hit")
        qty = self.requested_contracts if requested_contracts is None else requested_contracts
        return ConditionalOrder(
            order_id=order_id,
            side=side or decision.direction,
            leg=OrderLeg(month=decision.month, observation=decision.observation),
            requested_contracts=qty,
            created_as_of=decision.as_of,
            threshold=decision.threshold,
            change_points=decision.change_points,
            reference_value=decision.reference.value,
            continuous_value=decision.latest.value,
        )
