import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sim_audit import scenarios as examples
from sim_audit.desk import DeskPaused, TournamentDesk
from sim_audit.signing import Seal
from sim_audit.vouchers import replay_certificate

SEAL = Seal("synthetic-regression", b"local-educational-fixture-key-00")


desk = TournamentDesk(season_id="S3-CHAIN", period="practice", roster=examples.ROSTER_S3,
                      registrations=examples.s3_registrations(), seal=SEAL)
desk.ingest_match(examples.s3_match_ab(), received_at="2026-11-25T18:00:00Z")
desk.ingest_match(examples.s3_match_bc_win(), received_at="2026-11-25T18:00:00Z")
original = desk.issue_full_cert(cert_id="BEFORE", issued_at="2026-11-25T19:00:00Z")
desk.ingest_match(examples.s3_match_bc_tie_correction(), note="corrected",
                  received_at="2026-11-26T10:30:00Z")
corrected = desk.issue_full_cert(cert_id="AFTER", version=2, prev_cert_id="BEFORE",
                                issued_at="2026-11-26T11:00:00Z")
assert all(replay_certificate(cert, SEAL)["replay_ok"] for cert in (original, corrected))
assert [edge["match_id"] for edge in original["payload"]["constraints"]] == ["M_AB", "M_BC"]
assert [edge["match_id"] for edge in corrected["payload"]["constraints"]] == ["M_AB"]
assert any(receipt["receipt_kind"] == "tie_slip" for receipt in corrected["payload"]["receipts"])
print("The legal correction removes an ordering edge without overwriting its prior certificate.")
