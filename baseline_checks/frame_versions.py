from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from reservation.decoder import Decoder

layout = ROOT / "fixtures" / "index"
decoder = Decoder.from_fixtures(
    layout / "stream.bin", layout / "locations.csv", layout / "dictionary.json"
)
first, second = [d for d in decoder.resolved() if d.frame.type_id == 1]
assert (first.frame.loc.addr, first.frame.loc.block, first.frame.loc.tx) == ("R", 11, 0)
assert (second.frame.loc.addr, second.frame.loc.block, second.frame.loc.tx) == ("R", 11, 2)
assert (first.version_key, first.fields["owner"], first.fields["shared_visits"]) == ("v1", 2, 3)
assert (second.version_key, second.fields["owner"], second.fields["single"]) == ("v2", 1, 1)
print("same event code resolves to different chain provisions across tx index")
