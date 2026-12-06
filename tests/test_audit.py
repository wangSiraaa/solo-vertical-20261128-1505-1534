"""Audit charter tests: settlement math, guarantee DP, voucher flow and the
exact scenarios stated in the task (S3 chain/corrections/threshold, S20
delivery reconciliation, S4 receipts/cycle)."""
from __future__ import annotations

import copy
import itertools
import random
import unittest
from decimal import Decimal

from sim_audit import scenarios as sc
from sim_audit.committee import evaluate_terms_against_cert, reconcile_routes
from sim_audit.desk import DeskPaused, TournamentDesk
from sim_audit.graph import (
    CyclicConstraintError,
    build_graph,
    find_cycles,
    min_guaranteed_lead,
    pair_necessary_edges,
)
from sim_audit.settlement import settle_match
from sim_audit.signing import Seal, seal_envelope, verify_envelope
from sim_audit.vouchers import build_terms_payload, replay_certificate


DESK_SEAL = Seal("desk-test", b"0123456789abcdef0123456789abcdef")
COMM_SEAL = Seal("committee-test", b"fedcba9876543210fedcba9876543210")


def terms_env(season, incumbent, challenger, min_lead, *, terms_id="T-TEST", version=1,
              supersedes=None, seal=COMM_SEAL):
    payload = build_terms_payload(
        terms_id=terms_id, season_id=season, committee="测试任命委员会",
        incumbent=incumbent, challenger=challenger, min_lead=min_lead,
        version=version, supersedes=supersedes, issued_at="2026-12-02T00:00:00Z")
    return seal_envelope(payload, seal, issued_at="2026-12-02T00:00:00Z")


def decide(terms, cert, *, desk=DESK_SEAL, committee=COMM_SEAL):
    return evaluate_terms_against_cert(terms, cert, desk, committee)


def s3_desk() -> TournamentDesk:
    desk = TournamentDesk(season_id="S3-CHAIN", period="test", roster=sc.ROSTER_S3,
                          registrations=sc.s3_registrations(), seal=DESK_SEAL)
    desk.ingest_match(sc.s3_match_ab(), received_at="2026-11-25T18:00:00Z")
    desk.ingest_match(sc.s3_match_bc_win(), received_at="2026-11-25T18:00:00Z")
    return desk


class TestSettlement(unittest.TestCase):
    def test_fees_and_agreed_terminal_price(self):
        spec = {
            "match_id": "M1", "fixture_id": "F1", "season_id": "T",
            "pair": ["A", "B"], "fee_rate": "0.0005", "end_price": "101",
            "required_segments": ["s1"],
            "segments": {"s1": {"end_price": "101"}},
            "fills": [
                {"seq": 1, "segment": "s1", "team": "A", "side": "BUY", "qty": "1000", "price": "100"},
                {"seq": 2, "segment": "s1", "team": "B", "side": "BUY", "qty": "1000", "price": "100"},
            ],
        }
        r = settle_match(spec)
        a = r["match_settlement"]["A"]
        self.assertEqual(Decimal(a["paper_fees"]), Decimal("50"))
        self.assertEqual(a["terminal_price"], "101")
        self.assertEqual(Decimal(a["net_pnl_after_fees"]), Decimal("950"))
        self.assertEqual(a["final_qty"], "0")
        # Same fragment, identical trades -> exact tie segment and match tie.
        self.assertEqual(r["verdict"], "TIE")
        self.assertEqual(r["segment_tally"]["tie_segments"], 1)

    def test_terminal_close_uses_only_agreed_end_price(self):
        # Segment end differs from the match contractual end price.
        spec = {
            "match_id": "M2", "fixture_id": "F2", "season_id": "T",
            "pair": ["A", "B"], "fee_rate": "0", "end_price": "120",
            "required_segments": ["s1"],
            "segments": {"s1": {"end_price": "101"}},
            "fills": [
                {"seq": 1, "segment": "s1", "team": "A", "side": "BUY", "qty": "100", "price": "100"},
                {"seq": 2, "segment": "s1", "team": "B", "side": "BUY", "qty": "100", "price": "100"},
            ],
        }
        r = settle_match(spec)
        a = r["match_settlement"]["A"]
        self.assertEqual(a["open_qty_before_terminal_close"], "100")
        self.assertEqual(a["terminal_close_event"]["price"], "120")
        self.assertEqual(Decimal(a["net_pnl_after_fees"]), Decimal("2000"))  # 100*(120-100), no fees

    def test_missing_designated_segment_is_inconclusive(self):
        spec = sc.s4_match_missing()
        r = settle_match(spec)
        self.assertEqual(r["verdict"], "MISSING_DOCUMENT")
        self.assertTrue(any(m["segment"] == "r2" for m in r["missing_segments"]))
        self.assertIsNone(r["winner"])
        # Match P&L on the available trades is still produced.
        self.assertIn("net_pnl_after_fees", r["match_settlement"]["ma"])

    def test_segment_tally_and_direction(self):
        r = settle_match(sc.s3_match_ab())
        self.assertEqual(r["verdict"], "WIN_A")
        self.assertEqual((r["winner"], r["loser"]), ("jia", "yi"))
        self.assertEqual(r["segment_tally"]["wins_a"], 2)
        self.assertEqual(r["segment_tally"]["wins_b"], 1)


