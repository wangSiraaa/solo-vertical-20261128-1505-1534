"""选票链测试：上链验签、封票取最后有效票、截止质询、复演。"""

import unittest

from pressdesk.crypto import SigningKey
from pressdesk.ledger import (
    Ballot,
    ChainIntegrityError,
    InvalidTransaction,
    Ledger,
    SignedBallot,
    ballot_signing_payload,
)

CANDIDATES = ("cand-a", "cand-b", "cand-c")


def vote(signer: SigningKey, ranking, season="S1") -> SignedBallot:
    ballot = Ballot(season=season, ranking=tuple(ranking))
    return SignedBallot(
        ballot=ballot,
        signer=signer.public_key.raw.hex(),
        signature=signer.sign(ballot_signing_payload(ballot)),
    )


class LedgerTest(unittest.TestCase):
    def setUp(self):
        self.v1 = SigningKey(b"voter-1" * 8)
        self.v2 = SigningKey(b"voter-2" * 8)
        self.ledger = Ledger()

    def test_invalid_signature_rejected(self):
        good = vote(self.v1, ["cand-a"])
        forged = SignedBallot(
            ballot=good.ballot, signer=good.signer, signature=b"\x11" * 64
        )
        with self.assertRaises(InvalidTransaction):
            self.ledger.append_block([forged], "t0")

    def test_one_effective_ballot_per_signer_last_wins(self):
        self.ledger.append_block([vote(self.v1, ["cand-a"])], "t0")
        self.ledger.append_block([vote(self.v1, ["cand-b"])], "t1")
        self.ledger.append_block([vote(self.v2, ["cand-c"])], "t2")
        seal = self.ledger.seal("S1", 2, CANDIDATES, "t-seal")
        effective = self.ledger.effective_ballots("S1", seal.height, CANDIDATES)
        self.assertEqual(set(effective), {self.v1.public_key.id, self.v2.public_key.id})
        v1_ballot = effective[self.v1.public_key.id].signed.ballot
        self.assertEqual(v1_ballot.ranking, ("cand-b",))  # 最后一张覆盖前一张

    def test_malformed_ballot_does_not_overwrite_prior_valid(self):
        self.ledger.append_block([vote(self.v1, ["cand-a"])], "t0")
        # 重复候选人 → 结构无效
        self.ledger.append_block([vote(self.v1, ["cand-b", "cand-b"])], "t1")
        # 名册外候选人 → 结构无效
        self.ledger.append_block([vote(self.v1, ["ghost"])], "t2")
        seal = self.ledger.seal("S1", 2, CANDIDATES, "t-seal")
        effective = self.ledger.effective_ballots("S1", seal.height, CANDIDATES)
        self.assertEqual(
            effective[self.v1.public_key.id].signed.ballot.ranking, ("cand-a",)
        )

    def test_empty_ranking_is_valid_and_sealed(self):
        self.ledger.append_block([vote(self.v1, [])], "t0")
        seal = self.ledger.seal("S1", 0, CANDIDATES, "t-seal")
        effective = self.ledger.effective_ballots("S1", seal.height, CANDIDATES)
        self.assertEqual(effective[self.v1.public_key.id].signed.ballot.ranking, ())

    def test_other_season_ballots_ignored(self):
        self.ledger.append_block([vote(self.v1, ["cand-a"], season="S1")], "t0")
        self.ledger.append_block([vote(self.v1, ["cand-b"], season="S2")], "t1")
        seal = self.ledger.seal("S1", 1, CANDIDATES, "t-seal")
        effective = self.ledger.effective_ballots("S1", seal.height, CANDIDATES)
        self.assertEqual(
            effective[self.v1.public_key.id].signed.ballot.ranking, ("cand-a",)
        )

    def test_chain_replay_and_tamper_detection(self):
        self.ledger.append_block([vote(self.v1, ["cand-a"])], "t0")
        self.ledger.append_block([vote(self.v2, ["cand-b"])], "t1")
        rebuilt = Ledger.from_dict(self.ledger.to_dict())
        rebuilt.verify_chain()  # 完好链应通过
        # 篡改一笔选票的偏好
        block = rebuilt.blocks[0]
        tampered_entry = SignedBallot(
            ballot=Ballot(season="S1", ranking=("cand-c",)),
            signer=block.entries[0].signer,
            signature=block.entries[0].signature,
        )
        object.__setattr__(block, "entries", (tampered_entry,))
        with self.assertRaises(ChainIntegrityError):
            rebuilt.verify_chain()

    def test_cutoff_inquiry_branches(self):
        first = vote(self.v1, ["cand-a"])
        second = vote(self.v1, ["cand-b"])  # 截止前的改投票
        self.ledger.append_block([first], "t0")
        self.ledger.append_block([second], "t1")
        seal = self.ledger.seal("S1", 1, CANDIDATES, "t-seal")

        # 改投票赶上截止且被计入
        ans = self.ledger.cutoff_inquiry(second, seal, CANDIDATES)
        self.assertTrue(ans.on_chain and ans.before_seal and ans.counted)

        # 旧票已被覆盖
        ans_old = self.ledger.cutoff_inquiry(first, seal, CANDIDATES)
        self.assertFalse(ans_old.counted)
        self.assertEqual(ans_old.counted_tx_hash, second.tx_hash)

        # 封票之后才上链的票赶不上截止
        late = vote(self.v1, ["cand-c"])
        self.ledger.append_block([late], "t2")
        ans_late = self.ledger.cutoff_inquiry(late, seal, CANDIDATES)
        self.assertTrue(ans_late.on_chain)
        self.assertFalse(ans_late.before_seal)
        self.assertFalse(ans_late.counted)

        # 根本没上链的票
        ghost = vote(SigningKey(b"ghost" * 8), ["cand-a"])
        ans_ghost = self.ledger.cutoff_inquiry(ghost, seal, CANDIDATES)
        self.assertFalse(ans_ghost.on_chain)


if __name__ == "__main__":
    unittest.main()
