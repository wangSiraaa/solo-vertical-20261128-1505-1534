"""排序复票测试：题面七票、改票翻转、平手、用尽志愿、冻结。"""

import unittest

from pressdesk.crypto import SigningKey
from pressdesk.election import (
    Candidate,
    ElectionAuthority,
    FrozenElection,
    tally,
)
from pressdesk.ledger import Ballot, Ledger, ballot_signing_payload, SignedBallot


def make_registry():
    keys = [SigningKey(f"cand-key-{i}".encode() * 8) for i in range(3)]
    registry = tuple(
        Candidate(k.public_key.id, name, k.public_key)
        for k, name in zip(keys, ("甲", "乙", "丙"))
    )
    return keys, registry


def vote(signer, ranking, registry, season="S1"):
    cid = [registry[i].cid for i in ranking]
    ballot = Ballot(season=season, ranking=tuple(cid))
    return SignedBallot(
        ballot=ballot,
        signer=signer.public_key.raw.hex(),
        signature=signer.sign(ballot_signing_payload(ballot)),
    )


def run_election(voter_rankings, registry, voters, season="S1"):
    ledger = Ledger()
    block = ledger.append_block(
        [vote(voters[i], ranking, registry, season) for i, ranking in enumerate(voter_rankings)],
        "t0",
    )
    seal = ledger.seal(season, block.height, [c.cid for c in registry], "t-seal")
    effective = ledger.effective_ballots(season, seal.height, [c.cid for c in registry])
    return tally(season, registry, effective, seal), ledger, seal


class IRVMandateTest(unittest.TestCase):
    def setUp(self):
        self.keys, self.registry = make_registry()
        self.voters = [SigningKey(f"voter-{i}".encode() * 8) for i in range(7)]
        self.authority = ElectionAuthority(SigningKey(b"authority" * 8))

    def test_textbook_seven_ballots_b_wins(self):
        # 3 甲 / 2 乙 / 2 丙(次选乙)
        rankings = [
            [0], [0], [0],
            [1], [1],
            [2, 1], [2, 1],
        ]
        result, _, _ = run_election(rankings, self.registry, self.voters)
        self.assertEqual(len(result.rounds), 2)
        self.assertEqual(result.rounds[0].tallies[self.registry[2].cid], 2)
        # 平手（乙、丙各 2）淘汰登记号靠后的丙
        self.assertEqual(result.rounds[0].eliminated, self.registry[2].cid)
        # 丙票按次选转给乙 → 乙 4 票
        self.assertEqual(result.rounds[1].tallies[self.registry[1].cid], 4)
        self.assertEqual(result.winner, self.registry[1].cid)
        self.assertFalse(result.frozen)

    def test_changed_ballots_flip_to_a(self):
        # 两张丙票次选改为甲 → 丙淘汰后甲得 5 票
        rankings = [
            [0], [0], [0],
            [1], [1],
            [2, 0], [2, 0],
        ]
        result, _, _ = run_election(rankings, self.registry, self.voters)
        self.assertEqual(result.rounds[1].tallies[self.registry[0].cid], 5)
        self.assertEqual(result.winner, self.registry[0].cid)

    def test_exhausted_ballots_shrink_denominator(self):
        voters = [SigningKey(f"ex-{i}".encode() * 8) for i in range(7)]
        rankings = [
            [0], [0],
            [1], [1],
            [2], [2],
            [],  # 空白票，从首轮起用尽
        ]
        result, _, _ = run_election(rankings, self.registry, voters)
        self.assertEqual(result.rounds[0].valid_denominator, 6)
        self.assertEqual(result.rounds[0].exhausted, 1)
        # 丙淘汰后两张只选丙的票用尽，分母降到 4
        self.assertEqual(result.rounds[1].valid_denominator, 4)
        self.assertEqual(result.rounds[1].exhausted, 3)

    def test_all_blank_freezes_mandate(self):
        voters = [SigningKey(f"blank-{i}".encode() * 8) for i in range(3)]
        rankings = [[], [], []]
        result, _, _ = run_election(rankings, self.registry, voters)
        self.assertTrue(result.frozen)
        self.assertIsNone(result.winner)
        self.assertEqual(result.rounds[0].valid_denominator, 0)

    def test_all_candidates_eliminated_freezes(self):
        # 只有一名候选人，却没人把它列进偏好 → 它被淘汰后在席为空，冻结
        solo_key = SigningKey(b"solo-candidate" * 4)
        solo_registry = (
            Candidate(solo_key.public_key.id, "独苗", solo_key.public_key),
        )
        voters = [SigningKey(f"solo-v-{i}".encode() * 8) for i in range(2)]
        # 两张票都投名册外的人会被判结构无效，因此这里用空偏好（有效但用尽）
        result, _, _ = run_election([[], []], solo_registry, voters)
        self.assertTrue(result.frozen)
        self.assertIsNone(result.winner)
        self.assertIn("冻结", result.rounds[-1].note)

    def test_strict_majority_not_plurality(self):
        # 4 票分三派，无人严格过半（分母 4，需 >2 即至少 3）
        voters = [SigningKey(f"maj-{i}".encode() * 8) for i in range(4)]
        rankings = [[0], [0], [1], [2]]
        result, _, _ = run_election(rankings, self.registry, voters)
        self.assertIsNone(result.rounds[0].winner)  # 甲仅 2 票，不能凭相对多数出选
        self.assertIsNotNone(result.rounds[0].eliminated)

    def test_tie_breaks_toward_later_registration(self):
        voters = [SigningKey(f"tie-{i}".encode() * 8) for i in range(2)]
        rankings = [[0], [2]]  # 甲、丙各一票，乙零票 → 乙最少先淘汰
        result, _, _ = run_election(rankings, self.registry, voters)
        self.assertEqual(result.rounds[0].eliminated, self.registry[1].cid)

    def test_credential_issued_only_with_winner(self):
        result, _, _ = run_election(
            [[0], [0], [1], [1], [2, 1], [2, 1]],
            self.registry, self.voters,
        )
        cred = self.authority.issue_credential(result, "2026-12-01")
        self.assertTrue(cred.verify(self.authority.public_key))
        self.assertEqual(cred.winner, result.winner)

        blank_voters = [SigningKey(f"b-{i}".encode() * 8) for i in range(2)]
        frozen, _, _ = run_election([[], []], self.registry, blank_voters)
        with self.assertRaises(FrozenElection):
            self.authority.issue_credential(frozen, "2026-12-01")

    def test_result_hash_deterministic(self):
        rankings = [[0], [1], [2, 1]]
        r1, _, seal1 = run_election(rankings, self.registry, self.voters[:3])
        r2, _, seal2 = run_election(rankings, self.registry, self.voters[:3])
        self.assertEqual(seal1.fingerprint, seal2.fingerprint)
        self.assertEqual(r1.result_hash, r2.result_hash)


if __name__ == "__main__":
    unittest.main()