class TestGuaranteeMath(unittest.TestCase):
    def test_prompt_three_team_chain_lead_two(self):
        teams = ["jia", "yi", "bing"]
        edges = [
            {"winner": "jia", "loser": "yi", "match_id": "M_AB", "edge_id": "E1"},
            {"winner": "yi", "loser": "bing", "match_id": "M_BC", "edge_id": "E2"},
        ]
        sol = min_guaranteed_lead(build_graph(teams, edges), "jia", "bing")
        self.assertEqual(sol["guaranteed_lead"], 2)
        self.assertEqual(sol["witness_order"], ["jia", "yi", "bing"])
        self.assertEqual(sol["witness_positions"], {"jia": 1, "bing": 3})

    def test_corrected_tie_allows_incumbent_ahead(self):
        teams = ["jia", "yi", "bing"]
        edges = [{"winner": "jia", "loser": "yi", "match_id": "M_AB", "edge_id": "E1"}]
        sol = min_guaranteed_lead(build_graph(teams, edges), "jia", "bing")
        # Worst legal table puts 丙 first and 甲 second -> lead -1.
        self.assertEqual(sol["guaranteed_lead"], -1)
        self.assertEqual(sol["witness_order"], ["bing", "jia", "yi"])

    def test_threshold_three_not_met_by_chain(self):
        teams = ["jia", "yi", "bing"]
        edges = [
            {"winner": "jia", "loser": "yi", "match_id": "M_AB"},
            {"winner": "yi", "loser": "bing", "match_id": "M_BC"},
        ]
        g = min_guaranteed_lead(build_graph(teams, edges), "jia", "bing")["guaranteed_lead"]
        self.assertEqual(g, 2)
        self.assertFalse(g >= 3)

    def test_cycle_detection_names_conflicting_matches(self):
        teams = ["ca", "cb", "cc"]
        edges = [
            {"winner": "ca", "loser": "cb", "match_id": "M_C1", "edge_id": "E1"},
            {"winner": "cb", "loser": "cc", "match_id": "M_C2", "edge_id": "E2"},
            {"winner": "cc", "loser": "ca", "match_id": "M_C3", "edge_id": "E3"},
        ]
        g = build_graph(teams, edges)
        cycles = find_cycles(g)
        self.assertEqual(len(cycles), 1)
        self.assertEqual({e["match_id"] for e in cycles[0]}, {"M_C1", "M_C2", "M_C3"})
        with self.assertRaises(CyclicConstraintError):
            min_guaranteed_lead(g, "ca", "cb")

    def test_reciprocal_two_match_cycle(self):
        teams = ["A", "B"]
        edges = [
            {"winner": "A", "loser": "B", "match_id": "M_X", "edge_id": "E_X"},
            {"winner": "B", "loser": "A", "match_id": "M_Y", "edge_id": "E_Y"},
        ]
        cycles = find_cycles(build_graph(teams, edges))
        self.assertEqual({e["match_id"] for e in cycles[0]}, {"M_X", "M_Y"})

    def test_dp_matches_brute_force_on_random_dags(self):
        rng = random.Random(20261202)
        for n in range(2, 7):
            teams = [f"t{i}" for i in range(n)]
            for _ in range(40):
                edges = []
                for i in range(n):
                    for j in range(i + 1, n):  # forward edges only -> acyclic
                        if rng.random() < 0.35:
                            edges.append({"winner": teams[i], "loser": teams[j],
                                          "match_id": f"M{i}{j}", "edge_id": f"E{i}{j}"})
                c, i_team = rng.sample(teams, 2)
                graph = build_graph(teams, edges)
                sol = min_guaranteed_lead(graph, c, i_team)

                best = None
                for perm in itertools.permutations(teams):
                    pos = {t: k for k, t in enumerate(perm)}
                    if all(pos[e["winner"]] < pos[e["loser"]] for e in edges):
                        lead = pos[i_team] - pos[c]
                        best = lead if best is None else min(best, lead)
                self.assertEqual(sol["guaranteed_lead"], best,
                                 f"n={n} edges={edges} pair={c},{i_team}")
                self.assertEqual(sol["witness_lead"], best)

    def test_pair_projection_preserves_guarantee_and_witness_s20_shape(self):
        roster = [t["team_id"] for t in sc.s20_roster()]
        edges = [
            {"winner": "jia", "loser": "bing", "match_id": "M20_1", "edge_id": "E-M20_1"},
            {"winner": "yi", "loser": "wu", "match_id": "M20_2", "edge_id": "E-M20_2"},
        ]
        full = build_graph(roster, edges)
        nec = pair_necessary_edges(full, "ding", "bing")
        self.assertEqual([e["edge_id"] for e in nec], ["E-M20_1"])
        sub = build_graph(roster, nec)
        s_full = min_guaranteed_lead(full, "ding", "bing")
        s_sub = min_guaranteed_lead(sub, "ding", "bing")
        self.assertEqual((s_full["guaranteed_lead"], s_sub["guaranteed_lead"]), (-18, -18))
        self.assertEqual(s_full["witness_order"], s_sub["witness_order"])
        self.assertEqual(s_full["witness_order"][-1], "ding")


