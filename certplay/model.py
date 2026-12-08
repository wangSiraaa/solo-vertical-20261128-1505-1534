"""Data model for the content-addressed certificate chain.

All objects are loaded from the *actually present* archive files; nothing is
assumed.  Each chain object is addressed by the digest of its canonical
payload and carries an issuer signature over that payload.
"""
from __future__ import annotations

import os
import json
from dataclasses import dataclass, field
from typing import Any, Iterable

from .digest import (
    bytes_digest, canonical_json, digest_of_obj, normalize_digest,
    sign,
)


# --------------------------------------------------------------------------
# Digest value object
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class Digest:
    """A normalized ``sha256:<hex>`` content address."""

    value: str

    def __post_init__(self):
        object.__setattr__(self, "value", normalize_digest(self.value))

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.value

    @property
    def short(self) -> str:
        return self.value[7:19]


# --------------------------------------------------------------------------
# Chain objects
# --------------------------------------------------------------------------
IS_PUBLISHABLE_FIELDS = ("title", "visible_signature", "subtitle", "footnote_lines", "body")


@dataclass(frozen=True)
class ManifestEntry:
    """One language version promised by a work manifest for an issuance."""

    language: str
    fragment_digest: Digest
    publishable_fields: tuple[str, ...] = IS_PUBLISHABLE_FIELDS
    footnote_lines: int | None = None

    def publishes(self, field: str) -> bool:
        return field in self.publishable_fields


@dataclass(frozen=True)
class DirectCredit:
    """Attribution written directly on the certificate, per language."""

    names: dict[str, str]

    @property
    def mode(self) -> str:
        return "direct"


@dataclass(frozen=True)
class LedgerRef:
    """Certificate defers attribution to an effective rights ledger."""

    ledger_digest: Digest
    language_order: tuple[str, ...]

    @property
    def mode(self) -> str:
        return "ledger"


@dataclass(frozen=True)
class Certificate:
    cert_id: str
    work_title: str
    issuer: str
    issuance: str
    manifest_digest: Digest
    credit: DirectCredit | LedgerRef
    signature: str
    signer_key_id: str = "issuer-key"

    def signed_payload(self) -> dict:
        return {
            "cert_id": self.cert_id,
            "work_title": self.work_title,
            "issuer": self.issuer,
            "issuance": self.issuance,
            "manifest_digest": str(self.manifest_digest),
            "credit": _credit_to_dict(self.credit),
            "signer_key_id": self.signer_key_id,
        }

    @property
    def address(self) -> Digest:
        return Digest(digest_of_obj(self.signed_payload()))


@dataclass(frozen=True)
class WorkManifest:
    manifest_id: str
    cert_id: str
    issuance: str
    entries: tuple[ManifestEntry, ...]
    signature: str
    signer_key_id: str = "issuer-key"

    def signed_payload(self) -> dict:
        return {
            "manifest_id": self.manifest_id,
            "cert_id": self.cert_id,
            "issuance": self.issuance,
            "entries": [
                {
                    "language": e.language,
                    "fragment_digest": str(e.fragment_digest),
                    "publishable_fields": list(e.publishable_fields),
                    "footnote_lines": e.footnote_lines,
                }
                for e in self.entries
            ],
            "signer_key_id": self.signer_key_id,
        }

    @property
    def address(self) -> Digest:
        return Digest(digest_of_obj(self.signed_payload()))

    def entry(self, language: str) -> ManifestEntry:
        for e in self.entries:
            if e.language == language:
                return e
        raise KeyError(language)

    @property
    def languages(self) -> tuple[str, ...]:
        return tuple(e.language for e in self.entries)


@dataclass(frozen=True)
class NameGrant:
    """A rights-ledger row granting a public name for a language."""

    name: str
    public_names: tuple[str, ...]
    languages: tuple[str, ...]
    publishable: bool = True
    footnote_lines: int | None = None

    def covers(self, language: str) -> bool:
        return language in self.languages

    def allowed(self, requested: str | None) -> str | None:
        """Return the public name to display, or None if the request is barred.

        With no explicit request, respect the creator's declared order: the
        first permitted public name wins.  An *explicit* request is honoured
        only when it is itself a permitted public name -- never silently
        rewritten to the canonical name.
        """
        if requested is None:
            return self.public_names[0] if self.public_names else None
        return requested if requested in self.public_names else None


