"""A real approved ordinary drawing matches two grid flange cells."""
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from clay_mold.core import evaluate_order, load_json

if __name__ == "__main__":
    path = ROOT / "examples" / "package.json"
    case = evaluate_order(load_json(path), "ORD-NORMAL", base_dir=path.parent)
    assert case["status"] == "ready"
    assert case["alignment"][0]["expected_rect"] == [2, 0, 2, 1]
    assert case["alignment"][0]["actual_rect"] == [2, 0, 2, 1]
    print("Normal order matches the approved drawing and flange.")