class TestS3CorrectionAudit(unittest.TestCase):
    def test_full_correction_lifecycle_and_decisions(self):
        desk = s3_desk()
        cert1 = desk.issue_full_cert(cert_id="C1", issued_at="2026-11-25T19:00:00Z")
        self.assertTrue(replay_certificate(cert1, DESK_SEAL)["replay_ok"])
        t_k2 = terms_env("S3-CHAIN", "bing", "jia", 2, terms_id="T-K2")
        e1 = decide(t_k2, cert1)
        self.assertEqual(e1["verdict"], "APPROVE_HANDOVER")
        self.assertTrue(e1["handover_authorized"])
        self.assertEqual(e1["guaranteed_lead"], 2)

        desk.ingest_match(sc.s3_match_bc_tie_correction(), note="correction",
                          received_at="2026-11-26T10:30:00Z")
        cert2 = desk.issue_full_cert(cert_id="C2", version=2, prev_cert_id="C1",
                                     issued_at="2026-11-26T11:00:00Z")
        self.assertEqual([c["match_id"] for c in cert2["payload"]["constraints"]], ["M_AB"])
        e2 = decide(t_k2, cert2)
        self.assertEqual(e2["verdict"], "RETAIN_INCUMBENT")
        self.assertFalse(e2["handover_authorized"])
        self.assertEqual(e2["guaranteed_lead"], -1)
        self.assertTrue(any(r["receipt_kind"] == "tie_slip" for r in cert2["payload"]["receipts"]))

        desk.ingest_match(sc.s3_match_bc_win(), note="restore", received_at="2026-11-27T09:15:00Z")
        cert3 = desk.issue_full_cert(cert_id="C3", version=3, prev_cert_id="C2",
                                     issued_at="2026-11-27T09:30:00Z")
        t_k3 = terms_env("S3-CHAIN", "bing", "jia", 3, terms_id="T-K3", version=2,
                         supersedes="T-K2")
        e3 = decide(t_k3, cert3)
        self.assertEqual(e3["verdict"], "RETAIN_INCUMBENT")
        self.assertEqual(e3["guaranteed_lead"], 2)
        self.assertEqual(e3["witness_order"], ["jia", "yi", "bing"])

    def test_archived_certificates_are_not_overwritten(self):
        desk = s3_desk()
        c1 = desk.issue_full_cert(cert_id="ARCH-1", issued_at="t1")
        desk.ingest_match(sc.s3_match_bc_tie_correction(), received_at="t2")
        c2 = desk.issue_full_cert(cert_id="ARCH-2", issued_at="t2")
        self.assertEqual(c1["payload"]["cert_id"], "ARCH-1")
        self.assertEqual(len(c1["payload"]["constraints"]), 2)  # old archive keeps chain
        self.assertEqual(len(c2["payload"]["constraints"]), 1)