@dataclass(frozen=True)
class RightsLedger:
    """署名清册: effective for an issuance window, with a language order."""

    ledger_id: str
    issuance: str
    language_order: tuple[str, ...]
    grants: tuple[NameGrant, ...]
    signature: str
    signer_key_id: str = "issuer-key"
    effective_from_ordinal: int | None = None
    effective_to_ordinal: int | None = None

    def signed_payload(self) -> dict:
        return {
            "ledger_id": self.ledger_id,
            "issuance": self.issuance,
            "language_order": list(self.language_order),
            "grants": [
                {
                    "name": g.name,
                    "public_names": list(g.public_names),
                    "languages": list(g.languages),
                    "publishable": g.publishable,
                    "footnote_lines": g.footnote_lines,
                }
                for g in self.grants
            ],
            "signer_key_id": self.signer_key_id,
            "effective_from_ordinal": self.effective_from_ordinal,
            "effective_to_ordinal": self.effective_to_ordinal,
        }

    @property
    def address(self) -> Digest:
        return Digest(digest_of_obj(self.signed_payload()))

    def grant_for(self, language: str) -> NameGrant | None:
        for g in self.grants:
            if g.covers(language):
                return g
        return None

    def order_index(self, language: str) -> int:
        try:
            return self.language_order.index(language)
        except ValueError:
            return len(self.language_order)


@dataclass(frozen=True)
class MigrationRow:
    language: str
    from_cabinet: str
    to_cabinet: str
    digest: Digest  # the content address that must be preserved

    def as_dict(self) -> dict:
        return {
            "language": self.language,
            "from_cabinet": self.from_cabinet,
            "to_cabinet": self.to_cabinet,
            "digest": str(self.digest),
        }


@dataclass(frozen=True)
class MigrationTable:
    """获签迁移表: signed map of where an issuance's bytes now live."""

    issuance: str
    from_cabinet: str
    to_cabinet: str
    rows: tuple[MigrationRow, ...]
    signature: str
    signer_key_id: str = "migration-key"

    def signed_payload(self) -> dict:
        return {
            "issuance": self.issuance,
            "from_cabinet": self.from_cabinet,
            "to_cabinet": self.to_cabinet,
            "rows": [r.as_dict() for r in self.rows],
            "signer_key_id": self.signer_key_id,
        }

    @property
    def address(self) -> Digest:
        return Digest(digest_of_obj(self.signed_payload()))

    def row_for(self, language: str) -> MigrationRow | None:
        for r in self.rows:
            if r.language == language:
                return r
        return None


# --------------------------------------------------------------------------
# Content fragments / page bytes
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class PageBytes:
    """The raw bytes of a playable page fragment, plus parsed visible fields."""

    language: str
    data: bytes
    title: str
    visible_signature: str
    subtitle: str = ""
    footnote_lines: tuple[str, ...] = ()
    body: str = ""

    @property
    def digest(self) -> Digest:
        return Digest(bytes_digest(self.data))

    def field(self, name: str) -> Any:
        return {
            "title": self.title,
            "visible_signature": self.visible_signature,
            "subtitle": self.subtitle,
            "footnote_lines": list(self.footnote_lines),
            "body": self.body,
        }[name]

    def as_dict(self) -> dict:
        return {
            "language": self.language,
            "digest": str(self.digest),
            "title": self.title,
            "visible_signature": self.visible_signature,
            "subtitle": self.subtitle,
            "footnote_lines": list(self.footnote_lines),
            "body": self.body,
        }


def make_page_bytes(language: str, *, title: str, visible_signature: str,
                    subtitle: str = "", footnote_lines: Iterable[str] = (),
                    body: str = "", salt: str = "") -> PageBytes:
    """Build a fragment.  ``salt`` (or any field) tweaks the bytes so two pages
    can share a visible title/signature yet have different digests."""
    payload = {
        "language": language,
        "title": title,
        "visible_signature": visible_signature,
        "subtitle": subtitle,
        "footnote_lines": list(footnote_lines),
        "body": body,
        "salt": salt,
    }
    data = canonical_json(payload).encode("utf-8")
    return PageBytes(language=language, data=data, title=title,
                     visible_signature=visible_signature, subtitle=subtitle,
                     footnote_lines=tuple(footnote_lines), body=body)


def page_from_bytes(language: str, data: bytes) -> PageBytes:
    """Parse a fragment actually loaded from disk into its visible fields."""
    obj = json.loads(data.decode("utf-8"))
    return PageBytes(
        language=obj.get("language", language),
        data=data,
        title=obj.get("title", ""),
        visible_signature=obj.get("visible_signature", ""),
        subtitle=obj.get("subtitle", ""),
        footnote_lines=tuple(obj.get("footnote_lines", ())),
        body=obj.get("body", ""),
    )


