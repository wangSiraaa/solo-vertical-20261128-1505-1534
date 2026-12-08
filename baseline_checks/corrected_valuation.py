from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from forced_exit.engine import load_workspace, run_scenario

def main():
    workspace = load_workspace(ROOT / "data")
    result = run_scenario("c1_price_x5", ws=workspace)
    quote = next(row for row in result.snapshot if row["instrument"] == "SYN-X")
    assert quote["net_unit"] == 5 and quote["source"] == "SOURCE_CORRECTION"
    assert workspace.price_rows["SYN-X"]["net_unit"] == 6
    assert set(result.chosen_route["unit_ids"]) == {"C1-X", "C1-Y"}
    assert result.execution["total_paid"] == 6
    print("effective corrected valuation is 5 while original remains 6 and the desk actually pays 6")

if __name__ == "__main__":
    main()
