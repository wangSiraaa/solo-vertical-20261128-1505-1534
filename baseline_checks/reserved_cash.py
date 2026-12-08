from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fund_drill.manifests import import_manifest
from fund_drill.treasury import TreasuryCabinet
from fund_drill.world import World

def main():
    world = World("LESSON-CYCLE", b"synthetic-clearing")
    world.add_member("A", "Example A", 1, 10, 0)
    world.register_event({
        "event_id": "EV-ONLY", "name": "workshop loss",
        "occurred_at": "2026-12-02T09:00:00+08:00",
        "due_at": "2026-12-02T17:00:00+08:00",
        "defaulter_id": "D", "confirmed_loss": 10,
        "defaulter_margin_amount": 0, "house_fund_amount": 0, "survivor_ids": ["A"],
    })
    order = world.calls["CALL-001-A"]
    cabinet = TreasuryCabinet("TRAINING-A", "A", "A cabinet", b"synthetic-cabinet", 10)
    cabinet.add_other_case_lock(2, "OTHER-LESSON", "2026-12-02T08:00:00+08:00", "L-OTHER")
    payments = cabinet.pay_due_calls([order], "2026-12-02", "2026-12-02T10:00:00+08:00")
    manifest = cabinet.build_manifest("LESSON-CYCLE", "2026-12-02", "2026-12-02T17:00:00+08:00", "DAILY-ONE")
    import_manifest(world, manifest, b"synthetic-cabinet")
    assert payments[0]["amount"] == order["paid_confirmed"] == 8
    assert cabinet.cash_on_hand == cabinet.active_lock_total() == 2
    print("old confirmed payment is 8 and later spending cannot use the 2 already locked")

if __name__ == "__main__":
    main()
