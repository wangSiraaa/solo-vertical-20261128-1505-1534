"""序列化往返与跨模块凭证完整性测试。"""

import unittest

from pressdesk.crypto import SigningKey, canonical_json
from pressdesk.election import Candidate, Credential, ElectionAuthority, tally
from pressdesk.library import Bag, BranchLibrary, Clearance, NDA, WorkOrder
from pressdesk.ledger import Ballot, Ledger, SignedBallot, ballot_signing_payload

DATE = "2026-12-01"


def vote(signer, ranking, season="S1"):
    ballot = Ballot(season=season, ranking=tuple(ranking))
    return SignedBallot(
        ballot=ballot,
        signer=signer.public_key.raw.hex(),
        signature=signer.sign(ballot_signing_payload(ballot)),
    )


class SerializationRoundTripTest(unittest.TestCase):
    def test_credential_round_trip(self):
        authority = ElectionAuthority(SigningKey(b"roundtrip-authority" * 4))
        winner_key = SigningKey(b"roundtrip-winner" * 5)
        registry = (
            Candidate(winner_key.public_key.id, "胜", winner_key.public_key),
        )
        ledger = Ledger()
        voter = SigningKey(b"rt-voter" * 8)
        block = ledger.append_block(
            [vote(voter, [winner_key.public_key.id])], "t0"
        )
        seal = ledger.seal("S1", block.height, [winner_key.public_key.id], "t-seal")
        result = tally(
            "S1", registry,
            ledger.effective_ballots("S1", seal.height, [winner_key.public_key.id]),
            seal,
        )
        cred = authority.issue_credential(result, DATE)

        restored = Credential.from_dict(cred.to_dict())
        self.assertEqual(restored, cred)
        self.assertTrue(restored.verify(authority.public_key))

    def test_loan_record_survives_library_rebuild(self):
        authority = ElectionAuthority(SigningKey(b"lib-authority" * 5))
        winner_key = SigningKey(b"lib-winner" * 5)
        registry = (
            Candidate(winner_key.public_key.id, "胜", winner_key.public_key),
        )
        ledger = Ledger()
        voter = SigningKey(b"lib-voter" * 6)
        block = ledger.append_block(
            [vote(voter, [winner_key.public_key.id])], "t0"
        )
        seal = ledger.seal("S1", block.height, [winner_key.public_key.id], "t-seal")
        result = tally(
            "S1", registry,
            ledger.effective_ballots("S1", seal.height, [winner_key.public_key.id]),
            seal,
        )
        cred = authority.issue_credential(result, DATE)

        lib = BranchLibrary("本馆")
        lib.register_bag(Bag("B1", "稿", "本馆", 2))
        lib.grant_clearance(Clearance(winner_key.public_key.id, "本馆", 2))
        nda = NDA(winner_key.public_key.id, "本馆", 2, DATE, b"")
        nda = NDA(nda.proofreader_id, nda.branch_id, nda.level, nda.date,
                  winner_key.sign(nda.signing_payload()))
        lib.sign_nda(nda, winner_key)
        loan = lib.fulfill(
            WorkOrder("WO-1", "本馆", ("B1",)),
            cred, authority.public_key, winner_key, DATE,
        )

        # 借还台账 JSON 往返后，签收签名仍可验证、哈希不变
        serialized = [r.to_dict() for r in lib.loan_history()]
        from pressdesk.library import LoanRecord

        rebuilt_record = LoanRecord(**{
            **serialized[0],
            "bag_ids": tuple(serialized[0]["bag_ids"]),
            "signature": bytes.fromhex(serialized[0]["signature"]),
        })
        self.assertEqual(rebuilt_record.loan_hash, loan.loan_hash)
        self.assertTrue(
            winner_key.public_key.verify(
                canonical_json(rebuilt_record.signing_body()),
                rebuilt_record.signature,
            )
        )

    def test_election_result_dict_is_canonical(self):
        winner_key = SigningKey(b"canon-winner" * 5)
        registry = (Candidate(winner_key.public_key.id, "胜", winner_key.public_key),)
        ledger = Ledger()
        voter = SigningKey(b"canon-voter" * 6)
        block = ledger.append_block(
            [vote(voter, [winner_key.public_key.id])], "t0"
        )
        seal = ledger.seal("S1", block.height, [winner_key.public_key.id], "t-seal")
        result = tally(
            "S1", registry,
            ledger.effective_ballots("S1", seal.height, [winner_key.public_key.id]),
            seal,
        )
        d1 = canonical_json(result.to_dict())
        d2 = canonical_json(result.to_dict())
        self.assertEqual(d1, d2)


if __name__ == "__main__":
    unittest.main()