# --------------------------------------------------------------------------
# Corpus: everything actually loaded
# --------------------------------------------------------------------------
@dataclass
class Corpus:
    certificates: dict[str, Certificate] = field(default_factory=dict)
    manifests: dict[str, WorkManifest] = field(default_factory=dict)
    ledgers: dict[str, RightsLedger] = field(default_factory=dict)
    migrations: dict[str, MigrationTable] = field(default_factory=dict)
    fragments: dict[str, PageBytes] = field(default_factory=dict)
    # What each cabinet physically holds: cabinet -> language -> digest
    cabinet_fragments: dict[str, dict[str, str]] = field(default_factory=dict)
    open_cabinets: set[str] = field(default_factory=set)
    issuer_keys: dict[str, str] = field(default_factory=dict)
    evidence_key: str = "gallery-evidence-key"
    issuance_ordinals: dict[str, int] = field(default_factory=dict)

    # -- loading ----------------------------------------------------------
    @classmethod
    def from_directory(cls, root: str, *, evidence_key: str = "gallery-evidence-key") -> "Corpus":
        corpus = cls(evidence_key=evidence_key)

        def read_json(path: str) -> dict:
            with open(path, "r", encoding="utf-8") as fh:
                return json.load(fh)

        def glob_json(sub: str) -> list[str]:
            d = os.path.join(root, sub)
            if not os.path.isdir(d):
                return []
            return sorted(os.path.join(d, n) for n in os.listdir(d) if n.endswith(".json"))

        config_path = os.path.join(root, "config.json")
        if os.path.isfile(config_path):
            cfg = read_json(config_path)
            corpus.issuer_keys = dict(cfg.get("issuer_keys", {}))
            corpus.evidence_key = cfg.get("evidence_key", evidence_key)
            corpus.issuance_ordinals = dict(cfg.get("issuance_ordinals", {}))
            corpus.open_cabinets = set(cfg.get("open_cabinets", []))

        for p in glob_json("certificates"):
            obj = read_json(p)
            cert = certificate_from_dict(obj)
            corpus.certificates[cert.cert_id] = cert

        for p in glob_json("manifests"):
            obj = read_json(p)
            m = manifest_from_dict(obj)
            corpus.manifests[str(m.address)] = m

        for p in glob_json("ledgers"):
            obj = read_json(p)
            led = ledger_from_dict(obj)
            corpus.ledgers[str(led.address)] = led

        for p in glob_json("migrations"):
            obj = read_json(p)
            mig = migration_from_dict(obj)
            corpus.migrations[str(mig.address)] = mig

        # Cabinet contents manifest: {"cabinet": {"ja": "sha256:...", ...}}
        cabs_path = os.path.join(root, "cabinet_fragments.json")
        if os.path.isfile(cabs_path):
            corpus.cabinet_fragments = read_json(cabs_path)

        frag_dir = os.path.join(root, "fragments")
        if os.path.isdir(frag_dir):
            for name in sorted(os.listdir(frag_dir)):
                path = os.path.join(frag_dir, name)
                if not os.path.isfile(path):
                    continue
                with open(path, "rb") as fh:
                    data = fh.read()
                lang = name.split(".")[0]
                page = page_from_bytes(lang, data)
                corpus.add_fragment(page)

        return corpus

    # -- mutation helpers -------------------------------------------------
    def add_fragment(self, page: PageBytes) -> str:
        d = str(page.digest)
        self.fragments[d] = page
        return d

    def place_in_cabinet(self, cabinet: str, language: str, digest: str) -> None:
        self.cabinet_fragments.setdefault(cabinet, {})[language] = normalize_digest(digest)

    def key_for(self, key_id: str) -> str | None:
        return self.issuer_keys.get(key_id)

    def get_certificate(self, cert_id: str) -> Certificate:
        try:
            return self.certificates[cert_id]
        except KeyError:
            raise KeyError(f"unknown certificate {cert_id!r}")

    def get_manifest(self, digest: str) -> WorkManifest:
        return self.manifests[normalize_digest(digest)]

    def get_ledger(self, digest: str) -> RightsLedger:
        return self.ledgers[normalize_digest(digest)]

    def fragment(self, digest: str) -> PageBytes | None:
        return self.fragments.get(normalize_digest(digest))


# --------------------------------------------------------------------------
# (De)serialization
# --------------------------------------------------------------------------
def _credit_to_dict(credit: DirectCredit | LedgerRef) -> dict:
    if isinstance(credit, DirectCredit):
        return {"mode": "direct", "names": dict(credit.names)}
    return {
        "mode": "ledger",
        "ledger_digest": str(credit.ledger_digest),
        "language_order": list(credit.language_order),
    }


def _credit_from_dict(obj: dict) -> DirectCredit | LedgerRef:
    mode = obj.get("mode")
    if mode == "direct":
        return DirectCredit(names=dict(obj.get("names", {})))
    if mode == "ledger":
        return LedgerRef(
            ledger_digest=Digest(obj["ledger_digest"]),
            language_order=tuple(obj.get("language_order", ())),
        )
    raise ValueError(f"unknown credit mode {mode!r}")


