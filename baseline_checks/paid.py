"""A paid work receipt can be verified from a reopened cabinet."""
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import importlib.util

def main():
    filename = ROOT / "tests" / "test_exercise.py"
    spec = importlib.util.spec_from_file_location("original_case", filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    test = module.PersistenceQueryTest("test_reopen_store_queries_and_chain")
    result = unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite([test]))
    if not result.wasSuccessful():
        raise SystemExit(1)


if __name__ == "__main__":
    main()
