"""Two real source drawings are separately aligned to their own builds."""
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from clay_mold.core import canonical_placement, evaluate_order, load_json

if __name__ == "__main__":
    path = ROOT / "examples" / "package.json"
    case = load_json(path)
    assert canonical_placement(case, "D-TOP-LEGAL") == ([2, 0], "BUILD-NORMAL-LEGAL")
    assert canonical_placement(case, "D-TOP-ALT") == ([0, 0], "BUILD-TOP-ALT")
    print("The two genuine drawings have distinct placements and build identities.")