def certificate_from_dict(obj: dict) -> Certificate:
    return Certificate(
        cert_id=obj["cert_id"],
        work_title=obj["work_title"],
        issuer=obj["issuer"],
        issuance=obj["issuance"],
        manifest_digest=Digest(obj["manifest_digest"]),
        credit=_credit_from_dict(obj["credit"]),
        signature=obj["signature"],
        signer_key_id=obj.get("signer_key_id", "issuer-key"),
    )


def manifest_from_dict(obj: dict) -> WorkManifest:
    entries = tuple(
        ManifestEntry(
            language=e["language"],
            fragment_digest=Digest(e["fragment_digest"]),
            publishable_fields=tuple(e.get("publishable_fields", IS_PUBLISHABLE_FIELDS)),
            footnote_lines=e.get("footnote_lines"),
        )
        for e in obj.get("entries", [])
    )
    return WorkManifest(
        manifest_id=obj["manifest_id"],
        cert_id=obj["cert_id"],
        issuance=obj["issuance"],
        entries=entries,
        signature=obj["signature"],
        signer_key_id=obj.get("signer_key_id", "issuer-key"),
    )


def ledger_from_dict(obj: dict) -> RightsLedger:
    grants = tuple(
        NameGrant(
            name=g["name"],
            public_names=tuple(g.get("public_names", [g["name"]])),
            languages=tuple(g["languages"]),
            publishable=bool(g.get("publishable", True)),
            footnote_lines=g.get("footnote_lines"),
        )
        for g in obj.get("grants", [])
    )
    return RightsLedger(
        ledger_id=obj["ledger_id"],
        issuance=obj["issuance"],
        language_order=tuple(obj.get("language_order", ())),
        grants=grants,
        signature=obj["signature"],
        signer_key_id=obj.get("signer_key_id", "issuer-key"),
        effective_from_ordinal=obj.get("effective_from_ordinal"),
        effective_to_ordinal=obj.get("effective_to_ordinal"),
    )


def migration_from_dict(obj: dict) -> MigrationTable:
    rows = tuple(
        MigrationRow(
            language=r["language"],
            from_cabinet=r["from_cabinet"],
            to_cabinet=r["to_cabinet"],
            digest=Digest(r["digest"]),
        )
        for r in obj.get("rows", [])
    )
    return MigrationTable(
        issuance=obj["issuance"],
        from_cabinet=obj["from_cabinet"],
        to_cabinet=obj["to_cabinet"],
        rows=rows,
        signature=obj["signature"],
        signer_key_id=obj.get("signer_key_id", "migration-key"),
    )


# ------------------------------------------------------------------
# Signed-object construction (used by seed scripts and tests)
# ------------------------------------------------------------------
def build_manifest(manifest_id: str, cert_id: str, issuance: str,
                   entries: list[ManifestEntry], key: str,
                   key_id: str = "issuer-key") -> WorkManifest:
    m = WorkManifest(manifest_id, cert_id, issuance, tuple(entries), signature="",
                     signer_key_id=key_id)
    sig = sign(key, m.signed_payload())
    return WorkManifest(manifest_id, cert_id, issuance, tuple(entries), sig, key_id)


def build_ledger(ledger_id: str, issuance: str, language_order: list[str],
                 grants: list[NameGrant], key: str, key_id: str = "issuer-key",
                 effective_from_ordinal=None, effective_to_ordinal=None) -> RightsLedger:
    led = RightsLedger(ledger_id, issuance, tuple(language_order), tuple(grants),
                       signature="", signer_key_id=key_id,
                       effective_from_ordinal=effective_from_ordinal,
                       effective_to_ordinal=effective_to_ordinal)
    sig = sign(key, led.signed_payload())
    return RightsLedger(ledger_id, issuance, tuple(language_order), tuple(grants),
                        sig, key_id, effective_from_ordinal, effective_to_ordinal)


def build_migration(issuance: str, from_cabinet: str, to_cabinet: str,
                    rows: list[MigrationRow], key: str,
                    key_id: str = "migration-key") -> MigrationTable:
    mt = MigrationTable(issuance, from_cabinet, to_cabinet, tuple(rows), signature="",
                        signer_key_id=key_id)
    sig = sign(key, mt.signed_payload())
    return MigrationTable(issuance, from_cabinet, to_cabinet, tuple(rows), sig, key_id)


def build_certificate(cert_id: str, work_title: str, issuer: str, issuance: str,
                      manifest_digest: Digest, credit: DirectCredit | LedgerRef,
                      key: str, key_id: str = "issuer-key") -> Certificate:
    c = Certificate(cert_id, work_title, issuer, issuance, manifest_digest, credit,
                    signature="", signer_key_id=key_id)
    sig = sign(key, c.signed_payload())
    return Certificate(cert_id, work_title, issuer, issuance, manifest_digest, credit,
                       sig, key_id)
