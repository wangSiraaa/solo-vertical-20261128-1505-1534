"""A release kit renders an approved delivery offline with absolute cue positions."""
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import importlib.util

def main():
    filename = ROOT / "tests" / "test_pipeline.py"
    spec = importlib.util.spec_from_file_location("original_case", filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    test = module.KitTests("test_kit_freezes_positions_and_renders_offline")
    result = unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite([test]))
    if not result.wasSuccessful():
        raise SystemExit(1)


if __name__ == "__main__":
    main()
