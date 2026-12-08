#!/usr/bin/env python3
"""Command-line front end for the certificate playback archive tools.

Usage examples::

  # Reviewer: audit what a certificate promised, mark 缺档 and look-alikes
  python3 -m certplay.cli audit --corpus corpus --cert cert-yamemuro
  python3 -m certplay.cli audit --corpus corpus --cert cert-yamemuro \
      --alternate-issuance 乙展期

  # Gallery: generate an openable page for a buyer
  python3 -m certplay.cli page --corpus corpus --cert cert-yamemuro \
      --buyer 买家 --language ja --name-range '{"ja":["山室・別名"]}' \
      --out out/page.html

  # Portable evidence for a catalogue entry (re-verify offline later)
  python3 -m certplay.cli folio --corpus corpus --cert cert-yamemuro \
      --language ja --out out/entry.json

  # Minimal material fetch for a playback request
  python3 -m certplay.cli fetch --corpus corpus --cert cert-yamemuro \
      --language ja --language zh --available-cabinet 旧柜
"""
from __future__ import annotations

import argparse
import json
import sys

from .model import Corpus
from .reconstruct import archive_audit
from .render import build_playback_page, page_artifact
from .folio import (
    directory_entry, verify_directory_entry, fetch_material,
)


def _load(args) -> Corpus:
    return Corpus.from_directory(args.corpus, evidence_key=args.evidence_key)


def _emit(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True))


def cmd_audit(args) -> int:
    corpus = _load(args)
    out = archive_audit(corpus, args.cert, issuance=args.issuance,
                        alternate_issuance=args.alternate_issuance)
    _emit(out)
    # Non-zero exit if anything is withheld, so scripts can gate on it.
    return 0 if not out["missing"] and not out["stale"] else 3


def cmd_page(args) -> int:
    corpus = _load(args)
    name_range = json.loads(args.name_range) if args.name_range else None
    name_choices = json.loads(args.name) if args.name else None
    artifact = build_playback_page(
        corpus, cert_id=args.cert, buyer=args.buyer, issuance=args.issuance,
        requested_languages=args.language or None,
        name_choices=name_choices,
        public_name_range=name_range,
        language_choice=args.single_language,
    )
    written = page_artifact(corpus, artifact, args.out, also_evidence=True)
    _emit({
        "openable": artifact.openable,
        "page": written["page"],
        "evidence": written.get("evidence"),
        "released": [p.language for p in artifact.parts],
        "withheld": artifact.withheld,
        "page_digest": artifact.page_digest,
    })
    return 0 if artifact.openable else 3


def cmd_folio(args) -> int:
    corpus = _load(args)
    entry = directory_entry(corpus, cert_id=args.cert, issuance=args.issuance,
                            languages=args.language or None)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(entry, fh, ensure_ascii=False, indent=2, sort_keys=True)
    res = verify_directory_entry(entry, evidence_key=corpus.evidence_key,
                                 issuer_keys=corpus.issuer_keys)
    _emit({"entry": args.out, "verify": res})
    return 0 if res["ok"] else 3


def cmd_verify_folio(args) -> int:
    corpus = _load(args) if args.corpus else None
    with open(args.entry, "r", encoding="utf-8") as fh:
        entry = json.load(fh)
    key = args.evidence_key
    keys = None
    if corpus is not None:
        key = corpus.evidence_key
        keys = corpus.issuer_keys
    res = verify_directory_entry(entry, evidence_key=key, issuer_keys=keys)
    _emit(res)
    return 0 if res["ok"] else 3


def cmd_fetch(args) -> int:
    corpus = _load(args)
    out = fetch_material(corpus, cert_id=args.cert, languages=args.language,
                         issuance=args.issuance,
                         available_cabinets=args.available_cabinet or None)
    _emit(out)
    return 0 if out["served"] else 3


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="certplay",
                                 description="Certificate playback archive tools")
    ap.add_argument("--corpus", default="corpus")
    ap.add_argument("--evidence-key", default="gallery-evidence-key")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("audit", help="reconstruct promised attribution + 缺档 marks")
    p.add_argument("--cert", required=True)
    p.add_argument("--issuance", default=None)
    p.add_argument("--alternate-issuance", default=None)
    p.set_defaults(func=cmd_audit)

    p = sub.add_parser("page", help="render an openable page for a buyer")
    p.add_argument("--cert", required=True)
    p.add_argument("--buyer", required=True)
    p.add_argument("--issuance", default=None)
    p.add_argument("--language", action="append", default=[])
    p.add_argument("--name", default=None,
                   help='per-language name choice JSON, e.g. {"ja":"山室・別名"}')
    p.add_argument("--name-range", default=None,
                   help='gallery public name range JSON, e.g. {"ja":["山室・別名"]}')
    p.add_argument("--single-language", default=None,
                   help="release only this installed language; others are withheld")
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_page)

    p = sub.add_parser("folio", help="build + verify a portable catalogue entry")
    p.add_argument("--cert", required=True)
    p.add_argument("--issuance", default=None)
    p.add_argument("--language", action="append", default=[])
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_folio)

    p = sub.add_parser("verify-folio", help="re-verify a portable entry offline")
    p.add_argument("--entry", required=True)
    p.set_defaults(func=cmd_verify_folio)

    p = sub.add_parser("fetch", help="minimal material fetch for a request scope")
    p.add_argument("--cert", required=True)
    p.add_argument("--issuance", default=None)
    p.add_argument("--language", action="append", required=True)
    p.add_argument("--available-cabinet", action="append", default=[])
    p.set_defaults(func=cmd_fetch)

    args = ap.parse_args(argv)
    try:
        return args.func(args)
    except Exception as exc:  # surface a typed refusal cleanly
        print(json.dumps({"error": type(exc).__name__, "message": str(exc)},
                         ensure_ascii=False, indent=2), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
