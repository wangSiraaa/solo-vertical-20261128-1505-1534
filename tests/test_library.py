"""分馆原稿袋测试：级别/保密约、原子工单、独一份、借还留痕、跨馆预览。"""

import unittest

from pressdesk.crypto import SigningKey
from pressdesk.election import Candidate, ElectionAuthority
from pressdesk.library import (
    Bag,
    BranchLibrary,
    Clearance,
    FulfillmentDenied,
    LibraryError,
    NDA,
    WorkOrder,
)
from pressdesk.ledger import Ballot, Ledger, SignedBallot, ballot_signing_payload

DATE = "2026-12-01"


def vote(signer, ranking, season="S1"):
    ballot = Ballot(season=season, ranking=tuple(ranking))
    return SignedBallot(
        ballot=ballot,
        signer=signer.public_key.raw.hex(),
        signature=signer.sign(ballot_signing_payload(ballot)),
    )


def make_credential(winner_key, season="S1"):
    registry = (Candidate(winner_key.public_key.id, "胜者", winner_key.public_key),)
    ledger = Ledger()
    voter = SigningKey(b"credential-voter" * 4)
    block = ledger.append_block([vote(voter, [winner_key.public_key.id], season)], "t0")
    seal = ledger.seal(season, block.height, [winner_key.public_key.id], "t-seal")
    authority = ElectionAuthority(SigningKey(b"cred-authority" * 8))
    from pressdesk.election import tally

    result = tally(season, registry,
                   ledger.effective_ballots(season, seal.height, [winner_key.public_key.id]),
                   seal)
    return authority.issue_credential(result, DATE), authority


def signed_nda(key, branch, level, date=DATE):
    nda = NDA(key.public_key.id, branch, level, date, b"")
    return NDA(nda.proofreader_id, nda.branch_id, nda.level, nda.date,
               key.sign(nda.signing_payload()))


