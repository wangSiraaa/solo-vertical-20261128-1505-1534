"""End-to-end and unit tests for the reservation-market exercise."""

from __future__ import annotations

import json
from pathlib import Path

try:  # use real pytest when available, otherwise the dependency-free shim
    import pytest
except ModuleNotFoundError:  # pragma: no cover
    from tools import pytest_shim as pytest

from reservation.archive import (
    QuotaExceeded,
    encode_portable,
    encode_raw_segments,
    plan_archive,
)
from reservation.decoder import (
    Decoder,
    load_dictionary,
    load_locations,
    parse_frames,
    select_version,
)
from reservation.model import (
    CONSUMES_CREDIT,
    DictVersion,
    RESOLVED,
    WITHIN_EXPIRY,
)
from reservation.normalize import normalise
from reservation.scenarios import (
    late_dictionary_demo,
    raw_subscription_demo,
    v1_only_dictionary,
    v2_dictionary,
)
from reservation.wallet import (
    Desk,
    DeviceCalendar,
    NoFreeSlot,
    NotRedeemable,
    Wallet,
    load_bookings,
)

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


# --------------------------------------------------------------------------- #
# Fixtures
# --------------------------------------------------------------------------- #
@pytest.fixture()
def decoder() -> Decoder:
    return Decoder.from_fixtures(
        FIXTURES / "index" / "stream.bin",
        FIXTURES / "index" / "locations.csv",
        FIXTURES / "index" / "dictionary.json",
    )


@pytest.fixture()
def offer() -> dict:
    return json.loads((FIXTURES / "wallet" / "archive_offer.json").read_text())


@pytest.fixture()
def normalised(decoder):
    return normalise(decoder.decisions)


@pytest.fixture()
def calendar() -> DeviceCalendar:
    return DeviceCalendar.load(FIXTURES / "wallet" / "slots.csv")


@pytest.fixture()
def bookings() -> dict:
    return load_bookings(FIXTURES / "wallet" / "bookings.json")


# --------------------------------------------------------------------------- #
# Stream parsing
# --------------------------------------------------------------------------- #
def test_frames_parse_to_expected_shape():
    locations = load_locations(FIXTURES / "index" / "locations.csv")
    frames = parse_frames(
        (FIXTURES / "index" / "stream.bin").read_bytes(), locations
    )
    assert [(f.loc.offset, f.type_id, f.word_count) for f in frames] == [
        (0, 1, 3),
        (14, 1, 4),
        (32, 2, 3),
    ]
    assert [f.byte_len for f in frames] == [14, 18, 14]


def test_every_frame_has_a_location():
    locations = load_locations(FIXTURES / "index" / "locations.csv")
    frames = parse_frames(
        (FIXTURES / "index" / "stream.bin").read_bytes(), locations
    )
    assert all(f.loc.addr == "R" for f in frames)
    assert [f.loc.block for f in frames] == [11, 11, 11]
    assert [f.loc.tx for f in frames] == [0, 2, 3]


# --------------------------------------------------------------------------- #
# Dictionary selection is by location, not address or type
# --------------------------------------------------------------------------- #
def test_dictionary_selected_by_inclusive_origin():
    versions = load_dictionary(FIXTURES / "index" / "dictionary.json")
    # tx 0 is before the upgrade origin (11,2) -> v1.
    loc_tx0 = parse_frames(
        (FIXTURES / "index" / "stream.bin").read_bytes(),
        load_locations(FIXTURES / "index" / "locations.csv"),
    )[0].loc
    # tx 2 is exactly the origin -> v2 applies (inclusive).
    loc_tx2 = parse_frames(
        (FIXTURES / "index" / "stream.bin").read_bytes(),
        load_locations(FIXTURES / "index" / "locations.csv"),
    )[1].loc
    assert select_version(versions, loc_tx0).key == "v1"
    assert select_version(versions, loc_tx2).key == "v2"


