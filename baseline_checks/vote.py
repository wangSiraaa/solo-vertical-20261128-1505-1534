"""The active ballot round authorizes only one complete revision."""
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from renovote.engine import evaluate_round
from renovote.repository import DataBundle, DEFAULT_DATA_DIR

if __name__ == "__main__":
    bundle = DataBundle(DEFAULT_DATA_DIR)
    result = evaluate_round(bundle.ballots, bundle.proposals, bundle.round,
                            ballot_key=bundle.ballot_key, verify_sigs=True)
    assert result["authorized_proposal_keys"] == ["P-LNW@rev-1"]
    authorized = result["authorizations"][0]
    assert {x["item_code"] for x in authorized["approved_lines"]} == {"DRN", "NLT", "WAL"}
    print("P-LNW@rev-1 authorized; only DRN, NLT, and WAL are eligible.")
