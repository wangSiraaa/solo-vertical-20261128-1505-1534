"""Reconstruct the attribution a certificate promised for an issuance.

This is the archive reviewer's tool.  Given only the materials *actually
loaded* (manifests, content fragments, signed ledgers, signed migration
tables) it produces the attribution material belonging to a requested
issuance, and -- crucially -- marks:

* which promised language parts are missing (缺档), and
* whether an alternative carrier really carries the *same promise* (same
  digest), versus merely looking the same (same visible title/signature but
  different bytes).

The chain's promises are fixed.  A short link may point at two different
byte blobs over time; a page that merely *looks* identical does not inherit
the certificate's promise.  So attribution is derived from the certificate's
manifest / ledger -- never from what a page happens to display.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

from .digest import normalize_digest, verify_signature, verify_bytes
from .errors import (
    MigrationMismatch, MissingPolicy, MissingLanguageMaterial,
    StaleBytes, NameNotAllowed,
)
from .model import (
    Certificate, Corpus, DirectCredit, LedgerRef, ManifestEntry,
    MigrationRow, MigrationTable, PageBytes, RightsLedger,
)


# --------------------------------------------------------------------------
# Result value objects
# --------------------------------------------------------------------------
@dataclass
class LanguageAttribution:
    """Attribution for one language, as promised by the chain."""

    language: str
    order_index: int
    promised_digest: str
    display_name: str | None = None
    source: str = "none"           # "direct" | "ledger" | "none"
    publishable_fields: tuple[str, ...] = ()
    footnote_lines: int | None = None
    # Where the bytes were found, if at all.
    carrier_cabinet: str | None = None
    carrier_digest: str | None = None
    same_promise: bool | None = None  # digest equality of carrier vs promise
    available: bool = False
    blockers: list[dict] = field(default_factory=list)

    def block(self, err) -> None:
        self.blockers.append(err.as_dict())

    @property
    def released(self) -> bool:
        return self.available and not self.blockers

    def as_dict(self) -> dict:
        return {
            "language": self.language,
            "order_index": self.order_index,
            "promised_digest": self.promised_digest,
            "display_name": self.display_name,
            "source": self.source,
            "publishable_fields": list(self.publishable_fields),
            "footnote_lines": self.footnote_lines,
            "carrier_cabinet": self.carrier_cabinet,
            "carrier_digest": self.carrier_digest,
            "same_promise": self.same_promise,
            "available": self.available,
            "released": self.released,
            "blockers": list(self.blockers),
        }


@dataclass
class AttributionReport:
    """The full reviewer-facing reconstruction for one issuance."""

    cert_id: str
    issuance: str
    work_title: str
    credit_mode: str
    policy_source: str | None
    languages: list[LanguageAttribution]
    manifest_digest: str
    manifest_ok: bool
    certificate_ok: bool
    notes: list[str] = field(default_factory=list)

    @property
    def missing(self) -> list[LanguageAttribution]:
        return [l for l in self.languages if not l.available]

    @property
    def stale(self) -> list[LanguageAttribution]:
        return [l for l in self.languages if l.available and l.same_promise is False]

    def as_dict(self) -> dict:
        return {
            "cert_id": self.cert_id,
            "issuance": self.issuance,
            "work_title": self.work_title,
            "credit_mode": self.credit_mode,
            "policy_source": self.policy_source,
            "manifest_digest": self.manifest_digest,
            "manifest_ok": self.manifest_ok,
            "certificate_ok": self.certificate_ok,
            "languages": [l.as_dict() for l in self.languages],
            "missing": [l.language for l in self.missing],
            "stale": [l.language for l in self.stale],
            "notes": list(self.notes),
        }


# --------------------------------------------------------------------------
# Chain verification
# --------------------------------------------------------------------------
def verify_chain(corpus: Corpus, cert: Certificate, manifest) -> tuple[bool, bool, list[str]]:
    """Verify the certificate's signature and that the manifest it names
    is present, correctly addressed, signed, and bound to this issuance."""
    notes: list[str] = []
    cert_ok = True
    key = corpus.key_for(cert.signer_key_id)
    if key is None:
        cert_ok = False
        notes.append(f"no issuer key for {cert.signer_key_id!r}")
    elif not verify_signature(key, cert.signed_payload(), cert.signature):
        cert_ok = False
        notes.append("certificate signature does not verify")

    manifest_ok = True
    if manifest is None:
        manifest_ok = False
        notes.append("manifest named by certificate is not loaded")
    else:
        if str(manifest.address) != str(cert.manifest_digest):
            manifest_ok = False
            notes.append("manifest address != certificate manifest_digest")
        mk = corpus.key_for(manifest.signer_key_id)
        if mk is None or not verify_signature(mk, manifest.signed_payload(), manifest.signature):
            manifest_ok = False
            notes.append("manifest signature does not verify")
        if manifest.cert_id != cert.cert_id:
            manifest_ok = False
            notes.append("manifest cert_id does not match certificate")
        if manifest.issuance != cert.issuance:
            manifest_ok = False
            notes.append("manifest issuance does not match certificate")
    return cert_ok, manifest_ok, notes


def verify_ledger(corpus: Corpus, ledger: RightsLedger, issuance: str,
                  ordinal: int | None) -> tuple[bool, list[str]]:
    notes: list[str] = []
    key = corpus.key_for(ledger.signer_key_id)
    if key is None or not verify_signature(key, ledger.signed_payload(), ledger.signature):
        notes.append("ledger signature does not verify")
        return False, notes
    if ledger.issuance != issuance:
        notes.append(f"ledger issuance {ledger.issuance!r} != {issuance!r}")
    if ordinal is not None:
        if ledger.effective_from_ordinal is not None and ordinal < ledger.effective_from_ordinal:
            notes.append("ledger not yet effective for issuance")
        if ledger.effective_to_ordinal is not None and ordinal > ledger.effective_to_ordinal:
            notes.append("ledger window has closed for issuance")
    return not notes, notes


# --------------------------------------------------------------------------
# The core reconstruction
# --------------------------------------------------------------------------
def attribution_material(corpus: Corpus, cert_id: str, issuance: str | None = None,
                         *, request_languages: Iterable[str] | None = None) -> AttributionReport:
    """Produce attribution material for the requested issuance.

    ``issuance`` defaults to the issuance named on the certificate; if it
    differs, the certificate must not be used to serve that other issuance.
    ``request_languages`` narrows the minimal material to fetch (the
    request-as-archive-scope): only those languages are resolved.
    """
    cert = corpus.get_certificate(cert_id)
    target_issuance = issuance or cert.issuance
    notes: list[str] = []
    if target_issuance != cert.issuance:
        # Never substitute an alternate issuance's creator/permissions.
        notes.append(
            f"requested issuance {target_issuance!r} differs from certificate "
            f"issuance {cert.issuance!r}; attribution is bound to the certificate"
        )
        cert_issuance = cert.issuance
    else:
        cert_issuance = cert.issuance

    manifest = corpus.manifests.get(str(cert.manifest_digest))
    cert_ok, manifest_ok, chain_notes = verify_chain(corpus, cert, manifest)
    notes.extend(chain_notes)

    if manifest is None:
        # Cannot even enumerate languages.
        return AttributionReport(
            cert_id=cert.cert_id, issuance=cert_issuance, work_title=cert.work_title,
            credit_mode=cert.credit.mode, policy_source=None, languages=[],
            manifest_digest=str(cert.manifest_digest), manifest_ok=False,
            certificate_ok=cert_ok, notes=notes,
        )

    ordinal = corpus.issuance_ordinals.get(cert_issuance)
    ledger: RightsLedger | None = None
    policy_source: str | None = None
    ledger_ok = True
    if isinstance(cert.credit, LedgerRef):
        ledger = corpus.ledgers.get(str(cert.credit.ledger_digest))
        if ledger is None:
            ledger_ok = False
            notes.append("certificate's rights ledger is not loaded")
        else:
            ledger_ok, ledger_notes = verify_ledger(corpus, ledger, cert_issuance, ordinal)
            notes.extend(ledger_notes)
            if not ledger_ok:
                notes.append("ledger does not apply; refusing to draw names from it")
            policy_source = f"ledger:{ledger.ledger_id}"

    # Effective ordering: ledger order first, direct has no inherent order.
    lang_order: dict[str, int] = {}
    if ledger is not None:
        for i, lang in enumerate(ledger.language_order):
            lang_order[lang] = i

    requested = list(request_languages) if request_languages is not None else None
    langs = [e.language for e in manifest.entries]
    if requested is not None:
        for lang in requested:
            if lang not in langs:
                notes.append(f"requested language {lang!r} is not promised by the manifest")

    # Build per-language attribution in *manifest* order; sort by policy order
    # at the end when a ledger applies.
    results: list[LanguageAttribution] = []
    for entry in manifest.entries:
        if requested is not None and entry.language not in requested:
            continue
        la = LanguageAttribution(
            language=entry.language,
            order_index=lang_order.get(entry.language, 10_000 + len(results)),
            promised_digest=str(entry.fragment_digest),
            publishable_fields=tuple(entry.publishable_fields),
            footnote_lines=entry.footnote_lines,
        )
        # --- decide public name from the certificate's credit source ---
        if isinstance(cert.credit, DirectCredit):
            la.source = "direct"
            la.display_name = cert.credit.names.get(entry.language)
            if la.display_name is None:
                la.block(MissingPolicy(
                    f"certificate names no direct credit for {entry.language}",
                    detail={"language": entry.language}))
        else:
            la.source = "ledger"
            if ledger is None or not ledger_ok:
                la.block(MissingPolicy(
                    f"no effective signed ledger for {entry.language}",
                    detail={"language": entry.language, "ledger_loaded": ledger is not None}))
            else:
                grant = ledger.grant_for(entry.language)
                if grant is None:
                    la.block(MissingPolicy(
                        f"ledger grants no name for {entry.language}",
                        detail={"language": entry.language}))
                elif not grant.publishable:
                    la.block(NameNotAllowed(
                        f"ledger bars publication of the name for {entry.language}",
                        detail={"language": entry.language}))
                else:
                    # Declared public name (creator may have chosen a pseudonym).
                    la.display_name = grant.allowed(None)
                    if la.display_name is None:
                        la.block(NameNotAllowed(
                            f"ledger lists no permitted public name for {entry.language}",
                            detail={"language": entry.language}))
                    if grant.footnote_lines is not None:
                        la.footnote_lines = grant.footnote_lines
                # ``publishable_fields`` come from the *manifest* entry (which
                # fields of that version may be shown); a grant's
                # ``publishable`` flag governs the *name*, handled above.

        # --- resolve the promised bytes from actually-loaded cabinets ---
        resolve_carrier(corpus, cert_issuance, entry, la)
        results.append(la)

    if ledger is not None:
        results.sort(key=lambda l: (l.order_index, l.language))

    return AttributionReport(
        cert_id=cert.cert_id,
        issuance=cert_issuance,
        work_title=cert.work_title,
        credit_mode=cert.credit.mode,
        policy_source=policy_source,
        languages=results,
        manifest_digest=str(cert.manifest_digest),
        manifest_ok=manifest_ok,
        certificate_ok=cert_ok,
        notes=notes,
    )


def resolve_carrier(corpus: Corpus, issuance: str, entry: ManifestEntry,
                    la: LanguageAttribution) -> None:
    """Find the promised bytes among loaded fragments.

    Consider every *validly signed* migration row for this issuance & language.
    A row whose digest equals the manifest promise is authoritative and is
    preferred -- so restoring the true migration file wins over a stale/alias
    one.  A carrier is accepted only when its *bytes digest* equals the promise;
    the same visible signature is not enough.
    """
    promised = str(entry.fragment_digest)

    rows = _signed_migration_rows(corpus, issuance, entry.language)
    matching = [r for r in rows if str(r[0].digest) == promised]
    if matching:
        row = matching[0]
        _accept_matching_row(corpus, entry, la, row[0])
        return
    if rows:
        # Signed rows exist but none carries the promise: the link-alias trap.
        row = rows[0][0]
        la.carrier_cabinet = row.to_cabinet
        la.carrier_digest = str(row.digest)
        la.same_promise = False
        la.available = True  # bytes exist, but they are not the promised ones
        la.block(MigrationMismatch(
            f"migration for {entry.language} points at a different digest than the manifest",
            detail={"language": entry.language, "promised": promised,
                    "migrated": str(row.digest)}))
        return

    # No migration entry: is the promised fragment loaded directly?
    frag = corpus.fragment(promised)
    if frag is not None and verify_bytes(frag.data, promised):
        la.carrier_cabinet = find_cabinet(corpus, entry.language, promised)
        la.carrier_digest = promised
        la.same_promise = True
        la.available = True
        return

    # Nothing carrying the promise.  Report a look-alike (same visible text,
    # different bytes) if one exists -- but never serve it.
    lookalike = _find_lookalike_by_digest(corpus, entry.language)
    if lookalike is not None:
        la.carrier_cabinet = find_cabinet(corpus, entry.language, str(lookalike.digest))
        la.carrier_digest = str(lookalike.digest)
        la.same_promise = False
        la.available = True
        la.block(StaleBytes(
            f"only a look-alike fragment exists for {entry.language} "
            f"(same visible text, different bytes)",
            detail={"language": entry.language, "promised": promised,
                    "lookalike": str(lookalike.digest)}))
        return

    la.available = False
    la.same_promise = None
    la.block(MissingLanguageMaterial(
        f"no fragment carrying the promised digest for {entry.language}",
        detail={"language": entry.language, "promised": promised}))


def _signed_migration_rows(corpus: Corpus, issuance: str,
                           language: str) -> list[tuple[MigrationRow, MigrationTable]]:
    import hashlib
    out = []

    def sort_key(pair):
        row, mig = pair
        return hashlib.sha256((str(mig.address) + row.language).encode()).hexdigest()

    for mig in corpus.migrations.values():
        if mig.issuance != issuance:
            continue
        key = corpus.key_for(mig.signer_key_id)
        if key is None or not verify_signature(key, mig.signed_payload(), mig.signature):
            continue
        row = mig.row_for(language)
        if row is not None:
            out.append((row, mig))
    out.sort(key=sort_key)
    return out


def _accept_matching_row(corpus: Corpus, entry: ManifestEntry,
                         la: LanguageAttribution, row: MigrationRow) -> None:
    promised = str(entry.fragment_digest)
    held = corpus.cabinet_fragments.get(row.to_cabinet, {}).get(entry.language)
    if held is not None and normalize_digest(held) != promised:
        la.carrier_cabinet = row.to_cabinet
        la.carrier_digest = normalize_digest(held)
        la.same_promise = False
        la.available = True
        la.block(StaleBytes(
            f"cabinet {row.to_cabinet!r} holds different bytes for {entry.language}",
            detail={"language": entry.language, "promised": promised,
                    "held": normalize_digest(held)}))
        return
    frag = corpus.fragment(promised)
    if frag is not None and verify_bytes(frag.data, promised):
        la.carrier_cabinet = row.to_cabinet
        la.carrier_digest = promised
        la.same_promise = True
        la.available = True
        return
    # Digest matches in the table but the bytes are not loaded anywhere.
    la.carrier_cabinet = row.to_cabinet
    la.carrier_digest = promised
    la.same_promise = None
    la.available = False
    la.block(MissingLanguageMaterial(
        f"migration says {entry.language} is in {row.to_cabinet!r} but bytes are not loaded",
        detail={"language": entry.language, "cabinet": row.to_cabinet}))


def find_cabinet(corpus: Corpus, language: str, digest: str) -> str | None:
    d = normalize_digest(digest)
    for cab, langs in corpus.cabinet_fragments.items():
        if langs.get(language) == d:
            return cab
    return None


def _find_lookalike_by_digest(corpus: Corpus, language: str) -> PageBytes | None:
    """Find the first loaded fragment for ``language`` whose digest is not
    any language's promise -- a look-alike worth flagging, never served.

    Deterministic: sorted by digest so the report is stable across runs."""
    promised = {
        str(e.fragment_digest)
        for m in corpus.manifests.values()
        for e in m.entries
        if e.language == language
    }
    candidates = [f for f in corpus.fragments.values()
                  if f.language == language and str(f.digest) not in promised]
    candidates.sort(key=lambda f: str(f.digest))
    return candidates[0] if candidates else None


# --------------------------------------------------------------------------
# Archive audit (reviewer-facing, both cabinets)
# --------------------------------------------------------------------------
def archive_audit(corpus: Corpus, cert_id: str, issuance: str | None = None,
                  alternate_issuance: str | None = None) -> dict:
    """Reviewer tool: report on the certificate's promised issuance and,
    optionally, what an alternate issuance / cabinet would carry.

    Marks missing records (缺档) and whether each alternative carrier really
    carries the same promise (same digest), not merely the same look.
    """
    report = attribution_material(corpus, cert_id, issuance)
    out = report.as_dict()
    if alternate_issuance is not None:
        # Re-running with the *other* issuance must not borrow the cert's
        # creator privileges; report what such a request would yield.
        alt = attribution_material(corpus, cert_id, alternate_issuance)
        out["alternate"] = {
            "issuance": alternate_issuance,
            "would_release": sorted(l.language for l in alt.languages if l.released),
            "withheld": sorted(l.language for l in alt.languages if not l.released),
            "notes": alt.notes,
        }
    return out
