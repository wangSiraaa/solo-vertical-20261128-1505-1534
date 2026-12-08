"""Render a playable page for a buyer from reconstructed attribution.

The page is assembled *only* from fields the chain allows to be published
for the certificate's promised issuance.  Missing language parts are
withheld -- individually, with a recorded reason -- never substituted with
another issuance's creator or another language's subtitle.  Every released
part carries the basis (digests, ledger grant, migration) it was drawn from,
so an acceptor can re-verify without relying on any pre-baked signature in
the sample.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from .digest import bytes_digest
from .errors import MissingLanguageMaterial, NameNotAllowed
from .model import (
    Certificate, Corpus, DirectCredit, LedgerRef, PageBytes,
    RightsLedger,
)
from .reconstruct import LanguageAttribution, attribution_material


# --------------------------------------------------------------------------
# Page value objects
# --------------------------------------------------------------------------
@dataclass
class PagePart:
    language: str
    display_name: str
    fields: dict            # only publishable fields
    fragment_digest: str
    carrier_cabinet: str | None
    basis: dict

    def as_dict(self) -> dict:
        return {
            "language": self.language,
            "display_name": self.display_name,
            "fields": dict(self.fields),
            "fragment_digest": self.fragment_digest,
            "carrier_cabinet": self.carrier_cabinet,
            "basis": dict(self.basis),
        }


@dataclass
class PageArtifact:
    buyer: str
    cert_id: str
    issuance: str
    work_title: str
    parts: list[PagePart]
    withheld: list[dict]
    page_bytes: bytes
    page_digest: str
    evidence: dict

    @property
    def openable(self) -> bool:
        return bool(self.parts)

    def to_html(self) -> str:
        """The exact bytes that were digested when the page was built."""
        return self.page_bytes.decode("utf-8")

    def as_dict(self) -> dict:
        return {
            "buyer": self.buyer,
            "cert_id": self.cert_id,
            "issuance": self.issuance,
            "work_title": self.work_title,
            "openable": self.openable,
            "parts": [p.as_dict() for p in self.parts],
            "withheld": list(self.withheld),
            "page_digest": self.page_digest,
            "evidence": dict(self.evidence),
        }


# --------------------------------------------------------------------------
# Building the page
# --------------------------------------------------------------------------
def build_playback_page(corpus: Corpus, *, cert_id: str, buyer: str,
                        issuance: str | None = None,
                        requested_languages: Iterable[str] | None = None,
                        name_choices: dict[str, str] | None = None,
                        language_choice: str | None = None,
                        public_name_range: dict[str, Iterable[str]] | None = None,
                        ) -> PageArtifact:
    """Assemble an openable page for ``buyer`` from the promised issuance.

    ``name_choices`` lets the gallery pick, per language, one of the
    *creator-permitted* public names (e.g. an approved pseudonym).  Choosing
    a name never changes which issuance's ledger supplies the permission.

    ``public_name_range`` is the gallery's *current* publishable name scope
    per language (what the curator is permitted to make public right now).
    The shown name must lie in the intersection of the creator's permitted
    names and this range; if the range has narrowed onto a pseudonym, the
    page shows the permitted pseudonym -- still from the promised issuance.

    ``language_choice`` restricts the released page to a single language
    (the gallery's available/installable language); the others are withheld
    with a "not installed" reason rather than silently dropped.
    """
    cert = corpus.get_certificate(cert_id)
    name_choices = dict(name_choices or {})
    name_range = {lang: tuple(v) for lang, v in (public_name_range or {}).items()}

    requested = list(requested_languages) if requested_languages is not None else None
    # ``language_choice`` narrows *release*, not *reconstruction*: still
    # reconstruct every promised language so the others are recorded as
    # explicit not-installed withholdings rather than silently dropped.
    if language_choice is not None:
        requested = list(requested_languages) if requested_languages is not None else None

    report = attribution_material(corpus, cert_id, issuance, request_languages=requested)

    ledger: RightsLedger | None = None
    if isinstance(cert.credit, LedgerRef):
        ledger = corpus.ledgers.get(str(cert.credit.ledger_digest))

    parts: list[PagePart] = []
    withheld: list[dict] = []
    part_evidence: list[dict] = []

    for la in report.languages:
        # If the gallery has not installed this language, withhold it clearly.
        if language_choice is not None and la.language != language_choice:
            withheld.append({
                "language": la.language, "code": "not_installed",
                "message": f"gallery has not installed {la.language}",
            })
            continue

        blockers = list(la.blockers)
        # Name selection must be permitted by the *applicable ledger grant*.
        display = la.display_name
        if display is None:
            # already blocked above; ensure a blocker exists
            if not blockers:
                blockers.append(MissingLanguageMaterial(
                    f"no permitted name for {la.language}",
                    detail={"language": la.language}).as_dict())
        else:
            permitted = _permitted_names(cert, ledger, la)
            narrowed = la.language in name_range
            if la.language in name_choices:
                chosen = name_choices[la.language]
                allowed = _check_name(corpus, cert, ledger, la, chosen)
                if allowed is None:
                    blockers.append(NameNotAllowed(
                        f"requested public name {chosen!r} is not permitted for {la.language}",
                        detail={"language": la.language, "requested": chosen,
                                "permitted": permitted}).as_dict())
                else:
                    display = allowed
            # The gallery's current public range can narrow what may be shown.
            # Intersect with the creator-permitted names; if empty, refuse.
            if narrowed:
                scanned = list(name_range[la.language])
                candidates = [n for n in permitted if n in scanned]
                if not candidates:
                    blockers.append(NameNotAllowed(
                        f"no creator-permitted name is within the gallery's "
                        f"current publishable range for {la.language}",
                        detail={"language": la.language,
                                "permitted": permitted,
                                "range": scanned}).as_dict())
                elif display not in candidates:
                    # Narrow to a permitted name inside the current range
                    # (e.g. a pseudonym the creator already allows).
                    display = candidates[0]

        if blockers:
            withheld.extend({"language": la.language, **b} for b in blockers)
            continue

        frag = corpus.fragment(la.promised_digest)
        if frag is None:  # pragma: no cover - guarded above
            withheld.append({"language": la.language, "code": "missing_language_material",
                             "message": "promised fragment not loaded"})
            continue

        publishable = set(la.publishable_fields)
        fields = _publishable_fields(frag, publishable, la.footnote_lines)

        basis = {
            "certificate": str(cert.address),
            "certificate_signature": cert.signature,
            "manifest": str(cert.manifest_digest),
            "issuance": la.language and report.issuance,
            "language": la.language,
            "promised_digest": la.promised_digest,
            "carrier_digest": la.carrier_digest,
            "carrier_cabinet": la.carrier_cabinet,
            "same_promise": la.same_promise,
            "credit_mode": cert.credit.mode,
            "publishable_fields": sorted(publishable),
            "footnote_lines": la.footnote_lines,
            "name_source": _name_source(cert, ledger, la),
        }
        if ledger is not None:
            basis["ledger"] = str(ledger.address)
            basis["ledger_id"] = ledger.ledger_id
        parts.append(PagePart(
            language=la.language, display_name=display, fields=fields,
            fragment_digest=la.promised_digest, carrier_cabinet=la.carrier_cabinet,
            basis=basis,
        ))
        part_evidence.append(basis)

    html = _assemble_html(cert, buyer, report, parts, withheld)
    page_digest = bytes_digest(html.encode("utf-8"))
    evidence = {
        "buyer": buyer,
        "certificate": str(cert.address),
        "certificate_signature": cert.signature,
        "issuance": report.issuance,
        "manifest": str(cert.manifest_digest),
        "credit_mode": cert.credit.mode,
        "ledger": str(ledger.address) if ledger is not None else None,
        "released": [p.language for p in parts],
        "withheld": [w["language"] for w in withheld],
        "parts": part_evidence,
        "page_digest": page_digest,
    }
    return PageArtifact(
        buyer=buyer, cert_id=cert.cert_id, issuance=report.issuance,
        work_title=cert.work_title, parts=parts, withheld=withheld,
        page_bytes=html.encode("utf-8"), page_digest=page_digest,
        evidence=evidence,
    )


def _permitted_names(cert: Certificate, ledger: RightsLedger | None,
                     la: LanguageAttribution) -> list[str]:
    if isinstance(cert.credit, DirectCredit):
        n = cert.credit.names.get(la.language)
        return [n] if n else []
    if ledger is None:
        return []
    grant = ledger.grant_for(la.language)
    return list(grant.public_names) if grant else []


def _check_name(corpus: Corpus, cert: Certificate, ledger: RightsLedger | None,
                la: LanguageAttribution, requested: str) -> str | None:
    if isinstance(cert.credit, DirectCredit):
        n = cert.credit.names.get(la.language)
        return n if requested == n else None
    if ledger is None:
        return None
    grant = ledger.grant_for(la.language)
    if grant is None or not grant.publishable:
        return None
    return grant.allowed(requested)


def _name_source(cert: Certificate, ledger: RightsLedger | None,
                 la: LanguageAttribution) -> dict:
    if isinstance(cert.credit, DirectCredit):
        return {"mode": "direct"}
    if ledger is None:
        return {"mode": "ledger", "ledger": None}
    grant = ledger.grant_for(la.language)
    return {
        "mode": "ledger",
        "ledger_id": ledger.ledger_id,
        "grant_name": grant.name if grant else None,
        "public_names": list(grant.public_names) if grant else [],
    }


def _publishable_fields(frag: PageBytes, publishable: set[str],
                        footnote_lines: int | None) -> dict:
    out: dict = {}
    if "title" in publishable:
        out["title"] = frag.title
    if "subtitle" in publishable:
        out["subtitle"] = frag.subtitle
    if "visible_signature" in publishable:
        out["visible_signature"] = frag.visible_signature
    if "body" in publishable:
        out["body"] = frag.body
    if "footnote_lines" in publishable:
        lines = list(frag.footnote_lines)
        if footnote_lines is not None:
            lines = lines[:footnote_lines]
        out["footnote_lines"] = lines
    return out


def _assemble_html(cert: Certificate, buyer: str, report, parts: list[PagePart],
                   withheld: list[dict]) -> str:
    import html as _html
    rows = []
    for p in parts:
        f = p.fields
        block = [
            f'<section class="part" lang="{_html.escape(p.language)}" '
            f'data-language="{_html.escape(p.language)}">'
        ]
        if "title" in f:
            block.append(f'<h2>{_html.escape(f["title"])}</h2>')
        if f.get("subtitle"):
            block.append(f'<p class="subtitle">{_html.escape(f["subtitle"])}</p>')
        if f.get("body"):
            block.append(f'<div class="body">{_html.escape(f["body"])}</div>')
        block.append(f'<p class="credit">{_html.escape(p.display_name)}</p>')
        for line in f.get("footnote_lines", []):
            block.append(f'<p class="footnote">{_html.escape(line)}</p>')
        if "visible_signature" in f:
            block.append(f'<p class="sig">{_html.escape(f["visible_signature"])}</p>')
        block.append('</section>')
        rows.append("".join(block))
    withheld_html = ""
    if withheld:
        withheld_html = ('<aside class="withheld">'
                         + "".join(
                             f'<p data-language="{_html.escape(w["language"])}">'
                             f'<strong>{_html.escape(w["language"])}</strong>: '
                             f'{_html.escape(w["code"])} &mdash; {_html.escape(w["message"])}</p>'
                             for w in withheld)
                         + '</aside>')
    lang = parts[0].language if parts else "und"
    return (
        '<!DOCTYPE html>\n<html lang="' + _html.escape(lang) + '">\n'
        '<head><meta charset="utf-8">'
        f'<title>{_html.escape(cert.work_title)}</title>'
        '<style>body{font-family:serif;max-width:48rem;margin:2rem auto}'
        '.part{border-bottom:1px solid #ccc;padding:1rem 0}'
        '.withheld{background:#f7f7f7;padding:1rem;margin-top:2rem}</style>'
        '</head><body>'
        f'<header><h1>{_html.escape(cert.work_title)}</h1>'
        f'<p class="buyer">Issued for {_html.escape(buyer)}</p></header>'
        + "".join(rows) + withheld_html
        + '</body></html>'
    )


def page_artifact(corpus: Corpus, artifact: PageArtifact, out_path: str,
                  *, also_evidence: bool = True) -> dict:
    """Write the openable page (and optionally its evidence sidecar) to disk."""
    import json
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(artifact.to_html())
    if also_evidence:
        ev_path = out_path.rsplit(".", 1)[0] + ".evidence.json"
        with open(ev_path, "w", encoding="utf-8") as fh:
            json.dump(artifact.evidence, fh, ensure_ascii=False, indent=2, sort_keys=True)
        return {"page": out_path, "evidence": ev_path}
    return {"page": out_path}
