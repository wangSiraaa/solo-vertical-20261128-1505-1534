from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tape_market.market import Cabinet, Lease, Market, Station, make_receipt

market = Market()
market.add_cabinet(Cabinet("cabinet", "grid"))
market.add_station(Station("keeper", "cabinet"))
lease = Lease("L1", "vocal", (0, 1), "keeper", 0, 0, 250, 24)
market.add_lease(lease)
market.advance_to(70)
receipt = make_receipt(lease, 0, 70, {0: b"one", 1: b"two"})
assert market.submit_receipt(receipt)
assert market.ledger.balance("keeper") == 24
assert market.accepted[("L1", 0)] == receipt
market.advance_to(102)
later = make_receipt(lease, 1, 102, {0: b"one", 1: b"two"})
assert market.submit_receipt(later)
assert market.ledger.balance("keeper") == 48
assert set(market.accepted) == {("L1", 0), ("L1", 1)}
print("24 + 24 tokens credited to separate lease epochs")
