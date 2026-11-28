"""Point-in-time store for *published* research data.

The store models the only thing the researcher is allowed to see:

* settlement prices,
* open interest,
* expiry notices,

each tagged with the day it *became public* (``published_at``) as well as the
trading day it describes (``effective_date``).  Queries are always made
"as of" a day: an observation is visible iff ``published_at <= as_of``.

A settlement *correction* keeps the original ``effective_date`` but carries a
later ``published_at`` and a higher ``version``.  This is exactly what lets us

* replay an already-issued order under the original publication date (the
  correction is not yet visible), and
* run the *next* day with the correction visible.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Dict, Iterable, List, Optional, Tuple

from .model import ExpiryNotice, Observation


class PublishedData:
    def __init__(
        self,
        observations: Iterable[Observation] = (),
        expiry_notices: Iterable[ExpiryNotice] = (),
    ) -> None:
        # Index by (contract, field, effective_date) so we can pick the right
        # version quickly.
        self._obs: Dict[Tuple[str, str, date], List[Observation]] = {}
        for o in observations:
            self._obs.setdefault((o.contract, o.field, o.effective_date), []).append(o)
        for bucket in self._obs.values():
            bucket.sort(key=lambda o: (o.version, o.published_at))
        self._expiry: Dict[str, ExpiryNotice] = {n.contract: n for n in expiry_notices}

    # -- writes ----------------------------------------------------------
    def add(self, observation: Observation) -> None:
        """Add a newly published observation (e.g. a late correction)."""
        bucket = self._obs.setdefault(
            (observation.contract, observation.field, observation.effective_date), []
        )
        bucket.append(observation)
        bucket.sort(key=lambda o: (o.version, o.published_at))

    # -- expiry notices (known ahead of time) ----------------------------
    def expiry(self, contract: str) -> Optional[ExpiryNotice]:
        return self._expiry.get(contract)

    # -- point-in-time reads --------------------------------------------
    def _visible(
        self,
        contract: str,
        field: str,
        effective_date: date,
        as_of: date,
        include_corrections: bool,
    ) -> Optional[Observation]:
        bucket = self._obs.get((contract, field, effective_date))
        if not bucket:
            return None
        visible = [o for o in bucket if o.published_at <= as_of]
        if not visible:
            return None
        if not include_corrections:
            # Only the first-published version counts (counterfactual world).
            return visible[0]
        # Highest version visible as of the query date.
        return max(visible, key=lambda o: (o.version, o.published_at))

    def value_on(
        self,
        contract: str,
        field: str,
        effective_date: date,
        as_of: date,
        include_corrections: bool = True,
    ) -> Optional[Decimal]:
        """The value that describes ``effective_date`` and is known by ``as_of``."""
        o = self._visible(contract, field, effective_date, as_of, include_corrections)
        return None if o is None else o.value

    def observation_on(
        self,
        contract: str,
        field: str,
        effective_date: date,
        as_of: date,
        include_corrections: bool = True,
    ) -> Optional[Observation]:
        return self._visible(contract, field, effective_date, as_of, include_corrections)

    def effective_dates(self, contract: str, field: str, as_of: date) -> List[date]:
        """Effective dates for which *something* is published by ``as_of``."""
        out = set()
        for (c, f, eff), bucket in self._obs.items():
            if c == contract and f == field and any(o.published_at <= as_of for o in bucket):
                out.add(eff)
        return sorted(out)

    def have_common_quote(self, c1: str, c2: str, field: str, effective_date: date, as_of: date) -> bool:
        return (
            self.value_on(c1, field, effective_date, as_of) is not None
            and self.value_on(c2, field, effective_date, as_of) is not None
        )

    def snapshot(self, as_of: date, contracts: Iterable[str], field: str = "settlement") -> Dict[str, Optional[Decimal]]:
        """Latest visible value per contract as of ``as_of``."""
        out: Dict[str, Optional[Decimal]] = {}
        for c in contracts:
            dates = self.effective_dates(c, field, as_of)
            if not dates:
                out[c] = None
            else:
                out[c] = self.value_on(c, field, dates[-1], as_of)
        return out

    # -- introspection ---------------------------------------------------
    def all_versions(self, contract: str, field: str, effective_date: date) -> List[Observation]:
        return list(self._obs.get((contract, field, effective_date), []))
