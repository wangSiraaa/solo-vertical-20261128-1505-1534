from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from reservation.decoder import Decoder
from reservation.normalize import normalise

layout = ROOT / "fixtures" / "index"
decoder = Decoder.from_fixtures(
    layout / "stream.bin", layout / "locations.csv", layout / "dictionary.json"
)
by_owner = normalise(decoder.decisions).entitlements
old = by_owner[2]
new = by_owner[1]
assert (old.visits, old.extended_expiry, old.reschedule_credits) == (3, 12, 1)
assert (new.visits, new.valid_through, new.reschedule_credits) == (1, 7, 0)
assert sorted(x.as_dict()["tx"] for x in old.sources) == [0, 3]
assert [x.as_dict()["tx"] for x in new.sources] == [2]
print("owner 2 owns both old visits and later credit; owner 1 holds one visit")