class TestS20TwoRouteReconciliation(unittest.TestCase):
    def _desk(self):
        desk = TournamentDesk(season_id="S20-SEASON", period="p", roster=sc.s20_roster(),
                              registrations=sc.s20_registrations(), seal=DESK_SEAL)
        desk.ingest_match(sc.s20_match_jia_bing(), received_at="t")
        desk.ingest_match(sc.s20_match_yi_wu(), received_at="t")
        return desk

    def test_pause_swap_offline_full_then_pair_reconcile(self):
        desk = self._desk()
        full = desk.issue_full_cert(cert_id="FULL", issued_at="t")
        self.assertTrue(replay_certificate(full, DESK_SEAL)["replay_ok"])
        self.assertEqual(len(full["payload"]["roster"]), 20)

        t1 = terms_env("S20-SEASON", "bing", "jia", 2, terms_id="T1")
        d1f = decide(t1, full)
        self.assertEqual((d1f["verdict"], d1f["guaranteed_lead"]),
                         ("RETAIN_INCUMBENT", 1))
        pair1 = desk.issue_pair_cert(request_id="R1", challenger="jia", incumbent="bing", issued_at="t")
        d1p = decide(t1, pair1)
        rec1 = reconcile_routes(_decision_env("D1F", t1, full, d1f),
                                _decision_env("D1P", t1, pair1, d1p))
        self.assertTrue(rec1["checks"]["reconciled"])

        desk.pause()
        t2 = terms_env("S20-SEASON", "bing", "ding", 2, terms_id="T2", version=2, supersedes="T1")
        d2f = decide(t2, full)  # held full certificate decides the new pair offline
        self.assertEqual(d2f["guaranteed_lead"], -18)
        self.assertEqual(d2f["witness_order"][-1], "ding")
        with self.assertRaises(DeskPaused):
            desk.issue_pair_cert(request_id="R2", challenger="ding", incumbent="bing", issued_at="t")
        q = desk.queue_pair_request(request_id="R2", challenger="ding", incumbent="bing")
        self.assertEqual(q["receipt_kind"], "pair_voucher_queued")

        desk.resume()
        pair2 = desk.issue_pair_cert(request_id="R2", challenger="ding", incumbent="bing", issued_at="t")
        self.assertEqual([c["match_id"] for c in pair2["payload"]["constraints"]], ["M20_1"])
        self.assertTrue(pair2["payload"]["sufficiency"]["guarantee_preserved"])
        d2p = decide(t2, pair2)
        self.assertEqual(d2p["guaranteed_lead"], -18)
        self.assertEqual(d2p["witness_order"], d2f["witness_order"])

        rec2 = reconcile_routes(_decision_env("D2F", t2, full, d2f),
                                _decision_env("D2P", t2, pair2, d2p))
        self.assertTrue(rec2["checks"]["reconciled"], rec2["checks"])

    def test_pair_voucher_requires_existing_roster_pair(self):
        desk = self._desk()
        with self.assertRaises(ValueError):
            desk.issue_pair_cert(request_id="RX", challenger="ghost", incumbent="bing", issued_at="t")


