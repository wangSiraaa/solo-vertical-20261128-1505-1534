"""Tournament desk (赛事台): ingests registered matches, keeps a versioned
correction archive, builds the constraint graph and issues the two voucher
kinds.  A paused desk refuses new pair certificates and queues requests with a
receipt; the full season certificate remains self-contained and offline-verifiable.
"""
from __future__ import annotations

from typing import Any

from .graph import (
    build_graph,
    cycle_reports,
    find_cycles,
    forced_relations,
    interchangeable_pairs,
    min_guaranteed_lead,
    pair_necessary_edges,
)
from .settlement import settle_match
from .signing import Seal, seal_envelope
from .vouchers import (
    build_full_cert_payload,
    build_pair_cert_payload,
    cycle_conflict_report,
    missing_document_receipt,
    pair_request_queue_receipt,
    tie_slip_receipt,
    unplayed_team_notice,
)


class DeskPaused(RuntimeError):
    pass


class CycleConflictError(ValueError):
    def __init__(self, cycles: list[dict[str, Any]]):
        self.cycles = cycles
        super().__init__(f"cycle conflict: {len(cycles)} cycle(s)")


class TournamentDesk:
    def __init__(
        self,
        *,
        season_id: str,
        period: str,
        roster: list[dict[str, str]],
        registrations: list[dict[str, Any]],
        seal: Seal,
        desk_name: str = "模拟基金赛事台",
    ):
        self.season_id = season_id
        self.period = period
        self.roster = roster
        self.roster_ids = [t["team_id"] for t in roster]
        self.registrations = registrations
        self.seal = seal
        self.desk_name = desk_name
        self.match_versions: dict[str, list[dict[str, Any]]] = {}
        self.current_spec: dict[str, dict[str, Any]] = {}
        self.receipts: dict[str, dict[str, Any]] = {}
        self.full_certs: list[dict[str, Any]] = []
        self.pair_certs: dict[tuple[str, str], dict[str, Any]] = {}
        self.pair_queue: list[dict[str, Any]] = []
        self.paused = False
        self._cert_seq = 0

    # ------------------------------------------------------------ ingestion
    def ingest_match(self, spec: dict[str, Any], *, note: str = "", received_at: str) -> dict[str, Any]:
        fid = spec.get("fixture_id", spec["match_id"])
        if not any(r["fixture_id"] == fid for r in self.registrations):
            raise ValueError(f"match {spec['match_id']} has no pre-registered fixture {fid}")
        if spec["season_id"] != self.season_id:
            raise ValueError("match belongs to another season")
        settlement = settle_match(spec)
        version = len(self.match_versions.get(spec["match_id"], [])) + 1
        archive_record = {
            "version": version,
            "received_at": received_at,
            "correction_note": note,
            "spec": spec,
            "settlement": settlement,
        }
        self.match_versions.setdefault(spec["match_id"], []).append(archive_record)
        self.current_spec[spec["match_id"]] = spec

        if settlement["verdict"] == "TIE":
            rcpt = tie_slip_receipt(settlement)
            self.receipts[rcpt["receipt_id"]] = rcpt
        elif settlement["verdict"] == "MISSING_DOCUMENT":
            rcpt = missing_document_receipt(settlement)
            self.receipts[rcpt["receipt_id"]] = rcpt
        return archive_record

    def resume(self) -> None:
        self.paused = False

    def pause(self) -> None:
        self.paused = True

    # ------------------------------------------------------------ current view
    def current_match_entries(self) -> list[dict[str, Any]]:
        entries = []
        for reg in self.registrations:
            mid = reg.get("match_id", reg["fixture_id"])
            if mid in self.current_spec:
                versions = self.match_versions[mid]
                entries.append({"spec": self.current_spec[mid], "settlement": versions[-1]["settlement"]})
        return entries

    def current_settlements(self) -> list[dict[str, Any]]:
        return [e["settlement"] for e in self.current_match_entries()]

    def current_constraints(self) -> list[dict[str, Any]]:
        from .vouchers import constraints_from_settlements

        return constraints_from_settlements(self.current_settlements())

    def fixture_status(self) -> dict[str, str]:
        from .vouchers import fixture_status_map

        by_fixture: dict[str, dict[str, Any]] = {}
        for s in self.current_settlements():
            by_fixture[s["fixture_id"]] = s
        return fixture_status_map(self.registrations, by_fixture)

    def period_complete(self) -> bool:
        return all(st in ("SETTLED_WIN", "SETTLED_TIE") for st in self.fixture_status().values())

    def build_ranking_analysis(self, constraints: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        constraints = self.current_constraints() if constraints is None else constraints
        graph = build_graph(self.roster_ids, constraints)
        cycles = cycle_reports(graph)
        forced = forced_relations(graph)
        inter = interchangeable_pairs(graph)
        # "未上场队" = on the roster but never named in any pre-registered
        # fixture pair.  Teams in tie/missing matches were adjudicated and have
        # their own receipts even though they produce no constraint edge.
        registered_teams = {t for reg in self.registrations for t in reg["pair"]}
        unplayed = [tid for tid in self.roster_ids if tid not in registered_teams]
        return {
            "feasible": not cycles,
            "cycle_count": len(cycles),
            "cycles": cycles,
            "forced_ahead_pairs": forced["forced_ahead_pairs"],
            "forced_ahead_count": forced["count"],
            "interchangeable_pairs": inter,
            "interchangeable_count": len(inter),
            "unplayed_teams": unplayed,
        }

    def current_receipts(self, analysis: dict[str, Any]) -> list[dict[str, Any]]:
        receipts = list(self.receipts.values())
        unplayed = analysis.get("unplayed_teams", [])
        if unplayed:
            notice = unplayed_team_notice(self.season_id, unplayed)
            receipts = [r for r in receipts if r["receipt_id"] != notice["receipt_id"]]
            receipts.append(notice)
        if analysis.get("cycles"):
            report = cycle_conflict_report(self.season_id, analysis["cycles"])
            receipts = [r for r in receipts if r["receipt_id"] != report["receipt_id"]]
            receipts.append(report)
        return receipts

    # ------------------------------------------------------------ certificates
    def issue_full_cert(
        self,
        *,
        cert_id: str | None = None,
        version: int = 1,
        prev_cert_id: str | None = None,
        correction_note: str = "",
        issued_at: str,
    ) -> dict[str, Any]:
        self._cert_seq += 1
        cert_id = cert_id or f"CERT-{self.season_id}-FULL-{self._cert_seq:04d}"
        entries = self.current_match_entries()
        constraints = self.current_constraints()
        analysis = self.build_ranking_analysis(constraints)
        status = self.fixture_status()
        complete = all(st in ("SETTLED_WIN", "SETTLED_TIE") for st in status.values())
        receipts = self.current_receipts(analysis)
        payload = build_full_cert_payload(
            cert_id=cert_id,
            season_id=self.season_id,
            period=self.period,
            desk_name=self.desk_name,
            roster=self.roster,
            registrations=self.registrations,
            match_entries=entries,
            receipts=receipts,
            cycles=analysis["cycles"],
            period_complete=complete,
            fixture_status=status,
            issued_at=issued_at,
            version=version,
            prev_cert_id=prev_cert_id,
            correction_note=correction_note,
            ranking_analysis={
                "feasible": analysis["feasible"],
                "forced_ahead_count": analysis["forced_ahead_count"],
                "forced_ahead_pairs": analysis["forced_ahead_pairs"],
                "interchangeable_count": analysis["interchangeable_count"],
                "interchangeable_pairs": analysis["interchangeable_pairs"],
                "unplayed_teams": analysis["unplayed_teams"],
            },
        )
        envelope = seal_envelope(payload, self.seal, issued_at=issued_at)
        self.full_certs.append(envelope)
        return envelope

    def queue_pair_request(
        self, *, request_id: str, challenger: str, incumbent: str, reason: str = "赛事台暂停计算"
    ) -> dict[str, Any]:
        receipt = pair_request_queue_receipt(self.season_id, request_id, challenger, incumbent, reason)
        self.pair_queue.append({"request_id": request_id, "challenger": challenger,
                                "incumbent": incumbent, "receipt": receipt})
        return receipt

    def issue_pair_cert(
        self, *, request_id: str, challenger: str, incumbent: str, issued_at: str,
        source_full_cert_id: str | None = None, version: int = 1,
    ) -> dict[str, Any]:
        if self.paused:
            raise DeskPaused(f"desk paused; pair request {request_id} must be queued")
        if challenger not in self.roster_ids or incumbent not in self.roster_ids:
            raise ValueError("pair teams must be on the season roster")
        constraints = self.current_constraints()
        graph = build_graph(self.roster_ids, constraints)
        full_cycles = cycle_reports(graph)
        status = self.fixture_status()
        missing = [{"fixture_id": fid, "status": st}
                   for fid, st in status.items() if st in ("MISSING_DOCUMENT", "PENDING")]

        necessary = pair_necessary_edges(graph, challenger, incumbent)
        nec_match_ids = sorted({e["match_id"] for e in necessary})
        entries_by_mid = {e["settlement"]["match_id"]: e for e in self.current_match_entries()}
        nec_entries = [entries_by_mid[mid] for mid in nec_match_ids if mid in entries_by_mid]
        nec_receipts = [r for r in self.current_receipts(self.build_ranking_analysis(constraints))
                        if r.get("match_id") in nec_match_ids]

        sub_graph = build_graph(self.roster_ids, necessary)
        sub_solved = min_guaranteed_lead(sub_graph, challenger, incumbent)
        if full_cycles:
            # A global cycle means no full table exists; the pair voucher carries
            # the blocker and the committee suspends.  Still compute the
            # projection result for diagnostic completeness when acyclic.
            full_result = None
        else:
            full_solved = min_guaranteed_lead(graph, challenger, incumbent)
            full_result = {"guaranteed_lead": full_solved["guaranteed_lead"],
                           "witness_order": full_solved["witness_order"]}
            if full_solved["guaranteed_lead"] != sub_solved["guaranteed_lead"]:
                raise RuntimeError(
                    "pair projection not sufficient: "
                    f"full g={full_solved['guaranteed_lead']} subset g={sub_solved['guaranteed_lead']}")

        cert_id = f"PAIR-{self.season_id}-{challenger}-{incumbent}-v{version}"
        sufficiency = {
            "method": "weak_component_closure_of_pair",
            "included_edge_ids": [e["edge_id"] for e in necessary],
            "included_match_ids": nec_match_ids,
            "full_edge_count": len(constraints),
            "subset_guaranteed_lead": sub_solved["guaranteed_lead"],
            "full_guaranteed_lead": None if full_result is None else full_result["guaranteed_lead"],
            "guarantee_preserved": full_result is not None
            and full_result["guaranteed_lead"] == sub_solved["guaranteed_lead"],
            "canonical_witness_identical_on_subset": full_result is not None
            and full_result["witness_order"] == sub_solved["witness_order"],
            "full_cycle_count": len(full_cycles),
        }
        desk_result = full_result or {
            "guaranteed_lead": sub_solved["guaranteed_lead"],
            "witness_order": sub_solved["witness_order"],
        }
        payload = build_pair_cert_payload(
            cert_id=cert_id,
            season_id=self.season_id,
            desk_name=self.desk_name,
            roster=self.roster,
            request={"request_id": request_id, "challenger": challenger, "incumbent": incumbent},
            necessary_constraints=necessary,
            necessary_entries=nec_entries,
            included_receipts=nec_receipts,
            sufficiency=sufficiency,
            desk_result=desk_result,
            source_full_cert_id=source_full_cert_id or (self.full_certs[-1]["payload"]["cert_id"]
                                                        if self.full_certs else "UNARCHIVED"),
            issued_at=issued_at,
            version=version,
        )
        payload["relevant_cycle_conflicts"] = full_cycles
        payload["period_blockers"] = {"missing_fixtures": missing, "cycle_count": len(full_cycles)}
        envelope = seal_envelope(payload, self.seal, issued_at=issued_at)
        self.pair_certs[(challenger, incumbent)] = envelope
        return envelope
