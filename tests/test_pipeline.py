import unittest

from theater_subtitles import (
    AuthorizedMapping,
    CueSheet,
    DeliveryDesk,
    DeliveryRequest,
    DistributionIndex,
    Framework,
    FrameworkSession,
    FrameRange,
    LanguageAuthorization,
    Manifest,
    ManifestChain,
    ManifestMismatch,
    OriginalPiece,
    ScreeningOrder,
    SegmentRequest,
    Timetable,
    TranslatedCue,
    VerifiedSegment,
    build_release_kit,
    build_synthetic_reel,
    run_screening_order,
    CompositionEntry,
    StaleKitError,
    SheetStatus,
    SkipReason,
)


def make_timetable(*entries, reels):
    return Timetable(reels={reel.reel_id: reel for reel in reels}, composition=tuple(entries))


def reel_a():
    return build_synthetic_reel("A", 12, marker="alpha")


def reel_b():
    return build_synthetic_reel("B", 12, marker="beta")


def ab_timetable():
    """Target: A 2-5, then B 0-1.  (Brief: '甲的2–5帧，接着插乙0–1帧'.)"""
    return make_timetable(
        CompositionEntry("A", FrameRange(2, 5)),
        CompositionEntry("B", FrameRange(0, 1)),
        reels=(reel_a(), reel_b()),
    )


def cue(source_id, start, end, text, language="en", script="latin", cid=None):
    return TranslatedCue(
        cue_id=cid or f"{source_id}-{start}-{end}-{language}-{script}",
        source_id=source_id,
        src=FrameRange(start, end),
        text=text,
        language=language,
        script=script,
    )


def sheet(cues, target_version="cut1", language="en", script="latin", sid="sheet1"):
    return CueSheet(
        sheet_id=sid,
        target_version=target_version,
        language=language,
        script=script,
        cues=tuple(cues),
    )


class MappingAndSegmentTests(unittest.TestCase):
    def test_a_frames_go_to_start_and_b_frames_after(self):
        tt = ab_timetable()
        index = DistributionIndex()
        index.register_timetable("cut1", tt)
        manifest = Manifest.from_timetable(
            tt, manifest_id="m1", target_version="cut1", signer="dist"
        )
        report = index.verify(manifest)
        self.assertTrue(report.ok, report.discrepancies)

        a_seg = next(s for s in report.verified_segments if s.source_id == "A")
        b_seg = next(s for s in report.verified_segments if s.source_id == "B")
        self.assertEqual(a_seg.src, FrameRange(2, 5))
        self.assertEqual(a_seg.target, FrameRange(0, 3))
        self.assertEqual(b_seg.src, FrameRange(0, 1))
        self.assertEqual(b_seg.target, FrameRange(3, 4))

    def test_mapping_does_not_interpolate_between_discontinuous_endpoints(self):
        tt = ab_timetable()
        index = DistributionIndex()
        mapping = index.register_timetable("cut1", tt)
        # A frame 6..9 is NOT in the target even though A 2..5 is.  The gap
        # between 5 and ... is unknown; no endpoint interpolation is allowed.
        with self.assertRaises(LookupError):
            mapping.target_range_for(FrameRange(6, 9), "A")
        with self.assertRaises(LookupError):
            mapping.target_range_for(FrameRange(3, 4), "B")

    def test_promo_subtitles_are_not_moved_onto_feature_at_same_timecode(self):
        # Promo version contains A 0-12 whole; feature contains only A 2-5.
        whole = make_timetable(
            CompositionEntry("A", FrameRange(0, 12)), reels=(reel_a(),)
        )
        feature = ab_timetable()
        index = DistributionIndex()
        index.register_timetable("promo", whole)
        index.register_timetable("feature", feature)
        # Same original frame 2 on both versions, but a promo cue at A 0-2 is
        # not allowed to be relocated to the feature just because timecodes
        # would line up.
        with self.assertRaises(LookupError):
            index.mapping("feature").target_range_for(FrameRange(0, 2), "A")
        # A cue within the actually-kept range is fine.
        seg = index.mapping("feature").target_range_for(FrameRange(2, 4), "A")
        self.assertEqual(seg, FrameRange(0, 2))


