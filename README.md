# Rollover replay: one night, twelve points, which futures order?

A small, dependency-free Python engine that reproduces the question in the
prompt:

> *The continuous chart jumped twelve points overnight — which futures order
> did the model actually send?*

It implements **both** routes the prompt offers, then handles the reviewer's
late correction and the "far ask is one lot thinner" recovery test.

## Quick start

```bash
python3 demo.py                      # the full narrative, end to end
python3 -m unittest discover -s tests -v
```

No third-party packages; Python 3.10+ (uses `Decimal`, `dataclasses`).

## The scenario

Fictional commodity **Zephyrium (ZP)**, two overlapping listed months:

| contract | role | last trading day | close cutoff |
|----------|------|------------------|--------------|
| `ZP-NOV26` | near | 2026-11-30 | 2026-11-27 |
| `ZP-DEC26` | far  | 2026-12-31 | 2026-12-30 |

Timeline (2026):

| date | event |
|------|-------|
| 11-16 … 11-20 | pre-roll; only the near series matters |
| 11-23 | roll starts, but DEC26 has **no settlement** today → relabel **delayed** |
| 11-24 | both months quote → splice near→far (no level jump) |
| 11-25 | DEC26 raw **411 → 423** (+12 overnight); spliced series **416 → 428** → **threshold hit**, order names DEC26 |
| 11-26 | execution: 27 requested → **25 lots** filled @ 425.0, **2 left** |
| 11-27 | next-day mark-to-market; late correction becomes visible |

## Design

### Point-in-time published data (`replay/published.py`)

The researcher may only see *published* data, so every observation carries two
dates:

* `effective_date` — the trading day the number describes;
* `published_at` — the calendar day it became public.

Queries are always "as of" a day: an observation is visible iff
`published_at <= as_of`. A **correction** keeps the original `effective_date`
but a later `published_at` and a higher `version`. That single rule lets us

* replay an already-sent order at its **original publication date** (correction
  still hidden), and
* run the **next day** with the correction visible.

### Route A — spliced continuous series (`replay/series.py`)

Across the roll the near and far months are stitched with the cross-month
spread observed on the last day a **common** quote exists:

```
continuous = price(primary) + offset
```

On the splice day the offset makes the continuous level *equal the near level*
(no jump). If a roll is due but one side has no settlement, the relabel is
**delayed** — we keep the old primary rather than invent a spread. The
threshold is a point-change measured over a window that spans the roll; on a
hit the model emits a conditional order that names the **concrete far month**
and pins the exact **observation version** that triggered it.

### Route B — dual-contract roll (`replay/dual.py`)

Hold both months and accumulate the price-point P&L of the real book, day by
day, against an explicit roll schedule. Each scheduled step moves holdings and
trades **both legs** at that day's book, so the transition genuinely requires
simultaneous two-leg trading. This route measures realized P&L of the lots
actually carried (size-scaled), whereas Route A measures the normalized level
change of the spliced chart — both complete the same physical roll.

### Execution desk (`replay/execution.py`)

Given the conditional order + the day's book, the desk (which alone knows
these):

* **multiplier** — cash per price point;
* **whole-lot rule** — round *down* to whole lots;
* **expiry** — no *opening* on/after the close cutoff (closing is allowed);
* **marketable limit** — a BUY will not lift above the limit;
* **book walk** — level by level.

Every shortfall is reported so the **residual exposure** is explained:
`lot_residual` (whole-lot drop) + `liquidity_residual` (book could not fill
within the limit), valued in cash at the best reachable price.

In the scenario: `27 → 25` (2 dropped by whole-lot), `25` filled @ 425.0,
`2` residual (~42,500 cash at 425.0 × 2 × 50).

### Mark-to-market, correction, restatement (`replay/mtm.py`)

Marks use the latest settlement **visible as of** the mark day. A correction
to day *D* published on *D+1* is invisible on *D* but on *D+1* it:

1. **restates** day-*D*'s mark (a prior-period P&L adjustment), and
2. changes day-*D+1*'s **variation margin**, because VM is measured from the
   now-restated prior mark.

The two effects net to the same cumulative P&L — a correction **only shifts P&L
between days**, it neither creates nor destroys it. For this book:

| | prior (11-26) | mark (11-27) | VM points | VM cash |
|---|---|---|---|---|
| stale (first print) | 425.0 | 423.0 | −50 | −2,500 |
| corrected | 419.0 | 423.0 | +100 | +5,000 |

Restatement of 11-26: `(419 − 425) × 25 = −150` pts (−7,500 cash). Check:
`−150 + 100 = −50` = the stale VM. Conserved.

## The reviewer's two exercises

**Late correction.** Re-issue the order at its original publication date
(11-25) against a store that already contains the correction: it comes out
**byte-identical** (the correction is still unpublished as of 11-25, and it
targets 11-26 anyway, after the decision). Then run 11-27 both ways — the
next-day VM moves from −2,500 to +5,000 cash.

**One fewer lot on the far ask.** Restore the original data; make the far best
ask 24 lots instead of 25. The fill report changes from *25 filled, residual 2*
to *24 filled, residual 3* (a new `liquidity_residual` of 1 — the deeper 426.0
level sits beyond the 425.0 limit and cannot replace it). Next-day MTM moves
from −2,500 to −2,400 cash (+100), because one fewer contract carries the −2
point move. The original book is never mutated.

## Layout

```
replay/
  model.py      immutable carriers (Observation, OrderBook, ConditionalOrder, ...)
  published.py  point-in-time store (as-of visibility, versions, corrections)
  series.py     Route A: spliced continuous series + researcher decisions
  dual.py       Route B: dual-contract roll schedule, two-leg trading
  execution.py  desk: multiplier, whole lots, expiry, limit, book walk, residual
  mtm.py        marking, variation margin, restatement
  session.py    orchestration (issue -> execute -> mark -> replay/correct)
  scenario.py   the concrete dataset
demo.py         narrative driver
tests/          unittest suite
```

## Invariants the tests pin down

* The correction is invisible before `published_at`; visible after.
* The splice introduces no level jump; the overnight move is exactly 12 points.
* The order names the far month and pins the triggering version.
* Whole-lot clamp, partial fill, liquidity residual, and expiry rejection.
* Stale vs corrected next-day VM, restatement, and P&L conservation.
* Route B trades both legs and fully rolls near→far.
* Reducing the far best ask by one lot changes the fill report and the
  next-day MTM exactly as described, without mutating the original book.
