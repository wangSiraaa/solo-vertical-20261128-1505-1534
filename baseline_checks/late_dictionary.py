from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from reservation.scenarios import late_dictionary_demo

result = late_dictionary_demo(ROOT / "fixtures")
prior = result["phase1_old_dictionary_only"]
after = result["phase2_v2_arrives_late"]
assert len(prior["resolved"]) == 1 and len(prior["unresolved"]) == 2
assert after["unresolved"] == [] and len(after["newly_resolved"]) == 2
assert result["tx0_frozen_unchanged"]
assert (result["tx2_now_resolved_as"], result["tx3_now_resolved_as"]) == ("v2", "v2")
print("two pending decisions resolve, earlier accepted event stays identical")
