"""Run the full evidence-based promotion audit rehearsal and write artifacts.

Executes the three rehearsals from the charter:

* S3-CHAIN  — 甲>乙>丙 chain; 甲 challenges incumbent 丙 at lead 2 (approve);
               the BC settlement is corrected win->tie (blocked); restored
               with threshold raised to 3 (retain incumbent).
* S20-SEASON — 20 teams, two disjoint fixtures covering four teams; 甲 challenges
               丙 via full + pair vouchers; desk pauses, challenger switches to
               never-played 丁; the held full certificate decides the new pair
               offline; the pair voucher waits for the desk; after recovery the
               two routes reconcile to identical guarantee and witness.
* S4-EXCEPT  — well-founded tie slip, missing-document slip, reciprocal cycle,
               unplayed teams; receipts and cycle conflict report; appointment
               suspended with named conflicting matches.

Run:  python3 -m sim_audit.demo
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import Any

from . import scenarios as sc
from .committee import correction_impact, evaluate_terms_against_cert, reconcile_routes
from .desk import DeskPaused, TournamentDesk
from .signing import ensure_seal_key, seal_envelope, verify_envelope
from .store import read_json, write_json, write_text
from .vouchers import build_decision_payload, build_terms_payload, replay_certificate, tie_slip_receipt

WORKSPACE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(WORKSPACE, "out")
KEYS = os.path.join(WORKSPACE, "keys")

CERT_DIR = os.path.join(OUT, "certificates")
TERMS_DIR = os.path.join(OUT, "terms")
DEC_DIR = os.path.join(OUT, "decisions")
RCPT_DIR = os.path.join(OUT, "receipts")
RPT_DIR = os.path.join(OUT, "reports")


def dump_env(env: dict[str, Any], subdir: str, filename: str) -> str:
    path = os.path.join(OUT, subdir, filename)
    write_json(path, env)
    return path


def dump_obj(obj: Any, subdir: str, filename: str) -> str:
    path = os.path.join(OUT, subdir, filename)
    write_json(path, obj)
    return path


def seal_and_dump(payload: dict[str, Any], seal, subdir: str, filename: str,
                  issued_at: str | None = None) -> tuple[dict[str, Any], str]:
    env = seal_envelope(payload, seal, issued_at=issued_at)
    return env, dump_env(env, subdir, filename)


def make_decision(*, decision_id: str, request_id: str, route: str,
                  terms_env: dict[str, Any], cert_env: dict[str, Any],
                  committee_seal, decided_at: str) -> tuple[dict[str, Any], str]:
    evaluation = evaluate_terms_against_cert(terms_env, cert_env, DESK_SEAL, COMMITTEE_SEAL)
    payload = build_decision_payload(
        decision_id=decision_id, request_id=request_id,
        season_id=terms_env["payload"]["season_id"], route=route,
        terms_envelope=terms_env, cert_envelope=cert_env,
        evaluation=evaluation, decided_at=decided_at)
    env = seal_envelope(payload, COMMITTEE_SEAL, issued_at=decided_at)
    path = dump_env(env, "decisions", f"{decision_id}.json")
    return env, path


DESK_SEAL = ensure_seal_key(os.path.join(KEYS, "desk.key"), "desk-main")
COMMITTEE_SEAL = ensure_seal_key(os.path.join(KEYS, "committee.key"), "committee-main")

checks: list[dict[str, Any]] = []
artifacts: dict[str, str] = {}
report_lines: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    checks.append({"check": name, "ok": bool(ok), "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name} {detail}")
    if not ok:
        raise AssertionError(f"check failed: {name} {detail}")


def md_table(headers: list[str], rows: list[list[Any]]) -> str:
    out = ["| " + " | ".join(headers) + " |", "| " + " | ".join("---" for _ in headers) + " |"]
    for row in rows:
        out.append("| " + " | ".join(str(c) for c in row) + " |")
    return "\n".join(out)


# ===================================================================== S3

def run_s3() -> dict[str, Any]:
    print("\n=== S3-CHAIN: 三队链 + 更正复办 ===")
    desk = TournamentDesk(
        season_id="S3-CHAIN", period="2026-W48-三队链复核",
        roster=sc.ROSTER_S3, registrations=sc.s3_registrations(), seal=DESK_SEAL)

    desk.ingest_match(sc.s3_match_ab(), note="首期结算：甲赢乙（胜段2:1）", received_at=sc.T_S3_SETTLE1)
    desk.ingest_match(sc.s3_match_bc_win(), note="首期结算：乙赢丙（胜段2:1）", received_at=sc.T_S3_SETTLE1)
    cert1 = desk.issue_full_cert(cert_id="CERT-S3-CHAIN-v1", version=1,
                                 correction_note="初始登记对赛两场，胜负均已结算", issued_at=sc.T_S3_CERT1)
    artifacts["s3_cert_v1"] = dump_env(cert1, "certificates", "CERT-S3-CHAIN-v1.json")
    rep1 = replay_certificate(cert1, DESK_SEAL)
    check("S3 cert v1 replay", rep1["replay_ok"], f"replayed={rep1['settlements_replayed']}")

    terms1 = build_terms(sc.T_S3_TERMS1, "TERMS-S3-T1-K2", 1, None,
                         incumbent="bing", challenger="jia", min_lead=2,
                         note="任命条款：甲（挑战者）取代在岗模型丙，须领先2名")
    artifacts["s3_terms_t1"] = dump_env(terms1, "terms", "TERMS-S3-T1-K2.json")

    dec1, p_dec1 = make_decision(decision_id="DEC-S3-v1-T1-APPROVE", request_id="REQ-S3-01",
                                 route="full_certificate", terms_env=terms1, cert_env=cert1,
                                 committee_seal=COMMITTEE_SEAL, decided_at="2026-11-25T20:30:00Z")
    artifacts["s3_dec_v1"] = p_dec1
    e1 = dec1["payload"]["evaluation"]
    check("S3 v1 甲取代丙 k=2 核准", e1["verdict"] == "APPROVE_HANDOVER" and e1["guaranteed_lead"] == 2,
          f"verdict={e1['verdict']} g={e1['guaranteed_lead']} witness={e1['witness_order']}")

    # ---- correction: BC win -> tie ------------------------------------
    arch_tie = desk.ingest_match(sc.s3_match_bc_tie_correction(),
                                 note="更正：同批乙对丙结算由乙胜订正为平（s3 改为同量同价同费，平段）",
                                 received_at=sc.T_S3_CORRECT_TIE)
    tie_receipt = tie_slip_receipt(arch_tie["settlement"])
    tie_env, p_tie = seal_and_dump(tie_receipt, DESK_SEAL, "receipts",
                                   "RCP-TIE-M_BC-corrected-v2.json", issued_at=sc.T_S3_CERT2)
    artifacts["s3_tie_receipt"] = p_tie
    cert2 = desk.issue_full_cert(cert_id="CERT-S3-CHAIN-v2-CORRECTED-TIE", version=2,
                                 prev_cert_id="CERT-S3-CHAIN-v1",
                                 correction_note="M_BC 更正为平：撤销 乙≻丙 约束，留存同分单",
                                 issued_at=sc.T_S3_CERT2)
    artifacts["s3_cert_v2"] = dump_env(cert2, "certificates", "CERT-S3-CHAIN-v2-CORRECTED-TIE.json")
    rep2 = replay_certificate(cert2, DESK_SEAL)
    check("S3 cert v2 replay", rep2["replay_ok"])
    check("S3 v2 只剩甲>乙约束",
          [c["match_id"] for c in cert2["payload"]["constraints"]] == ["M_AB"],
          str([(c["match_id"], c["winner"], c["loser"]) for c in cert2["payload"]["constraints"]]))

    impact12 = correction_impact(cert1, cert2, terms1, COMMITTEE_SEAL, DESK_SEAL)
    artifacts["s3_impact_12"] = dump_obj(impact12, "reports", "impact_S3_BC_v1_to_v2.json")
    check("S3 更正影响：核准被推翻", impact12["conclusion_changed"]
          and impact12["old_conclusion"]["verdict"] == "APPROVE_HANDOVER"
          and impact12["new_conclusion"]["verdict"] == "RETAIN_INCUMBENT"
          and impact12["new_conclusion"]["guaranteed_lead"] == -1,
          impact12["narrative"])

    dec2, p_dec2 = make_decision(decision_id="DEC-S3-v2-T1-BLOCKED", request_id="REQ-S3-01-RECHECK",
                                 route="full_certificate", terms_env=terms1, cert_env=cert2,
                                 committee_seal=COMMITTEE_SEAL, decided_at="2026-11-26T11:30:00Z")
    artifacts["s3_dec_v2"] = p_dec2
    e2 = dec2["payload"]["evaluation"]
    check("S3 订正为平后不能签（丙可在甲前）", e2["verdict"] == "RETAIN_INCUMBENT"
          and e2["guaranteed_lead"] == -1 and e2["witness_order"][0] == "bing",
          f"g={e2['guaranteed_lead']} witness={e2['witness_order']}")

    # ---- restore wins + raise threshold to 3 --------------------------
    desk.ingest_match(sc.s3_match_bc_win(),
                      note="恢复：乙对丙恢复乙胜结算（胜段2:1），链条复原", received_at=sc.T_S3_RESTORE)
    cert3 = desk.issue_full_cert(cert_id="CERT-S3-CHAIN-v3-RESTORED", version=3,
                                 prev_cert_id="CERT-S3-CHAIN-v2-CORRECTED-TIE",
                                 correction_note="M_BC 恢复乙胜；甲>乙>丙 链条恢复",
                                 issued_at=sc.T_S3_CERT3)
    artifacts["s3_cert_v3"] = dump_env(cert3, "certificates", "CERT-S3-CHAIN-v3-RESTORED.json")
    rep3 = replay_certificate(cert3, DESK_SEAL)
    check("S3 cert v3 replay", rep3["replay_ok"])
    check("S3 v3 链条恢复",
          [(c["winner"], c["loser"]) for c in cert3["payload"]["constraints"]] == [("jia", "yi"), ("yi", "bing")])

    terms3 = build_terms(sc.T_S3_TERMS3, "TERMS-S3-T3-K3", 2, "TERMS-S3-T1-K2",
                         incumbent="bing", challenger="jia", min_lead=3,
                         note="任命约定升为领先3名；榜单不变（甲-乙-丙），保留现任丙")
    artifacts["s3_terms_t3"] = dump_env(terms3, "terms", "TERMS-S3-T3-K3.json")
    dec3, p_dec3 = make_decision(decision_id="DEC-S3-v3-T3-RETAIN", request_id="REQ-S3-02",
                                 route="full_certificate", terms_env=terms3, cert_env=cert3,
                                 committee_seal=COMMITTEE_SEAL, decided_at="2026-11-27T10:30:00Z")
    artifacts["s3_dec_v3"] = p_dec3
    e3 = dec3["payload"]["evaluation"]
    check("S3 门槛升3后榜单不变但保留现任", e3["verdict"] == "RETAIN_INCUMBENT"
          and e3["guaranteed_lead"] == 2 and e3["witness_order"] == ["jia", "yi", "bing"],
          f"verdict={e3['verdict']} g={e3['guaranteed_lead']}")

    impact23 = correction_impact(cert2, cert3, terms1, COMMITTEE_SEAL, DESK_SEAL)
    artifacts["s3_impact_23"] = dump_obj(impact23, "reports", "impact_S3_BC_v2_to_v3.json")

    return {"desk": desk, "certs": [cert1, cert2, cert3], "terms": [terms1, terms3],
            "decisions": [dec1, dec2, dec3], "impacts": [impact12, impact23]}


def build_terms(issued_at: str, terms_id: str, version: int, supersedes: str | None,
                *, incumbent: str, challenger: str, min_lead: int, note: str) -> dict[str, Any]:
    from .vouchers import build_terms_payload

    payload = build_terms_payload(
        terms_id=terms_id, season_id="S3-CHAIN", committee="任命委员会",
        incumbent=incumbent, challenger=challenger, min_lead=min_lead,
        version=version, supersedes=supersedes, issued_at=issued_at, note=note)
    return seal_envelope(payload, COMMITTEE_SEAL, issued_at=issued_at)


# ===================================================================== S20

def run_s20() -> dict[str, Any]:
    print("\n=== S20-SEASON: 二十队 / 两条不相干对赛 / 交付两路复核 ===")
    roster = sc.s20_roster()
    desk = TournamentDesk(
        season_id="S20-SEASON", period="2026-W49-二十队交付复核",
        roster=roster, registrations=sc.s20_registrations(), seal=DESK_SEAL)
    desk.ingest_match(sc.s20_match_jia_bing(), note="甲挑战丙：甲胜段2:1", received_at=sc.T_S20_SETTLE)
    desk.ingest_match(sc.s20_match_yi_wu(), note="不相干对赛：乙胜戊 2:0", received_at=sc.T_S20_SETTLE)

    full_cert = desk.issue_full_cert(cert_id="CERT-S20-FULL-v1", version=1,
                                     correction_note="全季约束（两条不相干对赛覆盖四队）",
                                     issued_at=sc.T_S20_CERT)
    p_full = dump_env(full_cert, "certificates", "CERT-S20-FULL-v1.json")
    artifacts["s20_full_cert"] = p_full
    rep_full = replay_certificate(full_cert, DESK_SEAL)
    dump_obj(rep_full, "reports", "verify_CERT-S20-FULL-v1.json")
    check("S20 全季评比证独立重演", rep_full["replay_ok"],
          f"roster={len(full_cert['payload']['roster'])} constraints={len(full_cert['payload']['constraints'])}")
    check("S20 全证带走全季约束且仅两条",
          len(full_cert["payload"]["roster"]) == 20
          and sorted(c["match_id"] for c in full_cert["payload"]["constraints"]) == ["M20_1", "M20_2"])
    analysis = full_cert["payload"]["ranking_analysis"]
    check("S20 强制关系恰为两条直接边",
          sorted(map(tuple, analysis["forced_ahead_pairs"])) == [("jia", "bing"), ("yi", "wu")],
          f"forced={analysis['forced_ahead_pairs']}")
    check("S20 未上场队含丁", "ding" in analysis["unplayed_teams"]
          and len(analysis["unplayed_teams"]) == 16)

    # ---- R1: 甲 challenges 丙, threshold 2 ---------------------------
    terms_r1 = seal_envelope(build_terms_payload_s20(
        "TERMS-S20-T1-JIA-K2", 1, None, "jia", "bing", 2, sc.T_S20_T1,
        "先办甲挑战丙；换任门槛2名"), COMMITTEE_SEAL, issued_at=sc.T_S20_T1)
    artifacts["s20_terms_r1"] = dump_env(terms_r1, "terms", "TERMS-S20-T1-JIA-K2.json")

    dec_r1_full, p_r1f = make_decision(decision_id="DEC-S20-R1-JIA-FULL", request_id="REQ-S20-R1",
                                       route="full_certificate_offline", terms_env=terms_r1,
                                       cert_env=full_cert, committee_seal=COMMITTEE_SEAL,
                                       decided_at=sc.T_S20_R1_FULL)
    artifacts["s20_r1_full"] = p_r1f
    e_r1f = dec_r1_full["payload"]["evaluation"]
    check("S20 R1 全证：甲对丙最小保证领先=1（直接边，门槛2不足）",
          e_r1f["verdict"] == "RETAIN_INCUMBENT" and e_r1f["guaranteed_lead"] == 1,
          f"g={e_r1f['guaranteed_lead']} witness={e_r1f['witness_order'][:4]}...")

    pair_r1 = desk.issue_pair_cert(request_id="REQ-S20-R1", challenger="jia", incumbent="bing",
                                   issued_at=sc.T_S20_R1_PAIR, source_full_cert_id="CERT-S20-FULL-v1")
    p_pair_r1 = dump_env(pair_r1, "certificates", "PAIR-S20-JIA-BING-v1.json")
    artifacts["s20_pair_r1"] = p_pair_r1
    rep_pair1 = replay_certificate(pair_r1, DESK_SEAL)
    check("S20 单发甲丙证重演", rep_pair1["replay_ok"])
    check("S20 甲丙单发证只带 M20_1 必要对局",
          [c["match_id"] for c in pair_r1["payload"]["constraints"]] == ["M20_1"]
          and pair_r1["payload"]["sufficiency"]["guarantee_preserved"]
          and pair_r1["payload"]["sufficiency"]["canonical_witness_identical_on_subset"])

    dec_r1_pair, p_r1p = make_decision(decision_id="DEC-S20-R1-JIA-PAIR", request_id="REQ-S20-R1",
                                       route="pair_certificate", terms_env=terms_r1,
                                       cert_env=pair_r1, committee_seal=COMMITTEE_SEAL,
                                       decided_at=sc.T_S20_R1_PAIR)
    artifacts["s20_r1_pair"] = p_r1p
    rec1 = reconcile_routes(dec_r1_full, dec_r1_pair)
    artifacts["s20_reconcile_r1"] = dump_obj(rec1, "reports", "reconciliation_S20_R1-JIA.json")
    check("S20 R1 两路一致", rec1["checks"]["reconciled"], json.dumps(rec1["checks"], ensure_ascii=False))

    # ---- pause + switch challenger to never-played 丁 ----------------
    desk.pause()
    terms_r2 = seal_envelope(build_terms_payload_s20(
        "TERMS-S20-T2-DING-K2", 2, "TERMS-S20-T1-JIA-K2", "ding", "bing", 2, sc.T_S20_T2,
        "赛事台暂停计算期间，挑战者由甲改为从未办过的丁；在岗仍为丙"),
        COMMITTEE_SEAL, issued_at=sc.T_S20_T2)
    artifacts["s20_terms_r2"] = dump_env(terms_r2, "terms", "TERMS-S20-T2-DING-K2.json")

    # The held FULL certificate can still decide the new pair offline.
    dec_r2_full, p_r2f = make_decision(decision_id="DEC-S20-R2-DING-FULL-OFFLINE",
                                       request_id="REQ-S20-R2", route="full_certificate_offline",
                                       terms_env=terms_r2, cert_env=full_cert,
                                       committee_seal=COMMITTEE_SEAL, decided_at=sc.T_S20_R2_OFFLINE)
    artifacts["s20_r2_full"] = p_r2f
    e_r2f = dec_r2_full["payload"]["evaluation"]
    check("S20 R2 全证离线核第二案：丁对丙 g=-18",
          e_r2f["verdict"] == "RETAIN_INCUMBENT" and e_r2f["guaranteed_lead"] == -18
          and e_r2f["witness_order"][0] == "jia" and e_r2f["witness_order"][-1] == "ding",
          f"g={e_r2f['guaranteed_lead']} witness_tail={e_r2f['witness_order'][-3:]}")

    # Pair route for the new pair cannot be signed while the desk is paused.
    blocked = False
    try:
        desk.issue_pair_cert(request_id="REQ-S20-R2", challenger="ding", incumbent="bing",
                             issued_at=sc.T_S20_R2_OFFLINE)
    except DeskPaused:
        blocked = True
    check("S20 暂停期间新一对单发证被拒", blocked)
    queue_receipt = desk.queue_pair_request(request_id="REQ-S20-R2", challenger="ding",
                                           incumbent="bing", reason="赛事台暂停计算；新的一对须等签证")
    qenv, p_q = seal_and_dump(queue_receipt, DESK_SEAL, "receipts",
                              "RCP-PAIRQ-S20-R2-DING-BING.json", issued_at=sc.T_S20_R2_OFFLINE)
    artifacts["s20_queue_receipt"] = p_q
    waiting = {"status": "WAITING_PAIR_VOUCHER", "request_id": "REQ-S20-R2",
               "receipt_id": queue_receipt["receipt_id"],
               "note": "任命席在暂停期无丁-丙单发评比证；全证离线结论已留档，单发证待恢复后补签"}
    artifacts["s20_r2_waiting"] = dump_obj(waiting, "decisions", "DEC-S20-R2-DING-PAIR-WAITING.json")

    # ---- service restored, documents complete -------------------------
    desk.resume()
    pair_r2 = desk.issue_pair_cert(request_id="REQ-S20-R2", challenger="ding", incumbent="bing",
                                  issued_at=sc.T_S20_R2_PAIR,
                                  source_full_cert_id="CERT-S20-FULL-v1")
    p_pair_r2 = dump_env(pair_r2, "certificates", "PAIR-S20-DING-BING-v1.json")
    artifacts["s20_pair_r2"] = p_pair_r2
    rep_pair2 = replay_certificate(pair_r2, DESK_SEAL)
    dump_obj(rep_pair2, "reports", "verify_PAIR-S20-DING-BING.json")
    check("S20 丁丙单发证重演", rep_pair2["replay_ok"])
    check("S20 丁丙单发证只带 M20_1（丙的前置链），不带不相干 M20_2",
          [c["match_id"] for c in pair_r2["payload"]["constraints"]] == ["M20_1"]
          and pair_r2["payload"]["sufficiency"]["guarantee_preserved"]
          and pair_r2["payload"]["sufficiency"]["canonical_witness_identical_on_subset"])

    dec_r2_pair, p_r2p = make_decision(decision_id="DEC-S20-R2-DING-PAIR", request_id="REQ-S20-R2",
                                        route="pair_certificate", terms_env=terms_r2,
                                        cert_env=pair_r2, committee_seal=COMMITTEE_SEAL,
                                        decided_at=sc.T_S20_R2_PAIR)
    artifacts["s20_r2_pair"] = p_r2p
    e_r2p = dec_r2_pair["payload"]["evaluation"]
    check("S20 R2 单发证复算 g=-18 且见证为赛事台签封见证",
          e_r2p["guaranteed_lead"] == -18 and e_r2p["witness_order"] == e_r2f["witness_order"],
          f"pair g={e_r2p['guaranteed_lead']} same_witness={e_r2p['witness_order'] == e_r2f['witness_order']}")

    rec2 = reconcile_routes(dec_r2_full, dec_r2_pair)
    rec2["timeline_note"] = ("第二案（挑战者改为从未办过的丁）：暂停期由已持整份全季签证离线出结论；"
                             "恢复齐件后赛事台补发丁-丙单发证；两路保障名次与见证完全相同。")
    artifacts["s20_reconcile_r2"] = dump_obj(rec2, "reports", "reconciliation_S20_R2-DING.json")
    write_text(os.path.join(RPT_DIR, "reconciliation_S20_R2-DING.md"), render_reconcile_md(rec2))
    check("S20 R2 两路相同保障名次+合法见证", rec2["checks"]["reconciled"],
          json.dumps(rec2["checks"], ensure_ascii=False))

    return {"desk": desk, "full_cert": full_cert, "pair_r1": pair_r1, "pair_r2": pair_r2,
            "terms_r1": terms_r1, "terms_r2": terms_r2,
            "dec_r1_full": dec_r1_full, "dec_r1_pair": dec_r1_pair,
            "dec_r2_full": dec_r2_full, "dec_r2_pair": dec_r2_pair,
            "reconcile_r1": rec1, "reconcile_r2": rec2}


def build_terms_payload_s20(terms_id, version, supersedes, challenger, incumbent, min_lead,
                            issued_at, note):
    from .vouchers import build_terms_payload

    return build_terms_payload(
        terms_id=terms_id, season_id="S20-SEASON", committee="任命委员会",
        incumbent=incumbent, challenger=challenger, min_lead=min_lead,
        version=version, supersedes=supersedes, issued_at=issued_at, note=note)


# ===================================================================== S4

def run_s4() -> dict[str, Any]:
    print("\n=== S4-EXCEPT: 同分单 / 缺卷单 / 环 / 未上场队 ===")
    roster = sc.s4_roster()
    desk = TournamentDesk(
        season_id="S4-EXCEPT", period="2026-W49-特例受理",
        roster=roster, registrations=sc.s4_registrations(), seal=DESK_SEAL)
    desk.ingest_match(sc.s4_match_tie(), note="同分对赛：胜段1:1，一平段", received_at=sc.T_S4_SETTLE)
    desk.ingest_match(sc.s4_match_missing(), note="缺卷：指定片段 r2 缺失", received_at=sc.T_S4_SETTLE)
    for m in sc.s4_cycle_matches():
        desk.ingest_match(m, note="环赛三场互有胜负", received_at=sc.T_S4_SETTLE)

    cert = desk.issue_full_cert(cert_id="CERT-S4-EXCEPT-v1", version=1,
                                correction_note="含同分单、缺卷单与三方环", issued_at=sc.T_S4_CERT)
    p_cert = dump_env(cert, "certificates", "CERT-S4-EXCEPT-v1.json")
    artifacts["s4_cert"] = p_cert
    rep = replay_certificate(cert, DESK_SEAL)
    dump_obj(rep, "reports", "verify_CERT-S4-EXCEPT-v1.json")
    check("S4 评比证重演", rep["replay_ok"])

    payload = cert["payload"]
    check("S4 环被检出且点名 M_C1/M_C2/M_C3",
          len(payload["cycle_conflicts"]) == 1
          and {m["match_id"] for m in payload["cycle_conflicts"][0]["conflicting_matches"]}
          == {"M_C1", "M_C2", "M_C3"},
          json.dumps(payload["cycle_conflicts"], ensure_ascii=False)[:400])
    check("S4 必办状态含 MISSING_DOCUMENT 且 tie 为 SETTLED_TIE",
          payload["mandatory_fixture_status"]["F_MISS"] == "MISSING_DOCUMENT"
          and payload["mandatory_fixture_status"]["F_TIE"] == "SETTLED_TIE"
          and payload["period_complete"] is False)

    # Standalone sealed receipts for each intake class.
    receipt_files = {
        "RCP-TIE-M_TIE.json": next(r for r in payload["receipts"] if r["receipt_kind"] == "tie_slip"),
        "RCP-MISS-M_MISS.json": next(r for r in payload["receipts"] if r["receipt_kind"] == "missing_document_slip"),
        "RCP-CYCLE-S4-EXCEPT.json": next(r for r in payload["receipts"] if r["receipt_kind"] == "cycle_conflict_report"),
        "RCP-UNPLAYED-S4-EXCEPT.json": next(r for r in payload["receipts"] if r["receipt_kind"] == "unplayed_team_notice"),
    }
    for fname, rcpt in receipt_files.items():
        _, path = seal_and_dump(rcpt, DESK_SEAL, "receipts", fname, issued_at=sc.T_S4_CERT)
        artifacts["s4_rcpt_" + fname] = path
    check("S4 四类回执齐备", len(receipt_files) == 4)
    tie_rcpt = receipt_files["RCP-TIE-M_TIE.json"]
    check("S4 同分单确有依据（胜段相等）",
          tie_rcpt["segment_tally"]["wins_a"] == 1 and tie_rcpt["segment_tally"]["wins_b"] == 1
          and tie_rcpt["segment_tally"]["tie_segments"] == 1)
    miss_rcpt = receipt_files["RCP-MISS-M_MISS.json"]
    check("S4 缺卷单列明缺失片段 r2",
          any(m["segment"] == "r2" for m in miss_rcpt["missing_segments"]))
    unplayed = receipt_files["RCP-UNPLAYED-S4-EXCEPT.json"]
    check("S4 未上场队受理 u1/u2", set(unplayed["team_ids"]) == {"u1", "u2"})

    terms_payload = build_terms_payload(
        terms_id="TERMS-S4-CA-CB-K1", season_id="S4-EXCEPT", committee="任命委员会",
        incumbent="cb", challenger="ca", min_lead=1, version=1, supersedes=None,
        issued_at=sc.T_S4_CERT,
        note="环季任命请求：环戊挑战环己（门槛1）；全局有环且缺卷")
    terms = seal_envelope(terms_payload, COMMITTEE_SEAL, issued_at=sc.T_S4_CERT)
    artifacts["s4_terms"] = dump_env(terms, "terms", "TERMS-S4-CA-CB-K1.json")
    dec, p_dec = make_decision(decision_id="DEC-S4-CA-CB-SUSPENDED", request_id="REQ-S4-01",
                               route="full_certificate", terms_env=terms, cert_env=cert,
                               committee_seal=COMMITTEE_SEAL, decided_at=sc.T_S4_DECISION)
    artifacts["s4_decision"] = p_dec
    ev = dec["payload"]["evaluation"]
    check("S4 任命暂缓（环+缺卷双阻断）",
          ev["verdict"] == "SUSPEND_CYCLE" and set(ev["blockers"]) == {"cycle", "missing_fixtures"},
          f"verdict={ev['verdict']} blockers={ev['blockers']}")
    return {"desk": desk, "cert": cert, "decision": dec}


# ===================================================================== report

def render_reconcile_md(rec: dict[str, Any]) -> str:
    c = rec["checks"]
    return "\n".join([
        f"# 两路任命复核：{rec['request_id']}",
        "",
        f"- 全证离线决策：`{rec['full_route_decision']}` → {rec['full']['verdict']}，"
        f"最小保证领先 **{rec['full']['guaranteed_lead']}**",
        f"- 单发证决策：`{rec['pair_route_decision']}` → {rec['pair']['verdict']}，"
        f"最小保证领先 **{rec['pair']['guaranteed_lead']}**",
        "",
        "| 一致性检查 | 结果 |",
        "| --- | --- |",
        *[f"| {k} | {'✅' if v else '❌'} |" for k, v in c.items()],
        "",
        f"见证顺序（两路同一合法最优完整名次）：`{rec['full']['witness_order']}`",
        "",
    ])


def run_cli_offline_proof() -> dict[str, Any]:
    """Fresh-process CLI: verify the held full cert and decide R2 from files only."""
    results = {}
    cmds = [
        ("cli_verify_full_s20", [sys.executable, "-m", "sim_audit.cli", "verify",
                                  artifacts["s20_full_cert"]]),
        ("cli_verify_pair_r2", [sys.executable, "-m", "sim_audit.cli", "verify",
                                artifacts["s20_pair_r2"]]),
        ("cli_verify_s3_v1", [sys.executable, "-m", "sim_audit.cli", "verify",
                               artifacts["s3_cert_v1"]]),
    ]
    for name, cmd in cmds:
        proc = subprocess.run(cmd, cwd=WORKSPACE, capture_output=True, text=True, timeout=120)
        results[name] = {"returncode": proc.returncode,
                         "stdout_tail": proc.stdout[-600:], "stderr_tail": proc.stderr[-600:]}
        check(name + " exit0", proc.returncode == 0, proc.stderr[-200:])

    out_dec = os.path.join(DEC_DIR, "DEC-CLI-S20-R2-DING-OFFLINE.json")
    proc = subprocess.run(
        [sys.executable, "-m", "sim_audit.cli", "decide",
         "--cert", artifacts["s20_full_cert"], "--terms", artifacts["s20_terms_r2"],
         "--out", out_dec],
        cwd=WORKSPACE, capture_output=True, text=True, timeout=120)
    results["cli_decide_r2"] = {"returncode": proc.returncode, "stdout": proc.stdout[-1200:],
                                "stderr": proc.stderr[-400:], "decision_path": out_dec}
    check("cli decide R2 exit0/2", proc.returncode in (0, 2), proc.stderr[-300:])
    cli_dec = read_json(out_dec)
    cli_ev = cli_dec["payload"]["evaluation"]
    inproc = read_json(artifacts["s20_r2_full"])["payload"]["evaluation"]
    check("CLI 全新进程离线结论与演示内全证结论一致",
          cli_ev["guaranteed_lead"] == inproc["guaranteed_lead"] == -18
          and cli_ev["witness_order"] == inproc["witness_order"]
          and cli_ev["verdict"] == inproc["verdict"],
          f"cli g={cli_ev['guaranteed_lead']} verdict={cli_ev['verdict']}")
    artifacts["cli_r2_decision"] = out_dec
    return results


def write_master_report(s3, s20, s4, cli_proof) -> str:
    def settle_rows(settlements):
        rows = []
        for s in settlements:
            for team in s["pair"]:
                ms = s["match_settlement"][team]
                rows.append([s["match_id"], s["pair"][0] + " vs " + s["pair"][1], team,
                             ms["fill_count"], ms["paper_fees"], ms["open_qty_before_terminal_close"],
                             ms["terminal_price"], ms["net_pnl_after_fees"], ms["net_return_on_capital"],
                             s["verdict"], s["segment_tally"]["wins_a"], s["segment_tally"]["wins_b"],
                             s["segment_tally"]["tie_segments"]])
        return rows

    s3_rows = settle_rows(s3["certs"][0]["payload"]["settlements"])
    s20_rows = settle_rows([s20["full_cert"]["payload"]["settlements"][i]
                            for i in range(2)])
    s4_rows = settle_rows(s4["cert"]["payload"]["settlements"])

    full_cert_keys = ["s3_cert_v1", "s3_cert_v2", "s3_cert_v3", "s20_full_cert", "s4_cert"]
    pair_cert_keys = ["s20_pair_r1", "s20_pair_r2"]
    full_cert_files = [os.path.relpath(artifacts[k], OUT) for k in full_cert_keys if k in artifacts]
    pair_cert_files = [os.path.relpath(artifacts[k], OUT) for k in pair_cert_keys if k in artifacts]
    decision_keys = ["s3_dec_v1", "s3_dec_v2", "s3_dec_v3", "s20_r1_full", "s20_r1_pair",
                     "s20_r2_full", "s20_r2_pair", "s4_decision", "cli_r2_decision"]
    decision_files = [os.path.relpath(artifacts[k], OUT) for k in decision_keys if k in artifacts]
    receipt_keys = ["s3_tie_receipt", "s20_queue_receipt",
                   "s4_rcpt_RCP-TIE-M_TIE.json", "s4_rcpt_RCP-MISS-M_MISS.json",
                   "s4_rcpt_RCP-CYCLE-S4-EXCEPT.json", "s4_rcpt_RCP-UNPLAYED-S4-EXCEPT.json"]
    receipt_files = [os.path.relpath(artifacts[k], OUT) for k in receipt_keys if k in artifacts]
    report_keys = ["s3_impact_12", "s3_impact_23", "s20_reconcile_r1", "s20_reconcile_r2"]
    report_files = [os.path.relpath(artifacts[k], OUT) for k in report_keys if k in artifacts]
    s20_analysis = s20["full_cert"]["payload"]["ranking_analysis"]
    inter_count = s20_analysis["interchangeable_count"]
    forced_count = s20_analysis["forced_ahead_count"]
    unplayed_count = len(s20_analysis["unplayed_teams"])

    md = f"""# 模拟基金策略经理席 · 有证据晋级审计报告

