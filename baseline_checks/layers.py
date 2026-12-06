"""Missing independent drawing blocks its own order only."""
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from clay_mold.core import evaluate_order, load_json

if __name__ == "__main__":
    path = ROOT / "examples" / "package.json"
    case = load_json(path)
    missing = evaluate_order(case, "ORD-MISSING", base_dir=path.parent)
    usable = evaluate_order(case, "ORD-NORMAL", base_dir=path.parent)
    assert missing["status"] == "blocked"
    assert "ORIGINAL_NOT_RECEIVED" in {c["code"] for c in missing["checks"]}
    assert usable["status"] == "ready"
    print("Missing independent drawing stays blocked without blocking the complete ordinary order.")
