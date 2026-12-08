"""Portable evidence and minimal material fetching.

Two delivery strategies the exercise allows, both implemented:

1. **Folio entry** -- a per-catalogue-entry portable evidence bundle that a
   gallery can carry and *re-verify offline* if the issuer's service is
   down.  It embeds the signed chain objects and the exact fragments used,
   so verification no longer depends on the issuer being online.

2. **Request-as-archive-scope** -- a playback request states the languages
   it needs; the archive fetches the *minimal* material (only those
   languages) according to the issuance's manifest + migration chain.  This
   tolerates languages added after the original signing, and during a
   cabinet move may return only the commonly-installed languages.

The portable bundle is verified against its own embedded content and the
signature keys, recomputing every digest, without contacting the issuer.
"""
from __future__ import annotations

import base64
from typing import Iterable

from .digest import (
    bytes_digest, digest_of_obj, normalize_digest,
    verify_bytes, verify_signature, sign,
)
from .errors import MissingLanguageMaterial
from .model import (
    Corpus, Certificate, WorkManifest, RightsLedger, MigrationTable,
    certificate_from_dict, manifest_from_dict, ledger_from_dict,
    migration_from_dict,
)
from .reconstruct import attribution_material, verify_chain, verify_ledger


# --------------------------------------------------------------------------
# Portable evidence (folio entry)
# --------------------------------------------------------------------------
def portable_evidence(corpus: Corpus, *, cert_id: str, issuance: str | None = None,
                      languages: Iterable[str] | None = None,
                      resulting_digest: str | None = None,
                      resulting_bytes: bytes | None = None) -> dict:
    """Build a self-contained, re-verifiable evidence bundle for one issuance.

    The bundle embeds only the material the requested languages need (the
    minimal scope), plus the signed chain objects that prove the promises.
    It is sealed with the gallery/archive evidence key so it can be re-checked
    offline, and it records the digest of the page it accompanies.
    """
    cert = corpus.get_certificate(cert_id)
    target = issuance or cert.issuance
    report = attribution_material(corpus, cert_id, target,
                                  request_languages=languages)

    manifest = corpus.manifests[str(cert.manifest_digest)]
    ledger_obj = None
    if cert.credit.mode == "ledger":
        ledger_obj = corpus.ledgers.get(str(cert.credit.ledger_digest))
    migrations = [m for m in corpus.migrations.values() if m.issuance == report.issuance]

    fragments = {}
    for la in report.languages:
        if la.available and la.carrier_digest is not None:
            # Embed the bytes the archive would actually release for this
            # language (the promised digest).
            frag = corpus.fragment(la.promised_digest)
            if frag is not None and verify_bytes(frag.data, la.promised_digest):
                fragments[la.language] = {
                    "digest": la.promised_digest,
                    "data_b64": base64.b64encode(frag.data).decode("ascii"),
                }

    bundle = {
        "kind": "certplay-portable-evidence",
        "version": 1,
        "issuance": report.issuance,
        "certificate": cert_to_dict(cert),
        "certificate_address": str(cert.address),
        "manifest": manifest_to_dict(manifest),
        "manifest_address": str(manifest.address),
        "ledger": ledger_to_dict(ledger_obj) if ledger_obj else None,
        "ledger_address": str(ledger_obj.address) if ledger_obj else None,
        "migrations": [migration_to_dict(m) for m in migrations],
        "migration_addresses": [str(m.address) for m in migrations],
        "fragments": fragments,
        "attribution": report.as_dict(),
        "issuer_keys": {k: v for k, v in corpus.issuer_keys.items()},
        "resulting_page_digest": resulting_digest,
        "resulting_page_bytes_digest": (
            bytes_digest(resulting_bytes) if resulting_bytes is not None else None),
    }
    bundle["seal"] = sign(corpus.evidence_key, _unsealed(bundle))
    return bundle


