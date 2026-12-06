"""两个可实际运行的业务入口。

入口一（批外客户递合并请求，收到新报告或按原编号回查延办）::

    python -m carbonchain.cli request --store <工作区> --flight <航班> \\
        --airport <机场账户> --date <出证日> --mode trustee|witness

入口二（按原编号回查；机场拿站级公开视图，审计/受托持授权看明细）::

    python -m carbonchain.cli query --store <工作区> --ref <RQ-/RPT-编号> \\
        --requester <主体> [--detail] [--on-day <日期>]
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict

from .authority import DEFERRED, ISSUED, Certifier, Deferral, Issuance
from .bootstrap import build_calculation_demo, build_disclosure_demo
from .station import TRUSTEE_MODE, WITNESS_MODE


def _cmd_init(args: argparse.Namespace) -> int:
    if args.demo == "calc":
        ids = build_calculation_demo(args.store)
    else:
        ids = build_disclosure_demo(args.store)
    print(json.dumps({"store": args.store, "demo": args.demo,
                      "piece_ids": ids}, ensure_ascii=False, indent=2))
    return 0


def _cmd_request(args: argparse.Namespace) -> int:
    certifier = Certifier(args.store)
    witnesses = (certifier.registry.witnesses_for(args.flight, args.date)
                 if args.mode == WITNESS_MODE else None)
    outcome = certifier.submit_merge(
        flight=args.flight, airport_id=args.airport,
        request_date=args.date, mode=args.mode, witnesses=witnesses)
    if isinstance(outcome, Deferral):
        payload = {"outcome": DEFERRED, **asdict(outcome)}
    else:
        assert isinstance(outcome, Issuance)
        payload = {"outcome": ISSUED, "report": asdict(outcome)}
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if payload["outcome"] == ISSUED else 2


def _cmd_query(args: argparse.Namespace) -> int:
    certifier = Certifier(args.store)
    try:
        result = certifier.query(
            args.ref, requester=args.requester,
            detail=args.detail, on_day=args.on_day)
    except KeyError as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False))
        return 3
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="carbonchain",
        description="虚构交通链碳排里程归集与出证（两个业务入口）")
    sub = parser.add_subparsers(dest="command", required=True)

    init = sub.add_parser("init", help="从零造一个演示工作区（固定小区块源）")
    init.add_argument("--store", required=True, help="工作区目录")
    init.add_argument("--demo", required=True,
                      choices=["calc", "disclosure"])
    init.set_defaults(func=_cmd_init)

    req = sub.add_parser("request", help="入口一：递交合并请求")
    req.add_argument("--store", required=True, help="工作区目录")
    req.add_argument("--flight", required=True)
    req.add_argument("--airport", required=True)
    req.add_argument("--date", required=True, help="出证日 YYYY-MM-DD")
    req.add_argument("--mode", required=True,
                     choices=[TRUSTEE_MODE, WITNESS_MODE])
    req.set_defaults(func=_cmd_request)

    qry = sub.add_parser("query", help="入口二：按原编号回查")
    qry.add_argument("--store", required=True, help="工作区目录")
    qry.add_argument("--ref", required=True, help="RQ-xxxx 或 RPT-xxxx-xxx")
    qry.add_argument("--requester", required=True,
                     help="查询主体（机场账户/审计人/受托席/承运商）")
    qry.add_argument("--detail", action="store_true",
                     help="请求分段来历（按查询日重新验权）")
    qry.add_argument("--on-day", default=None,
                     help="验权日期 YYYY-MM-DD，默认系统当天")
    qry.set_defaults(func=_cmd_query)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