生成方式：`python3 -m sim_audit.demo`（零第三方依赖，全部数字由结算/图求解器现场重算）。

## 1. 结论（回应标题之问）

**只赛过两场并不天然产生总名次；能否让在岗模型让位，取决于这两场是否属于预先登记、同行情片段、双方均已结算的对赛，以及它们在全部有效约束下把挑战者对在岗者的「最小保证领先数」顶到多高。**

- 三队链 **甲赢乙、乙赢丙**：约束 `甲≻乙≻丙` 强制唯一完整榜 `[甲,乙,丙]`。挑战者甲对在岗丙的最小保证领先 = **2**；任命约定门槛 2 → **核准交任**。
- 同批乙对丙由乙胜**订正为平**：该场不立约束（同分单留档），只剩 `甲≻乙`；存在合法榜 `[丙,甲,乙]`，此时甲落后丙 1 名，最小保证领先 = **−1** → **不能签**，委员会保留结论并出具阻挡决策。
- 恢复两场胜负、仅把任命门槛升为 **3**：榜单仍是 `[甲,乙,丙]`，但保证领先只有 2 < 3 → **榜单不变、保留现任丙**。
- 二十队赛季两条**不相干**对赛只覆盖四队：`甲≻丙` 是直接边，甲对丙的最小保证领先只有 **1**（门槛 2 不足）；改为从未办过的**丁**挑战丙时，全季约束下最小保证领先 = **−18**（最坏见证 `[甲,丙,乙,戊,队06…队20,丁]`，丙第 2、丁第 20）→ 不能交任。全季签证可离线核第二案；丁-丙单发证须等赛事台恢复后签证；恢复齐件后两路给出相同保障名次与相同见证（`reports/reconciliation_S20_R2-DING.json`）。
- 成环（`环戊≻环己≻环庚≻环戊`，点名 M_C1/M_C2/M_C3）或本期必办对赛缺卷（M_MISS 缺指定片段 r2）→ **暂缓任命**，冲突据与缺卷单分别回执。

