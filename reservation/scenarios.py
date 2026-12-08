"""Scenario demonstrations that exercise the tricky parts of the exercise.

These are not part of the "happy" fixture flow; they exist to show that the
decoder behaves correctly under the two hard conditions the prompt calls out:

1. **Late dictionary.**  Suppose the wallet first only holds the old (v1)
   dictionary.  Frames it cannot read -- the 4-word type-1 frame at tx 2 and the
   type-2 frame at tx 3 -- stay *unresolved*.  A v2 dictionary that arrives late
   may resolve exactly those pending frames, but it may **not** re-sign the
   already-decided v1 event at tx 0, and it may not reach back before its own
   origin.

2. **Raw subscription after the station goes offline.**  A phone subscribes to
   the raw segment of one chosen generation and pays storage only for that
   generation.  The archive station then goes offline.  Because the phone kept
   the raw frames, a newly-supplied v2 dictionary still lets it recognise a
   booking it had previously had to suspend as unreadable.
"""

from __future__ import annotations

from pathlib import Path

from .decoder import (
    Decoder,
    load_locations,
    parse_frames,
)
from .model import RESOLVED, UNRESOLVED, DictVersion
from .normalize import normalise


def v1_only_dictionary() -> list[DictVersion]:
    """The dictionary as it looked before the in-block upgrade."""
    return [
        DictVersion(
            key="v1",
            from_block=0,
            from_tx=0,
            types={1: ("owner", "expires", "shared_visits")},
        )
    ]


def v2_dictionary() -> DictVersion:
    return DictVersion(
        key="v2",
        from_block=11,
        from_tx=2,
        types={
            1: ("owner", "expires", "single", "extensions"),
            2: ("owner", "count", "new_expiry"),
        },
    )


def late_dictionary_demo(fixtures: Path) -> dict[str, object]:
    locations = load_locations(fixtures / "index" / "locations.csv")
    frames = parse_frames((fixtures / "index" / "stream.bin").read_bytes(), locations)

    # Phase 1: only the old dictionary is known.
    decoder = Decoder(versions=v1_only_dictionary(), frames=frames, decisions=[])
    decoder.decide_all()
    before = {
        "resolved": [d.as_dict() for d in decoder.resolved()],
        "unresolved": [d.as_dict() for d in decoder.unresolved()],
    }

    # Snapshot the frozen decision at tx 0 so we can prove it never changes.
    tx0_before = next(
        d for d in decoder.decisions if d.frame.loc.tx == 0
    ).as_dict()

    # Phase 2: the v2 dictionary arrives late.
    newly = decoder.add_late_dictionary([v2_dictionary()])
    after = {
        "resolved": [d.as_dict() for d in decoder.resolved()],
        "unresolved": [d.as_dict() for d in decoder.unresolved()],
        "newly_resolved": newly,
    }

    tx0_after = next(d for d in decoder.decisions if d.frame.loc.tx == 0).as_dict()
    tx2 = next(d for d in decoder.decisions if d.frame.loc.tx == 2)
    tx3 = next(d for d in decoder.decisions if d.frame.loc.tx == 3)

    return {
        "phase1_old_dictionary_only": before,
        "phase2_v2_arrives_late": after,
        "old_event_reinterpreted": tx0_before != tx0_after,
        "tx0_frozen_unchanged": tx0_before == tx0_after,
        "tx2_now_resolved_as": tx2.version_key,
        "tx3_now_resolved_as": tx3.version_key,
        "origin_gate_check": {
            # A frame before the late dictionary's origin can never be reached
            # by it: at tx 0 the v2 origin (11,2) is in the future.
            "v2_applies_at_tx0": v2_dictionary().applies_at(frames[0].loc),
            "v2_applies_at_tx2": v2_dictionary().applies_at(frames[1].loc),
        },
    }


def raw_subscription_demo(fixtures: Path, offer: dict) -> dict[str, object]:
    locations = load_locations(fixtures / "index" / "locations.csv")
    frames = parse_frames((fixtures / "index" / "stream.bin").read_bytes(), locations)

    # The phone chooses to subscribe to the *new* generation's raw segment.
    chosen = "v2"
    chosen_frames = [f for f in frames if f.loc.tx in (2, 3)]
    raw_cost = sum(f.byte_len for f in chosen_frames)
    quota = int(offer["quota_units"])
    assert raw_cost <= quota, (raw_cost, quota)

    # With only v1 knowledge, the chosen segment is unreadable: every frame is
    # "suspended" until a dictionary catches up.
    suspended = [
        {
            "offset": f.loc.offset,
            "tx": f.loc.tx,
            "type": f.type_id,
            "status": UNRESOLVED,
        }
        for f in chosen_frames
    ]

    # The archive station goes offline; then a late v2 dictionary arrives and
    # the phone re-reads *its own retained raw frames* to recognise the
    # previously-suspended booking.
    decoder = Decoder(
        versions=v1_only_dictionary() + [v2_dictionary()],
        frames=chosen_frames,
        decisions=[],
    )
    decoder.decide_all()
    recognised = [
        {
            "offset": d.frame.loc.offset,
            "tx": d.frame.loc.tx,
            "type": d.frame.type_id,
            "status": d.status,
            "version": d.version_key,
            "fields": d.fields,
        }
        for d in decoder.decisions
    ]
    ent = normalise(decoder.decisions)

    return {
        "chosen_generation": chosen,
        "paid_bytes_for_chosen_generation_only": raw_cost,
        "source_offline_after_export": bool(offer["source_offline_after_export"]),
        "suspended_before_dictionary": suspended,
        "recognised_after_late_dictionary": recognised,
        "recognised_entitlements": ent.as_dict()["entitlements"],
    }
