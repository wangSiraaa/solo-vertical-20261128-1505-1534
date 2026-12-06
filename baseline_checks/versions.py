"""旧快照与改目标后的快照仍按原版本分别读取。"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from rebalance_desk.scenarios import run_alpha_main

alpha, ctx = run_alpha_main()
before = ctx["store"].get("S-ALPHA-T1")
audit = alpha["target_version_audit"]
assert before.target.version == "RT-ALPHA-V1"
assert audit["later_snapshot_t4"]["target_version_used"] == "RT-ALPHA-V2-ONE-LINE-EDIT"
assert before.data_as_of is not None and before.taken_at is not None
print("Past and current reads retain the target version and observation time.")