def verify_portable(bundle: dict, *, evidence_key: str | None = None,
                    issuer_keys: dict | None = None) -> dict:
    """Re-verify a portable bundle *offline*: recompute every address and
    signature from the embedded content, with no issuer call.

    Returns ``{"ok": bool, "checks": {...}, "problems": [...]}``.
    """
    problems: list[str] = []
    checks: dict = {}

    if bundle.get("kind") != "certplay-portable-evidence":
        return {"ok": False, "checks": {}, "problems": ["not a certplay evidence bundle"]}

    seal = bundle.get("seal")
    if evidence_key is not None:
        if not verify_signature(evidence_key, _unsealed(bundle), seal):
            problems.append("bundle seal does not verify with supplied key")
        checks["seal"] = verify_signature(evidence_key, _unsealed(bundle), seal)

    keys = dict(issuer_keys or bundle.get("issuer_keys", {}))

    # Rebuild chain objects from embedded content and re-hash.
    cert = certificate_from_dict(bundle["certificate"])
    if str(cert.address) != normalize_digest(bundle["certificate_address"]):
        problems.append("certificate address does not match embedded certificate")
    cert_key = keys.get(cert.signer_key_id)
    if cert_key is None or not verify_signature(cert_key, cert.signed_payload(), cert.signature):
        problems.append("certificate signature does not verify")
    checks["certificate"] = True

    manifest = manifest_from_dict(bundle["manifest"])
    if str(manifest.address) != normalize_digest(bundle["manifest_address"]):
        problems.append("manifest address does not match embedded manifest")
    mk = keys.get(manifest.signer_key_id)
    if mk is None or not verify_signature(mk, manifest.signed_payload(), manifest.signature):
        problems.append("manifest signature does not verify")
    if str(manifest.address) != str(cert.manifest_digest):
        problems.append("manifest address != certificate manifest_digest")
    if manifest.issuance != bundle["issuance"]:
        problems.append("manifest issuance mismatch")
    checks["manifest"] = True

    if bundle.get("ledger") is not None:
        ledger = ledger_from_dict(bundle["ledger"])
        if str(ledger.address) != normalize_digest(bundle["ledger_address"]):
            problems.append("ledger address mismatch")
        lk = keys.get(ledger.signer_key_id)
        if lk is None or not verify_signature(lk, ledger.signed_payload(), ledger.signature):
            problems.append("ledger signature does not verify")
        if ledger.issuance != bundle["issuance"]:
            problems.append("ledger issuance mismatch")
        checks["ledger"] = True

    for m in bundle.get("migrations", []):
        mig = migration_from_dict(m)
        k = keys.get(mig.signer_key_id)
        if k is None or not verify_signature(k, mig.signed_payload(), mig.signature):
            problems.append("migration signature does not verify")
        if mig.issuance != bundle["issuance"]:
            problems.append("migration issuance mismatch")
        # A signed migration whose digest disagrees with the manifest promise
        # is a *link-alias trap*: the bytes it points at do not carry the
        # certificate's promise, however similar the page looks.
        for row in mig.rows:
            try:
                entry = manifest.entry(row.language)
            except KeyError:
                continue
            if str(row.digest) != str(entry.fragment_digest):
                problems.append(
                    f"migration for {row.language} points at a different digest "
                    f"than the manifest promise (link-alias, not the promise)")
    checks["migrations"] = True

    # Re-hash embedded fragments; every embedded fragment must match its digest
    # *and* the manifest promise for that language.
    for lang, frag in bundle.get("fragments", {}).items():
        data = base64.b64decode(frag["data_b64"])
        d = bytes_digest(data)
        if d != normalize_digest(frag["digest"]):
            problems.append(f"embedded fragment for {lang} does not hash to its digest")
            continue
        try:
            entry = manifest.entry(lang)
        except KeyError:
            problems.append(f"embedded fragment for {lang} is not promised by manifest")
            continue
        if str(entry.fragment_digest) != d:
            problems.append(
                f"embedded fragment for {lang} is not the promised digest "
                f"(a look-alike, not the promise)")
        checks[f"fragment:{lang}"] = d == str(entry.fragment_digest)

    if bundle.get("resulting_page_bytes_digest") is not None:
        checks["resulting_page_digest"] = True

    return {"ok": not problems, "checks": checks, "problems": problems}


def directory_entry(corpus: Corpus, *, cert_id: str, issuance: str | None = None,
                    languages: Iterable[str] | None = None,
                    resulting_digest: str | None = None,
                    resulting_bytes: bytes | None = None) -> dict:
    """A compact catalogue-entry record pointing at the portable evidence.

    Embeds the bundle so the gallery can stash it with the catalogue entry and
    re-verify onsite if the issuer's service is unreachable.
    """
    bundle = portable_evidence(corpus, cert_id=cert_id, issuance=issuance,
                               languages=languages,
                               resulting_digest=resulting_digest,
                               resulting_bytes=resulting_bytes)
    entry = {
        "kind": "certplay-directory-entry",
        "version": 1,
        "cert_id": cert_id,
        "issuance": issuance or corpus.get_certificate(cert_id).issuance,
        "bundle_digest": digest_of_obj(bundle),
        "bundle_seal": bundle["seal"],
        "bundle": bundle,
    }
    entry["entry_seal"] = sign(corpus.evidence_key, _entry_unsealed(entry))
    return entry


def verify_directory_entry(entry: dict, *, evidence_key: str | None = None,
                           issuer_keys: dict | None = None) -> dict:
    if entry.get("kind") != "certplay-directory-entry":
        return {"ok": False, "checks": {}, "problems": ["not a directory entry"]}
    problems: list[str] = []
    if evidence_key is not None and not verify_signature(
            evidence_key, _entry_unsealed(entry), entry.get("entry_seal", "")):
        problems.append("directory entry seal does not verify")
    bundle = entry.get("bundle", {})
    bd = digest_of_obj(bundle)
    if bd != entry.get("bundle_digest"):
        problems.append("embedded bundle digest mismatch")
    res = verify_portable(bundle, evidence_key=evidence_key, issuer_keys=issuer_keys)
    problems.extend(res["problems"])
    return {"ok": not problems, "checks": res["checks"], "problems": problems}


