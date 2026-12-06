import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sim_audit import scenarios as examples
from sim_audit.desk import DeskPaused, TournamentDesk
from sim_audit.signing import Seal
from sim_audit.vouchers import replay_certificate

SEAL = Seal("synthetic-regression", b"local-educational-fixture-key-00")


desk = TournamentDesk(season_id="S4-EXCEPT", period="practice", roster=examples.s4_roster(),
                      registrations=examples.s4_registrations(), seal=SEAL)
desk.ingest_match(examples.s4_match_tie(), received_at="now")
desk.ingest_match(examples.s4_match_missing(), received_at="now")
cert = desk.issue_full_cert(cert_id="EXCEPTIONS", issued_at="now")
rows = cert["payload"]["receipts"]
assert any(row["receipt_kind"] == "tie_slip" for row in rows)
assert any(row["receipt_kind"] == "missing_document_slip" for row in rows)
notice = next(row for row in rows if row["receipt_kind"] == "unplayed_team_notice")
assert set(notice["team_ids"]) == {"u1", "u2"}
print("The sealed source distinguishes a real tie, a missing trade segment and teams with no trades.")