class DeliveryTests(unittest.TestCase):
    def _build(self):
        tt = ab_timetable()
        index = DistributionIndex()
        index.register_timetable("cut1", tt)
        manifest = Manifest.from_timetable(
            tt, manifest_id="m1", target_version="cut1", signer="dist"
        )
        report = index.verify(manifest)
        return tt, index, report

    def test_a_three_frame_cue_to_target_1_and_b_one_frame_to_target_5(self):
        # Brief numbering is inclusive: target = A frames 2..5 then B 0..1.
        # So A {2,3,4,5} -> target 0..4 and B {0,1} -> target 4..6.  A's
        # frame-3 cue lands on target frame 1; B's frame-1 cue on target 5.
        tt = make_timetable(
            CompositionEntry("A", FrameRange(2, 6)),   # 4 frames -> target 0..4
            CompositionEntry("B", FrameRange(0, 2)),   # 2 frames -> target 4..6
            reels=(reel_a(), reel_b()),
        )
        index = DistributionIndex()
        index.register_timetable("cut1", tt)
        manifest = Manifest.from_timetable(
            tt, manifest_id="m1", target_version="cut1", signer="dist"
        )
        report = index.verify(manifest)
        self.assertTrue(report.ok, report.discrepancies)

        desk = DeliveryDesk()
        desk.make_available("en", "latin")
        desk.receive_cue_sheet(
            sheet([
                cue("A", 3, 4, "alpha line", cid="a3"),
                cue("B", 1, 2, "beta line", cid="b1"),
            ])
        )
        request = DeliveryRequest(
            request_id="r1",
            target_version="cut1",
            segments=report.verified_segments,
            authorizations=(LanguageAuthorization("en", "latin", "cred-en"),),
            presented_credentials=frozenset({"cred-en"}),
            order_id="o1",
        )
        result = desk.deliver(request)
        bundle = result.bundles["en/latin"]
        by_id = {c.cue_id: c for c in bundle.cues}
        # A original frame 3 -> offset 1 -> target frame 1 (one frame).
        self.assertEqual(by_id["a3"].target, FrameRange(1, 2))
        # B original frame 1 -> target start 5 (4 + 1).
        self.assertEqual(by_id["b1"].target, FrameRange(5, 6))
        self.assertEqual(len(bundle.receipts), 2)

    def test_partial_segment_cannot_use_old_a_subtitles(self):
        # Only first segment of target replaced with A 6-9; already bought the
        # same segment but may not substitute original A subtitles.
        reels = (reel_a(), reel_b())
        new_tt = make_timetable(
            CompositionEntry("A", FrameRange(6, 9)),
            reels=reels,
        )
        index = DistributionIndex()
        index.register_timetable("cut2", new_tt)
        manifest = Manifest.from_timetable(
            new_tt, manifest_id="m2", target_version="cut2", signer="dist"
        )
        report = index.verify(manifest)
        self.assertTrue(report.ok)

        desk = DeliveryDesk()
        desk.make_available("en", "latin")
        # Old A 2-5 subtitle sheet is supplied; none of it lies in A 6-9.
        desk.receive_cue_sheet(
            sheet([cue("A", 2, 5, "old alpha", cid="old")], target_version="cut2", sid="s2")
        )
        result = desk.deliver(
            DeliveryRequest(
                request_id="r2",
                target_version="cut2",
                segments=report.verified_segments,
                authorizations=(LanguageAuthorization("en", "latin", "c"),),
                presented_credentials=frozenset({"c"}),
                order_id="o2",
            )
        )
        bundle = result.bundles["en/latin"]
        self.assertEqual(len(bundle.cues), 0)
        self.assertTrue(bundle.skipped)
        self.assertEqual(bundle.skipped[0].reason, SkipReason.NOT_IN_VERSION)

    def test_partial_manifest_rejects_unlisted_frames(self):
        tt = ab_timetable()
        index = DistributionIndex()
        index.register_timetable("cut1", tt)
        # Distribute a manifest covering only A 2-5 via sources=["A"], but
        # claim A 6-9 too by forging a segment.
        manifest = Manifest.from_timetable(
            tt,
            manifest_id="m3",
            target_version="cut1",
            signer="dist",
            sources=["A"],
        )
        report = index.verify(manifest)
        self.assertTrue(report.ok, report.discrepancies)
        self.assertEqual(len(report.verified_segments), 1)

        # A mapping request across a discontinuity must be refused.
        with self.assertRaises(ManifestMismatch):
            index.request_segment(
                SegmentRequest(
                    request_id="req-x",
                    target_version="cut1",
                    source_id="A",
                    src=FrameRange(4, 7),
                    requester="house",
                )
            )


