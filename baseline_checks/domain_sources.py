from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tape_market.market import Cabinet, Lease, Market, Station

market = Market()
market.add_cabinet(Cabinet("left1", "grid-west"))
market.add_cabinet(Cabinet("left2", "grid-west"))
market.add_cabinet(Cabinet("right", "grid-east"))
for i, cab in enumerate(("left1", "left2", "right")):
    station = f"keeper-{i}"
    market.add_station(Station(station, cab))
    market.add_lease(Lease(f"lease-{i}", "thanks", (0,), station, 0, 0, 100, 9))
ids = ["lease-0", "lease-1", "lease-2"]
assert market.independent_sources(ids, set()) == 2
assert market.independent_sources(ids, {"grid-east"}) == 1
assert market.independent_sources(ids[:2], set()) == 1
print("3 custody leases span 2 independent domains; losing one leaves 1")
