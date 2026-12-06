"""同面额邻券保持具名登记和未赎回面额。"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from treasury import bonds
from treasury.db import connect
from treasury.scenario import VAL, redeem_named_two_batches, seed_bonds

conn = connect(":memory:")
seed_bonds(conn)
redeem_named_two_batches(conn)
owned = {r["serial"]: r for r in bonds.holder_report(conn, "Holder-B")["bonds"]}
assert owned["A-2"]["status"] == "outstanding"
assert owned["A-2"]["uncalled_face_cents"] == VAL
print("Holder-B retains the full uncalled face of the untouched neighbouring serial.")