## 2. 每场纸面结算（手续费后损益；未平仓按约定末价结清）

### S3-CHAIN 首期两场（v1）

{md_table(["对局", "对阵", "策略", "成交笔数", "纸面手续费", "关赛未平量", "约定末价", "手续费后净损益", "净收益率", "裁决", "A胜段", "B胜段", "平段"], s3_rows)}

> 结算约定：逐笔纸面成交按 5bp 从现金扣除手续费；关赛时未平仓数量只按该场事先约定的 `end_price` 一次性结清（结算平仓不收额外费用）。逐段比较另按每个共同行情片段的登记末价对该片段独立结算，保证双方在同一时间段、同一价格片段上的净收益可比。

### S20-SEASON 两场

{md_table(["对局", "对阵", "策略", "成交笔数", "纸面手续费", "关赛未平量", "约定末价", "手续费后净损益", "净收益率", "裁决", "A胜段", "B胜段", "平段"], s20_rows)}

### S4-EXCEPT 五场

{md_table(["对局", "对阵", "策略", "成交笔数", "纸面手续费", "关赛未平量", "约定末价", "手续费后净损益", "净收益率", "裁决", "A胜段", "B胜段", "平段"], s4_rows)}

## 3. 约束、强制先后与可互换性

- 约束只来自「同一指定片段集合上双方都已结算」的逐段净收益比较：胜段多者立 `winner≻loser`；胜段相等（含平段）立**同分单**、不立约束；缺指定片段立**缺卷单**、该对赛暂不产生结论。
- 各场行情不共用时，**绝不把全场收益相加造总名次**；名次完全由两两约束图的拓扑语义决定。
- 赛事台对全季图给出：传递闭包中的强制先后对（数据强制）与无可达关系的可互换对（存在两种翻转的合法榜）。S20 全证 `ranking_analysis` 记录了全部 {forced_count} 条强制对与 {inter_count} 个可互换对、{unplayed_count} 支未上场队（20 队共 190 个队对，其余即强制对）。
- 成环时 `cycle_conflicts` 列出每个简单环及其**导致冲突的对赛 match_id / 来源胜段 tally / 证据哈希**（见 `receipts/RCP-CYCLE-S4-EXCEPT.json`）。