class BothScriptsTests(unittest.TestCase):
    def _setup(self):
        tt = ab_timetable()
        index = DistributionIndex()
        index.register_timetable("cut1", tt)
        manifest = Manifest.from_timetable(
            tt, manifest_id="m1", target_version="cut1", signer="dist"
        )
        report = index.verify(manifest)
        desk = DeliveryDesk()
        desk.make_available("en", "latin")
        desk.make_available("en", "cyrillic")
        desk.receive_cue_sheet(
            sheet([cue("A", 2, 3, "hello", "en", "latin", "l1")],
                  language="en", script="latin", sid="lat")
        )
        desk.receive_cue_sheet(
            sheet([cue("A", 2, 3, "привет", "en", "cyrillic", "c1")],
                  language="en", script="cyrillic", sid="cyr")
        )
        return report, desk

    def test_two_scripts_taken_in_two_separate_authorized_movements(self):
        report, desk = self._setup()
        auths = (
            LanguageAuthorization("en", "latin", "cred-lat"),
            LanguageAuthorization("en", "cyrillic", "cred-cyr"),
        )
        # Only the Latin credential presented: only Latin released.
        first = desk.deliver(
            DeliveryRequest(
                request_id="r-lat",
                target_version="cut1",
                segments=report.verified_segments,
                authorizations=auths,
                presented_credentials=frozenset({"cred-lat"}),
                order_id="both",
            )
        )
        self.assertIn("en/latin", first.bundles)
        self.assertNotIn("en/cyrillic", first.bundles)
        self.assertEqual(first.skipped_scripts["en/cyrillic"], SkipReason.CREDENTIAL_NOT_PRESENTED)

        second = desk.deliver(
            DeliveryRequest(
                request_id="r-cyr",
                target_version="cut1",
                segments=report.verified_segments,
                authorizations=auths,
                presented_credentials=frozenset({"cred-cyr"}),
                order_id="both",
            )
        )
        self.assertIn("en/cyrillic", second.bundles)
        self.assertNotIn("en/latin", second.bundles)

    def test_script_ticket_only_releases_its_own_script(self):
        tt = ab_timetable()
        index = DistributionIndex()
        index.register_timetable("cut1", tt)
        manifest = Manifest.from_timetable(
            tt, manifest_id="m1", target_version="cut1", signer="dist"
        )
        report = index.verify(manifest)
        desk = DeliveryDesk()
        desk.make_available("en", "latin")
        desk.receive_cue_sheet(sheet([cue("A", 2, 3, "hi", cid="l1")], sid="lat"))
        # Ticket is for Cyrillic only; the present credential covers Cyrillic.
        from theater_subtitles.cues import ScriptTicket
        ticket = ScriptTicket("t-cyr", "en", "cyrillic")
        self.assertFalse(ticket.allows_script("en", "latin"))
        self.assertTrue(ticket.allows_script("en", "cyrillic"))
        # Latin authorization is not what the ticket scopes; delivering with
        # only a Cyrillic-scoped ticket must not leak Latin.  (Here the desk
        # is asked for Latin explicitly under a Cyrillic ticket -> not allowed.)
        result = desk.deliver(
            DeliveryRequest(
                request_id="r-ticket",
                target_version="cut1",
                segments=report.verified_segments,
                authorizations=(),  # no authorization covering Latin
                presented_credentials=frozenset({"cred"}),
                order_id="o-t",
            )
        )
        self.assertEqual(result.bundles, {})


