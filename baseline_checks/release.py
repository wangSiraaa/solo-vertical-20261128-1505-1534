"""撤单只释放未成交部分，成交仍占原来源。"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lending_desk.engine import Auditor, Simulation
from lending_desk.model import OrderStatus, T
from lending_desk.scenarios import venue_removed_events

sim = Simulation(venue_removed_events()).run()
first = next(o for o in sim.desk.orders.values() if o.created_ts == T("10:01"))
assert (first.filled, first.remaining, first.status) == (2, 4, OrderStatus.CANCELLED)
row = next(x for x in Auditor.source_report(sim, sim.end_ts)["locks"] if x["lock_id"] == "LK-S4")
assert row["released_lots"] == 4 and row["no_double_support"]
print("Only the unfilled quantity was released after cancellation.")