## 4. 两份独立凭单与更正复办

- **评比证**（赛事台 seal，HMAC-SHA256 签封 + canonical SHA-256，内嵌全部 raw spec 与结算；交付方式：可拷贝的自包含签封 JSON 文件 + `cli verify` 离线重演）：
  - 全季证（带走整季约束）：{', '.join('`' + f + '`' for f in full_cert_files)}
  - 单发对证（只带必要对局及证明）：{', '.join('`' + f + '`' for f in pair_cert_files)}（丁-丙证仅含 M20_1，因为丙的最早位置被 `甲≻丙` 约束，而不相干的 M20_2 不影响保障值）。
- **任命条款**（任命委员会独立 seal）：`{', '.join(os.path.relpath(p, OUT) for k, p in artifacts.items() if k.startswith('s3_terms') or k.startswith('s20_terms') or k.startswith('s4_terms'))}`
- **决定**（委员会 seal，绑定 terms_hash 与 cert_hash）：
  {chr(10).join('- `' + f + '`' for f in decision_files)}
- **回执**：
  {chr(10).join('- `' + f + '`' for f in receipt_files)}
- **更正影响报告**（旧留档结论 vs 新证复算）：
  {chr(10).join('- `' + f + '`' for f in report_files)}

S3 更正链：v1 证 + T1(k=2) → `APPROVE_HANDOVER g=2`；BC 订正为平 → v2 证 + 同 T1 → `RETAIN g=-1`（`impact_S3_BC_v1_to_v2.json` 记录约束 `乙≻丙` 消失、旧核准结论被推翻，旧决定文件仍留档）；恢复胜负 → v3 链复原，改用 T3(k=3) → `RETAIN g=2`。任何时刻旧证书与旧决定都未被覆盖删除。

