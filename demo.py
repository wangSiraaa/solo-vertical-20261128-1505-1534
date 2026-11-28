#!/usr/bin/env python3
"""Narrative driver for the rollover replay engine.

Run::

    python3 demo.py

It walks the whole story end to end:

1. Path A -- the spliced continuous chart, the delayed relabel, and the +12
   overnight jump that triggers a conditional order naming the far month.
2. Execution -- whole-lot clamp, book walk, and the residual (exposure left).
3. Next-day mark-to-market.
4. Path B -- the dual-contract roll, trading both legs through the transition.
5. The late settlement correction -- replay the order at its original
   publication date, then run the next day stale vs. corrected.
6. The "one fewer lot" book change -- fill report and MTM impact.
"""

from __future__ import annotations

from decimal import Decimal

from replay import mtm, scenario as S, session

D = Decimal


def rule(title: str) -> None:
    print()
    print("=" * 74)
    print(title)
    print("=" * 74)


def fmt(x):
    if x is None:
        return "   -  "
    return f"{x:>8}"


def main() -> None:
    data_c = S.build_data(include_correction=True)
    data_s = S.build_data(include_correction=False)
    books = S.build_books()
    sc = S.SCENARIO

    # ---------------------------------------------------------------- Path A
    rule("1. PATH A - spliced continuous series (point-in-time)")
    print(f"threshold = {sc.threshold} points across the roll; "
          f"window starts {sc.window_start}")
    print()
    print(f"{'date':<12}{'primary':<10}{'raw':>8}{'offset':>8}{'cont':>8}  note")
    from replay.series import continuous_series

    pts, delayed, roll_date = continuous_series(
        data_c, sc.near, sc.far, sc.trigger_day, sc.roll_start, sc.window_start
    )
    for p in pts:
        print(f"{p.effective_date.isoformat():<12}{p.primary:<10}"
              f"{fmt(p.raw)}{fmt(p.offset)}{fmt(p.value)}  {p.note}")
    print()
    print(f"delayed relabels: {[d.isoformat() for d in delayed]}")
    print(f"roll completed:   {roll_date}")

    # --------------------------------------------------------- decision/order
    rule("2. CONDITIONAL ORDER emitted on the threshold hit")
    res = session.issue(data_c, sc, sc.trigger_day)
    dec, order = res.decision, res.order
    print(f"as of {dec.as_of}: change = {dec.change_points} points "
          f"(reference {dec.reference.value} -> {dec.latest.value}), hit={dec.hit}")
    print(f"model names month : {order.month}  (the far month, not the near)")
    print(f"side              : {order.side.value}")
    print(f"pinned observation: {order.leg.observation.contract} "
          f"{order.leg.observation.effective_date} = {order.leg.observation.value} "
          f"(version {order.leg.observation.version}, published "
          f"{order.leg.observation.published_at})")
    print(f"requested size    : {order.requested_contracts} contracts "
          f"(desk owns multiplier / lots)")

    # -------------------------------------------------------------- execution
    rule("3. EXECUTION DESK -> position, and the exposure left over")
    fr = session.full_path_a(data_c, sc, books)
    rep = fr.report
    print(f"{sc.exec_day} book on {sc.far}:")
    for lvl in books[(sc.far, sc.exec_day)].asks:
        print(f"    ask {lvl.price} x {lvl.qty}")
    for lvl in books[(sc.far, sc.exec_day)].bids:
        print(f"    bid {lvl.price} x {lvl.qty}")
    print()
    print(f"status            : {rep.status.value}  ({rep.reason})")
    print(f"whole-lot clamp   : {sc.requested_contracts} requested -> "
          f"{rep.lot_clamped_contracts} tradable (dropped {rep.lot_residual})")
    print(f"filled            : {rep.filled_contracts} @ {rep.vwap} "
          f"(multiplier {sc.contract_size})")
    print(f"residual exposure : {rep.residual_contracts} contracts "
          f"~ {rep.residual_notional:.2f} cash ({rep.liquidity_residual} liquidity, "
          f"{rep.lot_residual} whole-lot)")

    # ------------------------------------------------------------------- MTM
    rule("4. NEXT-DAY MARK-TO-MARKET (corrected store)")
    nxt = fr.next
    since = mtm.mark_to_market(data_c, [fr.position], sc.next_day, sc.contract_size)
    print(f"position          : {fr.position.signed_contracts} {fr.position.contract} "
          f"@ {fr.position.avg_price}")
    print(f"prior mark (11-26): {nxt.prior_mark}  (restated by the correction)")
    print(f"mark (11-27)      : {nxt.mark}")
    print(f"day-2 variation   : {nxt.vm.total_points} points = "
          f"{nxt.vm.total_cash:.2f} cash  (mark vs restated prior)")
    print(f"since inception   : {since.total_points} points = "
          f"{since.total_cash:.2f} cash  (mark vs entry {fr.position.avg_price})")
    print("  note: day-1 restatement is -150 pts (-7500 cash); day-2 +100 pts")
    print("        (+5000 cash); net vs entry -50 pts (-2500 cash).")

    # ---------------------------------------------------------------- Path B
    rule("5. PATH B - dual-contract roll (both legs traded through transition)")
    pb = session.path_b(data_c, sc, books, S.dual_schedule())
    print(f"{'date':<12}{'near':>6}{'far':>6}{'Nchg':>8}{'Fchg':>8}"
          f"{'day':>8}{'cum':>9}")
    for d in pb.daily:
        print(f"{d.effective_date.isoformat():<12}{d.near_lots:>6}{d.far_lots:>6}"
              f"{fmt(d.near_change)}{fmt(d.far_change)}{fmt(d.day_points)}"
              f"{fmt(d.cum_points)}")
    print()
    print("leg trades (both legs on each transition day):")
    for t in pb.leg_trades:
        print(f"  {t.trade_date} {t.side.value:<4} {t.contract:<10} "
              f"{t.lots:>3} lots -> {t.report.status.value:<9} "
              f"filled {t.report.filled_contracts} @ {t.report.vwap}")
    print()
    print(f"accumulated points: {pb.total_points}  = {pb.total_cash:.2f} cash")
    print(f"final holdings    : near {pb.final_near}, far {pb.final_far}  "
          f"(both-legs-traded={pb.both_legs_traded()})")

    # ------------------------------------------------------ correction replay
    rule("6. LATE SETTLEMENT CORRECTION - replay then next day")
    cr = session.replay_and_correct(sc, data_c, data_s, books)
    print(f"original order (as sent {cr.issue_as_of}): {cr.original_order.month} "
          f"{cr.original_order.side.value}, pinned "
          f"{cr.original_order.leg.observation.effective_date} "
          f"= {cr.original_order.leg.observation.value} "
          f"v{cr.original_order.observation_version}")
    print(f"replayed at original publication date identical? {cr.replay_identical}")
    print()
    print("next day (11-27) variation margin:")
    print(f"  {'scenario':<22}{'prior(11-26)':>14}{'mark(11-27)':>14}"
          f"{'VM pts':>9}{'VM cash':>10}")
    for label, nd in (("stale (no correction)", cr.stale_next),
                      ("corrected", cr.corrected_next)):
        print(f"  {label:<22}{fmt(nd.prior_mark):>14}{fmt(nd.mark):>14}"
              f"{fmt(nd.vm.total_points):>9}{fmt(nd.vm.total_cash):>10}")
    print()
    print(f"next-day effect   : VM moves by {cr.vm_shift_points} points "
          f"= {cr.vm_shift_cash:.2f} cash")
    print(f"restatement line  : {cr.restatement.old_value} -> "
          f"{cr.restatement.new_value} on {cr.restatement.signed_contracts} lots "
          f"= {cr.restatement.price_points} points "
          f"({cr.restatement.cash:.2f} cash)")
    print("conservation      : restatement + corrected VM == stale VM "
          f"({cr.restatement.price_points + cr.corrected_next.vm.total_points} "
          f"== {cr.stale_next.vm.total_points})")

    # ------------------------------------------------------ one-fewer-lot book
    rule("7. RECOVERY TEST - far ask one lot thinner")
    full = session.full_path_a(data_s, sc, books,
                               book_override=books[(sc.far, sc.exec_day)])
    red = session.full_path_a(data_s, sc, books,
                              book_override=S.reduced_far_book(1))
    print(f"{'book':<22}{'filled':>8}{'vwap':>8}{'lot_res':>9}"
          f"{'liq_res':>9}{'resid':>7}{'VM pts':>9}{'VM cash':>10}")
    for label, fr2 in (("full (25 @ ask)", full), ("one lot thin (24)", red)):
        r2 = fr2.report
        print(f"{label:<22}{r2.filled_contracts:>8}{fmt(r2.vwap):>8}"
              f"{r2.lot_residual:>9}{r2.liquidity_residual:>9}"
              f"{r2.residual_contracts:>7}{fmt(fr2.next.vm.total_points):>9}"
              f"{fmt(fr2.next.vm.total_cash):>10}")
    print()
    print(f"fill report change : {full.report.filled_contracts} -> "
          f"{red.report.filled_contracts} filled; residual "
          f"{full.report.residual_contracts} -> {red.report.residual_contracts}")
    print(f"next-day MTM change: {full.next.vm.total_cash:.2f} -> "
          f"{red.next.vm.total_cash:.2f} (delta "
          f"{red.next.vm.total_cash - full.next.vm.total_cash:+.2f})")

    # Restore original book and confirm the driver is side-effect free.
    rule("8. RESTORE ORIGINAL BOOK")
    restored = S.build_books()[(sc.far, sc.exec_day)]
    print(f"far book restored: {[(str(l.price), l.qty) for l in restored.asks]}")
    print("(build_books() returns fresh objects each call; reduced_far_book() "
          "never mutates the original.)")


if __name__ == "__main__":
    main()
