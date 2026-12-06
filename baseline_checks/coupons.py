"""一笔实收只结束其具名券未来息票，未收同批与相邻券保留。"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from treasury import bonds
from treasury.db import connect
from treasury.scenario import TODAY, seed_bonds

conn = connect(":memory:")
seed_bonds(conn)
outcome = bonds.apply_redemption_receipt(conn, "CALL-2026-01", "REHEARSAL-ONE",
                                         10248, f"{TODAY}T09:00:00", ["A-1"])
assert outcome["applied"][0]["redeemed"] is True
periods = bonds.coupon_inquiry(conn, "SF26")["periods"]
future = {r["serial"]: r["coupon_status"] for r in periods[-1]["bonds"]}
assert future["A-1"] == "cancelled" and future["A-3"] == "scheduled"
assert future["A-2"] == "scheduled"
print("Only the serial with a matched cash receipt loses its future coupon.")
