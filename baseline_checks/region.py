"""An approved local pattern can be remade without replacing the old frame."""
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from clay_mold.core import load_json, run_session_plan

if __name__ == "__main__":
    path = ROOT / "examples" / "package.json"
    session = run_session_plan(load_json(path), "modular_inset", base_dir=path.parent)
    result = session["chosen_result"]
    assert result["status"] == "ready"
    assert result["rework"]["changed_block_ids"] == ["BLK-A-PATTERN"]
    assert {"A-INSERT-FRAME", "A-BASE-BODY"} <= set(result["rework"]["reusable_block_ids"])
    print("The approved revision replaces only the pattern; its frame and base stay reusable.")