class WithdrawalAndHistoryTests(unittest.TestCase):
    def test_restore_original_withdraws_only_requested_script_keeps_history(self):
        tt = ab_timetable()
        index = DistributionIndex()
        index.register_timetable("cut1", tt)
        manifest = Manifest.from_timetable(
            tt, manifest_id="m1", target_version="cut1", signer="dist"
        )
        report = index.verify(manifest)

        desk = DeliveryDesk()
        desk.make_available("en", "latin")
        desk.make_available("en", "cyrillic")
        desk.receive_cue_sheet(
            sheet([cue("A", 2, 4, "lat", "en", "latin", "l1")],
                  language="en", script="latin", sid="lat")
        )
        desk.receive_cue_sheet(
            sheet([cue("A", 2, 4, "cyr", "en", "cyrillic", "c1")],
                  language="en", script="cyrillic", sid="cyr")
        )
        auths = (
            LanguageAuthorization("en", "latin", "cred-lat"),
            LanguageAuthorization("en", "cyrillic", "cred-cyr"),
        )
        both = desk.deliver(
            DeliveryRequest(
                request_id="r-both",
                target_version="cut1",
                segments=report.verified_segments,
                authorizations=auths,
                presented_credentials=frozenset({"cred-lat", "cred-cyr"}),
                order_id="ord",
            )
        )
        old_receipts = both.all_receipts
        self.assertEqual(len(old_receipts), 2)

        # Restore the original sample: withdraw only the requested script
        # (Latin).  Cyrillic stays as an incomplete translation draft.
        touched = desk.withdraw_script("en", "latin", reason="sample restored to original")
        self.assertEqual(touched, ("lat",))
        latin = desk.sheet("lat")
        cyr = desk.sheet("cyr")
        self.assertEqual(latin.status, SheetStatus.DRAFT)
        self.assertEqual(cyr.status, SheetStatus.VALID)
        # Old receipts remain queryable and still point at the delivery-time
        # version fingerprint.
        for receipt in old_receipts:
            self.assertTrue(
                receipt.points_to_version(
                    "cut1", report.verified_segments[0].evidence.timetable_fingerprint
                )
            )
        self.assertEqual(
            {r.receipt_id for r in desk.receipts_for_order("ord")},
            {r.receipt_id for r in old_receipts},
        )

        # After withdrawal the Latin script is unavailable, but Cyrillic is
        # still deliverable and produces a *new* receipt.
        after = desk.deliver(
            DeliveryRequest(
                request_id="r-after",
                target_version="cut1",
                segments=report.verified_segments,
                authorizations=auths,
                presented_credentials=frozenset({"cred-lat", "cred-cyr"}),
                order_id="ord",
            )
        )
        self.assertNotIn("en/latin", after.bundles)
        self.assertEqual(after.skipped_scripts["en/latin"], SkipReason.SCRIPT_UNAVAILABLE)
        self.assertIn("en/cyrillic", after.bundles)
        self.assertTrue(after.bundles["en/cyrillic"].receipts)