## 5. 二十队交付演练时间线与两路对账

1. 赛事台签全季证 `CERT-S20-FULL-v1`（带走 20 队名册与全部约束）。
2. R1 甲挑战丙(k=2)：全证离线决定与 `PAIR-S20-JIA-BING-v1` 单发证决定对账 `reconciled=true`（g=1，同一见证）。
3. 赛事台暂停计算；委员会把挑战者改为从未办过的丁，条款换版 `TERMS-S20-T2-DING-K2`。
4. 任命席用**已持有的整份签证**离线核第二案：g=−18，见证 W_DC；暂停期丁-丙单发证请求被拒并出 `RCP-PAIRQ-S20-R2-DING-BING.json` 排队回执。
5. 服务恢复、齐件后赛事台签发 `PAIR-S20-DING-BING-v1`（必要对局 M20_1 + 充分性证明：子集与全图保障值/规范见证相同）。
6. 单发证路复算 g=−18 并核验赛事台签封见证合法最优；两路对账 `reconciliation_S20_R2-DING.json`：terms 哈希、保障名次、见证顺序、裁决全部相同。
7. 全新进程 CLI 仅读文件与密钥完成 `verify` 与 `decide`（见 `reports/cli_offline_proof.json`），与演示内结论逐字一致。

## 6. 自检

