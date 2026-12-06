"""两条实际成交分别记账并改变纸面仓位。"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from rebalance_desk.scenarios import run_alpha_main

alpha, _ = run_alpha_main()
fills = alpha["fills"]
assert [(row["side"], row["instrument_id"], row["lots"]) for row in fills] == [
    ("SELL", "NT_LONG", 1), ("BUY", "NT_SHORT", 1),
]
assert alpha["closing_positions_units"]["NT_LONG"] == 1900
assert alpha["closing_positions_units"]["NT_SHORT"] == 2100
print("The sell and buy were booked as distinct fills, each for a real paper lot.")
