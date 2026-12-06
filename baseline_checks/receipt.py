"""A normal cabinet handover keeps its historical receipt after revocation."""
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
        os.environ["WORKSHOP_NOW"] = "2026-12-04T09:00:00+08:00"
        ledger.init_home(home)
        inventory.ensure_slot(home, station="B", material="BOARD", slot_id="READY", date_str="2026-12-04")
        inventory.add_box(home, "READY", "BOARD-18")
        ticket = ledger.issue_credential(home, material="BOARD", deadline="2026-12-04T18:00:00+08:00",
                                         name="演练学徒")
        delivery = ledger.redeem(home, station="B", cred_path=ticket["cred_file"],
                                 box_id="BOARD-18", request_id="NORMAL-18")
        assert delivery["ok"]
        slip = delivery["receipt"]["slip_no"]
        assert ledger.receipt_query(home, slip)["receipt"]["box_id"] == "BOARD-18"
        ledger.revoke_marker(home, ticket["marker"], reason="到柜后例行撤换")
        history = ledger.receipt_query(home, slip)
        assert history["phase"] == "CONSUMED_THEN_REVOKED"
        assert history["receipt"]["box_id"] == "BOARD-18"
        print("实交 BOARD-18 已出回条；随后撤下发行标记，原回条仍按号可查。")


if __name__ == "__main__":
    run()
