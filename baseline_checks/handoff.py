import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sim_audit import scenarios as examples
from sim_audit.desk import DeskPaused, TournamentDesk
from sim_audit.signing import Seal
from sim_audit.vouchers import replay_certificate

SEAL = Seal("synthetic-regression", b"local-educational-fixture-key-00")


desk = TournamentDesk(season_id="S20-SEASON", period="practice", roster=examples.s20_roster(),
                      registrations=examples.s20_registrations(), seal=SEAL)
desk.ingest_match(examples.s20_match_jia_bing(), received_at="now")
desk.ingest_match(examples.s20_match_yi_wu(), received_at="now")
snapshot = desk.issue_full_cert(cert_id="FULL", issued_at="now")
desk.pause()
assert replay_certificate(snapshot, SEAL)["replay_ok"]
try:
    desk.issue_pair_cert(request_id="REQ", challenger="ding", incumbent="bing", issued_at="later")
except DeskPaused:
    pass
else:
    raise AssertionError("A paused desk issued a new pair certificate")
desk.resume()
pair = desk.issue_pair_cert(request_id="REQ", challenger="ding", incumbent="bing", issued_at="later")
assert pair["payload"]["sufficiency"]["guarantee_preserved"]
print("The archived full certificate replays offline, while a paused origin defers new pair issuance.")
