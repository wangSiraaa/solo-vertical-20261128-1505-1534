"""争议裁决：最早分歧、批尾相同、侧支隔离与两种受理路径。"""

import pytest

from rollup import adjudicator, executor, storage, vm


def test_find_earliest_divergence(submissions, genesis, program):
    step, honest, faulty, _ = adjudicator.find_divergence(
        submissions, genesis, program
    )
    assert step == 2
    assert honest == "X"
    assert faulty == "Y"


def test_tail_identical_but_midstream_differs(submissions, order):
    tail_x = submissions["X"].vector_at(4)
    tail_y = submissions["Y"].vector_at(4)
    assert tail_x == tail_y == (3, 6, 0)
    assert submissions["X"].vector_at(2) != submissions["Y"].vector_at(2)


def test_witness_names_the_unproduced_change(submissions, genesis, program, order):
    verdict = adjudicator.adjudicate("B42", submissions, genesis, program)
    text = verdict.witness.explain(order)
    assert "half" in text
    assert "5,3,0" in text          # 分歧步的前态
    assert "3,3,2" in text          # 诚实方 X 的后态
    assert "3,5,0" in text          # 失职方 Y 的后态


def test_faulty_executor_loses_divergence_step_and_after(submissions, genesis, program):
    verdict = adjudicator.adjudicate("B42", submissions, genesis, program)
    assert verdict.shared_prefix_steps == [1]
    assert verdict.rejected_steps == [2, 3, 4]
    assert not verdict.is_canonical("Y", 2)
    assert not verdict.is_canonical("Y", 4)
    assert verdict.is_canonical("X", 1) and verdict.is_canonical("X", 4)


def test_sibling_branch_is_not_invalidated(submissions, genesis, program, z_branch):
    verdict = adjudicator.adjudicate(
        "B42", submissions, genesis, program, sibling_branches=["Z"]
    )
    assert "Z" in verdict.untouched_branches
    assert z_branch.verify()  # Z 基于独立父状态仍然成立


def test_reject_cross_parent_confrontation(submissions, genesis, program):
    submissions["Y"].parent = "side-confirmed"
    with pytest.raises(ValueError):
        adjudicator.adjudicate("B42", submissions, genesis, program)


def test_no_dispute_when_identical(submissions, genesis, program, order):
    honest_canonical = vm.canonical_states(genesis, program)
    submissions["Y"].checkpoints = {
        step: state for step, state in enumerate(honest_canonical, start=1)
    }
    with pytest.raises(RuntimeError):
        adjudicator.adjudicate("B42", submissions, genesis, program)


def test_economy_and_immediate_agree_when_material_complete(
    submissions, genesis, program, orders
):
    basis = orders["basis"]
    counter = storage.EconomyCounter(
        basis["midpoints"], basis["commitment_fee"],
        orders["economy"]["max_steps_replay_after_lookup"],
    )
    clock = storage.Clock(orders["economy"]["query_budget"])
    economy_verdict, inquiry = adjudicator.adjudicate_economy(
        "B42", submissions, genesis, program, counter, clock, tape_available=True
    )
    immediate_verdict = adjudicator.adjudicate(
        "B42", submissions, genesis, program, mode="immediate"
    )
    assert not inquiry.backlogged
    assert inquiry.queries_used <= orders["economy"]["query_budget"]
    assert economy_verdict.divergence_step == immediate_verdict.divergence_step
    assert economy_verdict.honest == immediate_verdict.honest
    assert economy_verdict.faulty == immediate_verdict.faulty


def test_economy_backlog_when_tape_gone_without_originals(
    submissions, genesis, program, orders
):
    basis = orders["basis"]
    counter = storage.EconomyCounter(
        basis["midpoints"], basis["commitment_fee"],
        orders["economy"]["max_steps_replay_after_lookup"],
    )
    clock = storage.Clock(orders["economy"]["query_budget"])
    verdict, inquiry = adjudicator.adjudicate_economy(
        "B42", submissions, genesis, program, counter, clock, tape_available=False
    )
    assert verdict is None
    assert inquiry.backlogged and "转待办" in inquiry.reason


def test_economy_offline_originals_still_adjudicates(
    submissions, genesis, program, orders
):
    basis = orders["basis"]
    counter = storage.EconomyCounter(
        basis["midpoints"], basis["commitment_fee"],
        orders["economy"]["max_steps_replay_after_lookup"],
        accepted_program=program,
    )
    for name in ("X", "Y"):
        counter.admit(submissions[name], orders["economy"]["storage_credit"])
    clock = storage.Clock(orders["economy"]["query_budget"])
    originals = {step: program[step - 1] for step in (1, 2)}
    verdict, inquiry = adjudicator.adjudicate_economy(
        "B42", submissions, genesis, program, counter, clock,
        tape_available=False, step_originals=originals,
    )
    assert not inquiry.backlogged
    assert verdict.mode == "economy-offline"
    assert verdict.divergence_step == 2 and verdict.honest == "X"
    assert verdict.confirmed_steps == [1, 2]
    # 离线只确认锁定段及前缀，第 3、4 步未经原件重放，不被确认。
    assert not verdict.is_canonical("X", 3)
    assert verdict.is_canonical("X", 2)


def test_economy_offline_rejects_tampered_original(
    submissions, genesis, program, orders
):
    basis = orders["basis"]
    counter = storage.EconomyCounter(
        basis["midpoints"], basis["commitment_fee"],
        orders["economy"]["max_steps_replay_after_lookup"],
        accepted_program=program,
    )
    for name in ("X", "Y"):
        counter.admit(submissions[name], orders["economy"]["storage_credit"])
    clock = storage.Clock(orders["economy"]["query_budget"])
    tampered = {1: program[0], 2: ["half", "p", "q"]}  # 篡改入账账户
    verdict, inquiry = adjudicator.adjudicate_economy(
        "B42", submissions, genesis, program, counter, clock,
        tape_available=False, step_originals=tampered,
    )
    # 篡改的原件与签存片头不符：拒绝裁决并转待办，不让失职方借假原件翻案。
    assert verdict is None and inquiry.backlogged
    assert "片头不符" in inquiry.reason


def test_query_budget_is_enforced(submissions, genesis, program, orders):
    basis = orders["basis"]
    counter = storage.EconomyCounter(
        basis["midpoints"], basis["commitment_fee"],
        orders["economy"]["max_steps_replay_after_lookup"],
    )
    clock = storage.Clock(query_budget=0)
    with pytest.raises(RuntimeError):
        counter.query_midpoint(
            counter.open_inquiry(), clock, submissions, step=2
        )
