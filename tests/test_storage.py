"""两种托管柜：存储款门槛、当场核对、承诺封存与时限。"""

import pytest

from rollup import storage, vm


def test_immediate_requires_full_cell_credit(submissions, program, orders):
    counter = storage.ImmediateCounter(orders["basis"]["balance_cell_fee"])
    needed = counter.required_credit(orders["basis"]["accounts"], orders["basis"]["steps"])
    assert needed == 12
    with pytest.raises(storage.StorageCreditTooLow):
        counter.admit(submissions["X"], program, needed - 1)
    counter.admit(submissions["X"], program, needed)
    assert "X" in counter.hosted


def test_immediate_named_step_verifies_offline(submissions, program, orders):
    counter = storage.ImmediateCounter(orders["basis"]["balance_cell_fee"])
    counter.admit(submissions["X"], program, orders["immediate"]["storage_credit"])
    counter.admit(submissions["Y"], program, orders["immediate"]["storage_credit"])
    # 源带离线：仅凭签存的前态与指令片头核对具名一步。
    assert counter.hosted["X"].verify_named_step(2)
    assert not counter.hosted["Y"].verify_named_step(2)


def test_economy_cheaper_and_rejects_low_fee(submissions, orders):
    basis = orders["basis"]
    counter = storage.EconomyCounter(basis["midpoints"], basis["commitment_fee"])
    assert counter.required_credit() == 2
    with pytest.raises(storage.StorageCreditTooLow):
        counter.admit(submissions["X"], 1)
    counter.admit(submissions["X"], 2)
    seal = counter.seals["X"]
    assert set(seal.commitments) == {2, 4}
    # 主档只存承诺哈希，不含任何完整余额版本。
    assert all(len(value) == 64 for value in seal.commitments.values())


def test_economy_cannot_answer_unnamed_full_state(submissions, orders):
    basis = orders["basis"]
    counter = storage.EconomyCounter(basis["midpoints"], basis["commitment_fee"])
    counter.admit(submissions["X"], 2)
    # 节约柜没有 step3 的任何封存物，无法回答该步具名余额。
    assert 3 not in counter.seals["X"].commitments


def test_response_deadline_tracking(submissions, orders):
    basis = orders["basis"]
    counter = storage.EconomyCounter(basis["midpoints"], basis["commitment_fee"])
    clock = storage.Clock(query_budget=3, deadline_per_query=1)
    inquiry = counter.open_inquiry()
    answer = counter.query_midpoint(inquiry, clock, submissions, step=2)
    assert answer.on_time and answer.matching is False
    assert clock.queries_used == 1


def test_missing_reply_becomes_backlog(submissions, orders):
    basis = orders["basis"]
    counter = storage.EconomyCounter(basis["midpoints"], basis["commitment_fee"])
    clock = storage.Clock(query_budget=3)
    inquiry = counter.open_inquiry()
    answer = counter.query_midpoint(
        inquiry, clock, submissions, step=2,
        respond=lambda executor, step: None,
    )
    assert answer.matching is None and inquiry.backlogged
