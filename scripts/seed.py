"""Build a realistic on-disk archive corpus for the exercise.

Scenario (matching the brief):

* 创作证书 ``cert-yamemuro`` promises the issuance ``甲展期`` (issuance A).  Its
  signed work manifest lists a 日本語 (ja) version (and, in the full variant, a
  中文 zh version).  The certificate defers attribution to a rights ledger
  (署名清册) effective for 甲展期 with language order [ja, zh].  The ledger
  grants, for ja, the creator's public name ``山室`` with a 2-line footnote,
  and also permits the approved pseudonym ``山室・別名``.
* The signed migration table says ja is in the *new* cabinet ``新柜`` with the
  SAME digest as the manifest promise; bytes/digest match -> servable.
* ``乙展期`` (issuance B) has a ja fragment that *looks* identical (same title
  and visible signature) but has different bytes.  The trap variant points
  the signed 新柜 migration at those B bytes; the page must NOT be served
  from 甲展期 material.
* The missing variant leaves the zh fragment unloaded (a 缺档), so only the
  ja part may be released and the zh part is withheld -- never replaced by
  another issuance's creator.

Variants (``--variant``):
  true      (default) true migration, ja only in the minimal listing
  full      true migration, manifest lists ja + zh, both present
  alias     the 新柜 migration points ja at the 乙展期 bytes
  missing   true migration, but zh bytes are not loaded (缺档)
  missing-ja  true migration, but the ja bytes are not loaded either

Run:  python3 -m scripts.seed <output_dir> [--variant NAME]
"""
from __future__ import annotations

import argparse
import json
import os

from certplay.model import (
    ManifestEntry, NameGrant, MigrationRow,
    build_certificate, build_ledger, build_manifest, build_migration,
    make_page_bytes,
)

ISSUER_KEY = "issuer-secret-key"
ISSUER_KEY_ID = "issuer-key"
MIGRATION_KEY = "migration-secret-key"
MIGRATION_KEY_ID = "migration-key"
EVIDENCE_KEY = "gallery-evidence-key"

A = "甲展期"
B = "乙展期"

VARIANTS = ("true", "full", "alias", "missing", "missing-ja")


def build(root: str, variant: str = "true") -> dict:
    if variant not in VARIANTS:
        raise ValueError(f"unknown variant {variant!r}; choose from {VARIANTS}")
    import shutil
    if os.path.isdir(root):
        shutil.rmtree(root)
    os.makedirs(root, exist_ok=True)
    for sub in ("certificates", "manifests", "ledgers", "migrations", "fragments"):
        os.makedirs(os.path.join(root, sub), exist_ok=True)

    issuer_keys = {ISSUER_KEY_ID: ISSUER_KEY, MIGRATION_KEY_ID: MIGRATION_KEY}

    # ---- content fragments (bytes differ by issuance, visible text identical) ----
    ja_a = make_page_bytes(
        "ja", title="夜の譜", visible_signature="山室",
        subtitle="甲展期 日本語版", body="甲展期向け本文",
        footnote_lines=("写真提供: 山室", "© 甲展期"),
        salt="issuance-A",
    )
    ja_b = make_page_bytes(
        "ja", title="夜の譜", visible_signature="山室",   # looks identical!
        subtitle="乙展期 日本語版", body="乙展期向け本文",
        footnote_lines=("写真提供: 山室", "© 乙展期"),
        salt="issuance-B",
    )
    zh_a = make_page_bytes(
        "zh", title="夜之谱", visible_signature="山室",
        subtitle="甲展期中文本", body="甲展期中文正文",
        footnote_lines=("摄影: 山室", "© 甲展期"),
        salt="issuance-A",
    )

    d_ja_a, d_ja_b, d_zh_a = ja_a.digest, ja_b.digest, zh_a.digest

    # ---- manifests ----
    entries = [ManifestEntry("ja", d_ja_a, footnote_lines=2)]
    if variant in ("full", "missing", "missing-ja"):
        entries.append(ManifestEntry("zh", d_zh_a, footnote_lines=2))
    manifest_a = build_manifest("manifest-甲", "cert-yamemuro", A, entries,
                                ISSUER_KEY, ISSUER_KEY_ID)
    manifest_b = build_manifest(
        "manifest-乙", "cert-yamemuro-B", B,
        [ManifestEntry("ja", d_ja_b, footnote_lines=2)], ISSUER_KEY, ISSUER_KEY_ID,
    )

    # ---- rights ledger for 甲展期 ----
    grant_ja = NameGrant(name="山室", public_names=("山室", "山室・別名"),
                         languages=("ja",), publishable=True, footnote_lines=2)
    grant_zh = NameGrant(name="山室", public_names=("山室",),
                         languages=("zh",), publishable=True, footnote_lines=2)
    ledger_a = build_ledger(
        "ledger-甲", A, ["ja", "zh"], [grant_ja, grant_zh],
        ISSUER_KEY, ISSUER_KEY_ID, effective_from_ordinal=0, effective_to_ordinal=9,
    )

    # ---- certificates ----
    cert_a = build_certificate(
        "cert-yamemuro", "夜の譜", "离线发行社", A, manifest_a.address,
        _ledger_ref(ledger_a),
        ISSUER_KEY, ISSUER_KEY_ID,
    )
    cert_direct = build_certificate(
        "cert-direct", "昼の譜", "离线发行社", A, manifest_a.address,
        _direct_credit({"ja": "山室", "zh": "山室"}),
        ISSUER_KEY, ISSUER_KEY_ID,
    )

    # ---- signed migration table (exactly one, variant-dependent) ----
    ja_row_digest = d_ja_b if variant == "alias" else d_ja_a
    rows = [MigrationRow("ja", "旧柜", "新柜", ja_row_digest)]
    if variant in ("full", "missing"):
        rows.append(MigrationRow("zh", "旧柜", "新柜", d_zh_a))
    migration = build_migration(A, "旧柜", "新柜", rows, MIGRATION_KEY, MIGRATION_KEY_ID)

    # ---- write files ----
    def write_json(path: str, obj: dict) -> None:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2, sort_keys=True)

    write_json(os.path.join(root, "certificates", "cert-yamemuro.json"), _cert_dict(cert_a))
    write_json(os.path.join(root, "certificates", "cert-direct.json"), _cert_dict(cert_direct))
    write_json(os.path.join(root, "manifests", "manifest-甲.json"), _manifest_dict(manifest_a))
    write_json(os.path.join(root, "manifests", "manifest-乙.json"), _manifest_dict(manifest_b))
    write_json(os.path.join(root, "ledgers", "ledger-甲.json"), _ledger_dict(ledger_a))
    write_json(os.path.join(root, "migrations", "mig.json"), _migration_dict(migration))

    # Which raw bytes are physically present (some variants omit one).
    frags = {"ja.乙.json": ja_b}
    if variant != "missing-ja":
        frags["ja.甲.json"] = ja_a
    if variant not in ("missing", "missing-ja"):
        frags["zh.甲.json"] = zh_a
    for name, frag in frags.items():
        with open(os.path.join(root, "fragments", name), "wb") as fh:
            fh.write(frag.data)

    # Cabinet contents: what each cabinet physically holds for this issuance.
    # A 缺档 means the cabinet manifest simply has no entry for that language.
    cabinet_fragments: dict = {"旧柜": {}, "新柜": {}}
    if variant != "missing-ja":
        cabinet_fragments["新柜"]["ja"] = str(ja_row_digest)
        if variant not in ("alias",):
            cabinet_fragments["旧柜"]["ja"] = str(d_ja_a)
    if variant in ("full", "missing"):
        cabinet_fragments["旧柜"]["zh"] = str(d_zh_a)
        cabinet_fragments["新柜"]["zh"] = str(d_zh_a)

    config = {
        "issuer_keys": issuer_keys,
        "evidence_key": EVIDENCE_KEY,
        "issuance_ordinals": {A: 5, B: 8},
        "open_cabinets": ["旧柜", "新柜"],
    }
    write_json(os.path.join(root, "config.json"), config)
    write_json(os.path.join(root, "cabinet_fragments.json"), cabinet_fragments)

    return {
        "variant": variant,
        "root": root,
        "cert_a": str(cert_a.address),
        "cert_direct": str(cert_direct.address),
        "manifest_a": str(manifest_a.address),
        "manifest_b": str(manifest_b.address),
        "ledger_a": str(ledger_a.address),
        "migration": str(migration.address),
        "d_ja_a": str(d_ja_a),
        "d_ja_b": str(d_ja_b),
        "d_zh_a": str(d_zh_a),
    }


