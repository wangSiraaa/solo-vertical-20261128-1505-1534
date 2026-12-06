"""Command-line entry point for the paper-review demonstration."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .demo import run_demo
from .security import json_safe


def _print_summary(report: dict) -> None:
    print("=" * 72)
    print(report["title"])
    print("核心结论：", report["rule_answer"])
    print("-" * 72)
    print("教材三例")
    for case in report["textbook_cases"]:
        print(
            f"  {case['name']:<24} caps={case['capital_prefix']} "
            f"first_cross={case['first_cross_beat']} "
            f"case={'YES' if case['case'] else 'NO'} "
            f"chain={'OK' if case['receipt_chain_valid'] else 'FAIL'}"
        )

    tie = report["same_beat_tie_drill"]
    print("-" * 72)
    print("两份同拍碰线答卷（同一席位、同一值班人）")
    for trial_id, item in tie["two_sheets"].items():
        outcome = item.get("signed_route_case") or item.get("signed_overflow")
        print(
            f"  {trial_id} reg={item['registration_no']} caps={item['capital_prefix']} "
            f"cross=B{item['first_cross_beat']} -> {outcome.get('case_id') or outcome.get('overflow_id')}"
        )
    cold = tie["cold_storage_drill"]
    print(
        "冷存演练:",
        f"signed_route_after_cold={cold['signed_prefix_still_verifies_after_cold']}",
        f"package_cold_replay={cold['package_replay_while_cold_ok']}",
        f"after_retrieval={cold['package_replay_after_retrieval_ok']}",
    )
    recon = tie["reconciliation"]
    print(
        "期末对账:",
        f"reconciled={recon['reconciled']} "
        f"signed_cases={recon['awarded_case_count_signed_route']} "
        f"package_cases={recon['awarded_case_count_package_route']} "
        f"manifest_sig={recon['manifest_signature_valid']}",
    )
    edge = report["anomaly_drill"]
    print("-" * 72)
    print("异常演练:", edge["classifications"], "receipt_beats=", edge["receipt_beats"])
    print("=" * 72)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Paper strategy post-market review demo")
    parser.add_argument("command", nargs="?", default="demo", choices=["demo"])
    parser.add_argument("--output", "-o", type=Path, help="Write full JSON report to this path")
    args = parser.parse_args(argv)

    report = run_demo()
    _print_summary(report)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("w", encoding="utf-8") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=2, default=json_safe)
        print(f"Full JSON report written to {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
