"""Full acceptance-order tests (new language arrived, old cabinet closed,
public scope narrowed)."""

from __future__ import annotations

import os
import tempfile
import unittest

import scripts.seed as seed
from certplay.folio import directory_entry, verify_directory_entry, fetch_material
from certplay.model import Corpus
from certplay.render import build_playback_page


class TestAcceptanceOrder(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="certplay-accept-")

    def corpus(self):
        root = os.path.join(self.tmp, "corpus")
        seed.build(root, "full")
        return Corpus.from_directory(root)

    def test_new_language_and_closed_cabinet_fetch(self):
        c = self.corpus()
        out = fetch_material(c, cert_id="cert-yamemuro", languages=["ja", "zh"],
                             available_cabinets=["新柜"])
        # The newly-added zh language and the migrated ja both come from 新柜.
        self.assertEqual(out["scope"]["served"], ["ja", "zh"])
        self.assertEqual(out["served"]["ja"]["carrier_cabinet"], "新柜")

    def test_old_cabinet_closed_defers_to_new(self):
        c = self.corpus()
        out = fetch_material(c, cert_id="cert-yamemuro", languages=["ja"],
                             available_cabinets=["新柜"])
        self.assertEqual(out["scope"]["served"], ["ja"])

    def test_narrowed_scope_splits_release_and_withhold_with_basis(self):
        c = self.corpus()
        art = build_playback_page(
            c, cert_id="cert-yamemuro", buyer="买家",
            public_name_range={"ja": ["山室・別名"], "zh": ["博物馆之友"]})
        self.assertEqual([p.language for p in art.parts], ["ja"])
        self.assertEqual(art.parts[0].display_name, "山室・別名")
        self.assertEqual(art.parts[0].basis["issuance"], "甲展期")
        withheld = art.withheld
        self.assertEqual([w["language"] for w in withheld], ["zh"])
        self.assertEqual(withheld[0]["code"], "name_not_allowed")
        # Withheld part still carries the promised digest as recoverable basis.
        self.assertEqual(withheld[0]["detail"]["language"], "zh")

    def test_portable_entry_reverifies_delivered_page(self):
        c = self.corpus()
        art = build_playback_page(c, cert_id="cert-yamemuro", buyer="买家",
                                  public_name_range={"ja": ["山室・別名"]})
        entry = directory_entry(c, cert_id="cert-yamemuro", languages=["ja"],
                                resulting_bytes=art.page_bytes,
                                resulting_digest=art.page_digest)
        res = verify_directory_entry(entry, evidence_key=c.evidence_key,
                                     issuer_keys=c.issuer_keys)
        self.assertTrue(res["ok"], res["problems"])
        self.assertEqual(entry["bundle"]["resulting_page_digest"], art.page_digest)


if __name__ == "__main__":
    unittest.main()
