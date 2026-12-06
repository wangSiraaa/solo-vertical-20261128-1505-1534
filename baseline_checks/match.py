"""两处实际模拟成交回到同一具名锁段。"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lending_desk.engine import Simulation
from lending_desk.scenarios import normal_fill_events

sim = Simulation(normal_fill_events()).run()
fills = sim.desk.fills
assert {fill.venue for fill in fills} == {"V1", "V2"}
assert {fill.lock_id for fill in fills} == {"LK-S1"}
assert {fill.commitment_id for fill in fills} == {"C-S1"}
assert sorted(fill.lots for fill in fills) == [2, 2]
print("Two venue fills trace to the same confirmed lock.")
