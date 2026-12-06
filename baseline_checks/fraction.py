import sys
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from paperfund.loaders import load_limits, load_mapping, load_package
from paperfund.platform import Platform

DATA = ROOT / "data"


def open_platform(state_dir, *reports):
    desk = Platform(state_dir)
    for report in reports:
        desk.ingest_package(load_package(DATA / report))
    return desk


with TemporaryDirectory() as state:
    desk = open_platform(state, "reports_2026Q1_ten.json", "reports_2026Q2_change.json")
    first = desk.build_engine("2026Q1").look_through("A")
    second = desk.build_engine("2026Q2").look_through("A")
    assert first.terminal_fractions["STK_RED"] == Fraction(1, 3)
    assert second.terminal_fractions["STK_RED"] == Fraction(1, 2)
    assert first.check_sums_to_one() and second.check_sums_to_one()
    print("The same fund carries a different known red exposure in each quarter.")
