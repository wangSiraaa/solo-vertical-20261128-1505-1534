from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tape_market.market import Cabinet, Lease, Market, Station, make_receipt

market = Market(renewal_quota_per_period=60)
market.add_cabinet(Cabinet("cabinet", "grid"))
market.add_station(Station("keeper", "cabinet"))
lease = Lease("L2", "archive", (3, 4), "keeper", 0, 20, 100, 50)
market.add_lease(lease)
market.advance_to(75)
assert market.submit_receipt(make_receipt(lease, 0, 75, {3: b"three", 4: b"four"}))
renewed = market.renew_lease(lease.id, 1, 21)
assert (renewed.start_height, renewed.expiry_height, renewed.seg_indices) == (100, 200, (3, 4))
assert market.leases[lease.id].expiry_height == 75
assert market.ledger.balance("keeper") == 29
assert market.ledger.spent[-1]["amount"] == 21
print("confirmed balance funds the successor lease; original window shortens")
