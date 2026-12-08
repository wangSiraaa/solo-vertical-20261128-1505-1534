from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fund_drill.allocation import waterfall

def main():
    result = waterfall(17, 2, 3, [
        {"member_id": "A", "balance": 5},
        {"member_id": "B", "balance": 3},
    ])
    used = {row["member_id"]: row["consumed"] for row in result["prepay_layer"]["shares"]}
    assert used == {"A": 5, "B": 3}
    assert result["defaulter_margin"]["applied"] == 2
    assert result["clearing_house_special_fund"]["applied"] == 3
    assert result["assessment_gap"] == 4
    print("old waterfall posts 5 and 3 in member capital, with loss 4 remaining")

if __name__ == "__main__":
    main()
