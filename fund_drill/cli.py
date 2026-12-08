"""Command-line entry point: python -m fund_drill.cli demo."""
from __future__ import annotations

import argparse
import unittest

from .demo import run_demo
from .rational import load_json
from .signing import verify_signature


def cmd_demo(args: argparse.Namespace) -> int:
    summary = run_demo(args.output)
    print(f"wrote drill bundle to {summary['output_dir']}")
    for cid, call in summary["final_call_status"].items():
        print(f"{cid}\t{call['member_id']}\t{call['status']}\t"
              f"issued={call['amount']}\tpaid={call['paid_confirmed']}")
    return 0


def cmd_verify_manifest(args: argparse.Namespace) -> int:
    doc = load_json(args.path)
    ok = verify_signature(doc, args.key.encode("utf-8"))
    print("signature_valid=" + str(ok).lower())
    return 0 if ok else 2


def cmd_selftest(_args: argparse.Namespace) -> int:
    loader = unittest.TestLoader()
    suite = loader.discover("tests", pattern="test_*.py")
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Default-fund drill platform")
    sub = parser.add_subparsers(dest="command", required=True)

    p_demo = sub.add_parser("demo", help="run the course-host end-to-end scenario")
    p_demo.add_argument("--output", default="output", help="output directory")
    p_demo.set_defaults(func=cmd_demo)

    p_verify = sub.add_parser("verify-manifest", help="verify an HMAC-signed manifest")
    p_verify.add_argument("path")
    p_verify.add_argument("--key", required=True)
    p_verify.set_defaults(func=cmd_verify_manifest)

    p_test = sub.add_parser("selftest", help="run the unittest suite")
    p_test.set_defaults(func=cmd_selftest)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
