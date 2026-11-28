# showmarket

A small, self-contained implementation of a **show-preparation market** with
exactly **two binary conditions** (`A`, `B`), plus a media pipeline that turns a
holder's conditional position into a *playable short film*.

Everything runs on the Python standard library. The only external tool is
ImageMagick's `convert`, used to splice the film (an animated GIF). If it is
missing, the market and delivery logic still work; only rendering is skipped.

## Concepts

| Concept | Code | Meaning |
|---|---|---|
| Outcome (atom) | `outcomes.ATOMS` | One of the four fully-resolved states `(a, b)`. |
| Right | a `frozenset` of atoms | What a token entitles its holder to. |
| `right_id` | `outcomes.right_id` | Canonical, order-free name — same result set ⇒ same right. |
| Events | `events.EventLog` | Condition decisions, plus the single terminal event. |
| Ledger | `ledger.Ledger` | Account balances keyed by right. |
| Library | `media.MediaLibrary` | Segments, clips, stock, dependencies. |
| Order / package | `media.Order`, `media.deliver` | A view order in `finished` or `reservation` mode. |

### Conditional tokens

* **Mint** a collateral covering the whole universe.
* **Split** a right along `A` or `B` (in either order — the leaves agree).
* **Merge** disjoint parts that exactly cover a parent. Overlap, under-coverage
  and over-coverage are all rejected (`is_complete_partition`).
* **Transfer** any quantity of a single right — including one *intersection*
  leaf such as `A1B1` — between accounts.

Because rights are stored as atom sets, splitting `A` then `B` and splitting `B`
then `A` produce the identical four leaves, so the market recognises them as the
same rights. An overlapping pair can never merge into a "complete" partition.

### Events

The production group publishes only the **terminal event** of the question (an
atom). The media feed may also carry individual condition decisions early; both
live in one `EventLog`. Contradictions raise `EventConflict`.

### Packages (two delivery modes)

* **Finished** — a package that only opens once **both** conditions are decided
  and the order holds the realized outcome. It then ships all matching material
  for the final state at once. Early requests raise `PackageClosed`; orders that
  don't hold the realized atom raise `NotEntitled`.
* **Reservation** — ships progressively: first the material common to every
  outcome still possible for the order; variants the order does not cover are
  left in the library. Once both conditions are decided and rights are complete,
  it delivers the **same** playlist as a finished package.

### The library

Independently owns three delivery constraints:

* **clip substitution** — a segment may list a general clip that stands in for a
  missing specific one (`substituted=True`);
* **opening dependency** — a segment may `depends_on` another; if the dependency
  can't play, it and its dependents are omitted with a reason;
* **live stock** — a clip can be present only for some outcomes (`stock_atoms`).

## Run it

```bash
# market + delivery walkthrough, then splice artifacts/final_reel.gif
python3 -m showmarket.demo

# skip the ImageMagick render step
python3 -m showmarket.demo --no-render
```

Outputs:

* `artifacts/final_reel.gif` — a real animated short film assembled from the
  delivered playlist (title card → each segment → end card);
* `artifacts/final_reel.manifest.json` — the auditable shipment manifest.

## Test

```bash
python3 -m unittest discover -s tests -v
```

The suite covers the outcome algebra, splitting/merging/transfer, event
consistency, both package modes, substitution/dependency/live-stock behaviour,
the renderer's re-validation, and end-to-end brief scenarios (including
renderer tests that skip automatically if ImageMagick/DejaVu fonts are absent).

## Design notes

* **Order-free rights.** `right_id` names a set of atoms; no operation depends
  on the route used to reach it. This is what makes "the same result set = the
  same right" true by construction.
* **Strict partitions.** `is_complete_partition` requires pairwise disjointness
  and exact coverage, so an overlapping pair cannot masquerade as a split.
* **Re-validation at the receiver.** `render_film` re-checks every entry against
  the library (clip exists, in stock, dependency order) before writing a frame,
  so a tampered manifest cannot produce an unplayable reel.
* **Progressive = final at settlement.** Reservation shipping is the identity at
  full settlement; this is asserted in tests.

## Layout

```
showmarket/
  outcomes.py   outcome algebra, right ids, partition checks
  events.py     EventLog (condition decisions + terminal event)
  ledger.py     Ledger: mint / split / merge / transfer
  media.py      MediaLibrary, Order, deliver (finished & reservation)
  render.py     receiver-side film assembly (ImageMagick → GIF)
  demo.py       end-to-end walkthrough
tests/
  test_outcomes.py  test_events.py  test_ledger.py
  test_media.py     test_render.py  test_integration.py
```
