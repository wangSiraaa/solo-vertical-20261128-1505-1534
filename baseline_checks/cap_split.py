from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fund_drill.allocation import allocate_calls

def main():
    result = allocate_calls(8, [
        {"member_id": "A", "weight": 1, "cap_remaining": 3},
        {"member_id": "B", "weight": 1, "cap_remaining": 9},
    ])
    issued = {row["member_id"]: row["allocated_amount"] for row in result["orders"]}
    assert issued == {"A": 3, "B": 5}
    assert result["unissued_shortfall"] == 0
    print("old cap split issues 3 and 5 without unissued shortfall")

if __name__ == "__main__":
    main()