def test_same_address_same_type_different_meaning(decoder):
    """The two type-1 frames share addr R and type id but mean different things."""
    type1 = [d for d in decoder.resolved() if d.frame.type_id == 1]
    assert len(type1) == 2
    tx0 = next(d for d in type1 if d.frame.loc.tx == 0)
    tx2 = next(d for d in type1 if d.frame.loc.tx == 2)
    # Different generations...
    assert tx0.version_key == "v1"
    assert tx2.version_key == "v2"
    # ...and therefore different field sets and different owners.
    assert set(tx0.fields) == {"owner", "expires", "shared_visits"}
    assert set(tx2.fields) == {"owner", "expires", "single", "extensions"}
    assert tx0.fields["owner"] == 2
    assert tx2.fields["owner"] == 1


def test_all_frames_resolve_with_full_dictionary(decoder):
    assert len(decoder.resolved()) == 3
    assert decoder.unresolved() == []


def test_wrong_word_count_stays_unresolved():
    """A frame whose length does not match the in-force dictionary is pending."""
    versions = load_dictionary(FIXTURES / "index" / "dictionary.json")
    locations = load_locations(FIXTURES / "index" / "locations.csv")
    frames = parse_frames(
        (FIXTURES / "index" / "stream.bin").read_bytes(), locations
    )
    # Pretend only v1 exists; the 4-word and type-2 frames cannot be read.
    dec = Decoder(versions=v1_only_dictionary(), frames=frames, decisions=[])
    dec.decide_all()
    assert len(dec.resolved()) == 1
    assert {d.frame.loc.tx for d in dec.unresolved()} == {2, 3}
    # The v1 version is still a valid selection; it just has no matching type.
    assert select_version(v1_only_dictionary(), frames[1].loc).key == "v1"


# --------------------------------------------------------------------------- #
# Late dictionary: fill gaps, never re-sign frozen events
# --------------------------------------------------------------------------- #
def test_late_dictionary_resolves_but_does_not_reinterpret():
    report = late_dictionary_demo(FIXTURES)
    assert report["tx0_frozen_unchanged"] is True
    assert report["old_event_reinterpreted"] is False
    assert report["tx2_now_resolved_as"] == "v2"
    assert report["tx3_now_resolved_as"] == "v2"
    assert report["phase1_old_dictionary_only"]["unresolved"]
    assert report["phase2_v2_arrives_late"]["unresolved"] == []
    assert len(report["phase2_v2_arrives_late"]["newly_resolved"]) == 2


def test_late_dictionary_never_reaches_before_its_origin():
    report = late_dictionary_demo(FIXTURES)
    gate = report["origin_gate_check"]
    assert gate["v2_applies_at_tx0"] is False
    assert gate["v2_applies_at_tx2"] is True


def test_late_dictionary_cannot_change_a_decided_field(decoder):
    """Adding a compatible late version must leave frozen fields byte-identical."""
    frozen_before = {
        d.frame.loc.offset: dict(d.fields) for d in decoder.resolved()
    }
    # A late v3 with the *same* type-1 shape but different names would be a
    # re-interpretation; it must not touch already-frozen frames.
    conflicting = DictVersion(
        key="v3",
        from_block=11,
        from_tx=2,
        types={1: ("owner", "expires", "bonus", "credits")},
    )
    decoder.add_late_dictionary([conflicting])
    frozen_after = {
        d.frame.loc.offset: dict(d.fields) for d in decoder.resolved()
    }
    assert frozen_before == frozen_after


def test_decisions_are_frozen_after_resolution(decoder):
    assert all(d.frozen for d in decoder.resolved())


# --------------------------------------------------------------------------- #
# Normalisation across generations
# --------------------------------------------------------------------------- #
def test_normalisation_old_generation_shared_batch(normalised):
    ent = normalised.entitlements[2]
    # Old type-1 gave 3 shared visits through day 7, freely reschedulable.
    assert ent.visits == 3
    assert ent.valid_through == 7
    assert ent.reschedule_mode == WITHIN_EXPIRY
    # The late type-2 grant added one deferral credit out to day 12.
    assert ent.reschedule_credits == 1
    assert ent.extended_expiry == 12


