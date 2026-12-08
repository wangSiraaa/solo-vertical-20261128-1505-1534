from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from forced_exit.engine import load_workspace, run_scenario

def main():
    result = run_scenario("c1_baseline", ws=load_workspace(ROOT / "data"))
    assert result.chosen_route["unit_ids"] == ["C1-X"]
    assert result.execution["total_paid"] == 6
    assert result.execution["orders"]["C1-X"]["status"] == "WRITTEN_OFF"
    assert [row["leg_id"] for row in result.residuals] == ["C1-Y"]
    print("real six-unit simulated settlement removes X and leaves Y as a live position")

if __name__ == "__main__":
    main()
