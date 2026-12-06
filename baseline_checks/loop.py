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
    desk = open_platform(state, "reports_2026Q3_loop.json")
    engine = desk.build_engine("2026Q3")
    source = engine.look_through("W")
    groups = engine.closed_groups()
    assert len(groups) == 1 and groups[0].member_funds == ["P", "Q"]
    assert source.unattributable == Fraction(1, 4)
    trace = engine.unknown_trace("ACCT_LOOP", "W", 76)
    assert trace.total_unknown == Fraction(19)
    assert trace.group_traces[0]["entry_channels"][0]["representative_path"] == ["W", "P"]
    print("The feeder has a separately evidenced unassigned mass of 19 out of 76.")