class OpeningNightRestoreTests(unittest.TestCase):
    def test_restored_cut_frame_makes_new_draft_while_old_receipt_holds(self):
        # Opening-night version restores A frame 5 (which the earlier cut had
        # dropped).  The acceptance question: does the chosen method produce a
        # new draft whose frames are right, while the old receipt still points
        # to the version it was delivered against?
        earlier = make_timetable(
            CompositionEntry("A", FrameRange(2, 5)),   # target 0..3, frame 5 absent
            CompositionEntry("B", FrameRange(0, 1)),   # target 3..4
            reels=(reel_a(), reel_b()),
        )
        restored = make_timetable(
            CompositionEntry("A", FrameRange(2, 6)),   # target 0..4, frame 5 back
            CompositionEntry("B", FrameRange(0, 1)),   # target 4..5
            reels=(reel_a(), reel_b()),
        )
        index = DistributionIndex()
        index.register_timetable("cut-pre", earlier)
        index.register_timetable("cut-open", restored)

        desk = DeliveryDesk()
        desk.make_available("en", "latin")
        # A cue that IS present pre-restore (A 2..4 -> target 0..2), plus one
        # for the frame that was cut (A 5), which cannot be delivered yet.
        desk.receive_cue_sheet(
            sheet([
                cue("A", 2, 4, "kept line", cid="a2"),
                cue("A", 5, 6, "restored line", cid="a5"),
            ], target_version="cut-pre", sid="pre-sheet")
        )
        pre_manifest = Manifest.from_timetable(
            earlier, manifest_id="m-pre", target_version="cut-pre", signer="dist"
        )
        pre_report = index.verify(pre_manifest)
        self.assertTrue(pre_report.ok)
        pre_result = desk.deliver(
            DeliveryRequest(
                request_id="r-pre",
                target_version="cut-pre",
                segments=pre_report.verified_segments,
                authorizations=(LanguageAuthorization("en", "latin", "cred"),),
                presented_credentials=frozenset({"cred"}),
                order_id="open-night",
            )
        )
        pre_bundle = pre_result.bundles["en/latin"]
        pre_by_id = {c.cue_id: c for c in pre_bundle.cues}
        self.assertEqual(set(pre_by_id), {"a2"})
        self.assertEqual(pre_by_id["a2"].target, FrameRange(0, 2))
        skipped_ids = {s.cue_id for s in pre_bundle.skipped}
        self.assertEqual(skipped_ids, {"a5"})
        old_receipts = pre_bundle.receipts
        self.assertEqual(len(old_receipts), 1)
        old_receipt = old_receipts[0]
        self.assertEqual(old_receipt.target_version, "cut-pre")
        self.assertTrue(
            old_receipt.points_to_version(
                "cut-pre", pre_report.verified_segments[0].evidence.timetable_fingerprint
            )
        )

        # Restore the cut frame.  The same sheet now targets the restored
        # version and must produce a fresh, correctly placed draft at target 3.
        desk.receive_cue_sheet(
            sheet([
                cue("A", 2, 4, "kept line", cid="a2"),
                cue("A", 5, 6, "restored line", cid="a5"),
            ], target_version="cut-open", sid="open-sheet")
        )
        open_manifest = Manifest.from_timetable(
            restored, manifest_id="m-open", target_version="cut-open", signer="dist"
        )
        open_report = index.verify(open_manifest)
        self.assertTrue(open_report.ok, open_report.discrepancies)
        open_result = desk.deliver(
            DeliveryRequest(
                request_id="r-open",
                target_version="cut-open",
                segments=open_report.verified_segments,
                authorizations=(LanguageAuthorization("en", "latin", "cred"),),
                presented_credentials=frozenset({"cred"}),
                order_id="open-night",
            )
        )
        new_bundle = open_result.bundles["en/latin"]
        new_by_id = {c.cue_id: c for c in new_bundle.cues}
        self.assertEqual(set(new_by_id), {"a2", "a5"})
        self.assertEqual(new_by_id["a5"].target, FrameRange(3, 4))
        self.assertTrue(new_bundle.receipts)

        # The old receipt still points at the earlier version and its
        # delivery-time fingerprint; it does not drift onto the restored one.
        self.assertEqual(
            desk.receipt(old_receipt.receipt_id).version_fingerprint,
            old_receipt.version_fingerprint,
        )
        self.assertNotEqual(
            old_receipt.version_fingerprint,
            open_report.verified_segments[0].evidence.timetable_fingerprint,
        )
        self.assertTrue(old_receipt.points_to_version("cut-pre", old_receipt.version_fingerprint))
        self.assertFalse(
            old_receipt.points_to_version("cut-open", open_report.verified_segments[0].evidence.timetable_fingerprint)
        )
        # Every new receipt is bound to the restored version.
        for receipt in new_bundle.receipts:
            self.assertEqual(receipt.target_version, "cut-open")
        self.assertNotEqual(earlier.fingerprint, restored.fingerprint)


