"""Offline issuance reconstruction for certificate short-link playback pages.

A certificate is published on a content-addressed chain.  This package
reconstructs, from the actually loaded materials, the attribution that a
certificate promised for a given issuance, and renders a playable page from
that reconstruction while recording why each language part was or was not
released.
"""

from .errors import (
    Refusal, MissingRecord, MigrationMismatch, MissingPolicy,
    MissingLanguageMaterial, StaleBytes, OutOfWindow, NameNotAllowed,
)
from .model import (
    Certificate, ManifestEntry, WorkManifest, Digest, RightsLedger, NameGrant,
    MigrationRow, MigrationTable, PageBytes, Corpus, DirectCredit, LedgerRef,
    make_page_bytes, page_from_bytes, build_certificate, build_manifest,
    build_ledger, build_migration,
)
from .reconstruct import archive_audit, attribution_material
from .render import build_playback_page, page_artifact, PageArtifact
from .folio import (
    directory_entry, portable_evidence, verify_portable,
    verify_directory_entry, fetch_material,
)
from .digest import bytes_digest, canonical_json, digest_of_obj, sign, verify_signature

__all__ = [
    "Refusal", "MissingRecord", "MigrationMismatch", "MissingPolicy",
    "MissingLanguageMaterial", "StaleBytes", "OutOfWindow", "NameNotAllowed",
    "Certificate", "ManifestEntry", "WorkManifest", "Digest", "RightsLedger",
    "NameGrant", "MigrationRow", "MigrationTable", "PageBytes", "Corpus",
    "DirectCredit", "LedgerRef", "make_page_bytes", "page_from_bytes",
    "build_certificate", "build_manifest", "build_ledger", "build_migration",
    "archive_audit", "attribution_material",
    "build_playback_page", "page_artifact", "PageArtifact",
    "directory_entry", "portable_evidence", "verify_portable",
    "verify_directory_entry", "fetch_material",
    "bytes_digest", "canonical_json", "digest_of_obj", "sign", "verify_signature",
]