def test_normalisation_new_generation_splits_slot_and_credit(normalised):
    ent = normalised.entitlements[1]
    # New type-1: one one-time slot through day 7, no deferral credit yet.
    assert ent.visits == 1
    assert ent.valid_through == 7
    assert ent.reschedule_credits == 0
    assert ent.reschedule_mode == CONSUMES_CREDIT


def test_normalised_entitlements_carry_sources(normalised):
    assert normalised.entitlements[1].sources[0].as_dict() == {
        "block": 11,
        "tx": 2,
        "addr": "R",
        "offset": 14,
    }
    # Owner 2's rights come from two different transactions.
    srcs = normalised.entitlements[2].sources
    assert [s.tx for s in srcs] == [0, 3]


def test_reschedule_rules_by_mode(decoder):
    from reservation.model import Entitlement

    # Old shared batch: 3 visits through day 7, one deferral credit out to 12.
    old = Entitlement(
        owner=2, visits=3, valid_through=7, extended_expiry=12,
        reschedule_credits=1, reschedule_mode=WITHIN_EXPIRY,
    )
    # New one-time slot with no deferral credit...
    new_nocredit = Entitlement(
        owner=1, visits=1, valid_through=7, extended_expiry=7,
        reschedule_credits=0, reschedule_mode=CONSUMES_CREDIT,
    )
    # ...and the same slot after a type-2 grant tops it up.
    new_credit = Entitlement(
        owner=1, visits=1, valid_through=7, extended_expiry=9,
        reschedule_credits=1, reschedule_mode=CONSUMES_CREDIT,
    )

    # Old batch moves freely between valid days, pays only beyond its expiry.
    assert old.reschedule_cost(7) == 0
    assert old.reschedule_cost(8) == 1
    assert old.reschedule_cost(13) is None  # beyond extended expiry

    # A new slot with no credit cannot move at all.
    assert new_nocredit.reschedule_cost(7) is None
    # With a credit it may move, but only within its extended reach.
    assert new_credit.reschedule_cost(7) == 1
    assert new_credit.reschedule_cost(9) == 1
    assert new_credit.reschedule_cost(10) is None


# --------------------------------------------------------------------------- #
# Archive cabinet: costs, quota, choice
# --------------------------------------------------------------------------- #
def test_archive_costs_match_offer(decoder, offer, normalised):
    plan = plan_archive(decoder, offer, len(normalised.entitlements))
    costs = {o.name: o.cost for o in plan.options}
    assert costs["portable"] == 12  # 6 bytes x 2 entitlements
    assert costs["raw_full"] == 46  # 14 + 18 + 14
    assert costs["both_complete"] == 58
    assert plan.quota == 46


def test_both_encodings_charged_separately_and_over_quota(decoder, offer, normalised):
    plan = plan_archive(decoder, offer, len(normalised.entitlements))
    both = next(o for o in plan.options if o.name == "both_complete")
    # No free nesting: both ride the same quota, charged separately, and do not
    # fit.
    assert both.cost == 58 > plan.quota
    assert both.feasible is False


def test_archive_chooses_portable_to_carry_old_phone(decoder, offer, normalised):
    plan = plan_archive(decoder, offer, len(normalised.entitlements))
    assert plan.chosen == "portable"
    chosen = next(o for o in plan.options if o.name == "portable")
    assert chosen.feasible
    # Unified encoding lets an old device continue new-generation rights.
    assert chosen.detail["lets_old_device_continue_new_entitlements"] is True


def test_portable_bundle_fits_and_is_source_located(decoder, offer, normalised):
    bundle = encode_portable(decoder, offer, normalised)
    assert bundle["encoding"] == "portable"
    assert bundle["bytes"] == 12
    owners = {e["owner"] for e in bundle["entitlements"]}
    assert owners == {1, 2}
    for e in bundle["entitlements"]:
        assert e["sources"]  # every entitlement knows where it came from