class SlowMotionTests(unittest.TestCase):
    def test_each_original_frame_twice_and_boundary(self):
        # A 2-6 at speed 2 -> target 0-8, with B 0-2 following.
        tt = make_timetable(
            CompositionEntry("A", FrameRange(2, 6), rate=2),
            CompositionEntry("B", FrameRange(0, 2), rate=1),
            reels=(reel_a(), reel_b()),
        )
        index = DistributionIndex()
        index.register_timetable("slow", tt)
        manifest = Manifest.from_timetable(
            tt, manifest_id="ms", target_version="slow", signer="dist"
        )
        report = index.verify(manifest)
        self.assertTrue(report.ok, report.discrepancies)

        desk = DeliveryDesk()
        desk.make_available("en", "latin")
        desk.receive_cue_sheet(
            sheet([
                cue("A", 2, 3, "a2", cid="a2"),
                cue("A", 3, 4, "a3", cid="a3"),
                cue("B", 0, 1, "b0", cid="b0"),
            ], target_version="slow")
        )
        result = desk.deliver(
            DeliveryRequest(
                request_id="rs",
                target_version="slow",
                segments=report.verified_segments,
                authorizations=(LanguageAuthorization("en", "latin", "c"),),
                presented_credentials=frozenset({"c"}),
                order_id="os",
            )
        )
        bundle = result.bundles["en/latin"]
        by_id = {c.cue_id: c for c in bundle.cues}
        # First appearance of original A2 at target 0 (occupies 0-2).
        self.assertEqual(by_id["a2"].target, FrameRange(0, 2))
        # Original A3 first appears at target 2 (occupies 2-4).
        self.assertEqual(by_id["a3"].target, FrameRange(2, 4))
        # B starts after A's 8 target frames -> target 8.
        self.assertEqual(by_id["b0"].target, FrameRange(8, 9))
        # Hand-off boundary: A's last target frame is 7, B starts at 8.
        a_seg = next(s for s in report.verified_segments if s.source_id == "A")
        b_seg = next(s for s in report.verified_segments if s.source_id == "B")
        self.assertEqual(a_seg.target.end, b_seg.target.start)

    def test_segment_shrunk_to_half_maps_two_frames_per_target_frame(self):
        # "甲片段可以被缩到一半": A 2-6 (4 frames) at rate 1/2 -> target 0..2.
        # B 0-2 follows at target 2..4.
        tt = make_timetable(
            CompositionEntry("A", FrameRange(2, 6), rate="1/2"),
            CompositionEntry("B", FrameRange(0, 2), rate=1),
            reels=(reel_a(), reel_b()),
        )
        index = DistributionIndex()
        index.register_timetable("half", tt)
        manifest = Manifest.from_timetable(
            tt, manifest_id="mh", target_version="half", signer="dist"
        )
        report = index.verify(manifest)
        self.assertTrue(report.ok, report.discrepancies)
        a_seg = next(s for s in report.verified_segments if s.source_id == "A")
        b_seg = next(s for s in report.verified_segments if s.source_id == "B")
        self.assertEqual(a_seg.target, FrameRange(0, 2))
        self.assertEqual(b_seg.target, FrameRange(2, 4))
        self.assertEqual(a_seg.target.end, b_seg.target.start)

        desk = DeliveryDesk()
        desk.make_available("en", "latin")
        desk.receive_cue_sheet(
            sheet([
                cue("A", 2, 3, "a2", cid="a2"),
                cue("A", 3, 4, "a3", cid="a3"),
                cue("A", 5, 6, "a5", cid="a5"),
                cue("B", 1, 2, "b1", cid="b1"),
            ], target_version="half")
        )
        result = desk.deliver(
            DeliveryRequest(
                request_id="rh",
                target_version="half",
                segments=report.verified_segments,
                authorizations=(LanguageAuthorization("en", "latin", "c"),),
                presented_credentials=frozenset({"c"}),
                order_id="oh",
            )
        )
        by_id = {c.cue_id: c for c in result.bundles["en/latin"].cues}
        # A2 shares target frame 0 with A3; A3 first appears at target 0.
        self.assertEqual(by_id["a2"].target, FrameRange(0, 1))
        self.assertEqual(by_id["a3"].target, FrameRange(0, 1))
        # A5 -> offset 3 -> 1.5 -> floor 1.
        self.assertEqual(by_id["a5"].target, FrameRange(1, 2))
        # B1 starts at target 3 (2 + 1).
        self.assertEqual(by_id["b1"].target, FrameRange(3, 4))



