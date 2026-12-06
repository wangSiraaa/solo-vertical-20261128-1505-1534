"""An admissible later vote only extends an eligible scope."""
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from renovote.late import run_late_branch
from renovote.repository import DEFAULT_DATA_DIR

if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="renovote-revision-") as tmp:
        result = run_late_branch(DEFAULT_DATA_DIR, Path(tmp))
    old = result["before_import"]["generic_tally"]
    new = result["after_import"]["generic_tally"]
    assert old["matched_ballot_ids"] == ["V08", "V09", "V10", "V11"]
    assert new["matched_ballot_ids"] == [*old["matched_ballot_ids"], "V21"]
    print("Later lawful vote V21 extends the new branch; pinned votes remain with their revision.")