def test_raw_segment_bills_only_chosen_generation(decoder, offer):
    v1 = encode_raw_segments(decoder, offer, "v1")
    v2 = encode_raw_segments(decoder, offer, "v2")
    assert v1["bytes"] == 14
    assert v2["bytes"] == 32
    assert {f["version"] for f in v2["frames"]} == {"v2"}
    assert {f["version"] for f in v1["frames"]} == {"v1"}


def test_portable_never_smuggles_raw_events(decoder, offer, normalised):
    bundle = encode_portable(decoder, offer, normalised)
    # The portable bundle contains normalised entitlements only -- no raw frame
    # payloads ride along for free.
    assert "frames" not in bundle
    assert all("words" not in e for e in bundle["entitlements"])


# --------------------------------------------------------------------------- #
# Raw subscription after the station goes offline
# --------------------------------------------------------------------------- #
def test_raw_subscription_recovers_with_late_dictionary(offer):
    report = raw_subscription_demo(FIXTURES, offer)
    assert report["paid_bytes_for_chosen_generation_only"] == 32
    assert report["source_offline_after_export"] is True
    # Before the dictionary everything is suspended...
    assert all(s["status"] == "unresolved" for s in report["suspended_before_dictionary"])
    # ...afterward the retained raw frames are recognised.
    rec = report["recognised_after_late_dictionary"]
    assert all(r["status"] == RESOLVED for r in rec)
    assert {r["version"] for r in rec} == {"v2"}


# --------------------------------------------------------------------------- #
# Wallet desk
# --------------------------------------------------------------------------- #
def test_desk_attribution_uses_tx_not_type(decoder, normalised, calendar, bookings):
    desk = Desk(decoder, normalised, calendar, bookings)
    attrs = desk.attribution_report()
    assert [(a["tx"], a["version"], a["owner"]) for a in attrs] == [
        (0, "v1", 2),
        (2, "v2", 1),
    ]


def test_desk_places_bookings_in_free_slots(decoder, normalised):
    calendar = DeviceCalendar.load(FIXTURES / "wallet" / "slots.csv")
    bookings = load_bookings(FIXTURES / "wallet" / "bookings.json")
    desk = Desk(decoder, normalised, calendar, bookings)
    report = desk.run()
    ext = [v for v in report.vouchers if v.origin == "external"]
    assert len(ext) == 2
    for v in ext:
        # Day within slot bounds, room matches a real slot.
        assert (v.machine, v.room) in {
            (s.machine, s.room) for s in calendar.slots
        }
        assert any(
            s.machine == v.machine and s.day == v.day
            and s.start <= v.start and v.end <= s.end
            for s in calendar.slots
        )


def test_desk_shift_spends_the_late_extension_credit(decoder, normalised):
    calendar = DeviceCalendar.load(FIXTURES / "wallet" / "slots.csv")
    bookings = load_bookings(FIXTURES / "wallet" / "bookings.json")
    desk = Desk(decoder, normalised, calendar, bookings)
    report = desk.run()
    shift = next(v for v in report.vouchers if v.origin == "shift")
    assert shift.owner == 2
    assert shift.day == 8  # beyond base expiry 7
    # The credit that authorised the deferral traces to the type-2 grant at tx3.
    assert shift.credit_source is not None
    assert shift.credit_source.tx == 3
    # The original day-6 order is superseded, not silently dropped.
    old = next(v for v in report.vouchers if v.owner == 2 and v.day == 6)
    assert old.superseded_by == "day8/B"


def test_desk_shift_does_not_overrun_entitlement(decoder, normalised):
    calendar = DeviceCalendar.load(FIXTURES / "wallet" / "slots.csv")
    bookings = load_bookings(FIXTURES / "wallet" / "bookings.json")
    desk = Desk(decoder, normalised, calendar, bookings)
    report = desk.run()
    owner2 = next(e for e in report.entitlements_after if e["owner"] == 2)
    assert owner2["reschedule_credits"] == 0  # the one credit was spent
    assert owner2["visits"] == 2  # one external + one shifted use one visit each


