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
    desk.load_accounts_file(DATA / "accounts_demo.json")
    desk.freeze_batch("2026Q1", now="2026-03-30T09:00:00")
    entry = desk.submit_subscription(
        account_id="ACCT_EMPTY", fund_id="A", period="2026Q1", amount=12,
        mapping=load_mapping(DATA / "industry_map_2026Q1.json"),
        limits=load_limits(DATA / "limits_red4.json"), handoff="batch",
        now="2026-03-30T10:00:00")
    saved = (desk.state / "orders" / f"{entry.order_no}.json").read_bytes()
    desk.freeze_batch("2026Q2", now="2026-06-30T09:00:00")
    reopened = desk.get_order(entry.subscription_no)
    assert reopened.status == "APPROVED"
    assert (desk.state / "orders" / f"{entry.order_no}.json").read_bytes() == saved
    print("The signed first-quarter paper order reopens unchanged after the next freeze.")
