"""反向越带使旧卖意向作废，后来复入只观察实际新买一手。"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from rebalance_desk.scenarios import run_boundary_jitter

boundary, _ = run_boundary_jitter()
episode_states = {(ep["first_direction"], ep["state"]) for ep in boundary["episodes"]}
assert ("SELL", "SUPERSEDED") in episode_states and ("BUY", "CLOSED_IN_BAND") in episode_states
assert boundary["breach_timeline"]["reentry_snapshot"] == "S-BOUND-T3"
assert [(ticket["side"], ticket["lots"]) for ticket in boundary["real_fills"]] == [("BUY", 1)]
print("The stale sell episode is superseded; only the later buy was executed.")