class LibraryFulfillmentTest(unittest.TestCase):
    def setUp(self):
        self.winner = SigningKey(b"winner-key" * 8)
        self.other = SigningKey(b"other-person" * 8)
        self.cred, self.authority = make_credential(self.winner)
        self.lib = BranchLibrary("本馆")
        self.lib.register_bag(Bag("B1", "稿一", "本馆", 2))
        self.lib.register_bag(Bag("B2", "稿二", "本馆", 3))

    def test_happy_path_atomic_pickup_and_signature(self):
        self.lib.grant_clearance(Clearance(self.winner.public_key.id, "本馆", 3))
        self.lib.sign_nda(signed_nda(self.winner, "本馆", 3), self.winner)
        record = self.lib.fulfill(
            WorkOrder("WO-1", "本馆", ("B1", "B2")),
            self.cred, self.authority.public_key, self.winner, DATE,
        )
        self.assertEqual(record.bag_ids, ("B1", "B2"))
        from pressdesk.crypto import canonical_json

        self.assertTrue(
            self.winner.public_key.verify(
                canonical_json(record.signing_body()), record.signature
            )
        )
        self.assertEqual(len(self.lib.pickup_signatures()), 1)

    def test_missing_clearance_denies_whole_order(self):
        # 无任何级别
        with self.assertRaises(FulfillmentDenied) as ctx:
            self.lib.fulfill(
                WorkOrder("WO-2", "本馆", ("B1",)),
                self.cred, self.authority.public_key, self.winner, DATE,
            )
        self.assertTrue(any("无权签收" in r for r in ctx.exception.reasons))
        self.assertEqual(self.lib.active_loans(), ())  # 原子：无任何状态变更

    def test_nda_level_insufficient(self):
        self.lib.grant_clearance(Clearance(self.winner.public_key.id, "本馆", 3))
        self.lib.sign_nda(signed_nda(self.winner, "本馆", 1), self.winner)
        with self.assertRaises(FulfillmentDenied) as ctx:
            self.lib.fulfill(
                WorkOrder("WO-3", "本馆", ("B2",)),  # B2 需 3 级，约仅 1 级
                self.cred, self.authority.public_key, self.winner, DATE,
            )
        self.assertTrue(any("保密约仅覆盖" in r for r in ctx.exception.reasons))

    def test_nda_must_be_for_same_day(self):
        self.lib.grant_clearance(Clearance(self.winner.public_key.id, "本馆", 3))
        self.lib.sign_nda(signed_nda(self.winner, "本馆", 3, "2026-11-30"), self.winner)
        with self.assertRaises(FulfillmentDenied) as ctx:
            self.lib.fulfill(
                WorkOrder("WO-4", "本馆", ("B1",)),
                self.cred, self.authority.public_key, self.winner, DATE,
            )
        self.assertTrue(any("未签保密约" in r for r in ctx.exception.reasons))

    def test_single_copy_no_substitution(self):
        self.lib.grant_clearance(Clearance(self.winner.public_key.id, "本馆", 3))
        self.lib.sign_nda(signed_nda(self.winner, "本馆", 3), self.winner)
        self.lib.fulfill(
            WorkOrder("WO-5", "本馆", ("B1",)),
            self.cred, self.authority.public_key, self.winner, DATE,
        )
        # B1 已借出：再点 B1 必须拒绝，不会拿 B2 顶替
        with self.assertRaises(FulfillmentDenied) as ctx:
            self.lib.fulfill(
                WorkOrder("WO-6", "本馆", ("B1",)),
                self.cred, self.authority.public_key, self.winner, DATE,
            )
        self.assertTrue(any("已被合法借出" in r for r in ctx.exception.reasons))

    def test_multi_bag_order_atomic_when_one_blocked(self):
        self.lib.grant_clearance(Clearance(self.winner.public_key.id, "本馆", 3))
        self.lib.sign_nda(signed_nda(self.winner, "本馆", 3), self.winner)
        # 先借走 B2，再开同时要 B1、B2 的工单 → 整体拒绝，B1 也不动
        self.lib.fulfill(
            WorkOrder("WO-7", "本馆", ("B2",)),
            self.cred, self.authority.public_key, self.winner, DATE,
        )
        with self.assertRaises(FulfillmentDenied):
            self.lib.fulfill(
                WorkOrder("WO-8", "本馆", ("B1", "B2")),
                self.cred, self.authority.public_key, self.winner, DATE,
            )
        # 原子性：B1 从未被借出（唯一在借记录是 WO-7 的 B2）
        active = self.lib.active_loans()
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0].bag_ids, ("B2",))

    def test_only_winner_may_sign(self):
        self.lib.grant_clearance(Clearance(self.winner.public_key.id, "本馆", 3))
        self.lib.sign_nda(signed_nda(self.winner, "本馆", 3), self.winner)
        with self.assertRaises(FulfillmentDenied):
            self.lib.fulfill(
                WorkOrder("WO-9", "本馆", ("B1",)),
                self.cred, self.authority.public_key, self.other, DATE,
            )

    def test_return_keeps_history_and_frees_bag(self):
        self.lib.grant_clearance(Clearance(self.winner.public_key.id, "本馆", 3))
        self.lib.sign_nda(signed_nda(self.winner, "本馆", 3), self.winner)
        loan = self.lib.fulfill(
            WorkOrder("WO-10", "本馆", ("B1",)),
            self.cred, self.authority.public_key, self.winner, DATE,
        )
        self.lib.return_bags(loan.loan_id, "2026-12-03T00:00:00Z")
        # 台账留痕
        history = self.lib.loan_history(self.winner.public_key.id)
        self.assertEqual(len(history), 1)
        self.assertIsNotNone(history[0].returned_at)
        # 袋恢复可用，可再借，形成第二条独立记录
        second = self.lib.fulfill(
            WorkOrder("WO-11", "本馆", ("B1",)),
            self.cred, self.authority.public_key, self.winner, DATE,
        )
        self.assertEqual(len(self.lib.loan_history()), 2)
        self.assertNotEqual(second.loan_hash, loan.loan_hash)

    def test_forged_credential_rejected(self):
        self.lib.grant_clearance(Clearance(self.winner.public_key.id, "本馆", 3))
        self.lib.sign_nda(signed_nda(self.winner, "本馆", 3), self.winner)
        forged = type(self.cred)(
            **{**self.cred.to_dict(), "signature": b"\x22" * 64}
        )
        with self.assertRaises(FulfillmentDenied):
            self.lib.fulfill(
                WorkOrder("WO-12", "本馆", ("B1",)),
                forged, self.authority.public_key, self.winner, DATE,
            )

    def test_nda_signature_must_be_own_key(self):
        with self.assertRaises(LibraryError):
            self.lib.sign_nda(signed_nda(self.other, "本馆", 3), self.winner)

    def test_preview_reports_blockers_without_state_change(self):
        previews = self.lib.preview_for(self.cred, self.authority.public_key, DATE)
        self.assertEqual(len(previews), 2)
        self.assertTrue(all(not p.available for p in previews))
        self.assertEqual(self.lib.active_loans(), ())

    def test_duplicate_and_empty_work_order_rejected(self):
        self.lib.grant_clearance(Clearance(self.winner.public_key.id, "本馆", 3))
        self.lib.sign_nda(signed_nda(self.winner, "本馆", 3), self.winner)
        with self.assertRaises(FulfillmentDenied) as ctx:
            self.lib.fulfill(
                WorkOrder("WO-DUP", "本馆", ("B1", "B1")),
                self.cred, self.authority.public_key, self.winner, DATE,
            )
        self.assertTrue(any("重复袋号" in r for r in ctx.exception.reasons))
        with self.assertRaises(FulfillmentDenied):
            self.lib.fulfill(
                WorkOrder("WO-EMPTY", "本馆", ()),
                self.cred, self.authority.public_key, self.winner, DATE,
            )
        self.assertEqual(self.lib.active_loans(), ())


if __name__ == "__main__":
    unittest.main()