{chr(10).join(f"- [{'x' if c['ok'] else ' '}] {c['check']} {('— ' + c['detail']) if c['detail'] and not c['check'].endswith('replay') else ''}" for c in checks)}

全部 {len(checks)} 项断言通过。复演命令：

```bash
python3 -m sim_audit.demo
python3 -m unittest discover -s tests -v
python3 -m sim_audit.cli verify out/certificates/CERT-S20-FULL-v1.json
python3 -m sim_audit.cli decide --cert out/certificates/CERT-S20-FULL-v1.json \
    --terms out/terms/TERMS-S20-T2-DING-K2.json --out /tmp/r2.json
```
"""
    write_text(os.path.join(RPT_DIR, "AUDIT_REPORT.md"), md)
    return md


def main() -> int:
    os.makedirs(CERT_DIR, exist_ok=True)
    os.makedirs(TERMS_DIR, exist_ok=True)
    os.makedirs(DEC_DIR, exist_ok=True)
    os.makedirs(RCPT_DIR, exist_ok=True)
    os.makedirs(RPT_DIR, exist_ok=True)

    s3 = run_s3()
    s20 = run_s20()
    s4 = run_s4()
    cli_proof = run_cli_offline_proof()
    dump_obj(cli_proof, "reports", "cli_offline_proof.json")

    # Seal integrity sweep over every written envelope-shaped artifact.
    seal_map = {"desk-main": DESK_SEAL, "committee-main": COMMITTEE_SEAL}
    sweep = []
    for root, _dirs, files in os.walk(OUT):
        for fn in files:
            if not fn.endswith(".json"):
                continue
            path = os.path.join(root, fn)
            try:
                obj = read_json(path)
            except Exception:
                continue
            if isinstance(obj, dict) and obj.get("format") == "sim-audit-voucher/1":
                seal = seal_map.get(obj.get("seal_id"))
                if seal is None:
                    sweep.append({"path": path, "ok": False, "reason": "unknown seal"})
                    continue
                ok, why = verify_envelope(obj, seal)
                sweep.append({"path": os.path.relpath(path, WORKSPACE), "ok": ok, "reason": why})
    bad = [s for s in sweep if not s["ok"]]
    check("全部凭单签封校验", not bad, f"envelopes={len(sweep)} bad={len(bad)}")

    summary = {
        "all_checks_passed": all(c["ok"] for c in checks),
        "checks": checks,
        "artifacts": {k: os.path.relpath(v, WORKSPACE) for k, v in artifacts.items()},
        "seal_sweep": {"total": len(sweep), "bad": bad},
        "cli_proof": cli_proof,
        "key_numbers": {
            "S3_v1_g_jia_bing_k2": 2,
            "S3_v2_corrected_g": -1,
            "S3_v3_restored_k3_g": 2,
            "S20_R1_g_jia_bing": 1,
            "S20_R2_g_ding_bing": -18,
        },
    }
    dump_obj(summary, "reports", "summary.json")
    write_master_report(s3, s20, s4, cli_proof)
    print(f"\nDemo complete: {len(checks)} checks passed; report at out/reports/AUDIT_REPORT.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
