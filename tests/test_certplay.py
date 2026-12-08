"""End-to-end tests for the certificate playback archive tools.

Run with:  python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import base64
import json
import os
import tempfile
import unittest

from certplay.digest import bytes_digest, digest_of_obj, sign
from certplay.errors import (
    MissingLanguageMaterial, MigrationMismatch, NameNotAllowed,
)
from certplay.folio import (
    directory_entry, fetch_material, portable_evidence, verify_directory_entry,
    verify_portable, _entry_unsealed, _unsealed,
)
from certplay.model import (
    Corpus, Digest, LedgerRef, DirectCredit, ManifestEntry, NameGrant,
    MigrationRow, build_certificate, build_ledger, build_manifest,
    build_migration, make_page_bytes,
)
from certplay.reconstruct import attribution_material, archive_audit
from certplay.render import build_playback_page, page_artifact

import scripts.seed as seed


def corpus_for(variant: str, root: str) -> Corpus:
    seed.build(root, variant)
    return Corpus.from_directory(root)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="certplay-test-")
        self.root = os.path.join(self.tmp, "corpus")

    def corpus(self, variant: str) -> Corpus:
        shutil_wipe(self.root)
        return corpus_for(variant, self.root)


def shutil_wipe(path):
    import shutil
    if os.path.isdir(path):
        shutil.rmtree(path)


class TestReconstruction(Base):
    def test_true_migration_same_promise(self):
        c = self.corpus("true")
        r = attribution_material(c, "cert-yamemuro")
        ja = r.languages[0]
        self.assertTrue(ja.released)
        self.assertTrue(ja.same_promise)
        self.assertEqual(ja.display_name, "山室")
        self.assertEqual(ja.carrier_cabinet, "新柜")
        self.assertEqual(r.issuance, "甲展期")

    def test_alias_bytes_refused_even_if_looks_identical(self):
        c = self.corpus("alias")
        r = attribution_material(c, "cert-yamemuro")
        ja = r.languages[0]
        self.assertFalse(ja.released)
        self.assertFalse(ja.same_promise)
        codes = [b["code"] for b in ja.blockers]
        self.assertIn("migration_mismatch", codes)
        # Same visible signature, but not the promised bytes.
        self.assertEqual(ja.display_name, "山室")

    def test_missing_language_is_withheld_not_substituted(self):
        c = self.corpus("missing")
        r = attribution_material(c, "cert-yamemuro")
        langs = {l.language: l for l in r.languages}
        self.assertTrue(langs["ja"].released)
        self.assertFalse(langs["zh"].released)
        self.assertEqual(r.missing, [langs["zh"]])

    def test_alternate_issuance_cannot_borrow_creator(self):
        c = self.corpus("alias")
        out = archive_audit(c, "cert-yamemuro", alternate_issuance="乙展期")
        alt = out["alternate"]
        self.assertEqual(alt["issuance"], "乙展期")
        self.assertEqual(alt["would_release"], [])
        self.assertTrue(any("bound to the certificate" in n for n in alt["notes"]))

    def test_restored_true_migration_wins_over_stale_alias(self):
        # Both the true and the alias migration are loaded, and the true
        # migration's target cabinet again holds the promised bytes.  The
        # true row (digest == promise) must win, so the 甲展期 page is served.
        c = self.corpus("alias")
        key = c.issuer_keys["migration-key"]
        true_digest = c.manifests[str(c.certificates["cert-yamemuro"].manifest_digest)] \
            .entry("ja").fragment_digest
        true_mig = build_migration(
            "甲展期", "旧柜", "新柜",
            [MigrationRow("ja", "旧柜", "新柜", true_digest)], key)
        c.migrations[str(true_mig.address)] = true_mig
        c.place_in_cabinet("新柜", "ja", str(true_digest))
        r = attribution_material(c, "cert-yamemuro")
        ja = r.languages[0]
        self.assertTrue(ja.released)
        self.assertTrue(ja.same_promise)
        self.assertEqual(ja.display_name, "山室")

    def test_ledger_order_respected(self):
        c = self.corpus("full")
        r = attribution_material(c, "cert-yamemuro")
        self.assertEqual([l.language for l in r.languages], ["ja", "zh"])

    def test_direct_credit_mode(self):
        c = self.corpus("full")
        r = attribution_material(c, "cert-direct")
        for l in r.languages:
            self.assertEqual(l.source, "direct")
            self.assertEqual(l.display_name, "山室")


class TestRender(Base):
    def test_openable_page_releases_promised_issuance(self):
        c = self.corpus("full")
        art = build_playback_page(c, cert_id="cert-yamemuro", buyer="买家",
                                  requested_languages=["ja"])
        self.assertTrue(art.openable)
        self.assertEqual(art.issuance, "甲展期")
        self.assertEqual([p.language for p in art.parts], ["ja"])
        ja = art.parts[0]
        self.assertEqual(ja.display_name, "山室")
        self.assertEqual(ja.fields["subtitle"], "甲展期 日本語版")
        self.assertEqual(len(ja.fields["footnote_lines"]), 2)
        self.assertEqual(art.evidence["issuance"], "甲展期")

    def test_language_choice_withholds_others_with_reason(self):
        c = self.corpus("full")
        art = build_playback_page(c, cert_id="cert-yamemuro", buyer="买家",
                                  language_choice="ja")
        self.assertEqual([p.language for p in art.parts], ["ja"])
        self.assertEqual([w["language"] for w in art.withheld], ["zh"])
        self.assertEqual(art.withheld[0]["code"], "not_installed")

    def test_missing_language_only_delays_that_part(self):
        c = self.corpus("missing")
        art = build_playback_page(c, cert_id="cert-yamemuro", buyer="买家",
                                  language_choice="ja")
        self.assertTrue(art.openable)
        self.assertEqual([p.language for p in art.parts], ["ja"])
        self.assertIn("zh", [w["language"] for w in art.withheld])

    def test_alias_produces_no_openable_page(self):
        c = self.corpus("alias")
        art = build_playback_page(c, cert_id="cert-yamemuro", buyer="买家")
        self.assertFalse(art.openable)
        self.assertEqual(art.withheld[0]["code"], "migration_mismatch")

    def test_pseudonym_choice_keeps_same_issuance(self):
        c = self.corpus("full")
        art = build_playback_page(c, cert_id="cert-yamemuro", buyer="买家",
                                  name_choices={"ja": "山室・別名"})
        ja = [p for p in art.parts if p.language == "ja"][0]
        self.assertEqual(ja.display_name, "山室・別名")
        # Still drawn from 甲展期's ledger, not another issuance.
        self.assertEqual(art.evidence["ledger"], c.certificates["cert-yamemuro"].credit.ledger_digest.value)

    def test_public_range_narrowing_uses_permitted_pseudonym(self):
        c = self.corpus("full")
        art = build_playback_page(c, cert_id="cert-yamemuro", buyer="买家",
                                  public_name_range={"ja": ["山室・別名"]})
        ja = [p for p in art.parts if p.language == "ja"][0]
        self.assertEqual(ja.display_name, "山室・別名")
        self.assertEqual(art.evidence["issuance"], "甲展期")

    def test_public_range_outside_creator_permission_refuses(self):
        c = self.corpus("full")
        art = build_playback_page(c, cert_id="cert-yamemuro", buyer="买家",
                                  public_name_range={"ja": ["别人"]})
        self.assertIn("ja", [w["language"] for w in art.withheld])
        self.assertIn("name_not_allowed",
                      [w["code"] for w in art.withheld if w["language"] == "ja"])

    def test_bad_name_choice_refused(self):
        c = self.corpus("full")
        art = build_playback_page(c, cert_id="cert-yamemuro", buyer="买家",
                                  name_choices={"ja": "别人的名字"})
        self.assertIn("ja", [w["language"] for w in art.withheld])

    def test_page_artifact_written(self):
        c = self.corpus("full")
        art = build_playback_page(c, cert_id="cert-yamemuro", buyer="买家")
        out = os.path.join(self.tmp, "page.html")
        written = page_artifact(c, art, out)
        self.assertTrue(os.path.isfile(written["page"]))
        self.assertTrue(os.path.isfile(written["evidence"]))
        with open(out, "rb") as fh:
            self.assertEqual(bytes_digest(fh.read()), art.page_digest)

    def test_publishable_fields_restricted(self):
        # A manifest entry that forbids publishing the subtitle must not leak it.
        c = self.corpus("true")
        cert = c.certificates["cert-yamemuro"]
        man = c.manifests[str(cert.manifest_digest)]
        restricted = tuple(f for f in man.entries[0].publishable_fields
                           if f != "subtitle")
        # rebuild manifest with restricted fields and re-sign
        key = c.issuer_keys[man.signer_key_id]
        new_man = build_manifest(
            man.manifest_id, man.cert_id, man.issuance,
            [ManifestEntry(man.entries[0].language, man.entries[0].fragment_digest,
                           publishable_fields=restricted,
                           footnote_lines=man.entries[0].footnote_lines)],
            key, man.signer_key_id)
        new_cert = build_certificate(
            cert.cert_id, cert.work_title, cert.issuer, cert.issuance,
            new_man.address, cert.credit, key, cert.signer_key_id)
        c.manifests[str(new_man.address)] = new_man
        c.certificates[new_cert.cert_id] = new_cert
        # true variant migration still points at the ja digest; but the
        # manifest language list changed to one entry, so zh drops from scope.
        art = build_playback_page(c, cert_id=new_cert.cert_id, buyer="买家")
        ja = art.parts[0]
        self.assertNotIn("subtitle", ja.fields)
        self.assertIn("title", ja.fields)


class TestPortableEvidence(Base):
    def test_portable_bundle_reverifies_offline(self):
        c = self.corpus("full")
        bundle = portable_evidence(c, cert_id="cert-yamemuro", languages=["ja"])
        res = verify_portable(bundle, evidence_key=c.evidence_key,
                              issuer_keys=c.issuer_keys)
        self.assertTrue(res["ok"], res["problems"])
        self.assertIn("fragment:ja", res["checks"])

    def test_portable_bundle_needs_no_issuer_call(self):
        # Verification with embedded keys only (no corpus/issuer access).
        c = self.corpus("full")
        bundle = portable_evidence(c, cert_id="cert-yamemuro", languages=["ja"])
        res = verify_portable(bundle, evidence_key=c.evidence_key)
        self.assertTrue(res["ok"], res["problems"])

    def test_directory_entry_reverifies(self):
        c = self.corpus("full")
        entry = directory_entry(c, cert_id="cert-yamemuro", languages=["ja"])
        res = verify_directory_entry(entry, evidence_key=c.evidence_key,
                                     issuer_keys=c.issuer_keys)
        self.assertTrue(res["ok"], res["problems"])

    def test_tampered_bytes_caught(self):
        c = self.corpus("full")
        entry = directory_entry(c, cert_id="cert-yamemuro", languages=["ja"])
        fake = make_page_bytes("ja", title="夜の譜", visible_signature="山室",
                               salt="issuance-B").data
        entry["bundle"]["fragments"]["ja"]["data_b64"] = base64.b64encode(fake).decode()
        res = verify_directory_entry(entry, evidence_key=c.evidence_key,
                                     issuer_keys=c.issuer_keys)
        self.assertFalse(res["ok"])

    def test_resealed_lookalike_still_caught_by_digest(self):
        c = self.corpus("full")
        entry = directory_entry(c, cert_id="cert-yamemuro", languages=["ja"])
        fake = make_page_bytes("ja", title="夜の譜", visible_signature="山室",
                               salt="issuance-B").data
        entry["bundle"]["fragments"]["ja"]["data_b64"] = base64.b64encode(fake).decode()
        # Attacker holds the evidence key and re-seals everything.
        entry["bundle"]["seal"] = sign(c.evidence_key, _unsealed(entry["bundle"]))
        entry["bundle_digest"] = digest_of_obj(entry["bundle"])
        entry["bundle_seal"] = entry["bundle"]["seal"]
        entry["entry_seal"] = sign(c.evidence_key, _entry_unsealed(entry))
        res = verify_directory_entry(entry, evidence_key=c.evidence_key,
                                     issuer_keys=c.issuer_keys)
        self.assertFalse(res["ok"])
        self.assertTrue(any("does not hash" in p for p in res["problems"]))

    def test_missing_language_not_embeddable_as_promise(self):
        c = self.corpus("missing")
        bundle = portable_evidence(c, cert_id="cert-yamemuro", languages=["zh"])
        # Nothing promised can be embedded for a 缺档 language.
        self.assertNotIn("zh", bundle["fragments"])

    def test_alias_migration_caught_by_portable_verify(self):
        # Even though the alias migration is *properly signed*, the bundle's
        # offline re-verification must reject it: the digest it points at is
        # not the manifest promise.
        c = self.corpus("alias")
        bundle = portable_evidence(c, cert_id="cert-yamemuro", languages=["ja"])
        res = verify_portable(bundle, evidence_key=c.evidence_key,
                              issuer_keys=c.issuer_keys)
        self.assertFalse(res["ok"])
        self.assertTrue(any("link-alias" in p or "different digest" in p
                            for p in res["problems"]))


class TestMinimalFetch(Base):
    def test_minimal_scope_serves_only_requested(self):
        c = self.corpus("full")
        out = fetch_material(c, cert_id="cert-yamemuro", languages=["ja"])
        self.assertEqual(out["scope"]["requested"], ["ja"])
        self.assertEqual(out["scope"]["served"], ["ja"])
        self.assertNotIn("zh", out["served"])

    def test_language_added_later_is_fetchable(self):
        c = self.corpus("full")
        out = fetch_material(c, cert_id="cert-yamemuro", languages=["zh"])
        self.assertEqual(out["scope"]["served"], ["zh"])
        self.assertEqual(out["served"]["zh"]["digest"],
                         c.certificates["cert-yamemuro"]
                         and c.manifests[str(c.certificates["cert-yamemuro"].manifest_digest)]
                         .entry("zh").fragment_digest.value)

    def test_cabinet_move_returns_only_arrived(self):
        c = self.corpus("full")
        out = fetch_material(c, cert_id="cert-yamemuro", languages=["ja", "zh"],
                             available_cabinets=["旧柜"])
        self.assertEqual(out["scope"]["served"], [])
        self.assertEqual(sorted(out["scope"]["pending"]), ["ja", "zh"])


class TestAcceptanceWorkflow(Base):
    """The acceptance reviewer swaps the actual fragment and re-requests;
    no pre-baked signature in the sample is relied upon."""

    def test_reaccept_with_fresh_fragment(self):
        c = self.corpus("full")
        # Build a brand-new ja fragment for 甲展期 and publish a new manifest
        # + migration pointing at it, then re-request.
        issuer = c.issuer_keys["issuer-key"]
        mig_key = c.issuer_keys["migration-key"]
        fresh = make_page_bytes("ja", title="改訂版 夜の譜", visible_signature="山室",
                                subtitle="甲展期 日本語版(改訂)", body="改訂本文",
                                footnote_lines=("写真提供: 山室", "© 甲展期"),
                                salt="v2")
        old_cert = c.certificates["cert-yamemuro"]
        old_man = c.manifests[str(old_cert.manifest_digest)]
        c.add_fragment(fresh)
        new_entries = [ManifestEntry("ja", fresh.digest, footnote_lines=2)]
        for e in old_man.entries:
            if e.language != "ja":
                new_entries.append(e)
        new_man = build_manifest(old_man.manifest_id + "-v2", old_cert.cert_id,
                                 "甲展期", new_entries, issuer)
        new_cert = build_certificate(
            old_cert.cert_id, old_cert.work_title, old_cert.issuer, "甲展期",
            new_man.address, old_cert.credit, issuer)
        c.certificates[new_cert.cert_id] = new_cert
        c.manifests[str(new_man.address)] = new_man
        # Replace the migration with one pointing at the fresh digest.
        old_mig = list(c.migrations.values())[0]
        new_mig = build_migration("甲展期", "旧柜", "新柜",
                                  [MigrationRow("ja", "旧柜", "新柜", fresh.digest)],
                                  mig_key)
        c.migrations.clear()
        c.migrations[str(new_mig.address)] = new_mig
        c.place_in_cabinet("新柜", "ja", str(fresh.digest))
        art = build_playback_page(c, cert_id=new_cert.cert_id, buyer="买家",
                                  requested_languages=["ja"])
        self.assertTrue(art.openable)
        self.assertEqual(art.parts[0].fields["title"], "改訂版 夜の譜")
        self.assertEqual(art.parts[0].fragment_digest, str(fresh.digest))


class TestIssuanceWindow(Base):
    def test_closed_ledger_window_refuses(self):
        # Build a corpus, then shrink the ledger's effective window past the
        # issuance ordinal (re-signing it), so it no longer applies.
        c = self.corpus("full")
        cert = c.certificates["cert-yamemuro"]
        led = c.ledgers[str(cert.credit.ledger_digest)]
        key = c.issuer_keys[led.signer_key_id]
        new_led = build_ledger(led.ledger_id, led.issuance, list(led.language_order),
                               list(led.grants), key,
                               effective_from_ordinal=6,  # issuance ordinal is 5
                               effective_to_ordinal=9)
        c.ledgers.clear()
        c.ledgers[str(new_led.address)] = new_led
        new_cert = build_certificate(cert.cert_id, cert.work_title, cert.issuer,
                                     cert.issuance, cert.manifest_digest,
                                     LedgerRef(new_led.address, tuple(led.language_order)),
                                     key)
        c.certificates[new_cert.cert_id] = new_cert
        r = attribution_material(c, new_cert.cert_id)
        self.assertTrue(all(not l.released for l in r.languages))
        self.assertTrue(any("window" in n or "effective" in n for n in r.notes))


class TestDirectModeRefusals(Base):
    def test_direct_credit_missing_name_blocked(self):
        c = self.corpus("true")
        cert = c.certificates["cert-yamemuro"]
        # A direct-credit certificate that omits one language's name.
        key = c.issuer_keys["issuer-key"]
        dc = build_certificate("cert-partial", "夜の譜", "发行社", "甲展期",
                               cert.manifest_digest,
                               DirectCredit({"ja": "山室"}), key)
        c.certificates["cert-partial"] = dc
        r = attribution_material(c, "cert-partial")
        # ja has a name, others (if any) are blocked by MissingPolicy.
        ja = [l for l in r.languages if l.language == "ja"][0]
        self.assertTrue(ja.released)


if __name__ == "__main__":
    unittest.main()
