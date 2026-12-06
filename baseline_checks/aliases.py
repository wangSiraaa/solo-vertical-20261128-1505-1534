"""两入口指向同一供给批，同时保留各自锁定和收回。"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lending_desk.engine import Simulation
from lending_desk.model import T
from lending_desk.scenarios import ledger_events

sim = Simulation(ledger_events()).run()
batch = sim.room.batches["B-LED-600000"]
assert batch.aliases == {"L1-A", "L1-B"} and batch.confirmed_lots == 6
assert [(u.before, u.after) for u in batch.updates] == [(0, 3), (3, 6)]
left = sim.room.commitment_view("C-LED-A", T("10:00"))
assert (left.locked_lots, left.recalled_lots, left.available_lots) == (3, 1, 2)
print("Two source aliases share one batch without mixing their lock and recalls.")