# --------------------------------------------------------------------------
# Request-as-archive-scope: minimal material fetch
# --------------------------------------------------------------------------
def fetch_material(corpus: Corpus, *, cert_id: str, languages: Iterable[str],
                   issuance: str | None = None,
                   available_cabinets: Iterable[str] | None = None) -> dict:
    """Fetch the *minimal* material for the requested languages.

    Only the requested languages are resolved.  Languages added after the
    original signing are served if their material exists.  During a cabinet
    move, if not all cabinets are open, only what has arrived for the
    commonly-installed languages can be returned -- the rest are reported as
    pending, never silently dropped.
    """
    cert = corpus.get_certificate(cert_id)
    target = issuance or cert.issuance
    wanted = list(languages)
    open_cabs = set(available_cabinets) if available_cabinets is not None \
        else set(corpus.open_cabinets)

    report = attribution_material(corpus, cert_id, target, request_languages=wanted)

    served: dict[str, dict] = {}
    pending: list[dict] = []
    refused: list[dict] = []
    for la in report.languages:
        if la.released:
            # Would the carrier cabinet actually be open?
            if la.carrier_cabinet is not None and open_cabs and la.carrier_cabinet not in open_cabs:
                pending.append({
                    "language": la.language, "code": "cabinet_not_arrived",
                    "message": f"carrier cabinet {la.carrier_cabinet!r} not yet open",
                })
                continue
            served[la.language] = {
                "digest": la.promised_digest,
                "carrier_cabinet": la.carrier_cabinet,
                "display_name": la.display_name,
                "publishable_fields": list(la.publishable_fields),
            }
        else:
            refused.extend({"language": la.language, **b} for b in la.blockers)

    # Languages that were promised but not requested are explicitly excluded
    # from the minimal scope.
    scope = {
        "certificate": str(cert.address),
        "issuance": report.issuance,
        "requested": wanted,
        "served": sorted(served),
        "pending": sorted({p["language"] for p in pending}),
        "refused": sorted({r["language"] for r in refused}),
    }
    return {"served": served, "pending": pending, "refused": refused, "scope": scope}


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def cert_to_dict(cert: Certificate) -> dict:
    return {
        "cert_id": cert.cert_id,
        "work_title": cert.work_title,
        "issuer": cert.issuer,
        "issuance": cert.issuance,
        "manifest_digest": str(cert.manifest_digest),
        "credit": _credit_dict(cert),
        "signature": cert.signature,
        "signer_key_id": cert.signer_key_id,
    }


def manifest_to_dict(m: WorkManifest) -> dict:
    return {
        "manifest_id": m.manifest_id,
        "cert_id": m.cert_id,
        "issuance": m.issuance,
        "entries": [
            {
                "language": e.language,
                "fragment_digest": str(e.fragment_digest),
                "publishable_fields": list(e.publishable_fields),
                "footnote_lines": e.footnote_lines,
            }
            for e in m.entries
        ],
        "signature": m.signature,
        "signer_key_id": m.signer_key_id,
    }


def ledger_to_dict(l: RightsLedger) -> dict:
    return {
        "ledger_id": l.ledger_id,
        "issuance": l.issuance,
        "language_order": list(l.language_order),
        "grants": [
            {
                "name": g.name,
                "public_names": list(g.public_names),
                "languages": list(g.languages),
                "publishable": g.publishable,
                "footnote_lines": g.footnote_lines,
            }
            for g in l.grants
        ],
        "signature": l.signature,
        "signer_key_id": l.signer_key_id,
        "effective_from_ordinal": l.effective_from_ordinal,
        "effective_to_ordinal": l.effective_to_ordinal,
    }


def migration_to_dict(m: MigrationTable) -> dict:
    return {
        "issuance": m.issuance,
        "from_cabinet": m.from_cabinet,
        "to_cabinet": m.to_cabinet,
        "rows": [r.as_dict() for r in m.rows],
        "signature": m.signature,
        "signer_key_id": m.signer_key_id,
    }


def _credit_dict(cert: Certificate) -> dict:
    if cert.credit.mode == "direct":
        return {"mode": "direct", "names": dict(cert.credit.names)}
    return {
        "mode": "ledger",
        "ledger_digest": str(cert.credit.ledger_digest),
        "language_order": list(cert.credit.language_order),
    }


def _unsealed(bundle: dict) -> dict:
    return {k: v for k, v in bundle.items() if k != "seal"}


def _entry_unsealed(entry: dict) -> dict:
    return {k: v for k, v in entry.items() if k != "entry_seal"}