# small shims so seed does not import the reconstruction layer
def _ledger_ref(ledger):
    from certplay.model import Digest, LedgerRef
    return LedgerRef(Digest(str(ledger.address)), tuple(ledger.language_order))


def _direct_credit(names):
    from certplay.model import DirectCredit
    return DirectCredit(names)


def _cert_dict(c) -> dict:
    return {
        "cert_id": c.cert_id, "work_title": c.work_title, "issuer": c.issuer,
        "issuance": c.issuance, "manifest_digest": str(c.manifest_digest),
        "credit": ({"mode": "direct", "names": dict(c.credit.names)}
                   if c.credit.mode == "direct"
                   else {"mode": "ledger", "ledger_digest": str(c.credit.ledger_digest),
                         "language_order": list(c.credit.language_order)}),
        "signature": c.signature, "signer_key_id": c.signer_key_id,
    }


def _manifest_dict(m) -> dict:
    return {
        "manifest_id": m.manifest_id, "cert_id": m.cert_id, "issuance": m.issuance,
        "entries": [{"language": e.language, "fragment_digest": str(e.fragment_digest),
                     "publishable_fields": list(e.publishable_fields),
                     "footnote_lines": e.footnote_lines} for e in m.entries],
        "signature": m.signature, "signer_key_id": m.signer_key_id,
    }


def _ledger_dict(l) -> dict:
    return {
        "ledger_id": l.ledger_id, "issuance": l.issuance,
        "language_order": list(l.language_order),
        "grants": [{"name": g.name, "public_names": list(g.public_names),
                    "languages": list(g.languages), "publishable": g.publishable,
                    "footnote_lines": g.footnote_lines} for g in l.grants],
        "signature": l.signature, "signer_key_id": l.signer_key_id,
        "effective_from_ordinal": l.effective_from_ordinal,
        "effective_to_ordinal": l.effective_to_ordinal,
    }


def _migration_dict(m) -> dict:
    return {
        "issuance": m.issuance, "from_cabinet": m.from_cabinet,
        "to_cabinet": m.to_cabinet, "rows": [r.as_dict() for r in m.rows],
        "signature": m.signature, "signer_key_id": m.signer_key_id,
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("out", nargs="?", default="corpus")
    ap.add_argument("--variant", choices=VARIANTS, default="true")
    args = ap.parse_args()
    print(json.dumps(build(args.out, args.variant), ensure_ascii=False, indent=2))
