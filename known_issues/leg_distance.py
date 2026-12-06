"""Regression for net mileage across distinct physical legs in a synthetic ledger."""

from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from carbonchain import BlockStore, Certifier, Label
from carbonchain.bootstrap import (
    AIRPORT, CARRIER_A, D_FIRST, FLIGHT, SEGMENT, build_calculation_demo,
)
from carbonchain.station import TRUSTEE_MODE


class LegDistanceRegression(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = temporary.name
        build_calculation_demo(self.directory)

    def issue(self):
        certifier = Certifier(self.directory)
        report = certifier.submit_merge(
            flight=FLIGHT,
            airport_id=AIRPORT,
            request_date=D_FIRST,
            mode=TRUSTEE_MODE,
        )
        public_view = certifier.query(report.report_id, requester=AIRPORT)["public"]
        return report.net_km, public_view["net_km"]

    def test_same_leg_still_unions_overlapping_reports(self):
        self.assertEqual(self.issue(), (100, 100))

    def test_independently_measured_leg_increases_signed_net_distance(self):
        store = BlockStore.load(self.directory)
        store.append_piece(
            flight=FLIGHT,
            segment="SEG-CONNECTION-2",
            start_km=0,
            end_km=40,
            label=Label.OFFICIAL,
            reporter=CARRIER_A,
            order_no="OA-CONNECTION-2",
            effective_from="2026-01-08",
            signature="training-connection-2",
        )
        self.assertEqual(
            self.issue(),
            (140, 140),
            "D3: the separately measured connection leg belongs in normal issue and readback",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
