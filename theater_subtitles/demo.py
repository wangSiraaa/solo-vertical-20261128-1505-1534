"""End-to-end demonstration of the theater subtitle pipeline.

Run with ``python -m theater_subtitles.demo`` (from the repository root).

It walks a shipping order through every stage described in the exercise:

1. Register the *actual* sample timetable.
2. Sign and chain a distribution manifest; the index checks it against the
   real material and emits evidenced frame segments.
3. Deliver subtitles line-by-line at the desk, in two scripts that must be
   picked up with two separate authorizations.
4. Freeze a release kit and render it with the master library disconnected.
5. Show a stale kit after a venue modifies a source reel.
6. Fix a framework session's version, schedule only the requested language.
7. Restore a cut frame on opening night and confirm a new draft appears while
   old receipts keep pointing at their delivery-time version.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from .chain import Manifest, ManifestChain
from .cues import CueSheet, LanguageAuthorization, TranslatedCue
from .delivery import DeliveryDesk, DeliveryRequest
from .distribution import DistributionIndex
from .framework import AuthorizedMapping, Framework, FrameworkSession, OriginalPiece
from .frames import CompositionEntry, FrameRange, Timetable, build_synthetic_reel
from .kit import StaleKitError, build_release_kit


def _reel(reel_id: str, count: int, marker: str):
    return build_synthetic_reel(reel_id, count, marker=marker)


def _tt(composition, reels):
    return Timetable(
        reels={reel.reel_id: reel for reel in reels}, composition=tuple(composition)
    )


def _cue(source_id, start, end, text, language="en", script="latin", cid=None):
    return TranslatedCue(
        cue_id=cid or f"{source_id}-{start}-{end}-{language}-{script}",
        source_id=source_id,
        src=FrameRange(start, end),
        text=text,
        language=language,
        script=script,
    )


def _sheet(cues, version, language="en", script="latin", sid="sheet"):
    return CueSheet(
        sheet_id=sid,
        target_version=version,
        language=language,
        script=script,
        cues=tuple(cues),
    )


def main() -> None:
    reel_a = _reel("A", 12, "alpha")
    reel_b = _reel("B", 12, "beta")
    timetable = _tt(
        [
            CompositionEntry("A", FrameRange(2, 6)),  # target 0..4
            CompositionEntry("B", FrameRange(0, 1)),  # target 4..5
        ],
        (reel_a, reel_b),
    )

    print("== 1. Register actual timetable ==")
    index = DistributionIndex()
    index.register_timetable("cut1", timetable)
    print("target length:", timetable.target_length, "frames")

    print("\n== 2. Sign + verify manifest ==")
    chain = ManifestChain({"distribution": b"demo-key"})
    manifest = Manifest.from_timetable(
        timetable, manifest_id="man-1", target_version="cut1", signer="distribution"
    )
    chain.append(manifest, signer="distribution")
    chain.verify_integrity()
    report = index.verify(manifest, chain=chain)
    print("index ok:", report.ok)
    for seg in report.verified_segments:
        print(f"  {seg.source_id}{seg.src.to_dict()} -> target {seg.target.to_dict()}")

    print("\n== 3. Delivery desk, two scripts, two credentials ==")
    desk = DeliveryDesk(root=Path(tempfile.mkdtemp(prefix="subs-")))
    desk.make_available("en", "latin")
    desk.make_available("en", "cyrillic")
    desk.receive_cue_sheet(
        _sheet([_cue("A", 3, 4, "alpha line", cid="a3")], "cut1", sid="lat")
    )
    desk.receive_cue_sheet(
        _sheet(
            [_cue("A", 3, 4, "альфа", cid="a3c", script="cyrillic")],
            "cut1",
            script="cyrillic",
            sid="cyr",
        )
    )
    auths = (
        LanguageAuthorization("en", "latin", "cred-lat"),
        LanguageAuthorization("en", "cyrillic", "cred-cyr"),
    )
    first = desk.deliver(
        DeliveryRequest(
            request_id="pick-lat",
            target_version="cut1",
            segments=report.verified_segments,
            authorizations=auths,
            presented_credentials=frozenset({"cred-lat"}),
            order_id="demo-order",
        )
    )
    print("first pickup released:", sorted(first.bundles))
    second = desk.deliver(
        DeliveryRequest(
            request_id="pick-cyr",
            target_version="cut1",
            segments=report.verified_segments,
            authorizations=auths,
            presented_credentials=frozenset({"cred-cyr"}),
            order_id="demo-order",
        )
    )
    print("second pickup released:", sorted(second.bundles))
    for bundle in (*first.bundles.values(), *second.bundles.values()):
        for cue in bundle.cues:
            print(f"  {bundle.script_key}: {cue.cue_id} at target {cue.target.to_dict()}")

    print("\n== 4. Release kit frozen and rendered offline ==")
    kit = build_release_kit(
        kit_id="kit-1",
        target_version="cut1",
        timetable=timetable,
        segments=report.verified_segments,
        sheets=[
            _sheet([_cue("A", 3, 4, "alpha line", cid="a3")], "cut1", sid="lat"),
        ],
    )
    print("kit scripts:", kit.scripts)
    print("rendered offline:\n" + kit.render("en/latin"))

    print("\n== 5. A modified source reel makes the kit stale ==")
    modified = _tt(
        [
            CompositionEntry("A", FrameRange(2, 6)),
            CompositionEntry("B", FrameRange(0, 1)),
        ],
        (reel_a, _reel("B", 12, "beta-mod")),
    )
    print("kit stale for modified venue:", kit.is_stale_for(modified))
    try:
        kit.render("en/latin", require_fresh=modified)
    except StaleKitError as exc:
        print("refused:", exc)

    print("\n== 6. Framework: fix version, schedule only requested language ==")
    mapping = index.mapping("cut1")
    framework = Framework(
        framework_id="fw-1",
        target_version="cut1",
        pieces=(
            OriginalPiece("A", FrameRange(2, 6), reel_a.fingerprint),
            OriginalPiece("B", FrameRange(0, 1), reel_b.fingerprint),
        ),
        mapping=AuthorizedMapping.from_edit_mapping("cut1", mapping, authorized_by="distribution"),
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
    session.fix_version("cut1")
    produced = session.schedule(["en/latin"])
    print("scheduled scripts:", sorted(produced))

    print("\n== 7. Opening-night restore: new draft, old receipt intact ==")
    restored = _tt(
        [
            CompositionEntry("A", FrameRange(2, 7)),  # frame 6 restored
            CompositionEntry("B", FrameRange(0, 1)),
        ],
        (reel_a, reel_b),
    )
    index.register_timetable("cut-open", restored)
    old_receipt = second.bundles["en/cyrillic"].receipts[0]
    desk.receive_cue_sheet(
        _sheet(
            [_cue("A", 6, 7, "restored", cid="a6c", script="cyrillic")],
            "cut-open",
            script="cyrillic",
            sid="cyr-open",
        )
    )
    open_manifest = Manifest.from_timetable(
        restored, manifest_id="man-open", target_version="cut-open", signer="distribution"
    )
    chain.append(open_manifest, signer="distribution")
    open_report = index.verify(open_manifest, chain=chain)
    restored_pickup = desk.deliver(
        DeliveryRequest(
            request_id="pick-open",
            target_version="cut-open",
            segments=open_report.verified_segments,
            authorizations=auths,
            presented_credentials=frozenset({"cred-cyr"}),
            order_id="demo-order",
        )
    )
    for cue in restored_pickup.bundles["en/cyrillic"].cues:
        print(f"  new draft {cue.cue_id} at target {cue.target.to_dict()}")
    print(
        "old receipt still points to its own version:",
        old_receipt.target_version,
        old_receipt.version_fingerprint[:12],
    )


if __name__ == "__main__":
    main()
