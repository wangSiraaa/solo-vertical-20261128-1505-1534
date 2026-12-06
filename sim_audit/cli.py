"""Command line entry point.

Examples
--------
python -m sim_audit.cli verify out/certificates/CERT-S20-FULL-v1.json
python -m sim_audit.cli verify out/certificates/PAIR-S20-SEASON-ding-bing-v1.json
python -m sim_audit.cli decide \
    --cert out/certificates/CERT-S20-FULL-v1.json \
    --terms out/terms/TERMS-S20-T2-DING-K2.json \
    --out out/decisions/DEC-CLI-R2-full.json
python -m sim_audit.cli verify-decision out/decisions/DEC-S3-v1-T1-APPROVE.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone

from .committee import evaluate_terms_against_cert, reconcile_routes  # noqa: F401
from .signing import load_seal_key, seal_envelope, verify_envelope
from .store import read_json, write_json
from .vouchers import build_decision_payload, replay_certificate

WORKSPACE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_DESK_KEY = os.path.join(WORKSPACE, "keys", "desk.key")
DEFAULT_COMMITTEE_KEY = os.path.join(WORKSPACE, "keys", "committee.key")


def _print(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def cmd_verify(args: argparse.Namespace) -> int:
    env = read_json(args.cert)
    seal = load_seal_key(args.desk_key)
    report = replay_certificate(env, seal)
    _print(report)
    return 0 if report.get("replay_ok") else 1


def cmd_verify_decision(args: argparse.Namespace) -> int:
    env = read_json(args.decision)
    seal = load_seal_key(args.committee_key)
    ok, why = verify_envelope(env, seal)
    print(json.dumps({"decision": env.get("payload", {}).get("decision_id"),
                     "signature_ok": ok, "reason": why,
                     "verdict": env.get("payload", {}).get("evaluation", {}).get("verdict"),
                     "guaranteed_lead": env.get("payload", {}).get("evaluation", {}).get("guaranteed_lead")},
                    ensure_ascii=False, indent=2))
    return 0 if ok else 1


def cmd_decide(args: argparse.Namespace) -> int:
    terms_env = read_json(args.terms)
    cert_env = read_json(args.cert)
    desk_seal = load_seal_key(args.desk_key)
    committee_seal = load_seal_key(args.committee_key)
    evaluation = evaluate_terms_against_cert(terms_env, cert_env, desk_seal, committee_seal)
    tp = terms_env["payload"]
    cp = cert_env["payload"]
    decided_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    decision_id = f"DEC-CLI-{tp['terms_id']}-{cp['cert_id']}"
    payload = build_decision_payload(
        decision_id=decision_id,
        request_id=f"REQ-CLI-{tp['terms_id']}",
        season_id=tp["season_id"],
        route="full_certificate_offline" if cp["kind"] == "evaluation_certificate_full"
        else "pair_certificate",
        terms_envelope=terms_env,
        cert_envelope=cert_env,
        evaluation=evaluation,
        decided_at=decided_at,
    )
    decision_env = seal_envelope(payload, committee_seal, issued_at=decided_at)
    if args.out:
        write_json(args.out, decision_env)
    _print({
        "decision_id": decision_id,
        "decision_path": args.out,
        "verdict": evaluation["verdict"],
        "handover_authorized": evaluation["handover_authorized"],
        "guaranteed_lead": evaluation["guaranteed_lead"],
        "required_lead": evaluation["required_lead"],
        "witness_order": evaluation.get("witness_order"),
        "reasons": evaluation["reasons"],
    })
    return 0 if evaluation["verdict"] in ("APPROVE_HANDOVER", "RETAIN_INCUMBENT") else 2


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="sim_audit.cli", description="Evidence-based strategy-seat promotion audit")
    sub = p.add_subparsers(dest="cmd", required=True)

    pv = sub.add_parser("verify", help="verify seal and independently replay a 评比证")
    pv.add_argument("cert")
    pv.add_argument("--desk-key", default=DEFAULT_DESK_KEY)
    pv.set_defaults(func=cmd_verify)

    pd = sub.add_parser("verify-decision", help="verify a sealed appointment decision")
    pd.add_argument("decision")
    pd.add_argument("--committee-key", default=DEFAULT_COMMITTEE_KEY)
    pd.set_defaults(func=cmd_verify_decision)

    pc = sub.add_parser("decide", help="evaluate terms against a certificate and seal a decision")
    pc.add_argument("--cert", required=True)
    pc.add_argument("--terms", required=True)
    pc.add_argument("--desk-key", default=DEFAULT_DESK_KEY)
    pc.add_argument("--committee-key", default=DEFAULT_COMMITTEE_KEY)
    pc.add_argument("--out", default=None)
    pc.set_defaults(func=cmd_decide)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
