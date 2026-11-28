"""End-to-end demo of the two-binary-condition show market.

Run ``python -m showmarket.demo`` to:
  * split a collateral A-then-B and B-then-A and show the rights agree;
  * transfer a single "intersection" position and show what the seller can
    still claim versus what the buyer claims;
  * merge a genuine partition and reject an overlapping one;
  * build a media library and both package modes, settle the show, and show
    both orders deliver the same full playlist;
  * splice a real short film and print where it landed.

A ``--no-render`` flag skips the ImageMagick step (useful in CI).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .events import EventLog
from .ledger import Ledger, LedgerError
from .media import (
    MediaLibrary,
    NotEntitled,
    PackageClosed,
    deliver,
    make_order,
)
from .outcomes import ATOMS, UNIVERSE, project, right_id


def _hr(title: str) -> None:
    print("\n" + "=" * 68)
    print(title)
    print("=" * 68)


def _owned_atoms(ledger: Ledger, account: str) -> set:
    """All atoms covered by an account's positive positions."""
    out: set = set()
    for right, qty in ledger.positions(account).items():
        if qty > 0:
            out |= set(right)
    return out


def build_library() -> MediaLibrary:
    """A small library with substitution, an opening dependency, and live stock."""
    lib = MediaLibrary()

    # Opening: two variants (A=1 is the "special" opening).  Everything else
    # depends on the opening segment.
    lib.add_segment("open", role="opening", applies_to=UNIVERSE)
    lib.add_clip("open", "open_A1", "opening/a1", variant_atoms=project(UNIVERSE, "A", 1))
    lib.add_clip("open", "open_A0", "opening/a0", variant_atoms=project(UNIVERSE, "A", 0))

    # Main feature: fully per-outcome variants, depends on the opening.
    lib.add_segment("main", role="main", depends_on="open")
    for a, b in ATOMS:
        lib.add_clip(
            "main",
            f"main_A{a}B{b}",
            f"feature/a{a}b{b}",
            variant_atoms=frozenset({(a, b)}),
        )

    # A general "safety" clip for the finale covering every outcome.  The
    # per-outcome finale clips are more specific and preferred when stocked.
    lib.add_segment("finale", role="main", depends_on="open")
    lib.add_clip("finale", "finale_any", "finale/general", variant_atoms=UNIVERSE)
    for a, b in ATOMS:
        lib.add_clip(
            "finale",
            f"finale_A{a}B{b}",
            f"finale/a{a}b{a}",
            variant_atoms=frozenset({(a, b)}),
        )

    # Credits with live stock: the on-site copy is preferred when present, and
    # it is only on hand if A=1; otherwise the taped copy substitutes.
    lib.add_segment("credits", role="credits", depends_on="open")
    lib.add_clip(
        "credits",
        "credits_live",
        "credits/live-on-site",
        variant_atoms=UNIVERSE,
        stock_atoms=project(UNIVERSE, "A", 1),
    )
    lib.add_clip("credits", "credits_taped", "credits/taped", variant_atoms=UNIVERSE)
    return lib


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--no-render", action="store_true", help="skip GIF rendering")
    ap.add_argument(
        "--artifacts",
        default="artifacts",
        help="directory for the rendered film + manifest",
    )
    args = ap.parse_args(argv)

    ledger = Ledger()
    events = EventLog()
    lib = build_library()

    # ---- 1. split order is irrelevant ----------------------------------
    _hr("1. SPLIT A-THEN-B vs B-THEN-A (same rights)")
    ledger.mint("producer", 1)
    ab = ledger.split("producer", UNIVERSE, "A")
    for p in ab:
        ledger.split("producer", p, "B")
    holdings_ab = ledger.holdings("producer")
    print("producer after A then B:", holdings_ab)

    ledger2 = Ledger()
    ledger2.mint("producer", 1)
    ba = ledger2.split("producer", UNIVERSE, "B")
    for p in ba:
        ledger2.split("producer", p, "A")
    holdings_ba = ledger2.holdings("producer")
    print("producer after B then A:", holdings_ba)
    assert holdings_ab == holdings_ba, "split order changed the rights!"
    print("=> identical rights regardless of split order")

    # ---- 2. transfer one intersection position -------------------------
    _hr("2. TRANSFER A SINGLE INTERSECTION POSITION")
    # Merge the A=1 halves back into the A=1 block, then split it along B and
    # sell just the A1B1 leaf (a single "intersection" position).
    ledger.merge(
        "producer",
        [frozenset({(1, 0)}), frozenset({(1, 1)})],
        project(UNIVERSE, "A", 1),
    )
    ledger.split("producer", project(UNIVERSE, "A", 1), "B")
    print("producer holdings:", ledger.holdings("producer"))
    intersection = frozenset({(1, 1)})
    ledger.transfer("producer", "exhibitor", intersection, 1)
    print("after transferring", right_id(intersection))
    print("  producer now holds:", ledger.holdings("producer"))
    print("  exhibitor now holds:", ledger.holdings("exhibitor"))
    print("  producer can still claim shots:", sorted(lib.claimable(_owned_atoms(ledger, "producer"))))
    print("  exhibitor can claim shots:", sorted(lib.claimable(_owned_atoms(ledger, "exhibitor"))))

    # Restore the position: buy the A1B1 leaf back and merge it with the A1B0
    # leaf to reconstruct the A=1 block.
    ledger.transfer("exhibitor", "producer", intersection, 1)
    ledger.merge(
        "producer",
        [frozenset({(1, 0)}), frozenset({(1, 1)})],
        project(UNIVERSE, "A", 1),
    )
    print("  restored producer holdings:", ledger.holdings("producer"))
    assert ledger.holdings("producer") == {"A0B0": 1, "A0B1": 1, "A1B0|A1B1": 1}

    # ---- 3. overlapping sets cannot pose as a partition ----------------
    _hr("3. MERGE: TRUE PARTITION OK, OVERLAP REJECTED")
    ok = Ledger()
    ok.mint("x", 1)
    ok.split("x", UNIVERSE, "A")
    ok.split("x", project(UNIVERSE, "A", 0), "B")
    ok.merge("x", [frozenset({(0, 0)}), frozenset({(0, 1)})], project(UNIVERSE, "A", 0))
    print("merged a true A=0 partition -> ", ok.holdings("x"))

    # Under-coverage: the parts do not cover the claimed parent.
    bad = Ledger()
    bad.mint("y", 1)
    bad.split("y", UNIVERSE, "B")
    bad.split("y", project(UNIVERSE, "B", 1), "A")
    try:
        bad.merge("y", [frozenset({(0, 1)})], project(UNIVERSE, "B", 1))
        print("ERROR: under-coverage accepted")
    except LedgerError as e:
        print("rejected under-coverage:", e)

    # Genuine overlap: two parts share the atom (1,1).
    bad2 = Ledger()
    bad2.mint("z", 1)
    bad2.split("z", UNIVERSE, "B")
    bad2.split("z", project(UNIVERSE, "B", 1), "A")
    try:
        bad2.merge(
            "z",
            [frozenset({(1, 1), (0, 1)}), frozenset({(1, 1)})],
            project(UNIVERSE, "B", 1),
        )
        print("ERROR: overlap accepted")
    except LedgerError as e:
        print("rejected overlap:", e)

    # ---- 4. two package modes, both settle to the same reel ------------
    _hr("4. FINISHED vs RESERVATION PACKAGES")
    # Give the exhibitor the full universe for a finished order and a partial
    # position for a reservation order (to show progressive shipping).
    full_order = make_order("ORD-FIN", "exhibitor-full", "finished", UNIVERSE)
    reserve_order = make_order(
        "ORD-RES", "exhibitor-res", "reservation", frozenset({(1, 0), (1, 1)})
    )

    # Early feed: A decided = 1, B still open.
    events.decide("A", 1)
    print("events decided:", events.decided, "possible:", sorted(events.possible()))

    try:
        deliver(lib, full_order, events)
        print("ERROR: finished opened early")
    except PackageClosed as e:
        print("finished package correctly closed early:", e)

    res_early = deliver(lib, reserve_order, events)
    print("reservation early playlist:")
    for e in res_early.entries:
        print(f"   - {e.segment_id:8s} {e.clip_id:14s} sub={e.substituted}")
    print("   omissions:", [(o.segment_id, o.reason) for o in res_early.omissions])
    print("   NOTE: B-specific material not yet shipped (variants left in library).")

    # Terminal event: both conditions decided.
    final = (1, 1)
    events.resolve(final)
    print("\nterminal event published:", events.final, "settled:", events.settled)

    fin_play = deliver(lib, full_order, events)
    res_final = deliver(lib, reserve_order, events)
    print("finished final clips:", fin_play.clip_ids)
    print("reservation final clips:", res_final.clip_ids)
    assert fin_play.clip_ids == res_final.clip_ids, "modes disagree at settlement!"
    print("=> both modes deliver the same full playlist once settled")

    # An order holding only the realized atom also plays.
    atom_order = make_order("ORD-ATOM", "exhibitor-atom", "finished", frozenset({(1, 1)}))
    atom_play = deliver(lib, atom_order, events)
    print("single-atom order clips:", atom_play.clip_ids)

    # An order not holding the realized atom cannot play.
    wrong = make_order("ORD-WRONG", "x", "finished", frozenset({(0, 0)}))
    try:
        deliver(lib, wrong, events)
        print("ERROR: wrong outcome played")
    except NotEntitled as e:
        print("wrong-outcome order refused:", e)

    # ---- 5. live stock substitution -----------------------------------
    _hr("5. LIVE STOCK + SUBSTITUTION")
    # credits_live is preferred and exists only when A=1; for A=0 coverage it is
    # not stocked and credits_taped substitutes, so the segment still plays.
    pl_a1 = lib.plan({(1, 0)}, mode="finished")
    c1 = next(e for e in pl_a1.entries if e.segment_id == "credits")
    print(f"For outcome A1B0 credits uses {c1.clip_id} (substituted={c1.substituted})")
    pl_a0 = lib.plan({(0, 0)}, mode="finished")
    c0 = next(e for e in pl_a0.entries if e.segment_id == "credits")
    print(f"For outcome A0B0 credits uses {c0.clip_id} (substituted={c0.substituted})")

    # Now knock out the specific finale clip for the realized outcome and show
    # the general safety clip substitutes while the rest of the reel survives.
    lib.set_stock("finale_A1B1", False)
    pl_sub = lib.plan({(1, 1)}, mode="finished")
    fin = next(e for e in pl_sub.entries if e.segment_id == "finale")
    print(f"finale after knockout uses {fin.clip_id} (substituted={fin.substituted})")

    # And knock out the opening -> dependency cascade removes main/finale/credits,
    # demonstrating the opening dependency.  (The opening segment itself stays
    # in the reel only if a stocked clip still covers the shipment.)
    lib.set_stock("open_A1", False)
    pl_dep = lib.plan({(1, 1)}, mode="finished")
    print("after opening knockout, included:", [e.segment_id for e in pl_dep.entries])
    print("   omissions:", [(o.segment_id, o.reason) for o in pl_dep.omissions])
    assert "main" not in [e.segment_id for e in pl_dep.entries]
    assert all(o.segment_id != "main" or "dependency" in o.reason for o in pl_dep.omissions)

    # ---- 6. render the short film -------------------------------------
    if not args.no_render:
        _hr("6. SPLICE THE SHORT FILM")
        from .render import render_film

        # restore stock for a good final print
        lib.set_stock("open_A1", True)
        lib.set_stock("finale_A1B1", True)
        out = Path(args.artifacts) / "final_reel.gif"
        man = Path(args.artifacts) / "final_reel.manifest.json"
        manifest = render_film(
            lib,
            fin_play,
            out,
            subtitle="A1 B1 · terminal outcome",
            final_label="A1B1",
            manifest_path=man,
        )
        print("wrote film:", out)
        print("wrote manifest:", man)
        print("segments in film:", [e["segment"] for e in manifest["entries"]])

        # Also render the early *reservation* shipment (A decided, B open) to
        # show progressive delivery: common material now, variants held back.
        res_out = Path(args.artifacts) / "reservation_reel.gif"
        res_man = Path(args.artifacts) / "reservation_reel.manifest.json"
        res_manifest = render_film(
            lib,
            res_early,
            res_out,
            subtitle="A1 · reservation, B still open",
            final_label="A1 (partial)",
            manifest_path=res_man,
        )
        print("wrote film:", res_out)
        print("wrote manifest:", res_man)
        print("reservation early segments:", [e["segment"] for e in res_manifest["entries"]])
    else:
        print("\n(skipping render: --no-render)")

    print("\nDONE.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