class KitTests(unittest.TestCase):
    def _report(self):
        tt = ab_timetable()
        index = DistributionIndex()
        index.register_timetable("cut1", tt)
        manifest = Manifest.from_timetable(
            tt, manifest_id="m1", target_version="cut1", signer="dist"
        )
        return tt, index.verify(manifest)

    def test_kit_freezes_positions_and_renders_offline(self):
        tt, report = self._report()
        kit = build_release_kit(
            kit_id="kit1",
            target_version="cut1",
            timetable=tt,
            segments=report.verified_segments,
            sheets=[sheet([cue("A", 2, 4, "alpha", cid="a"), cue("B", 0, 1, "beta", cid="b")])],
        )
        self.assertEqual(kit.scripts, ("en/latin",))
        rendered = kit.render("en/latin")
        self.assertIn("alpha", rendered)
        self.assertIn("beta", rendered)
        # The rendered positions are absolute target frames, so no source
        # library was needed.
        frozen = {c.cue_id: c for c in kit.cues}
        self.assertEqual(frozen["a"].target, FrameRange(0, 2))
        self.assertEqual(frozen["b"].target, FrameRange(3, 4))

    def test_modified_source_reel_makes_kit_stale(self):
        tt, report = self._report()
        kit = build_release_kit(
            kit_id="kit1",
            target_version="cut1",
            timetable=tt,
            segments=report.verified_segments,
            sheets=[sheet([cue("A", 2, 4, "alpha", cid="a")])],
        )
        # A venue modifies reel B after the kit was shipped.
        modified_b = build_synthetic_reel("B", 12, marker="beta-mod")
        modified_tt = make_timetable(
            CompositionEntry("A", FrameRange(2, 5)),
            CompositionEntry("B", FrameRange(0, 1)),
            reels=(reel_a(), modified_b),
        )
        self.assertTrue(kit.is_stale_for(modified_tt))
        with self.assertRaises(StaleKitError):
            kit.render("en/latin", require_fresh=modified_tt)
        # A matching venue can still render offline.
        self.assertTrue(kit.render("en/latin", require_fresh=tt))

    def test_kit_drops_cues_outside_verified_segments(self):
        tt, report = self._report()
        kit = build_release_kit(
            kit_id="kit1",
            target_version="cut1",
            timetable=tt,
            segments=report.verified_segments,
            sheets=[sheet([cue("A", 8, 9, "not in cut", cid="outside")])],
        )
        self.assertEqual(kit.cues, ())