class TestS4ReceiptsAndCycleSuspension(unittest.TestCase):
    def test_tie_missing_cycle_unplayed_and_suspension(self):
        desk = TournamentDesk(season_id="S4-EXCEPT", period="p", roster=sc.s4_roster(),
                              registrations=sc.s4_registrations(), seal=DESK_SEAL)
        desk.ingest_match(sc.s4_match_tie(), received_at="t")
        desk.ingest_match(sc.s4_match_missing(), received_at="t")
        for m in sc.s4_cycle_matches():
            desk.ingest_match(m, received_at="t")
        cert = desk.issue_full_cert(cert_id="S4", issued_at="t")
        payload = cert["payload"]
        kinds = {r["receipt_kind"] for r in payload["receipts"]}
        self.assertIn("tie_slip", kinds)
        self.assertIn("missing_document_slip", kinds)
        self.assertIn("cycle_conflict_report", kinds)
        self.assertIn("unplayed_team_notice", kinds)
        unplayed = next(r for r in payload["receipts"] if r["receipt_kind"] == "unplayed_team_notice")
        self.assertEqual(set(unplayed["team_ids"]), {"u1", "u2"})

        t = terms_env("S4-EXCEPT", "cb", "ca", 1, terms_id="T-S4")
        ev = decide(t, cert)
        self.assertEqual(ev["verdict"], "SUSPEND_CYCLE")
        self.assertEqual(set(ev["blockers"]), {"cycle", "missing_fixtures"})
        self.assertEqual({m["match_id"] for c in ev["cycle_conflicts"]
                          for m in c["conflicting_matches"]}, {"M_C1", "M_C2", "M_C3"})


class TestSealAndTamper(unittest.TestCase):
    def test_wrong_seal_and_tampered_payload_rejected(self):
        desk = s3_desk()
        cert = desk.issue_full_cert(cert_id="C-SEAL", issued_at="t")
        self.assertTrue(verify_envelope(cert, DESK_SEAL)[0])
        self.assertFalse(verify_envelope(cert, Seal("other", b"x" * 32))[0])

        tampered = copy.deepcopy(cert)
        tampered["payload"]["constraints"][0]["winner"] = "bing"
        ok, why = verify_envelope(tampered, DESK_SEAL)
        self.assertFalse(ok)
        self.assertIn("hash", why)
        ev = decide(terms_env("S3-CHAIN", "bing", "jia", 2), tampered)
        self.assertEqual(ev["verdict"], "INVALID_VOUCHER")

    def test_terms_seal_verified_when_seal_supplied(self):
        desk = s3_desk()
        cert = desk.issue_full_cert(cert_id="C-T", issued_at="t")
        good = terms_env("S3-CHAIN", "bing", "jia", 2)
        ev = evaluate_terms_against_cert(good, cert, DESK_SEAL, COMM_SEAL)
        self.assertEqual(ev["verdict"], "APPROVE_HANDOVER")
        bad_terms = seal_envelope(build_terms_payload(
            terms_id="T-BAD", season_id="S3-CHAIN", committee="C",
            incumbent="bing", challenger="jia", min_lead=2, issued_at="t"),
            Seal("forged", b"z" * 32))
        ev2 = evaluate_terms_against_cert(bad_terms, cert, DESK_SEAL, COMM_SEAL)
        self.assertEqual(ev2["verdict"], "INVALID_VOUCHER")
        self.assertTrue(any("任命条款签封" in r for r in ev2["reasons"]))

    def test_season_mismatch_rejected(self):
        desk = s3_desk()
        cert = desk.issue_full_cert(cert_id="C-M", issued_at="t")
        t = terms_env("OTHER-SEASON", "bing", "jia", 2)
        ev = decide(t, cert)
        self.assertEqual(ev["verdict"], "INVALID_VOUCHER")


def _decision_env(decision_id, terms, cert, evaluation):
    """Minimal decision envelope shape used by reconcile_routes."""
    from sim_audit.vouchers import build_decision_payload

    payload = build_decision_payload(
        decision_id=decision_id, request_id=f"REQ-{decision_id}", season_id=terms["payload"]["season_id"],
        route="test", terms_envelope=terms, cert_envelope=cert,
        evaluation=evaluation, decided_at="2026-12-02T00:00:00Z")
    return seal_envelope(payload, COMM_SEAL)


if __name__ == "__main__":
    unittest.main(verbosity=2)
