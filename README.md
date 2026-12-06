# theater_subtitles

A standalone, dependency-free Python model of a cross-venue theatrical subtitle
pipeline. Everything is addressed by **original frame number**, never by
timecode. The chain only stores what the distribution unit signed; the
distribution index verifies those signatures against the *actual* sample film
timetable; the delivery desk delivers line by line from freshly issued version
frame segments.

```
python3 -m unittest discover -s tests -v   # run the suite (19 tests)
python3 -m theater_subtitles.demo          # end-to-end walkthrough
```

## Modules

| Module | Responsibility |
| --- | --- |
| `frames.py` | Half-open `FrameRange`, real `SourceReel` (bytes + fingerprints), rational playback `rate`, actual `Timetable`. |
| `mapping.py` | `EditMapping` from original → target frames. Explicit `Gap`s; lookups **refuse** to interpolate across discontinuities. Rational rates (2 = slow motion, `1/2` = shrunk segment). |
| `chain.py` | Append-only, hash-linked chain of HMAC-signed `Manifest`s. `verify_integrity()` detects tampering. Manifests are partial by nature. |
| `distribution.py` | `DistributionIndex.verify()` checks a signed manifest against the real timetable and emits evidenced `VerifiedSegment`s. Refuses frames not actually present. `request_segment()` serves translator fragment requests; `assert_source_identity()` blocks cross-version timecode reuse. |
| `cues.py` | `Cue`, `TranslatedCue`, `CueSheet`, `ScriptTicket`, `LanguageAuthorization`, `DeliveredCue` (with `render_srt`). |
| `delivery.py` | `DeliveryDesk`: holds available scripts, received word sheets (valid/draft), screening windows, and immutable `Receipt`s. Line-by-line delivery, per-script credential gating, real SRT materialization. |
| `kit.py` | `ReleaseKit`: positions frozen before dispatch, renders **offline** without the master library, and detects a modified source reel as stale. |
| `framework.py` | `Framework` + `FrameworkSession`: segmented originals + authorized mapping; schedule only after the version is fixed, only requested languages, with back-checks against still-authorized source drafts. |
| `order.py` | Ordinary screening order wired from real material through verification to the desk. |

## How the brief's requirements are covered

* **Only the signed manifest goes on chain** and the index must confirm it
  matches the real timetable → `chain.ManifestChain` + `distribution.verify`
  (tests: `ChainTests`, `MappingAndSegmentTests`).
* **A segment can be shrunk to half / spliced after another** → rational
  `rate` in `CompositionEntry`/`Piece`; `test_segment_shrunk_to_half_...`.
* **Same timecode does not license moving promo subtitles onto the feature** →
  `assert_source_identity`, `test_promo_subtitles_are_not_moved_...`.
* **Partial mappings cannot be completed from two endpoints** → `Gap` + lookups
  that raise `LookupError`; `test_mapping_does_not_interpolate_...`.
* **Index output is evidenced frame segments + target version; translation
  houses request fragments** → `VerifiedSegment`, `SegmentRequest`,
  `Evidence` (source + first/last frame hashes + timetable fingerprint).
* **Desk independently holds scripts, received drafts, screening window, and
  prior deliveries; two-script packages are picked up under two separate
  authorizations** → `DeliveryDesk`, `test_two_scripts_taken_in_two_separate_authorized_movements`.
* **Ordinary order goes real material → delivery, not log-only** →
  `run_screening_order` writes real SRT files; `OrdinaryOrderTests`.
* **Old signed-off drafts stay queryable** → immutable `Receipt`s with
  delivery-time version fingerprint; `WithdrawalAndHistoryTests` and
  `OpeningNightRestoreTests`.
* **Restore original keeps only the withdrawn script; both remain translation
  drafts** → `DeliveryDesk.withdraw_script`; test asserts Latin becomes a draft
  while Cyrillic stays valid and old receipts survive.
* **Each original frame twice, first appearance, boundary check** →
  `test_each_original_frame_twice_and_boundary`.
* **Release kit: freeze positions, render offline, stale on source edit** →
  `kit.ReleaseKit`, `KitTests`.
* **Framework: wait for fixed version, schedule only requested languages,
  back-check authorized source** → `FrameworkSession`, `FrameworkTests`.

## Design notes

* **Frame ranges are half-open** (`[start, end)`), so lengths and hand-off
  boundaries are unambiguous. The brief's "frames 2–5" is modeled as
  `FrameRange(2, 6)` where needed; tests state which convention they use.
* **The chain and the index are separate.** A signature proves *who claimed*
  a timeline; only the index proves the claim matches the real reels.
* **Failures are explicit.** No interpolation, no timecode-based cue reuse, no
  silent repair of a mismatched manifest — mismatches raise or are reported.
* **Receipts are immutable and version-bound.** Re-cutting the film produces
  new receipts; old receipts keep pointing at the version they were delivered
  against.
* Signatures are HMAC-SHA256 with a local keyring to model a private,
  single-venue chain; production would use public-key signatures.