class FrameworkTests(unittest.TestCase):
    def _framework(self):
        tt = ab_timetable()
        index = DistributionIndex()
        mapping = index.register_timetable("cut1", tt)
        reels = tt.reels
        pieces = (
            OriginalPiece("A", FrameRange(2, 5), reels["A"].fingerprint),
            OriginalPiece("B", FrameRange(0, 1), reels["B"].fingerprint),
        )
        authorized = AuthorizedMapping.from_edit_mapping(
            "cut1", mapping, authorized_by="dist"
        )
        return Framework("fw1", "cut1", pieces, authorized), index, tt

    def test_waits_for_version_before_scheduling_and_only_requested_scripts(self):
        framework, index, tt = self._framework()
        desk = DeliveryDesk()
        desk.make_available("en", "latin")
        desk.make_available("en", "cyrillic")
        desk.receive_cue_sheet(
            sheet([cue("A", 2, 4, "lat", "en", "latin", "l1")], sid="lat")
        )
        desk.receive_cue_sheet(
            sheet([cue("A", 2, 4, "cyr", "en", "cyrillic", "c1")], sid="cyr")
        )
        session = FrameworkSession(framework, desk)
        session.queue_sheet(
            desk.sheet("lat").sheet,
            LanguageAuthorization("en", "latin", "cred-lat"),
            request_credential="cred-lat",
        )
        session.queue_sheet(
            desk.sheet("cyr").sheet,
            LanguageAuthorization("en", "cyrillic", "cred-cyr"),
            request_credential="cred-cyr",
        )
        self.assertEqual(set(session.queued_sheet_ids), {"lat", "cyr"})
        self.assertFalse(session.is_fixed)
        with self.assertRaises(Exception):
            session.schedule(["en/latin"])

        session.fix_version("cut1")
        produced = session.schedule(["en/latin"])
        self.assertIn("en/latin", produced)
        self.assertNotIn("en/cyrillic", produced)
        self.assertEqual(len(produced["en/latin"]), 1)

    def test_back_check_authorized_source_still_valid(self):
        framework, index, tt = self._framework()
        desk = DeliveryDesk()
        desk.receive_cue_sheet(sheet([cue("A", 2, 4, "lat", cid="l1")], sid="lat"))
        session = FrameworkSession(framework, desk)
        session.queue_sheet(
            desk.sheet("lat").sheet,
            LanguageAuthorization("en", "latin", "cred-lat"),
            request_credential="cred-lat",
        )
        session.fix_version("cut1")
        self.assertTrue(
            session.back_check_authorized_source("lat", source_id="A", src=FrameRange(2, 4))
        )
        # Withdrawn sheet no longer back-checks as authorized.
        desk.withdraw_script("en", "latin", reason="restored")
        self.assertFalse(
            session.back_check_authorized_source("lat", source_id="A", src=FrameRange(2, 4))
        )


class ChainTests(unittest.TestCase):
    def test_signed_manifest_chain_and_tamper_detection(self):
        tt = ab_timetable()
        chain = ManifestChain({"dist": b"secret"})
        manifest = Manifest.from_timetable(
            tt, manifest_id="m1", target_version="cut1", signer="dist"
        )
        chain.append(manifest, signer="dist")
        chain.verify_integrity()
        self.assertEqual(chain.latest_manifest("cut1").manifest_id, "m1")
        self.assertEqual(chain.versions(), ("cut1",))

        # Tamper with a stored block's manifest and re-verify.
        block = chain.blocks[0]
        object.__setattr__(block.manifest, "target_version", "evil")
        with self.assertRaises(Exception):
            chain.verify_integrity()


class OrdinaryOrderTests(unittest.TestCase):
    def test_real_material_to_delivery_writes_files(self):
        import tempfile
        from pathlib import Path

        tt = ab_timetable()
        chain = ManifestChain({"distribution": b"key"})
        index = DistributionIndex()
        with tempfile.TemporaryDirectory() as tmp:
            desk = DeliveryDesk(root=Path(tmp))
            order = ScreeningOrder(
                order_id="ord-1",
                target_version="cut1",
                timetable=tt,
                manifest_id="man-1",
                sheets=(sheet([cue("A", 2, 4, "alpha", cid="a")]),),
                authorizations=(LanguageAuthorization("en", "latin", "cred"),),
                presented_credentials=frozenset({"cred"}),
            )
            outcome = run_screening_order(
                order, chain=chain, index=index, desk=desk, root=Path(tmp)
            )
            self.assertTrue(outcome.ok, outcome.report.discrepancies)
            self.assertIn("en/latin", outcome.delivery.bundles)
            files = outcome.delivery.bundles["en/latin"].files
            self.assertEqual(len(files), 1)
            self.assertTrue(Path(files[0]).exists())
            content = Path(files[0]).read_text(encoding="utf-8")
            self.assertIn("alpha", content)


if __name__ == "__main__":
    unittest.main()
