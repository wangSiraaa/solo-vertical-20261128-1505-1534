"""An authorized offline cabinet does one legitimate handover and synchronizes it."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from workshop import inventory, ledger
from workshop.util import Home


def run():
    with TemporaryDirectory() as scratch:
        home = Home(Path(scratch))
        os.environ["WORKSHOP_NOW"] = "2026-12-04T10:00:00+08:00"
        ledger.init_home(home)
        inventory.ensure_slot(home, station="A", material="ELEC", slot_id="READY-A", date_str="2026-12-04")
        inventory.add_box(home, "READY-A", "ELEC-1")
        ticket = ledger.issue_credential(home, material="ELEC", deadline="2026-12-04T18:00:00+08:00",
                                         name="演练来件人", bind_station="A", offline=True)
        ledger.set_link(home, "A", "offline")
        delivery = ledger.redeem(home, station="A", cred_path=ticket["cred_file"],
                                 box_id="ELEC-1", request_id="SCHEDULED-A")
        assert delivery["ok"] and delivery["mode"] == "offline"
        ledger.set_link(home, "A", "online")
        exported = ledger.sync_station(home, "A")
        assert exported["uploaded_count"] == 1 and exported["conflict_count"] == 0
        found = next(r for r in ledger.reconcile(home)["report"]["rows"] if r["marker"] == ticket["marker"])
        assert found["physical_handover_count"] == found["chain_redemption_count"] == 1
        print("站绑券由甲站合法实交，联网后一份柜面记录与一份链上消耗对齐。")


if __name__ == "__main__":
    run()
