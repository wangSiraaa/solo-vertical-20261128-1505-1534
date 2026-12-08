from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from forced_exit.engine import load_workspace, run_scenario

def main():
    result = run_scenario("c1_pledge_new_custodian", ws=load_workspace(ROOT / "data"))
    assert result.execution["total_paid"] == 4
    assert result.execution["open_shortfall_amount"] == 2
    assert "C1-X" in {row["leg_id"] for row in result.residuals}
    print("a pledge keeps X in the old account; only 4 was paid against 6 due")

if __name__ == "__main__":
    main()