def test_desk_changes_exactly_one_machine_stop(decoder, normalised):
    calendar = DeviceCalendar.load(FIXTURES / "wallet" / "slots.csv")
    bookings = load_bookings(FIXTURES / "wallet" / "bookings.json")
    desk = Desk(decoder, normalised, calendar, bookings)
    report = desk.run()
    changed = report.stop_change["changed"]
    assert set(changed) == {"M1"}
    # M2 is untouched.
    assert report.calendar["stop_at"]["M2"] == 10


def test_change_one_machine_leaves_others_alone(decoder, normalised):
    calendar = DeviceCalendar.load(FIXTURES / "wallet" / "slots.csv")
    before = dict(calendar.stop_at)
    calendar.change_one_machine_stop("M1", 7)
    after = calendar.stop_at
    assert after["M1"] == 7
    assert after["M2"] == before["M2"]


def test_change_stop_before_committed_booking_is_refused(decoder, normalised, calendar, bookings):
    desk = Desk(decoder, normalised, calendar, bookings)
    desk.place_external()
    desk.apply_shift()
    with pytest.raises(ValueError):
        # M1 has a committed day-7 booking; cannot stop it at day 6.
        calendar.change_one_machine_stop("M1", 6)


def test_vouchers_are_individually_redeemable(decoder, normalised):
    calendar = DeviceCalendar.load(FIXTURES / "wallet" / "slots.csv")
    bookings = load_bookings(FIXTURES / "wallet" / "bookings.json")
    desk = Desk(decoder, normalised, calendar, bookings)
    # Issue without running the partner handoff (which itself redeems them).
    desk.place_external()
    desk.apply_reschedule_request()
    wallet = Wallet("w")
    live = [v for v in desk.vouchers if not v.superseded_by]
    for v in live:
        wallet.receive(v)
    # Redeem each one by one; every code is distinct and works exactly once.
    codes = set()
    for v in live:
        assert v.code not in codes
        codes.add(v.code)
        res = wallet.redeem(v)
        assert res["redeemed"] is True
        with pytest.raises(NotRedeemable):
            wallet.redeem(v)  # cannot double-redeem


def test_prose_is_not_a_redemption(decoder, normalised):
    calendar = DeviceCalendar.load(FIXTURES / "wallet" / "slots.csv")
    bookings = load_bookings(FIXTURES / "wallet" / "bookings.json")
    report = Desk(decoder, normalised, calendar, bookings).run()
    wallet = Wallet("w")
    for v in report.vouchers:
        wallet.receive(v)
    with pytest.raises(NotRedeemable):
        wallet.redeem("kindly honour owner 2 on day 8, room B")


def test_external_handoff_redeems_through_normal_entrance(decoder, normalised):
    calendar = DeviceCalendar.load(FIXTURES / "wallet" / "slots.csv")
    bookings = load_bookings(FIXTURES / "wallet" / "bookings.json")
    report = Desk(decoder, normalised, calendar, bookings).run()
    handoff = report.external_handoff
    assert handoff["wallet"] == "partner"
    assert handoff["prose_refused"] is True
    assert handoff["redeemed"]
    for r in handoff["redeemed"]:
        assert r["redeemed_via"] == "partner.normal"


def test_slot_conflict_is_rejected(decoder, normalised):
    calendar = DeviceCalendar.load(FIXTURES / "wallet" / "slots.csv")
    # Book the whole 9-11 window on day 6 M1, then a second 1h ask must fit in
    # the remaining hour, and a third must fail.
    calendar.reserve(6, "A", 1)
    calendar.reserve(6, "A", 1)
    with pytest.raises(NoFreeSlot):
        calendar.reserve(6, "A", 1)


def test_quota_exceeded_is_raised(decoder, normalised, offer):
    tight = dict(offer)
    tight["quota_units"] = 1
    with pytest.raises(QuotaExceeded):
        encode_portable(decoder, tight, normalised)
