"""Demonstrate the full acceptance workflow end to end.

Scenario assembled here (the brief's acceptance order):

1. A new language (zh) arrives after the original ja-only signing, and the
   archive can fetch it on request (request-as-scope).
2. The old cabinet 旧柜 is closed; the migration chain points at 新柜, so
   material is fetched from the new cabinet.
3. The gallery's public name scope has been narrowed to the creator-approved
   pseudonym 山室・別名.

Then we re-verify the delivered page and the withheld part, showing that
each has a recoverable basis:

* released page  -> portable evidence whose fragment digest == manifest promise
* withheld part  -> typed refusal with the promised digest + why it was held

Run:  python3 -m scripts.demo <workdir>
"""
from __future__ import annotations

import json
import os

import scripts.seed as seed
from certplay.model import Corpus
from certplay.render import build_playback_page, page_artifact
from certplay.folio import directory_entry, verify_directory_entry, fetch_material
from certplay.reconstruct import attribution_material


def main(root: str) -> dict:
    seed.build(root, variant="full")
    corpus = Corpus.from_directory(root)

    # 2) Close the old cabinet: only 新柜 is open for fetching.
    open_cabinets = ["新柜"]

    # 1) New language arrival: fetch minimal scope for both languages.
    fetched = fetch_material(corpus, cert_id="cert-yamemuro",
                             languages=["ja", "zh"],
                             available_cabinets=open_cabinets)

    # 3) Public scope narrowed.  For ja the creator-approved pseudonym is the
    #    only publishable name now; for zh the narrowed scope admits a name the
    #    creator did NOT approve, so zh must be withheld (but with a basis).
    art = build_playback_page(
        corpus, cert_id="cert-yamemuro", buyer="复验买家",
        public_name_range={"ja": ["山室・別名"], "zh": ["博物館之友"]},
    )

    out = os.path.join(root, "out")
    os.makedirs(out, exist_ok=True)
    written = page_artifact(corpus, art, os.path.join(out, "page.html"))

    # Portable evidence for the catalogue entry (ja only in minimal scope).
    entry = directory_entry(corpus, cert_id="cert-yamemuro", languages=["ja"],
                            resulting_bytes=art.page_bytes,
                            resulting_digest=art.page_digest)
    entry_path = os.path.join(out, "entry.json")
    with open(entry_path, "w", encoding="utf-8") as fh:
        json.dump(entry, fh, ensure_ascii=False, indent=2, sort_keys=True)

    # Re-verify the portable entry offline (embedded keys only).
    recheck = verify_directory_entry(entry, evidence_key=corpus.evidence_key,
                                     issuer_keys=corpus.issuer_keys)

    report = attribution_material(corpus, "cert-yamemuro")

    # Every withheld part must still have a recoverable basis: the promised
    # digest (what should have been shown) and the typed reason it was held.
    withheld_basis = []
    for w in art.withheld:
        lang = w["language"]
        matched = [l for l in report.languages if l.language == lang]
        wb = {
            "language": lang,
            "code": w.get("code"),
            "message": w.get("message"),
            "promised_digest": matched[0].promised_digest if matched else None,
            "same_promise": matched[0].same_promise if matched else None,
            "basis_issuance": report.issuance,
        }
        withheld_basis.append(wb)

    result = {
        "fetched_scope": fetched["scope"],
        "page": written,
        "released_parts": [
            {"language": p.language, "display_name": p.display_name,
             "promised_digest": p.fragment_digest,
             "basis_issuance": p.basis["issuance"]}
            for p in art.parts
        ],
        "withheld_parts": art.withheld,
        "withheld_basis": withheld_basis,
        "attribution_languages": [
            {"language": l.language, "released": l.released,
             "promised_digest": l.promised_digest,
             "same_promise": l.same_promise,
             "blockers": [b["code"] for b in l.blockers]}
            for l in report.languages
        ],
        "portable_entry_verify": recheck,
        "evidence_files": written,
    }
    with open(os.path.join(out, "result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2, sort_keys=True)
    return result


if __name__ == "__main__":
    import sys
    wd = sys.argv[1] if len(sys.argv) > 1 else "/tmp/certplay-demo"
    print(json.dumps(main(wd), ensure_ascii=False, indent=2, sort_keys=True))
